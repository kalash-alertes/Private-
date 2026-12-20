"""Relais du proxy d'accès Windows, testé avec un faux canal (aucun appel à wsl.exe ni au réseau)."""

import socket
import threading
import time

from scripts import windows_access_proxy
from scripts.windows_access_proxy import WslChannelReserve, serve_client_connection


class FakeWslChannel:
    """Canal simulé : renvoie une réponse fixe, puis « le serveur ferme » ; mémorise ce qu'il a reçu."""

    def __init__(self, response: bytes = b"HTTP/1.1 200 OK\r\n\r\nbonjour", is_usable: bool = True) -> None:
        self.received = b""
        self.is_closed = False
        self._pending_response = [response]
        self._usable = is_usable
        self._request_arrived = threading.Event()

    def is_usable(self) -> bool:
        return self._usable

    def send(self, data: bytes) -> None:
        if self.is_closed:
            raise ValueError("canal fermé")
        self.received += data
        self._request_arrived.set()

    def receive(self) -> bytes:
        # Comme un vrai serveur : répond après avoir reçu la requête, puis ferme la connexion.
        self._request_arrived.wait(timeout=5)
        return self._pending_response.pop() if self._pending_response else b""

    def close(self) -> None:
        self.is_closed = True


class ReserveReturning:
    def __init__(self, channel: FakeWslChannel) -> None:
        self.channel = channel

    def take_channel(self) -> FakeWslChannel:
        return self.channel


def test_request_and_response_are_relayed_and_browser_sees_the_close() -> None:
    browser_side, proxy_side = socket.socketpair()
    channel = FakeWslChannel()
    relay = threading.Thread(target=serve_client_connection, args=(proxy_side, ReserveReturning(channel)))
    relay.start()

    browser_side.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
    response = b""
    browser_side.settimeout(5)
    while data := browser_side.recv(1024):  # se termine car le proxy ferme côté navigateur
        response += data
    browser_side.close()
    relay.join(timeout=5)

    assert response == b"HTTP/1.1 200 OK\r\n\r\nbonjour"
    assert channel.received == b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"
    assert channel.is_closed and not relay.is_alive()


def test_reserve_skips_unusable_channels_and_opens_one_when_empty(monkeypatch) -> None:
    opened_channels = []

    def open_new_channel(_distribution, _port):
        opened_channels.append(FakeWslChannel())
        return opened_channels[-1]

    monkeypatch.setattr(windows_access_proxy, "WslChannel", open_new_channel)
    monkeypatch.setattr(windows_access_proxy, "RESERVE_WAIT_TIMEOUT_SECONDS", 0.1)
    reserve = WslChannelReserve("Ubuntu-SOC", 8001, reserved_channel_count=2)
    expired_channel, ready_channel = FakeWslChannel(is_usable=False), FakeWslChannel()
    reserve._ready_channels.put(expired_channel)
    reserve._ready_channels.put(ready_channel)

    assert reserve.take_channel() is ready_channel
    assert expired_channel.is_closed
    started = time.monotonic()
    assert reserve.take_channel() is opened_channels[0]
    assert time.monotonic() - started < 1


def test_reserved_channel_expires_before_the_server_closes_idle_connections() -> None:
    # Le serveur garde une connexion inactive au moins 60 s (mesuré) : la réserve doit renouveler avant.
    assert windows_access_proxy.MAXIMUM_RESERVED_CHANNEL_AGE_SECONDS < 60


class ReserveReturningInOrder:
    def __init__(self, *channels: FakeWslChannel) -> None:
        self.channels = list(channels)

    def take_channel(self) -> FakeWslChannel:
        return self.channels.pop(0)


def exchange_through_proxy(request: bytes, reserve) -> bytes:
    browser_side, proxy_side = socket.socketpair()
    relay = threading.Thread(target=serve_client_connection, args=(proxy_side, reserve))
    relay.start()
    browser_side.sendall(request)
    response = b""
    browser_side.settimeout(5)
    while data := browser_side.recv(1024):
        response += data
    browser_side.close()
    relay.join(timeout=5)
    assert not relay.is_alive()
    return response


def test_page_request_is_replayed_when_the_reserved_channel_was_dead() -> None:
    # Canal mort (conteneur redémarré) : fermé sans un octet de réponse. Le navigateur ne doit pas voir de page vide.
    dead_channel, fresh_channel = FakeWslChannel(response=b""), FakeWslChannel()
    request = b"GET /alertes HTTP/1.1\r\nHost: x\r\n\r\n"

    response = exchange_through_proxy(request, ReserveReturningInOrder(dead_channel, fresh_channel))

    assert response == b"HTTP/1.1 200 OK\r\n\r\nbonjour"
    assert fresh_channel.received == request and dead_channel.is_closed and fresh_channel.is_closed


def test_form_submission_is_never_replayed() -> None:
    # Un POST a peut-être été traité avant la coupure : le rejouer pourrait créer deux incidents.
    dead_channel, unused_channel = FakeWslChannel(response=b""), FakeWslChannel()

    response = exchange_through_proxy(
        b"POST /incidents HTTP/1.1\r\nContent-Length: 0\r\n\r\n", ReserveReturningInOrder(dead_channel, unused_channel)
    )

    assert response == b"" and unused_channel.received == b""


def run_linux_side_relay_against(server_behaviour, request: bytes) -> tuple[bytes, int]:
    """Lance le vrai relais (ici avec le Python des tests) devant un petit serveur local ; retourne sa sortie et son code."""
    import subprocess
    import sys

    listening_socket = socket.create_server(("127.0.0.1", 0))
    target_port = listening_socket.getsockname()[1]
    accepted_connections = []

    def serve_once() -> None:
        listening_socket.settimeout(5)
        try:
            server_connection, _ = listening_socket.accept()
        except OSError:
            return
        accepted_connections.append(server_connection)
        server_behaviour(server_connection)

    server_thread = threading.Thread(target=serve_once)
    server_thread.start()
    command = windows_access_proxy.build_linux_side_relay_command(target_port)
    process = subprocess.Popen([sys.executable, *command[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    time.sleep(0.3)
    connected_before_request = bool(accepted_connections)
    process.stdin.write(request)
    process.stdin.flush()
    output = process.stdout.read()  # se termine seulement si le relais s'arrête de lui-même
    return_code = process.wait(timeout=5)
    server_thread.join(timeout=5)
    listening_socket.close()
    assert not connected_before_request
    return output, return_code


def test_linux_side_relay_connects_on_request_and_stops_when_the_server_closes() -> None:
    def answer_then_close(server_connection) -> None:
        server_connection.recv(1024)
        server_connection.sendall(b"HTTP/1.1 200 OK\r\n\r\nok")
        server_connection.close()  # stdin du relais reste ouvert : il doit quand même s'arrêter

    output, return_code = run_linux_side_relay_against(answer_then_close, b"GET / HTTP/1.1\r\n\r\n")

    assert output == b"HTTP/1.1 200 OK\r\n\r\nok" and return_code == 0
