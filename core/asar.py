"""最小但完整的 Electron ASAR 讀寫器（不依賴 Node）。

ASAR 檔頭格式（實測 Electron 44 / AGY 2.36）：
    uint32 4
    uint32 header_size            (= json_size + 8)
    uint32 header_size - 4
    uint32 json_size
    JSON（長度 json_size）
    檔案資料（offset 相對於資料起點）

本模組只處理 app.asar 這種等級（數 MB）的檔案；採串流複製，不會把
整個 archive 讀進記憶體。
"""

from __future__ import annotations

import json
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .utils import ensure_dir, sha256_bytes, sha256_file

PREFIX = struct.Struct("<IIII")
MAX_HEADER = 64 * 1024 * 1024


class AsarError(Exception):
    pass


@dataclass(frozen=True)
class AsarEntry:
    path: str
    size: int
    offset: int
    unpacked: bool = False
    executable: bool = False
    link: str | None = None


class AsarArchive:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.exists():
            raise AsarError(f"找不到 ASAR：{self.path}")
        self._f = open(self.path, "rb")
        try:
            self._load_header()
        except BaseException:
            self._f.close()
            raise

    def _load_header(self) -> None:
        head = self._f.read(8)
        if len(head) < 8:
            raise AsarError("ASAR 檔頭不足")
        magic, header_size = struct.unpack("<II", head)
        if magic != 4 or header_size <= 0 or header_size > MAX_HEADER:
            raise AsarError(f"不是有效的 ASAR（magic={magic}, header_size={header_size}）")
        payload = self._f.read(header_size)
        if len(payload) != header_size:
            raise AsarError("ASAR 檔頭被截斷")
        json_size = struct.unpack("<I", payload[4:8])[0]
        if json_size > header_size - 8:
            raise AsarError("ASAR JSON 長度不合理")
        try:
            self.header: dict[str, Any] = json.loads(payload[8 : 8 + json_size].decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise AsarError(f"ASAR 檔頭 JSON 解析失敗：{exc}") from exc
        self.data_offset = 8 + header_size

    def close(self) -> None:
        try:
            self._f.close()
        except OSError:
            pass

    def __enter__(self) -> "AsarArchive":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ walk
    def iter_entries(self, node: dict[str, Any] | None = None, prefix: str = "") -> Iterator[AsarEntry]:
        node = node if node is not None else self.header
        for name, entry in node.get("files", {}).items():
            path = f"{prefix}/{name}" if prefix else name
            if "files" in entry:
                yield from self.iter_entries(entry, path)
            elif "link" in entry:
                yield AsarEntry(path, 0, 0, link=str(entry.get("link")))
            else:
                yield AsarEntry(
                    path=path,
                    size=int(entry.get("size", 0)),
                    offset=int(entry.get("offset", 0)),
                    unpacked=bool(entry.get("unpacked", False)),
                    executable=bool(entry.get("executable", False)),
                )

    def list_paths(self) -> list[str]:
        return [e.path for e in self.iter_entries()]

    # ------------------------------------------------------------------ read
    def read(self, path: str) -> bytes:
        path = path.replace("\\", "/").lstrip("/")
        entry = self._find(path)
        if entry is None:
            raise KeyError(f"ASAR 內找不到：{path}")
        if entry.unpacked:
            unpacked = self.path.with_name(self.path.name + ".unpacked") / path
            if not unpacked.exists():
                raise AsarError(f"unpacked 檔案不存在：{unpacked}")
            return unpacked.read_bytes()
        if entry.link:
            raise AsarError(f"{path} 是符號連結，無法直接讀取")
        self._f.seek(self.data_offset + entry.offset)
        data = self._f.read(entry.size)
        if len(data) != entry.size:
            raise AsarError(f"讀取 {path} 時檔案被截斷")
        return data

    def _find(self, path: str) -> AsarEntry | None:
        node = self.header
        parts = path.split("/")
        for i, part in enumerate(parts):
            files = node.get("files", {})
            if part not in files:
                return None
            node = files[part]
            if i == len(parts) - 1:
                if "files" in node:
                    return None
                return AsarEntry(
                    path=path,
                    size=int(node.get("size", 0)),
                    offset=int(node.get("offset", 0)),
                    unpacked=bool(node.get("unpacked", False)),
                    executable=bool(node.get("executable", False)),
                    link=str(node.get("link")) if "link" in node else None,
                )
        return None

    def read_text(self, path: str) -> str:
        return self.read(path).decode("utf-8", errors="replace")

    # ---------------------------------------------------------------- verify
    def verify_integrity(self) -> list[str]:
        """檢查每個檔案的 offset/size 是否落在資料區內。回傳問題清單。"""
        problems: list[str] = []
        file_size = self.path.stat().st_size
        for e in self.iter_entries():
            if e.unpacked or e.link:
                continue
            if e.offset < 0 or e.size < 0:
                problems.append(f"{e.path}: offset/size 為負")
            elif self.data_offset + e.offset + e.size > file_size:
                problems.append(f"{e.path}: 超出檔案結尾")
        return problems


# ---------------------------------------------------------------------------
# Repack
# ---------------------------------------------------------------------------

@dataclass
class _Source:
    kind: str  # "orig" | "bytes" | "none"
    offset: int = 0
    size: int = 0
    data: bytes = b""


def _clean_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """移除 integrity（外層 exe 的 root hash 無法重算，且 fuse 關閉時未使用）。"""
    return {k: v for k, v in entry.items() if k != "integrity"}


def _build_tree(
    node: dict[str, Any],
    prefix: str,
    replacements: dict[str, bytes],
    sources: list[_Source],
    data_pos: list[int],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, entry in node.get("files", {}).items():
        path = f"{prefix}/{name}" if prefix else name
        if "files" in entry:
            out[name] = {"files": _build_tree(entry, path, replacements, sources, data_pos)}
            continue
        if "link" in entry:
            out[name] = _clean_entry(entry)
            continue

        base = _clean_entry(entry)
        if path in replacements:
            data = replacements[path]
            base.pop("unpacked", None)
            base["size"] = len(data)
            base["offset"] = str(data_pos[0])
            sources.append(_Source("bytes", data=data))
            data_pos[0] += len(data)
            out[name] = base
            continue

        if entry.get("unpacked"):
            base.pop("offset", None)
            base["unpacked"] = True
            sources.append(_Source("none"))
            out[name] = base
            continue

        size = int(entry.get("size", 0))
        offset = int(entry.get("offset", 0))
        base["size"] = size
        base["offset"] = str(data_pos[0])
        sources.append(_Source("orig", offset=offset, size=size))
        data_pos[0] += size
        out[name] = base
    return out


def repack(
    src: str | Path,
    dest: str | Path,
    replacements: dict[str, bytes] | None = None,
    *,
    strip_integrity: bool = True,
) -> dict[str, Any]:
    """以 replacements 取代指定檔案，重建 ASAR。

    回傳統計資訊；dest 必須與 src 不同（避免邊讀邊寫）。
    """
    src_p, dest_p = Path(src), Path(dest)
    replacements = {k.replace("\\", "/").lstrip("/"): v for k, v in (replacements or {}).items()}
    if src_p.resolve() == dest_p.resolve():
        raise AsarError("repack 的來源與目的不可相同")

    with AsarArchive(src_p) as arc:
        original_paths = set(arc.list_paths())
        for path in replacements:
            if path not in original_paths:
                raise AsarError(f"要取代的檔案不存在於 ASAR：{path}")
        sources: list[_Source] = []
        data_pos = [0]
        new_tree = _build_tree(arc.header, "", replacements, sources, data_pos)

        header = {"files": new_tree}
        json_bytes = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        json_size = len(json_bytes)
        prefix = PREFIX.pack(4, json_size + 8, json_size + 4, json_size)

        ensure_dir(dest_p.parent)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest_p.name}.", suffix=".tmp", dir=str(dest_p.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(prefix)
                out.write(json_bytes)
                for source in sources:
                    if source.kind == "bytes":
                        out.write(source.data)
                    elif source.kind == "orig":
                        arc._f.seek(arc.data_offset + source.offset)
                        remaining = source.size
                        while remaining > 0:
                            block = arc._f.read(min(1024 * 1024, remaining))
                            if not block:
                                raise AsarError("複製原始資料時遇到 EOF")
                            out.write(block)
                            remaining -= len(block)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, dest_p)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        return {
            "src": str(src_p),
            "dest": str(dest_p),
            "json_size": json_size,
            "data_size": data_pos[0],
            "files": len(original_paths),
            "replaced": sorted(replacements),
        }


def verify_repack(original: str | Path, repacked: str | Path, replacements: dict[str, bytes]) -> list[str]:
    """逐檔比對：未替換的檔案內容必須完全相同；回傳問題清單。"""
    problems: list[str] = []
    reps = {k.replace("\\", "/").lstrip("/"): v for k, v in replacements.items()}
    with AsarArchive(original) as a, AsarArchive(repacked) as b:
        a_paths = {e.path for e in a.iter_entries()}
        b_paths = {e.path for e in b.iter_entries()}
        if a_paths != b_paths:
            problems.append(f"檔案清單不同：缺少 {sorted(a_paths - b_paths)[:5]}，多出 {sorted(b_paths - a_paths)[:5]}")
        for path in sorted(a_paths & b_paths):
            try:
                ea = a._find(path)
                eb = b._find(path)
                if ea is None or eb is None:
                    problems.append(f"{path}: 無法定位")
                    continue
                if ea.unpacked or ea.link:
                    continue
                if path in reps:
                    if b.read(path) != reps[path]:
                        problems.append(f"{path}: 替換內容不符")
                else:
                    if ea.size != eb.size:
                        problems.append(f"{path}: 大小不同 {ea.size} -> {eb.size}")
                    elif sha256_bytes(a.read(path)) != sha256_bytes(b.read(path)):
                        problems.append(f"{path}: 內容不同")
            except (AsarError, KeyError, OSError) as exc:
                problems.append(f"{path}: 驗證失敗 {exc}")
    return problems


def extract_all(src: str | Path, dest_dir: str | Path) -> int:
    dest = Path(dest_dir)
    count = 0
    with AsarArchive(src) as arc:
        for entry in arc.iter_entries():
            if entry.link or entry.unpacked:
                continue
            out = dest / entry.path
            ensure_dir(out.parent)
            out.write_bytes(arc.read(entry.path))
            count += 1
    return count


def read_asar_file(path: str | Path, member: str) -> bytes:
    with AsarArchive(path) as arc:
        return arc.read(member)


def write_asar_from_dir(src_dir: str | Path, dest: str | Path) -> dict[str, Any]:
    """測試用：把一般目錄打包成 ASAR。"""
    src = Path(src_dir)
    sources: list[_Source] = []
    data_pos = [0]
    tree: dict[str, Any] = {}

    def walk(dir_path: Path, node: dict[str, Any]) -> None:
        for child in sorted(dir_path.iterdir(), key=lambda p: p.name):
            if child.is_dir():
                sub: dict[str, Any] = {}
                node[child.name] = {"files": sub}
                walk(child, sub)
            elif child.is_file():
                data = child.read_bytes()
                node[child.name] = {"size": len(data), "offset": str(data_pos[0])}
                sources.append(_Source("bytes", data=data))
                data_pos[0] += len(data)

    walk(src, tree)
    json_bytes = json.dumps({"files": tree}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    json_size = len(json_bytes)
    ensure_dir(Path(dest).parent)
    with open(dest, "wb") as out:
        out.write(PREFIX.pack(4, json_size + 8, json_size + 4, json_size))
        out.write(json_bytes)
        for s in sources:
            out.write(s.data)
    return {"files": len(sources), "size": Path(dest).stat().st_size}
