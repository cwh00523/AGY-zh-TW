"""本機收集器：接收執行期回報的未翻譯字串。

只綁定 127.0.0.1，並要求每次請求帶隨機 token，避免其他本機程式誤寫。
"""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from . import __version__
from .state import PendingStore
from .utils import now_iso

MAX_BODY = 1024 * 1024
MAX_ITEMS = 300


class CollectorError(Exception):
    pass


class _Handler(BaseHTTPRequestHandler):
    server_version = f"AgyZhTw/{__version__}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return

    def _json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") == "/api/health":
            self._json(200, {"ok": True, "service": "agy-zh-tw", "version": __version__, "time": now_iso()})
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/api/missing":
            self._json(404, {"ok": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._json(413, {"ok": False, "error": "invalid body size"})
            return
        try:
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "error": "invalid json"})
            return

        srv: "CollectorServer" = self.server  # type: ignore[assignment]
        token = str(self.headers.get("X-Agyzh-Token") or payload.get("token") or "")
        if not secrets.compare_digest(token, srv.token):
            self._json(403, {"ok": False, "error": "forbidden"})
            return

        items = payload.get("items")
        if not isinstance(items, list):
            self._json(400, {"ok": False, "error": "items must be a list"})
            return
        cleaned: list[dict[str, Any]] = []
        for item in items[:MAX_ITEMS]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text or len(text) > 500:
                continue
            cleaned.append({
                "text": text,
                "count": max(1, min(1000, int(item.get("count", 1) or 1))),
                "context": str(item.get("context") or "")[:80],
                "url": str(item.get("url") or "")[:200],
            })
        try:
            added = srv.store.add_many(cleaned, srv.glossary_keys())
        except Exception as exc:
            srv.error(f"收集器寫入失敗：{exc}")
            self._json(500, {"ok": False, "error": "store failed"})
            return
        if cleaned and srv.on_items:
            try:
                srv.on_items(cleaned, added)
            except Exception as exc:
                srv.error(f"收集器回呼失敗：{exc}")
        self._json(200, {"ok": True, "added": added, "received": len(cleaned)})


class CollectorServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        port: int,
        token: str,
        store: PendingStore,
        glossary_keys: Callable[[], set[str]],
        on_items: Callable[[list[dict[str, Any]], int], None] | None = None,
        error: Callable[[str], None] | None = None,
    ):
        self.token = token
        self.store = store
        self.glossary_keys = glossary_keys
        self.on_items = on_items
        self.error = error or (lambda _msg: None)
        super().__init__(("127.0.0.1", port), _Handler)

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/missing"


class Collector:
    """管理收集器的啟動／停止與埠號後備。"""

    def __init__(
        self,
        store: PendingStore,
        glossary_keys: Callable[[], set[str]],
        on_items: Callable[[list[dict[str, Any]], int], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ):
        self.store = store
        self.glossary_keys = glossary_keys
        self.on_items = on_items
        self.on_log = on_log or (lambda _msg: None)
        self.token = secrets.token_urlsafe(24)
        self.server: CollectorServer | None = None
        self.thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.server is not None

    @property
    def url(self) -> str:
        return self.server.url if self.server else ""

    @property
    def port(self) -> int:
        return self.server.port if self.server else 0

    def start(self, preferred_port: int = 8765) -> int:
        with self._lock:
            if self.server:
                return self.server.port
            last_error: Exception | None = None
            for port in range(preferred_port, preferred_port + 12):
                try:
                    srv = CollectorServer(
                        port,
                        self.token,
                        self.store,
                        self.glossary_keys,
                        on_items=self.on_items,
                        error=self.on_log,
                    )
                    self.server = srv
                    self.thread = threading.Thread(target=srv.serve_forever, name="agyzh-collector", daemon=True)
                    self.thread.start()
                    self.on_log(f"未翻譯字串收集器已啟動：http://127.0.0.1:{port}")
                    return port
                except OSError as exc:
                    last_error = exc
                    continue
            raise CollectorError(f"無法啟動收集器（埠 {preferred_port}-{preferred_port + 11} 都被占用）：{last_error}")

    def stop(self) -> None:
        with self._lock:
            if not self.server:
                return
            srv, thread = self.server, self.thread
            self.server = None
            self.thread = None
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
        if thread:
            thread.join(timeout=2)
        self.on_log("未翻譯字串收集器已停止。")

    def restart(self, preferred_port: int) -> int:
        self.stop()
        return self.start(preferred_port)
