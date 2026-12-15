import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hass_power.ha_client import (
    HAAuthError,
    HAClient,
    HAConnectionError,
    HAError,
    HANotFoundError,
)

TOKEN = "secret-token"
LASER = "switch.laser"


class Handler(BaseHTTPRequestHandler):
    def _handle(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.server.requests.append(
            {
                "method": self.command,
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": json.loads(body) if body else None,
            }
        )
        status, reply, headers = self.server.reply
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    do_GET = do_POST = _handle

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.requests = []
    srv.url = f"http://127.0.0.1:{srv.server_port}"

    def respond(data=None, status=200, raw=None, headers=None):
        reply = json.dumps(data).encode() if raw is None else raw
        srv.reply = (status, reply, headers or {})

    srv.respond = respond
    thread = threading.Thread(target=srv.serve_forever, args=(0.01,))
    thread.start()
    yield srv
    srv.shutdown()
    thread.join()
    srv.server_close()


@pytest.fixture
def client(server):
    return HAClient(server.url + "/", TOKEN)


def test_get_state(server, client):
    server.respond({"entity_id": LASER, "state": "on"})
    assert client.get_state(LASER) == "on"
    assert server.requests == [
        {
            "method": "GET",
            "path": "/api/states/switch.laser",
            "auth": f"Bearer {TOKEN}",
            "body": None,
        }
    ]


def test_check(server, client):
    server.respond({"message": "API running."})
    assert client.check() == "API running."
    assert server.requests[0]["path"] == "/api/"


@pytest.mark.parametrize("service", ["turn_on", "turn_off"])
@pytest.mark.parametrize("entity", [LASER, "input_boolean.laser"])
def test_services(server, client, service, entity):
    server.respond([])
    getattr(client, service)(entity)
    domain = entity.split(".")[0]
    assert server.requests == [
        {
            "method": "POST",
            "path": f"/api/services/{domain}/{service}",
            "auth": f"Bearer {TOKEN}",
            "body": {"entity_id": entity},
        }
    ]


def test_service_rejects_entity_without_domain(server, client):
    with pytest.raises(HAError):
        client.turn_on("laser")
    assert server.requests == []


def test_wait_for_state(client, monkeypatch):
    states = iter(["on", "on", "off", "never read"])
    monkeypatch.setattr(client, "get_state", lambda entity: next(states))
    assert client.wait_for_state(LASER, "off", delay=0) == "off"


def test_wait_for_state_gives_up(client, monkeypatch):
    reads = []
    monkeypatch.setattr(
        client, "get_state", lambda entity: reads.append(entity) or "on"
    )
    assert client.wait_for_state(LASER, "off", attempts=3, delay=0) == "on"
    assert len(reads) == 3


def test_list_entities_filters_and_sorts(server, client):
    server.respond(
        [
            {"entity_id": "switch.z", "attributes": {"friendly_name": "Zed"}},
            {"entity_id": "sensor.t", "attributes": {"friendly_name": "T"}},
            {"entity_id": "light.a", "attributes": {"friendly_name": "amber"}},
            {"entity_id": "fan.b", "attributes": {}},
            {"entity_id": "input_boolean.c", "attributes": {
                "friendly_name": "Cut"}},
        ]
    )
    assert client.list_entities() == [
        ("light.a", "amber"),
        ("input_boolean.c", "Cut"),
        ("fan.b", "fan.b"),
        ("switch.z", "Zed"),
    ]


@pytest.mark.parametrize(
    "status, error",
    [(401, HAAuthError), (403, HAAuthError), (404, HANotFoundError)],
)
def test_http_errors(server, client, status, error):
    server.respond({}, status=status)
    with pytest.raises(error):
        client.get_state(LASER)


def test_other_http_error(server, client):
    server.respond({}, status=500)
    with pytest.raises(HAError, match="500") as info:
        client.get_state(LASER)
    assert type(info.value) is HAError


@pytest.mark.parametrize("raw", [b"<html>", b"", b"\xff", b"[]", b"{}"])
def test_unexpected_response(server, client, raw):
    server.respond(raw=raw)
    with pytest.raises(HAError):
        client.get_state(LASER)


def test_redirect_is_not_followed(server, client):
    server.respond({}, 302, headers={"Location": server.url + "/other"})
    with pytest.raises(HAError, match="/other"):
        client.get_state(LASER)
    assert len(server.requests) == 1


def test_connection_refused():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(HAConnectionError):
        HAClient(f"http://127.0.0.1:{port}", TOKEN).check()


def test_timeout():
    # Accepts the connection but never answers.
    with socket.create_server(("127.0.0.1", 0)) as s:
        url = f"http://127.0.0.1:{s.getsockname()[1]}"
        with pytest.raises(HAConnectionError):
            HAClient(url, TOKEN, timeout=0.1).check()


@pytest.mark.parametrize("verify", [True, False])
def test_tls_failure(server, verify):
    url = server.url.replace("http:", "https:")
    with pytest.raises(HAConnectionError):
        HAClient(url, TOKEN, verify_tls=verify).check()


@pytest.mark.parametrize("token", ["secret\nline", "secret…"])
def test_invalid_token_is_not_leaked(server, token):
    with pytest.raises(HAError) as info:
        HAClient(server.url, token).check()
    assert "secret" not in str(info.value)
    assert info.value.__cause__ is None


@pytest.mark.parametrize("url", ["", "ha.local:8123", "file:///etc"])
def test_rejects_other_schemes(url):
    with pytest.raises(HAError):
        HAClient(url, TOKEN).check()
