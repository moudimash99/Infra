"""Prometheus that doesn't answer. Run from Infra/lab: PYTHONPATH=. python -m pytest -q tests/test_prom.py"""
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.sources import prom


@pytest.fixture
def silent():
    """A server that takes connections and never answers."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(50)
    yield f"http://127.0.0.1:{s.getsockname()[1]}"
    s.close()


def test_a_silent_prometheus_costs_a_page_two_waits_not_a_hundred(silent, monkeypatch):
    monkeypatch.setattr(prom, "PROMETHEUS", silent)
    client = type(prom._http)(timeout=.3)
    if hasattr(client, "SLOW_S"):
        client.SLOW_S = .2
    monkeypatch.setattr(prom, "_http", client)
    t = time.time()
    for _ in range(12):
        with pytest.raises(httpx.TimeoutException):
            prom.query("up")
    assert time.time() - t < 1.5                 # 12 waits would be 3.6 s


def test_one_slow_question_does_not_silence_the_others(monkeypatch):
    class Quick(BaseHTTPRequestHandler):
        def do_GET(self):
            slow = "slow" in self.path
            if slow:
                time.sleep(.5)
            body = b'{"data": {"result": [{"metric": {}, "value": [0, "1"]}]}}'
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Quick)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(prom, "PROMETHEUS", f"http://127.0.0.1:{server.server_port}")
    client = prom.Client(timeout=.3)
    client.SLOW_S = .2
    monkeypatch.setattr(prom, "_http", client)
    try:
        with ThreadPoolExecutor(3) as pool:                                # two heavy ones side by side, others answered
            heavy = [pool.submit(prom.query, "slow") for _ in range(2)]
            time.sleep(.1)
            assert pool.submit(prom.query, "up").result() == [({}, 1.0)]
            assert all(isinstance(f.exception(), httpx.TimeoutException) for f in heavy)
        assert prom.query("up") == [({}, 1.0)]
        for _ in range(3):
            with pytest.raises(httpx.TimeoutException):
                prom.query("slow")
            time.sleep(.3)
            assert prom.query("up") == [({}, 1.0)]
        client._silent["other:1"] = (2, time.time())                       # another server's silence is its own
        assert prom.query("up") == [({}, 1.0)]
        port = server.server_port
        client._silent[f"127.0.0.1:{port}".encode()] = (2, time.time() - client.PAUSE_S - 1)
        assert prom.query("up") == [({}, 1.0)] and not client._silent.get(f"127.0.0.1:{port}".encode())
    finally:
        server.shutdown()
        server.server_close()
