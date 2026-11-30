"""設定、狀態與待翻譯清單的持久化。"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .paths import (
    ensure_layout,
    pending_path,
    settings_path,
    state_path,
)
from .utils import atomic_write_json, clamp_text, now_iso, read_json


@dataclass
class Settings:
    agy_path: str = ""
    auto_reapply: bool = False
    launch_after_apply: bool = True
    deep_hash: bool = True
    collector_autostart: bool = True
    collector_port: int = 8765
    report_missing: bool = True
    max_report_length: int = 300
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: str = ""
    llm_temperature: float = 0.2
    llm_batch_size: int = 20
    llm_timeout: int = 60
    theme: str = "dark"
    log_level: str = "INFO"
    allow_macos_patch: bool = False
    last_export_dir: str = ""

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        target = path or settings_path()
        try:
            data = read_json(target, default={}) or {}
        except (ValueError, OSError):
            # 損毀的設定檔：備份後重來，避免啟動失敗
            try:
                if target.exists():
                    target.rename(target.with_suffix(".json.corrupt"))
            except OSError:
                pass
            data = {}
        known = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in data.items() if k in known}
        obj = cls(**kwargs)
        # 型別寬鬆修正
        try:
            obj.collector_port = int(obj.collector_port or 8765)
        except (TypeError, ValueError):
            obj.collector_port = 8765
        try:
            obj.max_report_length = max(40, min(1000, int(obj.max_report_length or 300)))
        except (TypeError, ValueError):
            obj.max_report_length = 300
        try:
            obj.llm_batch_size = max(1, min(100, int(obj.llm_batch_size or 20)))
        except (TypeError, ValueError):
            obj.llm_batch_size = 20
        return obj

    def save(self, path: Path | None = None) -> None:
        ensure_layout()
        atomic_write_json(path or settings_path(), asdict(self))


@dataclass
class AppState:
    last_fingerprint: dict[str, Any] = field(default_factory=dict)
    last_patch: dict[str, Any] = field(default_factory=dict)
    last_backup: str = ""
    last_check: str = ""
    last_apply: str = ""
    last_restore: str = ""
    previously_patched: bool = False
    glossary_version: str = ""

    @classmethod
    def load(cls, path: Path | None = None) -> "AppState":
        target = path or state_path()
        try:
            data = read_json(target, default={}) or {}
        except (ValueError, OSError):
            try:
                if target.exists():
                    target.rename(target.with_suffix(".json.corrupt"))
            except OSError:
                pass
            data = {}
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self, path: Path | None = None) -> None:
        ensure_layout()
        atomic_write_json(path or state_path(), asdict(self))


class _JsonStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def _read(self) -> dict[str, Any]:
        with self._lock:
            try:
                return read_json(self.path, default={}) or {}
            except ValueError:
                return {}

    def _write(self, data: dict[str, Any]) -> None:
        with self._lock:
            ensure_layout()
            atomic_write_json(self.path, data)


class PendingStore(_JsonStore):
    """runtime 收集到的未翻譯字串。"""

    def __init__(self, path: Path | None = None):
        super().__init__(path or pending_path())
        self._dirty = False
        self._last_save = 0.0

    def all(self) -> dict[str, dict[str, Any]]:
        data = self._read()
        items = data.get("items", {})
        return items if isinstance(items, dict) else {}

    def add_many(self, items: list[dict[str, Any]], glossary_keys: set[str] | None = None) -> int:
        glossary_keys = glossary_keys or set()
        added = 0
        with self._lock:
            data = self._read()
            store: dict[str, dict[str, Any]] = data.setdefault("items", {})
            for item in items:
                text = clamp_text(str(item.get("text") or ""), 500)
                if not text or len(text) < 2:
                    continue
                if text in glossary_keys:
                    continue
                if _looks_like_code(text):
                    continue
                rec = store.get(text)
                if rec is None:
                    rec = {
                        "text": text,
                        "count": 0,
                        "first_seen": now_iso(),
                        "last_seen": now_iso(),
                        "contexts": [],
                        "urls": [],
                    }
                    store[text] = rec
                    added += 1
                rec["count"] = int(rec.get("count", 0)) + int(item.get("count", 1) or 1)
                rec["last_seen"] = now_iso()
                ctx = str(item.get("context") or "")[:80]
                if ctx and ctx not in rec["contexts"] and len(rec["contexts"]) < 12:
                    rec["contexts"].append(ctx)
                url = str(item.get("url") or "")[:200]
                if url and url not in rec["urls"] and len(rec["urls"]) < 6:
                    rec["urls"].append(url)
            data["updated_at"] = now_iso()
            self._write(data)
            self._dirty = False
        return added

    def remove(self, texts: list[str]) -> int:
        with self._lock:
            data = self._read()
            store = data.setdefault("items", {})
            n = 0
            for text in texts:
                if text in store:
                    del store[text]
                    n += 1
            data["updated_at"] = now_iso()
            self._write(data)
            return n

    def clear(self) -> None:
        self._write({"updated_at": now_iso(), "items": {}})

    def count(self) -> int:
        return len(self.all())


def _looks_like_code(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if len(t) > 500:
        return True
    if any(ch in t for ch in ("\n", "\t", "\x00")):
        return True
    if t.startswith(("http://", "https://", "file://", "data:", "/", "\\", "./", "../")):
        return True
    if t.startswith(("{", "}", "[", "]", "<", ">")):
        return True
    if "function(" in t or "=>" in t or "();" in t or "==" in t:
        return True
    if t.count("{") + t.count("}") > 2:
        return True
    if not any(ch.isalpha() for ch in t):
        return True
    return False
