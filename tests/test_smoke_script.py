import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "dev" / "smoke_test.py"
LASER = "switch.laser"
TOKEN = "secret-token"


class FakeHA(BaseHTTPRequestHandler):
    def _reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        entity = {"entity_id": LASER, "state": self.server.state}
        if self.path == "/api/":
            self._reply({"message": "API running."})
        elif self.path == "/api/states":
            self._reply([entity])
        else:
            self._reply(entity)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        service = self.path.rsplit("/", 1)[1]
        self.server.services.append(service)
        self.server.state = service.removeprefix("turn_")
        # The first call switches the outlet but reports a failure.
        failed = self.server.fail_first and len(self.server.services) == 1
        self._reply([], 500 if failed else 200)

    def log_message(self, *args):
        pass


@pytest.fixture
def ha():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHA)
    server.state = "on"
    server.services = []
    server.fail_first = False
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


def run(*args, ha=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HASS_")}
    if ha:
        env["HASS_URL"] = f"http://127.0.0.1:{ha.server_port}"
        env["HASS_TOKEN"] = TOKEN
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert TOKEN not in result.stdout + result.stderr
    return result


@pytest.mark.parametrize("args", [[], [LASER]])
def test_reads_only_by_default(ha, args):
    result = run(*args, ha=ha)
    assert result.returncode == 0, result.stderr
    assert LASER in result.stdout
    assert ha.services == []


@pytest.mark.parametrize("original, other", [("on", "off"), ("off", "on")])
def test_toggle_restores_state(ha, original, other):
    ha.state = original
    assert run(LASER, "--toggle", ha=ha).returncode == 0
    assert ha.services == [f"turn_{other}", f"turn_{original}"]


def test_toggle_restores_state_after_failure(ha):
    ha.fail_first = True
    assert run(LASER, "--toggle", ha=ha).returncode == 1
    assert ha.state == "on"


def test_toggle_refuses_unavailable_entity(ha):
    ha.state = "unavailable"
    assert run(LASER, "--toggle", ha=ha).returncode == 1
    assert ha.services == []


def test_usage_errors(ha):
    result = run()
    assert result.returncode == 2
    assert "HASS_URL" in result.stderr
    assert run("--toggle", ha=ha).returncode == 2
