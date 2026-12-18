"""Proxy côté Windows pour ouvrir dans le navigateur l'interface servie par Docker dans WSL.

Problème observé sur le poste de l'équipe (WSL en `networkingMode=mirrored`) : depuis Windows, les connexions TCP
vers les ports publiés par WSL perdent leurs paquets d'ouverture. Elles mettent 1, 3, 7 s ou plus à s'établir
(retransmissions), ou échouent ; Chrome et Edge affichent ERR_CONNECTION_TIMED_OUT. Depuis WSL, la même adresse
répond en quelques millisecondes : l'application va bien, c'est le passage réseau Windows -> WSL qui est en cause.

Contournement : ne pas utiliser ce passage réseau. Le proxy écoute sur 127.0.0.1 côté Windows et, pour chaque
connexion du navigateur, relaie les octets dans un `nc` lancé DANS WSL par `wsl.exe` (canal interne de WSL, fiable).
Lancer `wsl.exe` prend environ une seconde : une réserve de canaux est donc ouverte à l'avance, et chaque connexion
du navigateur en prend un aussitôt. Les octets sont relayés tels quels (HTTP non interprété).

Pièges vérifiés :
- ne jamais fermer seulement l'envoi vers le serveur (demi-fermeture) : uvicorn abandonne alors sa réponse.
  À la fin d'une connexion, le processus `nc` est arrêté entièrement ;
- une connexion inactive reste valable au moins 60 s : la réserve est renouvelée après 50 s.

Uniquement la bibliothèque standard : il tourne avec le Python Windows, sans installer de paquet.
Lancement : `py scripts/windows_access_proxy.py` (voir docs/overview/running_the_application.md).
"""

import argparse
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

logger = logging.getLogger("windows_access_proxy")


class WslChannel:
    """Connexion vers `127.0.0.1:port` vue depuis WSL, portée par un processus `nc` lancé par `wsl.exe`."""

    def __init__(self, wsl_distribution: str, target_port: int) -> None:
        # Sans option -N : nc ne demi-ferme jamais la connexion (voir le piège en tête de module).
        self._process = subprocess.Popen(
            ["wsl.exe", "-d", wsl_distribution, "--exec", "nc", "127.0.0.1", str(target_port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.opened_at = time.monotonic()

    def is_usable(self) -> bool:
        """Vrai si le canal est récent et que `nc` tourne encore (il s'arrête si le serveur ferme la connexion)."""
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


def relay_client_to_channel(client_connection: socket.socket, channel: WslChannel) -> None:
    """Copie la requête du navigateur vers WSL jusqu'à ce que le navigateur ferme sa connexion."""
    try:
        while data := client_connection.recv(RELAY_BUFFER_SIZE_BYTES):
            channel.send(data)
    except (OSError, ValueError):
        # OSError : navigateur ou `nc` fermé ; ValueError : canal déjà fermé par l'autre sens.
        pass


def relay_channel_to_client(channel: WslChannel, client_connection: socket.socket) -> None:
    """Copie la réponse de WSL vers le navigateur ; quand le serveur ferme, ferme aussi côté navigateur.

    Sans cette fermeture, le navigateur croirait la connexion encore ouverte et y enverrait sa requête suivante.
    """
    try:
        while data := channel.receive():
            client_connection.sendall(data)
    except (OSError, ValueError):
        pass
    try:
        client_connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def serve_client_connection(client_connection: socket.socket, reserve: WslChannelReserve) -> None:
    """Relie un navigateur à un canal WSL dans les deux sens ; ferme tout dès qu'un des deux côtés a fini."""
    try:
        channel = reserve.take_channel()
    except OSError as launch_error:
        logger.warning("Client refusé, wsl.exe indisponible : %s", launch_error)
        client_connection.close()
        return
    response_thread = threading.Thread(
        target=relay_channel_to_client, args=(channel, client_connection), daemon=True
    )
    response_thread.start()
    relay_client_to_channel(client_connection, channel)
    # Le navigateur a fermé : arrêt complet du canal (jamais de demi-fermeture, voir en tête de module).
    channel.close()
    response_thread.join()
    client_connection.close()


def run_proxy(listen_port: int, wsl_distribution: str, target_port: int, reserved_channel_count: int) -> None:
    """Écoute sur 127.0.0.1:`listen_port` (poste local uniquement) et relaie vers WSL. Ne rend pas la main."""
    reserve = WslChannelReserve(wsl_distribution, target_port, reserved_channel_count)
    reserve.start_filling()
    with socket.create_server(("127.0.0.1", listen_port)) as listening_socket:
        logger.info(
            "Proxy prêt : http://127.0.0.1:%s -> %s, 127.0.0.1:%s (%s canaux en réserve)",
            listen_port, wsl_distribution, target_port, reserved_channel_count,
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
    arguments = argument_parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_proxy(arguments.listen_port, arguments.wsl_distribution, arguments.target_port, arguments.reserved_channels)


if __name__ == "__main__":
    main()
