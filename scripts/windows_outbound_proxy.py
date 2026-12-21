"""Proxy de SORTIE, solution TEMPORAIRE du poste de développement Windows + WSL : les requêtes du conteneur
`ia_worker` vers les serveurs de Claude partent de Windows, pas du réseau de WSL.

Problème mesuré (docs/technical/ai_assistant.md, « Lenteur ») : depuis Docker dans WSL, une connexion HTTPS déjà
ouverte vers api.anthropic.com cesse parfois de répondre. Claude Code attend alors 70 s (« Connection error ») ou
jusqu'à 10 min (« Request timed out ») avant de réessayer : une réponse de 10 s en prend 1 à 12 min. Depuis Windows,
les mêmes requêtes passent normalement. En production (Linux sans WSL) ce proxy n'a pas lieu d'être :
AI_WORKER_HTTPS_PROXY reste vide dans le .env.

Fonctionnement (tourne DANS WSL, lancé par scripts/start_windows_outbound_proxy.ps1) :
1. écoute sur l'adresse de la passerelle Docker (172.17.0.1, `host.docker.internal` vu des conteneurs) : seuls WSL et
   ses conteneurs la joignent ; rien n'est ouvert sur le réseau local ;
2. le conteneur envoie `CONNECT api.anthropic.com:443` (variable HTTPS_PROXY, respectée par Claude Code) ;
3. seuls les noms de ALLOWED_HOST_SUFFIXES, port 443, sont acceptés (sinon 403) ;
4. pour chaque tunnel, le Python WINDOWS est lancé par l'interopérabilité de WSL (canal interne, fiable, le même que
   celui de windows_access_proxy.py) ; c'est lui qui ouvre la connexion TCP depuis Windows ;
5. les octets sont relayés tels quels : le TLS reste de bout en bout entre Claude Code et Anthropic. Le proxy ne voit
   ni le jeton ni le contenu, et ne journalise que le nom de l'hôte.

Le relais Windows écrit un octet d'état (CONNECTION_OPENED_STATUS ou CONNECTION_FAILED_STATUS) avant tout octet du
serveur : le proxy répond « 200 » ou « 502 » au conteneur en conséquence. Quand l'un des deux côtés ferme, le tunnel
entier est fermé (pas de demi-fermeture : même choix que windows_access_proxy.py).

Uniquement la bibliothèque standard, des deux côtés.
Lancement manuel, dans WSL : `python3 scripts/windows_outbound_proxy.py --windows-python /mnt/c/.../python.exe`.
"""

import argparse
import base64
import logging
import socket
import subprocess
import threading

DEFAULT_LISTEN_ADDRESS = "172.17.0.1"
DEFAULT_LISTEN_PORT = 8094
# Noms autorisés (le nom lui-même ou un sous-domaine) : ceux dont Claude Code a besoin, rien d'autre.
ALLOWED_HOST_SUFFIXES = ("anthropic.com", "claude.ai", "claude.com")
ALLOWED_PORTS = (443,)
MAXIMUM_REQUEST_HEAD_BYTES = 8192
RELAY_BUFFER_SIZE_BYTES = 65536
CONNECTION_OPENED_STATUS = b"\x01"
CONNECTION_FAILED_STATUS = b"\x00"
# Délai pour que le relais Windows démarre et se connecte (démarrage ≈ 0,5 s, connexion ≈ 0,3 s mesurés).
WINDOWS_RELAY_CONNECT_TIMEOUT_SECONDS = 15

logger = logging.getLogger("windows_outbound_proxy")

# Exécuté par le Python Windows (arguments : hôte, port). Transmis en base64 : aucun souci de guillemets.
# Les flux standard sont passés en binaire (Windows traduirait sinon les retours à la ligne et casserait le TLS).
WINDOWS_SIDE_RELAY_SCRIPT = """
import os, socket, sys, threading
if os.name == "nt":
    import msvcrt
    msvcrt.setmode(0, os.O_BINARY)
    msvcrt.setmode(1, os.O_BINARY)
try:
    connection = socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=10)
    connection.settimeout(None)
except OSError:
    os.write(1, b"\\x00")
    os._exit(1)
os.write(1, b"\\x01")
def copy_from_container():
    try:
        while data := os.read(0, 65536):
            connection.sendall(data)
    except OSError:
        pass
    os._exit(0)
threading.Thread(target=copy_from_container, daemon=True).start()
try:
    while data := connection.recv(65536):
        view = memoryview(data)
        while view:
            written = os.write(1, view)
            view = view[written:]
except OSError:
    pass
os._exit(0)
"""


def build_windows_relay_command(windows_python_path: str, host: str, port: int) -> list[str]:
    """Ligne de commande qui lance le relais avec le Python Windows (chemin vu depuis WSL, /mnt/c/...)."""
    encoded_script = base64.b64encode(WINDOWS_SIDE_RELAY_SCRIPT.encode("utf-8")).decode("ascii")
    return [windows_python_path, "-c", f"import base64; exec(base64.b64decode('{encoded_script}'))", host, str(port)]


def parse_connect_request(request_head: bytes) -> tuple[str, int] | None:
    """Hôte et port d'une requête `CONNECT hôte:port HTTP/1.1` ; None si ce n'est pas une telle requête."""
    first_line = request_head.split(b"\r\n", 1)[0].decode("latin-1")
    parts = first_line.split(" ")
    if len(parts) != 3 or parts[0].upper() != "CONNECT" or not parts[2].startswith("HTTP/"):
        return None
    host, separator, port_text = parts[1].rpartition(":")
    if not separator or not host or not port_text.isdigit():
        return None
    return host.strip("[]").lower(), int(port_text)


def is_destination_allowed(host: str, port: int, allowed_host_suffixes=ALLOWED_HOST_SUFFIXES) -> bool:
    """Vrai pour un nom autorisé (lui-même ou un sous-domaine) sur un port autorisé. Jamais une adresse IP."""
    if port not in ALLOWED_PORTS:
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in allowed_host_suffixes)


def read_request_head(client_socket: socket.socket) -> tuple[bytes, bytes]:
    """Lit l'en-tête de la requête du conteneur. Retourne (en-tête, octets déjà reçus après l'en-tête)."""
    received = b""
    while b"\r\n\r\n" not in received:
        data = client_socket.recv(4096)
        if not data:
            break
        received += data
        if len(received) > MAXIMUM_REQUEST_HEAD_BYTES:
            break
    head, _separator, remainder = received.partition(b"\r\n\r\n")
    return head, remainder


class OutboundTunnel:
    """Un tunnel : socket du conteneur <-> relais Python Windows (stdin/stdout) <-> serveur distant."""

    def __init__(self, client_socket: socket.socket, windows_python_path: str, allowed_host_suffixes) -> None:
        self._client_socket = client_socket
        self._windows_python_path = windows_python_path
        self._allowed_host_suffixes = allowed_host_suffixes
        self._windows_relay: subprocess.Popen | None = None
        self._close_lock = threading.Lock()
        self._is_closed = False

    def run(self) -> None:
        """Traite la connexion jusqu'à sa fermeture. Ne lève pas : toute erreur ferme simplement le tunnel."""
        try:
            self._client_socket.settimeout(WINDOWS_RELAY_CONNECT_TIMEOUT_SECONDS)
            request_head, early_bytes = read_request_head(self._client_socket)
            destination = parse_connect_request(request_head)
            if destination is None:
                self._reply_and_close(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")
                return
            host, port = destination
            if not is_destination_allowed(host, port, self._allowed_host_suffixes):
                logger.warning("Destination refusée : %s:%s", host[:100], port)
                self._reply_and_close(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            if not self._open_windows_relay(host, port):
                logger.warning("Windows n'a pas pu joindre %s:%s", host, port)
                self._reply_and_close(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            self._client_socket.settimeout(None)
            self._client_socket.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            if early_bytes:
                self._windows_relay.stdin.write(early_bytes)
            logger.info("Tunnel ouvert vers %s:%s", host, port)
            threading.Thread(target=self._copy_container_to_windows, daemon=True).start()
            self._copy_windows_to_container()
        except OSError:
            pass
        finally:
            self._close()

    def _open_windows_relay(self, host: str, port: int) -> bool:
        self._windows_relay = subprocess.Popen(
            build_windows_relay_command(self._windows_python_path, host, port),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        status = self._windows_relay.stdout.read(1)
        return status == CONNECTION_OPENED_STATUS

    def _copy_container_to_windows(self) -> None:
        try:
            while data := self._client_socket.recv(RELAY_BUFFER_SIZE_BYTES):
                self._windows_relay.stdin.write(data)
        except (OSError, ValueError):
            pass
        self._close()

    def _copy_windows_to_container(self) -> None:
        try:
            while data := self._windows_relay.stdout.read(RELAY_BUFFER_SIZE_BYTES):
                self._client_socket.sendall(data)
        except (OSError, ValueError):
            pass

    def _reply_and_close(self, response: bytes) -> None:
        try:
            self._client_socket.sendall(response)
        except OSError:
            pass
        self._close()

    def _close(self) -> None:
        # Les deux sens s'arrêtent ensemble : socket fermée et relais Windows arrêté (pas de demi-fermeture).
        with self._close_lock:
            if self._is_closed:
                return
            self._is_closed = True
        try:
            self._client_socket.close()
        except OSError:
            pass
        if self._windows_relay is not None and self._windows_relay.poll() is None:
            self._windows_relay.kill()


def serve_forever(listen_address: str, listen_port: int, windows_python_path: str,
                  allowed_host_suffixes=ALLOWED_HOST_SUFFIXES, ready_event: threading.Event | None = None) -> None:
    """Accepte les connexions et ouvre un tunnel (un thread) pour chacune. Bloque jusqu'à l'arrêt du processus."""
    listening_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listening_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listening_socket.bind((listen_address, listen_port))
    listening_socket.listen(64)
    logger.info("Proxy de sortie à l'écoute sur %s:%s (sortie par Windows : %s)", listen_address, listen_port,
                windows_python_path)
    if ready_event is not None:
        ready_event.set()
    while True:
        client_socket, _address = listening_socket.accept()
        tunnel = OutboundTunnel(client_socket, windows_python_path, allowed_host_suffixes)
        threading.Thread(target=tunnel.run, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(description="Proxy de sortie : conteneurs de WSL -> Internet par Windows.")
    parser.add_argument("--windows-python", required=True, help="Chemin du python.exe Windows vu depuis WSL (/mnt/c/...)")
    parser.add_argument("--listen-address", default=DEFAULT_LISTEN_ADDRESS)
    parser.add_argument("--listen-port", type=int, default=DEFAULT_LISTEN_PORT)
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    serve_forever(arguments.listen_address, arguments.listen_port, arguments.windows_python)


if __name__ == "__main__":
    main()
