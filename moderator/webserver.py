"""Мини HTTP-сервер для Render Free Web Service.

Render требует слушать 0.0.0.0:$PORT и отвечать на health-check, иначе
сервис не стартует/перезапускается. Бот при этом остаётся Long Poll процессом
в том же процессе: HTTP крутится в отдельном daemon-потоке.

На бесплатном плане сервис засыпает через 15 минут без входящего HTTP-трафика,
поэтому:
  * снаружи его надо будить внешним пингером (UptimeRobot / cron-job.org -> /health каждые 5 мин);
  * дополнительно встроенный self-ping каждые KEEPALIVE_INTERVAL_SECONDS ходит
    на PUBLIC_URL/health (Render задаёт RENDER_EXTERNAL_URL сам). Это подстраховка,
    а не гарантия: основной способ — внешний пингер, см. README.
"""

import json
import logging
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger(__name__)
_started_at = time.time()


def _make_handler(db):
    class Handler(BaseHTTPRequestHandler):
        server_version = "VkUserbotModerator/1.0"

        def log_message(self, fmt, *args):  # не засоряем логи бота на каждый пинг
            log.debug("%s - %s", self.address_string(), fmt % args)

        def _send(self, code: int, body: bytes, content_type: str):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = (self.path or "").split("?", 1)[0]
            if path in ("/health", "/healthz"):
                try:
                    chats = len(db.list_chats())
                    paused = db.is_paused()
                    payload = {
                        "status": "ok",
                        "paused": paused,
                        "chats": chats,
                        "uptime_seconds": int(time.time() - _started_at),
                    }
                    code = 200
                except Exception:
                    log.exception("Health check failed")
                    payload = {"status": "error"}
                    code = 503
                self._send(code, json.dumps(payload).encode("utf-8"), "application/json")
            elif path == "/":
                body = (
                    "VK Userbot Moderator работает.\n"
                    "Состояние: GET /health\n"
                    "Управление — командами в ЛС владельцу (/help).\n"
                ).encode("utf-8")
                self._send(200, body, "text/plain; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

    return Handler


def start_web_server(db, port: int, host: str = "0.0.0.0") -> ThreadingHTTPServer | None:
    """Слушать порт в фоне. port=0 — эфемерный порт (для тестов)."""
    try:
        server = ThreadingHTTPServer((host, port), _make_handler(db))
    except OSError:
        log.exception("Не удалось занять порт %s/%s — продолжаю без HTTP (на Render это убьёт деплой)", host, port)
        return None
    thread = threading.Thread(target=server.serve_forever, name="health-http", daemon=True)
    thread.start()
    log.info("Health HTTP сервер: http://%s:%s/health", host, server.server_address[1])
    return server


def start_keepalive(settings) -> threading.Thread | None:
    """Self-ping своего публичного /health, чтобы реже засыпать на Render Free."""
    if not settings.keepalive_enabled:
        log.info("Keep-alive выключен (KEEPALIVE_ENABLED=0)")
        return None
    base = (settings.public_url or "").strip().rstrip("/")
    if not base:
        log.info("Keep-alive пропущен: нет PUBLIC_URL/RENDER_EXTERNAL_URL (локальный запуск)")
        return None
    url = base + "/health"
    interval = max(30, int(settings.keepalive_interval_seconds))

    def loop():
        while True:
            time.sleep(interval)
            try:
                with urllib.request.urlopen(url, timeout=20) as resp:
                    resp.read()
                log.debug("Keep-alive ping ok: %s", url)
            except Exception:
                log.warning("Keep-alive ping не удался: %s", url, exc_info=True)

    thread = threading.Thread(target=loop, name="keepalive", daemon=True)
    thread.start()
    log.info("Keep-alive: self-ping %s каждые %s c (внешний пингер всё равно нужен, см. README)", url, interval)
    return thread
