"""Small local HTTP endpoint for uptime monitors (stdlib only)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = logging.getLogger(__name__)


class _Handler(BaseHTTPRequestHandler):
    server: HealthServer
    timeout = 10

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/metrics":
            self._serve_metrics()
            return
        if path not in {"/", "/healthz"}:
            self.send_error(404)
            return
        self._serve_health()

    def _serve_health(self) -> None:
        try:
            payload = self.server.get_health()
            status = 200
        except Exception as exc:
            LOG.warning("Health payload failed: %s", exc)
            payload = {"status": "error"}
            status = 500
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_metrics(self) -> None:
        if self.server.metrics_payload is None:
            self.send_error(404)
            return
        try:
            body = self.server.get_metrics().encode("utf-8")
            status = 200
        except Exception as exc:
            LOG.warning("Metrics payload failed: %s", exc)
            body = b"# metrics error\n"
            status = 500
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        return


class HealthServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], payload: Callable[[], dict],
                 metrics_payload: Callable[[], str] | None = None,
                 cache_ttl: float = 0.0):
        super().__init__(address, _Handler)
        self.payload = payload
        self.metrics_payload = metrics_payload
        self._cache_ttl = max(0.0, float(cache_ttl))
        self._cache_lock = threading.Lock()
        self._health_cache: tuple[float, dict] | None = None
        self._metrics_cache: tuple[float, str] | None = None

    def get_health(self) -> dict:
        if self._cache_ttl <= 0:
            return self.payload()
        now = time.monotonic()
        with self._cache_lock:
            if self._health_cache and now - self._health_cache[0] < self._cache_ttl:
                return self._health_cache[1]
            data = self.payload()
            self._health_cache = (now, data)
            return data

    def get_metrics(self) -> str:
        assert self.metrics_payload is not None
        if self._cache_ttl <= 0:
            return self.metrics_payload()
        now = time.monotonic()
        with self._cache_lock:
            if self._metrics_cache and now - self._metrics_cache[0] < self._cache_ttl:
                return self._metrics_cache[1]
            data = self.metrics_payload()
            self._metrics_cache = (now, data)
            return data


def start_health_server(host: str, port: int,
                        payload: Callable[[], dict],
                        metrics_payload: Callable[[], str] | None = None,
                        *, cache_ttl: float = 0.0) -> HealthServer | None:
    """Bind and serve in a daemon thread; ``port <= 0`` disables the endpoint."""
    if port <= 0:
        return None
    try:
        server = HealthServer((host, port), payload, metrics_payload=metrics_payload, cache_ttl=cache_ttl)
    except OSError as exc:
        LOG.warning("Health endpoint could not bind %s:%s: %s", host, port, exc)
        return None
    thread = threading.Thread(target=server.serve_forever, name="healthz", daemon=True)
    thread.start()
    LOG.info("Health endpoint: http://%s:%s/healthz", host, port)
    if metrics_payload is not None:
        LOG.info("Metrics endpoint: http://%s:%s/metrics", host, port)
    return server
