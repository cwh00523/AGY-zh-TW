"""詞庫管理、佔位符保護、驗證與執行期詞庫編譯。"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .paths import ensure_layout, live_glossary_path, runtime_glossary_path
from .utils import atomic_write_json, atomic_write_text, now_iso, read_json

SCHEMA = 2
LOCALE = "zh-TW"

DEFAULT_PROTECTED = [
    "Antigravity", "AGY", "Google", "Gemini", "Chrome", "Chromium", "Electron",
    "Windows", "macOS", "Linux", "WSL", "GitHub", "Git", "MCP", "LLM", "AI",
    "API", "SDK", "CLI", "GUI", "UI", "URL", "URI", "JSON", "YAML", "CSV",
    "HTML", "CSS", "JavaScript", "TypeScript", "Python", "Node.js", "npm",
    "SSH", "OAuth", "HTTP", "HTTPS", "WebSocket", "WebRTC", "gRPC", "REST",
    "CPU", "GPU", "RAM", "PID", "ID", "UUID", "JWT", "TLS", "SSL", "DNS",
    "Docker", "Kubernetes", "SQL", "PDF", "Markdown", "Copilot", "Claude",
    "GPT", "OpenAI", "Anthropic", "VS Code", "JetBrains", "Vim", "Emacs",
]

IDENTITY_OK = {
    "AGY", "Antigravity", "Google", "Gemini", "Chrome", "Chromium", "Electron",
    "Windows", "macOS", "Linux", "WSL", "GitHub", "Git", "MCP", "LLM", "AI",
    "API", "SDK", "CLI", "GUI", "UI", "URL", "URI", "JSON", "YAML", "CSV",
    "HTML", "CSS", "JavaScript", "TypeScript", "Python", "Node.js", "npm",
    "SSH", "OAuth", "HTTP", "HTTPS", "WebSocket", "WebRTC", "gRPC", "REST",
    "CPU", "GPU", "RAM", "PID", "ID", "UUID", "JWT", "TLS", "SSL", "DNS",
    "Docker", "Kubernetes", "SQL", "PDF", "Markdown", "Copilot", "Claude",
    "GPT", "OpenAI", "Anthropic", "VS Code", "JetBrains", "Vim", "Emacs",
}

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
PLACEHOLDER_RE = re.compile(r"(\{\{\s*[A-Za-z0-9_.-]+\s*\}\}|\{[A-Za-z0-9_.-]+\}|%[sdif]|%\d+\$[sd]|\$[1-9]\d*)")
COMMAND_RE = re.compile(r"(?<![\w])/[A-Za-z][\w-]*")
AT_RE = re.compile(r"(?<![\w@])@[A-Za-z][\w.-]*")
HASH_RE = re.compile(r"(?<![\w#])#[A-Za-z][\w-]*")
SHORTCUT_RE = re.compile(
    r"\b(?:Ctrl|Control|Cmd|Command|Alt|Option|Shift|Meta|Super|Win|Fn)\s*\+\s*"
    r"(?:[A-Za-z0-9]|F\d{1,2}|Enter|Esc|Tab|Space|Backspace|Delete|Home|End|Page\s*Up|Page\s*Down|Arrow\s*\w+)"
    r"(?:\s*\+\s*(?:[A-Za-z0-9]|F\d{1,2}))*",
    re.IGNORECASE,
)
STANDALONE_KEY_RE = re.compile(r"\b(?:Esc|Enter|Tab|Space|Backspace|Delete|Home|End|Page\s*Up|Page\s*Down|F\d{1,2})\b")
URL_RE = re.compile(r"https?://[^\s]+|mailto:[^\s]+")
VARIABLE_RE = re.compile(r"\{\{[^}]+\}\}|\{[^}]+\}|\$\{[^}]+\}")


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str]
    warnings: list[str]


class Glossary:
    def __init__(self, path: Path | None = None):
        self.path = path or live_glossary_path()
        self.data: dict[str, Any] = {}
        self.load()

    # ------------------------------------------------------------------ load
    def load(self) -> None:
        if not self.path.exists():
            self.data = self._empty()
            return
        try:
            raw = read_json(self.path, default=None)
        except (ValueError, OSError):
            try:
                if self.path.exists():
                    self.path.rename(self.path.with_suffix(self.path.suffix + ".corrupt"))
            except OSError:
                pass
            self.data = self._empty()
            return
        if raw is None:
            self.data = self._empty()
            return
        # 相容舊格式：{ "English": "中文" }
        if "entries" not in raw and all(isinstance(v, str) for v in raw.values()):
            self.data = self._empty()
            for en, zh in raw.items():
                self.data["entries"][en] = self._entry(zh, "translated", "")
        else:
            self.data = self._empty()
            self.data.update({k: v for k, v in raw.items() if k not in ("entries", "patterns", "protected")})
            entries = raw.get("entries", {})
            if isinstance(entries, dict):
                for en, val in entries.items():
                    if isinstance(val, str):
                        self.data["entries"][en] = self._entry(val, "translated", "")
                    elif isinstance(val, dict):
                        e = self._entry(str(val.get("zh", "")), str(val.get("status", "translated")), str(val.get("context", "")))
                        for k in ("note", "first_seen", "updated_at", "mode"):
                            if k in val:
                                e[k] = val[k]
                        self.data["entries"][en] = e
            self.data["patterns"] = raw.get("patterns", []) or []
            self.data["protected"] = list(dict.fromkeys(DEFAULT_PROTECTED + list(raw.get("protected", []) or [])))
        self.data.setdefault("schema", SCHEMA)
        self.data.setdefault("locale", LOCALE)
        self.data.setdefault("version", "1.0.0")
        self.data.setdefault("updated_at", now_iso())

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "locale": LOCALE,
            "version": "1.0.0",
            "updated_at": now_iso(),
            "entries": {},
            "patterns": [],
            "protected": list(DEFAULT_PROTECTED),
        }

    @staticmethod
    def _entry(zh: str, status: str, context: str) -> dict[str, Any]:
        return {
            "zh": zh,
            "status": status,
            "context": context,
            "note": "",
            "updated_at": now_iso(),
        }

    # ------------------------------------------------------------------ save
    def save(self, path: Path | None = None) -> None:
        ensure_layout()
        self.data["updated_at"] = now_iso()
        target = path or self.path
        atomic_write_json(target, self.data)
        if target == self.path:
            self.compile_runtime()

    # --------------------------------------------------------------- access
    @property
    def entries(self) -> dict[str, dict[str, Any]]:
        return self.data.setdefault("entries", {})

    def get(self, en: str) -> dict[str, Any] | None:
        return self.entries.get(en)

    def upsert(self, en: str, zh: str, status: str = "translated", context: str = "", note: str = "") -> None:
        en = " ".join((en or "").split())
        if not en:
            raise ValueError("英文原文不可為空")
        cur = self.entries.get(en, self._entry("", "new", context))
        cur.update({"zh": zh.strip(), "status": status, "context": context or cur.get("context", ""), "note": note, "updated_at": now_iso()})
        if not cur.get("first_seen"):
            cur["first_seen"] = now_iso()
        self.entries[en] = cur

    def delete(self, en: str) -> bool:
        return self.entries.pop(en, None) is not None

    def set_status(self, en: str, status: str) -> None:
        if en in self.entries:
            self.entries[en]["status"] = status
            self.entries[en]["updated_at"] = now_iso()

    def search(self, query: str = "", status: str = "all") -> list[tuple[str, dict[str, Any]]]:
        q = (query or "").strip().lower()
        out = []
        for en, e in self.entries.items():
            if status != "all" and e.get("status") != status:
                continue
            if q and q not in en.lower() and q not in str(e.get("zh", "")).lower() and q not in str(e.get("context", "")).lower():
                continue
            out.append((en, e))
        out.sort(key=lambda kv: (kv[1].get("status") != "translated", kv[0].lower()))
        return out

    def stats(self) -> dict[str, int]:
        total = len(self.entries)
        translated = sum(1 for e in self.entries.values() if e.get("status") == "translated" and e.get("zh"))
        ignored = sum(1 for e in self.entries.values() if e.get("status") == "ignored")
        review = sum(1 for e in self.entries.values() if e.get("status") == "review")
        new = sum(1 for e in self.entries.values() if e.get("status") == "new")
        return {
            "total": total,
            "translated": translated,
            "ignored": ignored,
            "review": review,
            "new": new,
            "pending": total - translated - ignored,
        }

    def protected_terms(self) -> list[str]:
        return list(dict.fromkeys(DEFAULT_PROTECTED + list(self.data.get("protected", []) or [])))

    # ----------------------------------------------------------- validation
    def validate(self, en: str, zh: str, status: str = "translated") -> ValidationResult:
        errors: list[str] = []
        warnings: list[str] = []
        en = en or ""
        zh = (zh or "").strip()
        if not en.strip():
            errors.append("英文原文不可為空。")
        if status == "ignored":
            return ValidationResult(True, errors, warnings)
        if not zh:
            errors.append("繁體中文翻譯不可為空。")
            return ValidationResult(False, errors, warnings)
        if any(ord(c) < 32 and c not in "\n\t" for c in zh):
            errors.append("翻譯含有不可見的控制字元。")

        en_tokens = _tokens(en)
        zh_tokens = _tokens(zh)
        missing = [t for t in en_tokens if t not in zh]
        if missing:
            errors.append("翻譯缺少原文中的指令／快捷鍵／佔位符：" + "、".join(sorted(set(missing))[:8]))

        # 產品名稱保護
        for term in self.protected_terms():
            if not term:
                continue
            pattern = re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])", re.IGNORECASE)
            if pattern.search(en) and not pattern.search(zh):
                errors.append(f"翻譯缺少受保護的專有名詞：{term}")

        # 純指令／快捷鍵／網址不需要翻譯
        stripped = en.strip()
        if _is_only_code(stripped):
            warnings.append("原文看起來只是指令、快捷鍵或網址，建議設為「忽略」。")
            return ValidationResult(not errors, errors, warnings)

        if not CJK_RE.search(zh) and stripped not in IDENTITY_OK:
            errors.append("翻譯必須包含繁體中文字元（除非是專有名詞）。")

        if len(zh) > max(24, len(en) * 5):
            warnings.append("譯文長度明顯大於原文，可能造成介面擁擠。")

        # 常見簡體字／中國用語提示
        simplified = set("设档搜寻删关联网终扩测图标颜语载启闭时间项级别类")
        hits = [c for c in zh if c in simplified]
        if hits:
            warnings.append("譯文含疑似簡體字：" + "".join(sorted(set(hits))[:8]))
        return ValidationResult(not errors, errors, warnings)

    # ------------------------------------------------------------- compile
    def compile_runtime(self, path: Path | None = None) -> Path:
        target = path or runtime_glossary_path()
        entries: dict[str, str] = {}
        for en, e in self.entries.items():
            if e.get("status") == "translated" and e.get("zh"):
                entries[en] = str(e["zh"])
        patterns = []
        for p in self.data.get("patterns", []) or []:
            en = str(p.get("en", "")).strip()
            zh = str(p.get("zh", "")).strip()
            if not en or not zh:
                continue
            try:
                re.compile(en)
            except re.error:
                continue
            patterns.append({"en": en, "zh": zh, "flags": str(p.get("flags", ""))})
        payload = {
            "schema": SCHEMA,
            "locale": LOCALE,
            "version": self.data.get("version", "1.0.0"),
            "updated_at": now_iso(),
            "entries": entries,
            "patterns": patterns,
            "protected": self.protected_terms(),
        }
        ensure_layout()
        atomic_write_json(target, payload)
        return target

    # ------------------------------------------------------------- import
    def import_data(self, data: Any, overwrite: bool = False) -> dict[str, int]:
        stats = {"added": 0, "updated": 0, "skipped": 0}
        if isinstance(data, dict) and "entries" in data:
            entries = data.get("entries", {})
        elif isinstance(data, dict):
            entries = data
        else:
            raise ValueError("匯入格式必須是 JSON 物件")
        if not isinstance(entries, dict):
            raise ValueError("entries 必須是物件")
        for en, val in entries.items():
            en = " ".join(str(en).split())
            if not en:
                continue
            if isinstance(val, str):
                zh, status, context, note = val, "translated", "", ""
            elif isinstance(val, dict):
                zh = str(val.get("zh", ""))
                status = str(val.get("status", "translated"))
                context = str(val.get("context", ""))
                note = str(val.get("note", ""))
            else:
                stats["skipped"] += 1
                continue
            if en in self.entries and not overwrite:
                stats["skipped"] += 1
                continue
            if en in self.entries:
                stats["updated"] += 1
            else:
                stats["added"] += 1
            self.upsert(en, zh, status, context, note)
        if isinstance(data, dict) and data.get("patterns"):
            existing = {p.get("en") for p in self.data.get("patterns", [])}
            for p in data["patterns"]:
                if isinstance(p, dict) and p.get("en") not in existing:
                    self.data.setdefault("patterns", []).append(p)
        return stats

    def import_file(self, path: str | Path, overwrite: bool = False) -> dict[str, int]:
        p = Path(path)
        if p.suffix.lower() == ".csv":
            return self.import_csv(p, overwrite)
        data = read_json(p)
        return self.import_data(data, overwrite)

    def import_csv(self, path: str | Path, overwrite: bool = False) -> dict[str, int]:
        stats = {"added": 0, "updated": 0, "skipped": 0}
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                en = (row.get("en") or row.get("English") or row.get("原文") or "").strip()
                zh = (row.get("zh") or row.get("Chinese") or row.get("翻譯") or "").strip()
                status = (row.get("status") or "translated").strip() or "translated"
                if not en:
                    continue
                if en in self.entries and not overwrite:
                    stats["skipped"] += 1
                    continue
                if en in self.entries:
                    stats["updated"] += 1
                else:
                    stats["added"] += 1
                self.upsert(en, zh, status, row.get("context", ""), row.get("note", ""))
        return stats

    def export_json(self, path: str | Path, status: str = "all") -> int:
        rows = {en: e for en, e in self.entries.items() if status == "all" or e.get("status") == status}
        payload = {
            "schema": SCHEMA,
            "locale": LOCALE,
            "version": self.data.get("version"),
            "exported_at": now_iso(),
            "entries": rows,
            "patterns": self.data.get("patterns", []),
        }
        atomic_write_json(path, payload)
        return len(rows)

    def export_csv(self, path: str | Path, status: str = "all") -> int:
        rows = self.search("", status)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["en", "zh", "status", "context", "note", "updated_at"])
        for en, e in rows:
            writer.writerow([en, e.get("zh", ""), e.get("status", ""), e.get("context", ""), e.get("note", ""), e.get("updated_at", "")])
        atomic_write_text(path, buf.getvalue())
        return len(rows)

    def add_missing(self, texts: Iterable[str], context: str = "runtime") -> int:
        n = 0
        for en in texts:
            en = " ".join((en or "").split())
            if not en or en in self.entries:
                continue
            self.upsert(en, "", "new", context)
            n += 1
        return n

    def ignore(self, en: str) -> None:
        if en in self.entries:
            self.set_status(en, "ignored")
        else:
            self.upsert(en, "", "ignored", "runtime")


def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for rx in (PLACEHOLDER_RE, COMMAND_RE, AT_RE, HASH_RE, SHORTCUT_RE, STANDALONE_KEY_RE, URL_RE):
        for m in rx.finditer(text or ""):
            tokens.add(m.group(0))
    return tokens


def _is_only_code(text: str) -> bool:
    if not text:
        return True
    if URL_RE.fullmatch(text):
        return True
    if COMMAND_RE.fullmatch(text):
        return True
    if SHORTCUT_RE.fullmatch(text):
        return True
    if STANDALONE_KEY_RE.fullmatch(text):
        return True
    if PLACEHOLDER_RE.fullmatch(text):
        return True
    if re.fullmatch(r"[\W_]+", text):
        return True
    return False


def compile_from_file(path: str | Path, out: str | Path | None = None) -> Path:
    g = Glossary(Path(path))
    return g.compile_runtime(Path(out) if out else None)
