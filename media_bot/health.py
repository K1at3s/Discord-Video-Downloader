"""Small local HTTP endpoint for uptime monitors (stdlib only)."""

from __future__ import annotations

import html
import ipaddress
import json
import logging
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = logging.getLogger(__name__)


def _cache_hit_pct(cache: dict) -> float:
    if cache.get("hit_rate") is not None:
        return float(cache.get("hit_rate") or 0.0) * 100
    hits = int(cache.get("hits") or 0)
    misses = int(cache.get("misses") or 0)
    total = hits + misses
    return (100.0 * hits / total) if total else 0.0


def render_dashboard_html(payload: dict) -> str:
    """Render a minimal, safe, self-contained HTML status dashboard."""
    esc = html.escape
    status = esc(str(payload.get("status", "unknown")))
    status_color = "#22c55e" if status == "ok" else "#f59e0b"
    uptime_s = int(payload.get("uptime_seconds") or 0)
    hours, rem = divmod(uptime_s, 3600)
    mins, secs = divmod(rem, 60)
    uptime = f"{hours}s {mins}d {secs}sn"
    queue = payload.get("queue") or {}
    disk = payload.get("disk") or {}
    media_cache = payload.get("cache") or payload.get("media_cache") or {}
    card_cache = payload.get("card_cache") or {}
    breakers_raw = payload.get("providers") if isinstance(payload.get("providers"), dict) else (payload.get("breakers") or {})
    if isinstance(breakers_raw.get("open"), dict):
        breakers = breakers_raw["open"]
    else:
        breakers = {k: v for k, v in breakers_raw.items() if isinstance(v, dict) and v.get("open")}
    backup = payload.get("backup") or {}
    db_maint = payload.get("db_maintenance") or {}
    metrics_text = esc(str(payload.get("provider_metrics_24h") or payload.get("provider_metrics") or "Veri yok"))
    recent_requests = payload.get("recent_requests") or []
    recent_errors = payload.get("recent_errors") or []

    if breakers:
        breaker_rows = "".join(
            f"<li><code>{esc(str(k))}</code>: {esc(str(v))}</li>"
            for k, v in breakers.items()
        )
        breaker_html = f"<ul>{breaker_rows}</ul>"
    else:
        breaker_html = "<p class='muted'>Açık devre kesici yok.</p>"

    if recent_errors:
        err_items = "".join(
            f"<li><code>{esc(str(row.get('platform', '?')))}</code> · "
            f"{esc(str(row.get('user', '?')))} · "
            f"{esc(str(row.get('detail', ''))[:160])}</li>"
            for row in recent_errors[:10]
            if isinstance(row, dict)
        )
        errors_html = f"<ul>{err_items}</ul>"
    else:
        errors_html = "<p class='muted'>Son 24 saatte hata kaydı yok.</p>"

    if recent_requests:
        req_rows = "".join(
            "<tr>"
            f"<td>{esc(str(row.get('platform', '?')))}</td>"
            f"<td>{esc(str(row.get('outcome', '?')))}</td>"
            f"<td>{esc(str(row.get('user', '?')))}</td>"
            f"<td>{esc(str(row.get('guild', '?')))}</td>"
            f"<td>{esc(str(row.get('files', 0)))}</td>"
            f"<td>{esc(str(row.get('detail', ''))[:100])}</td>"
            "</tr>"
            for row in recent_requests[:20]
            if isinstance(row, dict)
        )
        requests_html = (
            "<table><thead><tr><th>Platform</th><th>Sonuç</th><th>Kullanıcı</th>"
            "<th>Sunucu</th><th>Dosya</th><th>Detay</th></tr></thead>"
            f"<tbody>{req_rows}</tbody></table>"
        )
    else:
        requests_html = "<p class='muted'>Son 24 saatte istek kaydı yok.</p>"

    mc_hit = _cache_hit_pct(media_cache)
    cc_hit = _cache_hit_pct(card_cache)
    free_mb = disk.get("free_mb")
    disk_text = f"{free_mb} MB boş" if free_mb is not None else "Bilinmiyor"
    backup_last = esc(str(backup.get("last") or "Yok"))
    backup_age = backup.get("age_hours")
    backup_text = f"{backup_last} ({backup_age}s önce)" if backup_age is not None else backup_last
    db_ok = db_maint.get("ok")
    db_text = "Tamam" if db_ok is True else ("Hata" if db_ok is False else "Henüz çalışmadı")

    return f"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="30">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Discord Video Bot · Durum</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; }}
  .wrap {{ max-width: 960px; margin: 0 auto; }}
  h1 {{ margin: 0 0 8px; font-size: 22px; }}
  .badge {{ display: inline-block; padding: 2px 10px; border-radius: 999px; background: {status_color}; color: #0b1220; font-weight: 700; font-size: 12px; vertical-align: middle; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin: 20px 0; }}
  .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 14px 16px; }}
  .label {{ color: #94a3b8; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }}
  .val {{ font-size: 20px; font-weight: 600; margin-top: 4px; }}
  .muted {{ color: #94a3b8; }}
  pre {{ background: #0b1220; border: 1px solid #334155; border-radius: 8px; padding: 12px; overflow-x: auto; font-size: 12px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 13px; }}
  th, td {{ text-align: left; padding: 6px 8px; border-bottom: 1px solid #334155; }}
  th {{ color: #94a3b8; font-weight: 600; font-size: 12px; }}
  a {{ color: #60a5fa; text-decoration: none; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>Discord Video Bot <span class="badge">{status.upper()}</span></h1>
  <p class="muted">Çalışma süresi: {esc(uptime)} · Sunucu: {esc(str(payload.get("guilds", 0)))} · Gecikme: {esc(str(payload.get("latency_ms", 0)))} ms · <a href="/healthz">JSON</a> · <a href="/metrics">Metrics</a></p>
  <div class="grid">
    <div class="card"><div class="label">İş Kuyruğu</div><div class="val">{esc(str(queue.get("active", 0)))} / {esc(str(queue.get("capacity", 0)))} (bekleyen: {esc(str(queue.get("waiting", 0)))})</div></div>
    <div class="card"><div class="label">Disk</div><div class="val">{esc(disk_text)}</div></div>
    <div class="card"><div class="label">Medya Önbelleği</div><div class="val">{mc_hit:.1f}% isabet ({esc(str(media_cache.get("entries", 0)))} kayıt)</div></div>
    <div class="card"><div class="label">Kart Önbelleği</div><div class="val">{cc_hit:.1f}% isabet ({esc(str(card_cache.get("entries", 0)))} kayıt)</div></div>
    <div class="card"><div class="label">Son Yedek</div><div class="val">{backup_text}</div></div>
    <div class="card"><div class="label">Veritabanı</div><div class="val">{esc(db_text)}</div></div>
  </div>
  <div class="card" style="margin-bottom:14px"><div class="label">Açık Devre Kesiciler</div>{breaker_html}</div>
  <div class="card" style="margin-bottom:14px"><div class="label">Son Hatalar (24s)</div>{errors_html}</div>
  <div class="card" style="margin-bottom:14px"><div class="label">Son İstekler (24s)</div>{requests_html}</div>
  <div class="card"><div class="label">Sağlayıcı Metrikleri (24s)</div><pre>{metrics_text}</pre></div>
</div>
</body>
</html>"""


class _Handler(BaseHTTPRequestHandler):
    server: HealthServer
    timeout = 10

    def _trusted_host(self) -> bool:
        """Accept only ``localhost`` or an IP address as the Host header.

        The pages show user names. A website can point its own domain at
        127.0.0.1 and read them from the owner's browser (DNS rebinding); such
        a request always carries that domain here.
        """
        host = (self.headers.get("Host") or "").strip().lower()
        name = host[1:].partition("]")[0] if host.startswith("[") else host.partition(":")[0]
        if name in {"", "localhost"}:
            return True
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True

    def do_GET(self) -> None:
        if not self._trusted_host():
            self.send_error(403)
            return
        path = self.path.split("?", 1)[0]
        if path == "/metrics":
            self._serve_metrics()
            return
        if path in {"/dashboard", "/status"}:
            self._serve_dashboard()
            return
        if path not in {"/", "/healthz"}:
            self.send_error(404)
            return
        self._serve_health()

    def _serve_dashboard(self) -> None:
        try:
            payload = self.server.get_health()
            body = render_dashboard_html(payload).encode("utf-8")
            status = 200
        except Exception as exc:
            LOG.warning("Dashboard render failed: %s", exc)
            body = b"<h1>dashboard error</h1>"
            status = 500
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
    LOG.info("Dashboard endpoint: http://%s:%s/dashboard", host, port)
    if metrics_payload is not None:
        LOG.info("Metrics endpoint: http://%s:%s/metrics", host, port)
    return server
