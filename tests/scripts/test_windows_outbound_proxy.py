"""Proxy de sortie par Windows (scripts/windows_outbound_proxy.py) : analyse de CONNECT, liste d'hôtes autorisés, et un
tunnel complet de bout en bout. Le « Python Windows » est remplacé par le Python des tests : le relais est le même
script, et aucune connexion ne sort de la machine (serveur d'écho local)."""

import socket
import sys
import threading

import pytest

from scripts import windows_outbound_proxy as proxy_module


def test_connect_request_is_parsed():
    assert proxy_module.parse_connect_request(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\nHost: x") == (
        "api.anthropic.com",
        443,
    )
    assert proxy_module.parse_connect_request(b"GET http://api.anthropic.com/ HTTP/1.1") is None
    assert proxy_module.parse_connect_request(b"CONNECT api.anthropic.com HTTP/1.1") is None


def test_only_claude_hosts_on_port_443_are_allowed():
    assert proxy_module.is_destination_allowed("api.anthropic.com", 443)
    assert proxy_module.is_destination_allowed("claude.ai", 443)
    assert not proxy_module.is_destination_allowed("api.anthropic.com", 80)
    assert not proxy_module.is_destination_allowed("example.com", 443)
    # Un nom qui se termine seulement par le texte autorisé n'est pas un sous-domaine.
    assert not proxy_module.is_destination_allowed("evilanthropic.com", 443)
    assert not proxy_module.is_destination_allowed("160.79.104.10", 443)


def start_echo_server() -> int:
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            connection, _ = server.accept()
            with connection:
                while data := connection.recv(4096):
                    connection.sendall(data)

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1]


def start_proxy(monkeypatch, allowed_suffixes: tuple[str, ...], allowed_port: int) -> int:
    monkeypatch.setattr(proxy_module, "ALLOWED_PORTS", (allowed_port,))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        proxy_port = probe.getsockname()[1]
    ready = threading.Event()
    threading.Thread(
        target=proxy_module.serve_forever,
        args=("127.0.0.1", proxy_port, sys.executable, allowed_suffixes, ready),
        daemon=True,
    ).start()
    assert ready.wait(5)
    return proxy_port


@pytest.mark.skipif(sys.platform == "win32", reason="Le proxy tourne dans WSL (Linux).")
def test_tunnel_relays_bytes_both_ways_through_the_relay_process(monkeypatch):
    echo_port = start_echo_server()
    proxy_port = start_proxy(monkeypatch, ("localhost",), echo_port)

    with socket.create_connection(("127.0.0.1", proxy_port), timeout=10) as client:
        client.sendall(f"CONNECT localhost:{echo_port} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
        assert client.recv(100).startswith(b"HTTP/1.1 200")
        client.sendall(b"octets TLS opaques \x00\xff")
        assert client.recv(100) == b"octets TLS opaques \x00\xff"


@pytest.mark.skipif(sys.platform == "win32", reason="Le proxy tourne dans WSL (Linux).")
def test_tunnel_to_a_host_outside_the_allowlist_is_refused(monkeypatch):
    proxy_port = start_proxy(monkeypatch, ("anthropic.com",), 443)

    with socket.create_connection(("127.0.0.1", proxy_port), timeout=10) as client:
        client.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
        assert client.recv(100).startswith(b"HTTP/1.1 403")
