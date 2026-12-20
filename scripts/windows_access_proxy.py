"""Proxy côté Windows pour ouvrir dans le navigateur l'interface servie par Docker dans WSL.

Problème observé sur le poste de l'équipe (WSL en `networkingMode=mirrored`) : depuis Windows, les connexions TCP
vers les ports publiés par WSL perdent leurs paquets d'ouverture. Elles mettent 1, 3, 7 s ou plus à s'établir
(retransmissions), ou échouent ; Chrome et Edge affichent ERR_CONNECTION_TIMED_OUT. Depuis WSL, la même adresse
répond en quelques millisecondes : l'application va bien, c'est le passage réseau Windows -> WSL qui est en cause.

Contournement : ne pas utiliser ce passage réseau. Le proxy écoute sur 127.0.0.1 côté Windows et, pour chaque
connexion du navigateur, relaie les octets dans un petit relais Python lancé DANS WSL par `wsl.exe` (canal interne
de WSL, fiable ; voir LINUX_SIDE_RELAY_SCRIPT). Lancer `wsl.exe` prend environ une seconde : une réserve de canaux est
donc lancée à l'avance, et chaque connexion du navigateur en prend un aussitôt. Les octets sont relayés tels quels
(HTTP non interprété).

Pièges vérifiés :
- ne jamais fermer seulement l'envoi vers le serveur (demi-fermeture) : uvicorn abandonne alors sa réponse.
  À la fin d'une connexion, le processus du canal est arrêté entièrement ;
- `nc` (utilisé auparavant) se connectait dès son lancement et restait vivant après la fermeture par le serveur.
  Les serveurs ferment une connexion restée sans requête (nginx d'atm-chatbot : 15 s) ou une connexion réutilisée
  après le délai de keep-alive (uvicorn : 5 s) : la requête partait alors dans le vide et la page restait bloquée.
  Le relais Python ne se connecte qu'à l'arrivée du premier octet de la requête et s'arrête dès que le serveur
  ferme, ce que le navigateur voit aussitôt (il rouvre alors une connexion neuve) ;
- la réserve est renouvelée après 50 s, par prudence pour la session `wsl.exe` elle-même ;
- un canal peut mourir avant toute réponse (conteneur redémarré : Docker accepte la
  connexion puis la ferme). Le navigateur recevait alors une réponse vide (ERR_EMPTY_RESPONSE, pages ou
  graphiques incomplets). Une requête GET ou HEAD restée sans aucun octet de réponse est donc rejouée sur un
  canal neuf (MAXIMUM_REPLAY_ATTEMPTS fois au plus) ; jamais une requête qui modifie quelque chose (POST...).

Uniquement la bibliothèque standard : il tourne avec le Python Windows, sans installer de paquet.
Lancement : `py scripts/windows_access_proxy.py` (voir docs/overview/running_the_application.md).
"""

import argparse
import base64
import logging
import queue
import socket
import subprocess
import threading
import time

DEFAULT_LISTEN_PORT = 8090
DEFAULT_TARGET_PORT = 8001
DEFAULT_WSL_DISTRIBUTION = "Ubuntu-SOC"
DEFAULT_RESERVED_CHANNEL_COUNT = 8
# Une connexion inactive tient au moins 60 s côté serveur (mesuré) : marge de 10 s.
MAXIMUM_RESERVED_CHANNEL_AGE_SECONDS = 50.0
# Si la réserve est vide, un client attend au plus ce délai avant d'ouvrir lui-même un canal.
RESERVE_WAIT_TIMEOUT_SECONDS = 3.0
RELAY_BUFFER_SIZE_BYTES = 65536
MAXIMUM_REPLAY_ATTEMPTS = 3
# Au-delà, la requête n'est plus gardée pour être rejouée (un GET tient toujours largement dedans).
MAXIMUM_REPLAYABLE_REQUEST_BYTES = 256 * 1024
REPLAYABLE_REQUEST_PREFIXES = (b"GET ", b"HEAD ")

logger = logging.getLogger("windows_access_proxy")

# Exécuté par python3 dans WSL (argument : port cible). Connexion paresseuse au premier octet reçu, arrêt immédiat
# quand le serveur ferme ou quand le proxy ferme l'entrée. Transmis en base64 : aucun souci de guillemets ni de
# retours à la ligne dans la ligne de commande de wsl.exe.
LINUX_SIDE_RELAY_SCRIPT = """
import os, socket, sys, threading
first_bytes = os.read(0, 65536)
if not first_bytes:
    os._exit(0)
try:
    connection = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
    connection.sendall(first_bytes)
except OSError:
    os._exit(1)
def copy_request():
    try:
        while data := os.read(0, 65536):
            connection.sendall(data)
    except OSError:
        pass
    os._exit(0)
threading.Thread(target=copy_request, daemon=True).start()
try:
    while data := connection.recv(65536):
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
except OSError:
    pass
os._exit(0)
"""


def build_linux_side_relay_command(target_port: int) -> list[str]:
    """Arguments de python3 dans WSL qui lancent LINUX_SIDE_RELAY_SCRIPT vers `target_port`."""
    encoded_script = base64.b64encode(LINUX_SIDE_RELAY_SCRIPT.encode("utf-8")).decode("ascii")
    return [
        "python3", "-c", f"import base64; exec(base64.b64decode('{encoded_script}'))", str(target_port),
    ]


class WslChannel:
    """Connexion vers `127.0.0.1:port` vue depuis WSL, portée par le relais Python lancé par `wsl.exe`."""

    def __init__(self, wsl_distribution: str, target_port: int) -> None:
        self._process = subprocess.Popen(
            ["wsl.exe", "-d", wsl_distribution, "--exec", *build_linux_side_relay_command(target_port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.opened_at = time.monotonic()

    def is_usable(self) -> bool:
        """Vrai si le canal est récent et que son relais tourne encore."""
        return time.monotonic() - self.opened_at < MAXIMUM_RESERVED_CHANNEL_AGE_SECONDS and self._process.poll() is None

    def send(self, data: bytes) -> None:
        self._process.stdin.write(data)

    def receive(self) -> bytes:
        """Retourne les octets disponibles ; b"" quand le serveur a fermé la connexion."""
        return self._process.stdout.read(RELAY_BUFFER_SIZE_BYTES)

    def close(self) -> None:
        if self._process.poll() is None:
            self._process.kill()
        self._process.wait()


class WslChannelReserve:
    """Réserve de canaux déjà ouverts, reconstituée en arrière-plan pour que le navigateur n'attende jamais `wsl.exe`."""

    def __init__(self, wsl_distribution: str, target_port: int, reserved_channel_count: int) -> None:
        self._wsl_distribution = wsl_distribution
        self._target_port = target_port
        self._reserved_channel_count = reserved_channel_count
        self._ready_channels: queue.Queue[WslChannel] = queue.Queue()

    def start_filling(self) -> None:
        threading.Thread(target=self._keep_reserve_full, name="reserve", daemon=True).start()

    def take_channel(self) -> WslChannel:
        """Retourne un canal utilisable : de la réserve si possible, sinon ouvert à la demande."""
        deadline = time.monotonic() + RESERVE_WAIT_TIMEOUT_SECONDS
        while (remaining_seconds := deadline - time.monotonic()) > 0:
            try:
                channel = self._ready_channels.get(timeout=remaining_seconds)
            except queue.Empty:
                break
            if channel.is_usable():
                return channel
            channel.close()
        return WslChannel(self._wsl_distribution, self._target_port)

    def _keep_reserve_full(self) -> None:
        while True:
            self._discard_one_unusable_channel()
            if self._ready_channels.qsize() < self._reserved_channel_count:
                try:
                    self._ready_channels.put(WslChannel(self._wsl_distribution, self._target_port))
                except OSError as launch_error:
                    logger.warning("Impossible de lancer wsl.exe : %s", launch_error)
                    time.sleep(2)
            else:
                time.sleep(0.5)

    def _discard_one_unusable_channel(self) -> None:
        """Examine le plus ancien canal : le remet en file s'il est utilisable, sinon le ferme."""
        try:
            channel = self._ready_channels.get_nowait()
        except queue.Empty:
            return
        if channel.is_usable():
            self._ready_channels.put(channel)
        else:
            channel.close()


class ClientConnectionRelay:
    """Relaie une connexion du navigateur vers un canal WSL, et la rejoue sur un canal neuf si ce canal était mort.

    Un fil lit le navigateur et écrit dans le canal courant ; le fil appelant lit le canal et écrit au navigateur.
    Les octets de la requête sont gardés tant qu'aucune réponse n'est arrivée, pour pouvoir changer de canal.
    """

    def __init__(self, client_connection: socket.socket, reserve: WslChannelReserve) -> None:
        self._client_connection = client_connection
        self._reserve = reserve
        self._lock = threading.Lock()
        self._channel = reserve.take_channel()
        self._sent_request_bytes = bytearray()
        self._has_received_response = False
        self._is_client_finished = False

    def run(self) -> None:
        request_thread = threading.Thread(target=self._relay_client_to_channel, daemon=True)
        request_thread.start()
        replay_attempt_count = 0
        while True:
            channel = self._channel
            self._relay_channel_to_client(channel)
            with self._lock:
                if self._has_received_response or self._is_client_finished or not self._is_request_replayable():
                    break
                if replay_attempt_count >= MAXIMUM_REPLAY_ATTEMPTS:
                    break
                replay_attempt_count += 1
                logger.info("Canal mort avant toute réponse : requête rejouée (essai %s)", replay_attempt_count)
                channel.close()
                self._channel = self._reserve.take_channel()
                try:
                    self._channel.send(bytes(self._sent_request_bytes))
                except (OSError, ValueError):
                    pass
        try:
            self._client_connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        # Fin : arrêt complet du canal (jamais de demi-fermeture, voir en tête de module).
        with self._lock:
            self._channel.close()
        request_thread.join()
        self._client_connection.close()

    def _is_request_replayable(self) -> bool:
        return (
            0 < len(self._sent_request_bytes) <= MAXIMUM_REPLAYABLE_REQUEST_BYTES
            and bytes(self._sent_request_bytes).startswith(REPLAYABLE_REQUEST_PREFIXES)
        )

    def _relay_client_to_channel(self) -> None:
        """Copie la requête du navigateur vers le canal courant jusqu'à ce que le navigateur ferme."""
        try:
            while data := self._client_connection.recv(RELAY_BUFFER_SIZE_BYTES):
                with self._lock:
                    if not self._has_received_response:
                        self._sent_request_bytes += data
                    channel = self._channel
                try:
                    channel.send(data)
                except (OSError, ValueError):
                    # Canal mort : les octets sont gardés et seront rejoués sur le suivant si c'est possible.
                    pass
        except OSError:
            pass
        with self._lock:
            self._is_client_finished = True
            # Le navigateur a fermé : arrêter le canal débloque la lecture de la réponse.
            self._channel.close()

    def _relay_channel_to_client(self, channel: WslChannel) -> None:
        """Copie la réponse du canal vers le navigateur jusqu'à sa fermeture."""
        try:
            while data := channel.receive():
                with self._lock:
                    self._has_received_response = True
                    self._sent_request_bytes.clear()
                self._client_connection.sendall(data)
        except (OSError, ValueError):
            pass


def serve_client_connection(client_connection: socket.socket, reserve: WslChannelReserve) -> None:
    """Relie un navigateur à un canal WSL dans les deux sens ; ferme tout dès qu'un des deux côtés a fini."""
    try:
        relay = ClientConnectionRelay(client_connection, reserve)
    except OSError as launch_error:
        logger.warning("Client refusé, wsl.exe indisponible : %s", launch_error)
        client_connection.close()
        return
    relay.run()


def run_proxy(
    listen_port: int,
    wsl_distribution: str,
    target_port: int,
    reserved_channel_count: int,
    listen_address: str = "127.0.0.1",
) -> None:
    """Écoute sur `listen_address`:`listen_port` et relaie vers WSL. Ne rend pas la main.

    Par défaut 127.0.0.1 : ce poste seulement. 0.0.0.0 ouvre l'interface aux autres postes du réseau (onglet IA
    partagé, par exemple) : l'application n'ayant pas encore de comptes, restreindre au pare-feu Windows.
    """
    reserve = WslChannelReserve(wsl_distribution, target_port, reserved_channel_count)
    reserve.start_filling()
    with socket.create_server((listen_address, listen_port)) as listening_socket:
        logger.info(
            "Proxy prêt : http://%s:%s -> %s, 127.0.0.1:%s (%s canaux en réserve)",
            listen_address, listen_port, wsl_distribution, target_port, reserved_channel_count,
        )
        while True:
            client_connection, _ = listening_socket.accept()
            threading.Thread(
                target=serve_client_connection, args=(client_connection, reserve), daemon=True
            ).start()


def main() -> None:
    argument_parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    argument_parser.add_argument("--listen-port", type=int, default=DEFAULT_LISTEN_PORT)
    argument_parser.add_argument("--wsl-distribution", default=DEFAULT_WSL_DISTRIBUTION)
    argument_parser.add_argument("--target-port", type=int, default=DEFAULT_TARGET_PORT)
    argument_parser.add_argument("--reserved-channels", type=int, default=DEFAULT_RESERVED_CHANNEL_COUNT)
    argument_parser.add_argument(
        "--listen-address", default="127.0.0.1", help="0.0.0.0 pour les autres postes du réseau (voir la doc)."
    )
    arguments = argument_parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_proxy(
        arguments.listen_port,
        arguments.wsl_distribution,
        arguments.target_port,
        arguments.reserved_channels,
        arguments.listen_address,
    )


if __name__ == "__main__":
    main()
