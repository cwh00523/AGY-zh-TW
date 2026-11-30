"""從 AGY 的 UI bundle／Code Cache 提取英文介面字串，並與詞庫做差異比對。"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

from .asar import AsarArchive, AsarError
from .paths import cache_dir, ensure_layout, user_antigravity_data_dirs
from .translator import Glossary
from .utils import atomic_write_json, clamp_text, human_size, now_iso

try:
    import brotli  # type: ignore
except Exception:  # pragma: no cover
    brotli = None

PROP_NAMES = (
    "label", "title", "placeholder", "message", "description", "tooltip", "text",
    "children", "aria-label", "ariaLabel", "subtitle", "heading", "buttonLabel",
    "confirmLabel", "cancelLabel", "emptyMessage", "loadingMessage", "errorMessage",
    "displayName", "name",
)

CODE_WORDS = re.compile(
    r"(^|\s)(const|let|var|function|return|import|export|class|new|this|true|false|null|undefined|"
    r"async|await|if|else|for|while|switch|case|break|continue|try|catch|throw|typeof|instanceof|"
    r"void|delete|in|of|extends|super|yield|static|get|set)(\s|$)"
)

BAD_SUBSTRINGS = (
    "http://", "https://", "node_modules", "function(", "=>", "rgba(", "var(--",
    ".js", ".ts", ".css", "className", "useState", "useEffect", "React.", "webpack",
    "sourceMappingURL", "@media", "box-shadow", "background:", "display:", "color:",
    "font-", "margin", "padding", "border", "position:", "width:", "height:",
    "align-", "justify-", "flex-", "grid-", "transform", "transition", "animation",
    "webkit", "moz-", "-ms-", "data:", "blob:", "chrome-extension", "vscode-",
    "workbench.", "\x00", "undefined", "null",
)

UI_WORDS = re.compile(
    r"(Settings|File|Edit|View|Help|Window|Search|Open|Close|New|Add|Delete|Remove|Cancel|Save|"
    r"Apply|Reset|Select|Copy|Paste|Cut|Undo|Redo|Show|Hide|Enable|Disable|Update|Install|Sign|"
    r"Log|Account|Profile|Agent|Chat|Message|Project|Folder|Workspace|Terminal|Extension|Theme|"
    r"Language|Keyboard|Shortcut|Notification|Privacy|Security|Permission|Error|Warning|Success|"
    r"Loading|Retry|Continue|Back|Next|Done|Finish|Start|Stop|Run|Build|Debug|Preview|Editor|"
    r"Code|Review|Changes|History|Version|About|Documentation|Support|Feedback|Report|Send|"
    r"Receive|Upload|Download|Import|Export|Share|Link|Rename|Move|Duplicate|Archive|Pin|Unpin|"
    r"Mute|Block|Accept|Decline|Approve|Reject|Submit|Confirm|Discard|Dismiss|Ignore|Allow|Deny|"
    r"Connect|Disconnect|Refresh|Reload|Sync|Restart|Pause|Resume|Play|Record|Capture|Attach|"
    r"Browse|Choose|Drop|Drag|Resize|Zoom|Minimize|Maximize|Restore|Fullscreen|Exit|Quit|Welcome|"
    r"Please|Sorry|Thanks|Thank you|Try|Failed|Unable|Available|Enabled|Disabled|Custom|Default|"
    r"General|Advanced|Appearance|Behavior|Network|Model|Quota|Credits|Remote|Control|Browser|"
    r"Artifact|Subagent|Background|Task|Skill|Hook|MCP|Server|Tool|Context|Rule|Memory|Workflow)",
    re.IGNORECASE,
)


@dataclass
class Candidate:
    en: str
    count: int = 1
    score: int = 0
    props: set[str] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "en": self.en,
            "count": self.count,
            "score": self.score,
            "props": sorted(self.props),
            "sources": sorted(self.sources),
        }


@dataclass
class Corpus:
    items: dict[str, Candidate] = field(default_factory=dict)
    bundles: list[str] = field(default_factory=list)
    generated_at: str = field(default_factory=now_iso)

    def merge(self, other: "Corpus") -> None:
        for en, c in other.items.items():
            cur = self.items.get(en)
            if cur is None:
                self.items[en] = c
            else:
                cur.count += c.count
                cur.score = max(cur.score, c.score)
                cur.props |= c.props
                cur.sources |= c.sources
        self.bundles.extend(other.bundles)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "bundles": self.bundles,
            "items": {en: c.to_dict() for en, c in sorted(self.items.items())},
        }

    def save(self, path: str | Path) -> None:
        atomic_write_json(path, self.to_dict())

    @classmethod
    def load(cls, path: str | Path) -> "Corpus":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        c = cls(bundles=list(data.get("bundles", [])), generated_at=data.get("generated_at", now_iso()))
        for en, item in data.get("items", {}).items():
            c.items[en] = Candidate(
                en=en,
                count=int(item.get("count", 1)),
                score=int(item.get("score", 0)),
                props=set(item.get("props", [])),
                sources=set(item.get("sources", [])),
            )
        return c


# ---------------------------------------------------------------------------
# JS 字串掃描
# ---------------------------------------------------------------------------

def iter_js_strings(text: str) -> Iterator[str]:
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            quote = c
            j = i + 1
            buf: list[str] = []
            while j < n:
                ch = text[j]
                if ch == "\\":
                    if j + 1 < n:
                        buf.append(text[j : j + 2])
                        j += 2
                        continue
                    break
                if ch == quote:
                    break
                if ch == "\n" and quote != "`":
                    break
                buf.append(ch)
                j += 1
            if j < n and text[j] == quote:
                s = "".join(buf)
                s = (
                    s.replace("\\n", "\n")
                    .replace("\\t", "\t")
                    .replace('\\"', '"')
                    .replace("\\'", "'")
                    .replace("\\\\", "\\")
                )
                yield s
            i = j + 1
        else:
            i += 1


def _prop_matches(text: str) -> Iterator[tuple[str, str]]:
    names = "|".join(re.escape(n) for n in PROP_NAMES)
    for quote in ('"', "'"):
        rx = re.compile(r"(?:" + names + r")\s*:\s*" + quote + r"([^" + quote + r"\\]{2,140})" + quote)
        for m in rx.finditer(text):
            yield "prop", m.group(1)


def looks_like_ui(s: str) -> bool:
    s = s.strip()
    if len(s) < 2 or len(s) > 140:
        return False
    if not re.search(r"[A-Za-z]", s):
        return False
    if not re.search(r"[A-Za-z]{2}", s):
        return False
    if any(x in s for x in BAD_SUBSTRINGS):
        return False
    if "\n" in s or "\t" in s:
        return False
    if CODE_WORDS.search(s):
        return False
    if s.count("{") + s.count("}") > 1:
        return False
    if s.count("(") + s.count(")") > 1:
        return False
    if s.startswith((".", "/", "#", "\\")):
        return False
    if re.fullmatch(r"[a-z][a-zA-Z0-9_]*", s):
        return False
    if re.fullmatch(r"[A-Z0-9_]{3,}", s):
        return False
    if re.fullmatch(r"[a-z_]+(_[a-z0-9]+)+", s):
        return False
    if " " not in s and not s[0].isupper():
        return False
    # 太多程式符號
    if sum(s.count(ch) for ch in "{}[]<>;=") > 2:
        return False
    # 檔案路徑／副檔名
    if re.fullmatch(r"[\w.-]+\.(js|ts|tsx|jsx|css|json|md|png|svg|html|py|go|rs|java|cs|cpp|c|h)", s, re.I):
        return False
    return True


def score_string(s: str, count: int, is_prop: bool) -> int:
    sc = 0
    if is_prop:
        sc += 4
    if " " in s:
        sc += 2
    if s[0].isupper():
        sc += 2
    if 3 <= len(s) <= 48:
        sc += 2
    if s.endswith((".", "?", "!", ":", "…")):
        sc += 1
    if count >= 2:
        sc += 1
    if UI_WORDS.search(s):
        sc += 3
    return sc


def extract_from_text(text: str, source: str) -> Corpus:
    corpus = Corpus()
    prop_values: set[str] = set()
    for _, value in _prop_matches(text):
        prop_values.add(value)

    counts: dict[str, int] = {}
    for s in iter_js_strings(text):
        s = s.strip()
        if not looks_like_ui(s):
            continue
        counts[s] = counts.get(s, 0) + 1

    for en, count in counts.items():
        is_prop = en in prop_values
        corpus.items[en] = Candidate(
            en=en,
            count=count,
            score=score_string(en, count, is_prop),
            props={"ui"} if is_prop else set(),
            sources={source},
        )
    for en in prop_values:
        if en in corpus.items:
            corpus.items[en].score = max(corpus.items[en].score, 7)
            corpus.items[en].props.add("prop")
    corpus.bundles.append(source)
    return corpus


# ---------------------------------------------------------------------------
# 快取探索
# ---------------------------------------------------------------------------

def _decompress(data: bytes) -> bytes | None:
    for fn in (gzip.decompress, zlib.decompress):
        try:
            out = fn(data)
            if len(out) > 1024:
                return out
        except Exception:
            continue
    if brotli:
        try:
            out = brotli.decompress(data)
            if len(out) > 1024:
                return out
        except Exception:
            pass
    return None


def _looks_like_bundle(text: str) -> bool:
    return ("inputPlaceholder" in text or "createElement" in text or "React" in text) and len(text) > 500_000


def discover_bundles(max_bundles: int = 6) -> list[Path]:
    """從 Chromium HTTP 快取解壓出 JS bundle，存到本工具快取目錄。"""
    ensure_layout()
    out: list[Path] = []
    seen: set[str] = set()
    for root in user_antigravity_data_dirs():
        cache_root = root / "Cache" / "Cache_Data"
        if not cache_root.exists():
            continue
        for p in sorted(cache_root.glob("f_*"), key=lambda x: x.stat().st_size if x.exists() else 0, reverse=True):
            if len(out) >= max_bundles:
                return out
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            text_bytes = _decompress(raw)
            if not text_bytes:
                continue
            h = hashlib.sha256(text_bytes).hexdigest()[:16]
            if h in seen:
                continue
            text = text_bytes.decode("utf-8", errors="replace")
            if not _looks_like_bundle(text):
                continue
            seen.add(h)
            dest = cache_dir() / f"bundle_{h}.js"
            if not dest.exists():
                dest.write_bytes(text_bytes)
            out.append(dest)
    return out


def discover_code_caches() -> list[Path]:
    out: list[Path] = []
    for root in user_antigravity_data_dirs():
        d = root / "Code Cache" / "js"
        if d.exists():
            for p in sorted(d.glob("*"), key=lambda x: x.stat().st_size, reverse=True)[:4]:
                out.append(p)
    return out


def scan_install(app_asar: Path | None = None, max_bundles: int = 6) -> Corpus:
    corpus = Corpus()
    bundles = discover_bundles(max_bundles=max_bundles)
    for b in bundles:
        try:
            text = b.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        corpus.merge(extract_from_text(text, b.name))
    if not corpus.items:
        # 沒有快取時，退而從 app.asar 的選單／preload 提取
        if app_asar and app_asar.exists():
            try:
                with AsarArchive(app_asar) as arc:
                    for member in ("dist/menu.js", "dist/preload.js", "dist/tray.js"):
                        try:
                            corpus.merge(extract_from_text(arc.read_text(member), f"asar:{member}"))
                        except (KeyError, AsarError):
                            continue
            except (AsarError, OSError):
                pass
        for p in discover_code_caches():
            try:
                text = p.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                continue
            corpus.merge(extract_from_text(text, f"codecache:{p.name}"))
    return corpus


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------

@dataclass
class DiffResult:
    new: list[str]
    untranslated: list[str]
    ignored: list[str]
    orphaned: list[str]
    translated: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "new": self.new,
            "untranslated": self.untranslated,
            "ignored": self.ignored,
            "orphaned": self.orphaned,
            "translated": self.translated,
        }


def diff_corpus(corpus: Corpus, glossary: Glossary, min_score: int = 0) -> DiffResult:
    entries = glossary.entries
    new: list[str] = []
    untranslated: list[str] = []
    ignored: list[str] = []
    translated = 0
    for en, c in corpus.items.items():
        if c.score < min_score:
            continue
        e = entries.get(en)
        if e is None:
            new.append(en)
        elif e.get("status") == "ignored":
            ignored.append(en)
        elif e.get("status") == "translated" and e.get("zh"):
            translated += 1
        else:
            untranslated.append(en)
    orphaned = [en for en in entries if en not in corpus.items]
    new.sort(key=lambda s: (-corpus.items[s].score, s.lower()))
    untranslated.sort(key=lambda s: (-corpus.items[s].score, s.lower()))
    return DiffResult(new=new, untranslated=untranslated, ignored=ignored, orphaned=orphaned, translated=translated)


def import_corpus_to_glossary(corpus: Corpus, glossary: Glossary, min_score: int = 0, context: str = "scan") -> int:
    n = 0
    for en, c in corpus.items.items():
        if c.score < min_score or en in glossary.entries:
            continue
        glossary.upsert(en, "", "new", context)
        n += 1
    return n


def export_pending_csv(path: str | Path, items: Iterable[tuple[str, dict[str, Any]]]) -> int:
    import csv

    rows = list(items)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["en", "zh", "status", "context", "count", "first_seen", "last_seen"])
        for en, e in rows:
            w.writerow([en, e.get("zh", ""), e.get("status", ""), e.get("context", ""), e.get("count", ""), e.get("first_seen", ""), e.get("last_seen", "")])
    return len(rows)
