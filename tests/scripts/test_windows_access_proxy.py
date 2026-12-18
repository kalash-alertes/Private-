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
