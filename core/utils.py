"""通用工具：雜湊、原子寫入、路徑開啟、程序執行。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

CHUNK = 1024 * 1024


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk_size: int = CHUNK) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def sha256_head_tail(path: str | Path, size: int = 512 * 1024) -> str:
    """大型執行檔用：檔頭 + 檔尾 + 檔案大小的指紋，避免每次讀 200MB。"""
    p = Path(path)
    total = p.stat().st_size
    h = hashlib.sha256()
    h.update(str(total).encode("ascii"))
    with open(p, "rb") as f:
        h.update(f.read(size))
        if total > size * 2:
            f.seek(-size, os.SEEK_END)
            h.update(f.read(size))
    return h.hexdigest()


def short_hash(value: str, length: int = 12) -> str:
    return (value or "")[:length]


def human_size(num: int | float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num) < 1024.0 or unit == "GB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024.0
    return f"{num:.1f} GB"


def _fsync_dir(path: Path) -> None:
    """在 POSIX 上把目錄項也寫入磁碟；Windows 不支援。"""
    if os.name == "nt":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def atomic_write_bytes(path: str | Path, data: bytes, mode: int | None = None) -> Path:
    """同目錄暫存檔 → fsync → os.replace，避免寫一半損毀。"""
    target = Path(path)
    ensure_dir(target.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, target)
        _fsync_dir(target.parent)
        return target
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
    return atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(path: str | Path, data: Any, indent: int = 2) -> Path:
    text = json.dumps(data, ensure_ascii=False, indent=indent) + "\n"
    return atomic_write_text(path, text)


def read_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        raise ValueError(f"無法讀取 JSON：{p}（{exc}）") from exc


def read_text(path: str | Path, default: str = "") -> str:
    p = Path(path)
    if not p.exists():
        return default
    return p.read_text(encoding="utf-8", errors="replace")


def copy_with_verify(src: str | Path, dst: str | Path, expected_hash: str | None = None) -> str:
    """複製檔案並驗證 SHA256，回傳複製後雜湊。"""
    src_p, dst_p = Path(src), Path(dst)
    ensure_dir(dst_p.parent)
    shutil.copy2(src_p, dst_p)
    actual = sha256_file(dst_p)
    if expected_hash and actual != expected_hash:
        raise OSError(f"複製後雜湊不符：{dst_p}（預期 {expected_hash[:12]}，實際 {actual[:12]}）")
    return actual


def open_in_explorer(path: str | Path) -> None:
    p = str(path)
    if sys.platform.startswith("win"):
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def launch_detached(argv: list[str], cwd: str | Path | None = None, env: dict[str, str] | None = None) -> subprocess.Popen:
    kwargs: dict[str, Any] = {"cwd": str(cwd) if cwd else None, "env": env, "close_fds": True}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)


def run_hidden(argv: list[str], timeout: float = 15, cwd: str | Path | None = None) -> subprocess.CompletedProcess:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "cwd": str(cwd) if cwd else None,
    }
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(argv, **kwargs)


def retry_call(func, attempts: int = 5, delay: float = 0.25, exceptions=(OSError, PermissionError)):
    last = None
    for i in range(attempts):
        try:
            return func()
        except exceptions as exc:  # type: ignore[misc]
            last = exc
            if i < attempts - 1:
                time.sleep(delay)
    raise last  # type: ignore[misc]


def format_ts(value: str | None) -> str:
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(value)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value


def clamp_text(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text[:limit]


def dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
