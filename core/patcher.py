"""備份、套用、還原與更新後重套用。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import PATCHER_VERSION, PATCH_SCHEMA
from .asar import AsarArchive, AsarError, repack, verify_repack
from .detector import AgyInstall, can_write, close_antigravity, detect_fuse, is_file_locked, is_running, patch_state
from .paths import (
    backups_dir,
    ensure_layout,
    install_runtime_files,
    is_macos,
    runtime_config_path,
    runtime_dir,
)
from .translator import Glossary
from .utils import (
    atomic_write_bytes,
    atomic_write_json,
    ensure_dir,
    human_size,
    now_iso,
    read_json,
    retry_call,
    sha256_bytes,
    sha256_file,
    short_hash,
)

PRELOAD = "dist/preload.js"
MAIN = "dist/main.js"
UTILS = "dist/utils.js"
START = "\n;/* AGY_ZH_TW_PATCH:v2:START */\n"
END = "\n;/* AGY_ZH_TW_PATCH:v2:END */\n"
MARKER = "AGY_ZH_TW_PATCH:v2"
OLD_MARKER = "AGY_ZH_TW_PATCH:v1"
SANDBOX_OLD = "contextIsolation: true,\n            preload:"
SANDBOX_NEW = "contextIsolation: true,\n            sandbox: false,\n            preload:"


class PatchError(Exception):
    pass


@dataclass
class ApplyResult:
    status: str
    version: str = ""
    original_hash: str = ""
    patched_hash: str = ""
    backup_dir: str = ""
    duration: float = 0.0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "version": self.version,
            "original_hash": self.original_hash,
            "patched_hash": self.patched_hash,
            "backup_dir": self.backup_dir,
            "duration": round(self.duration, 2),
            "warnings": self.warnings,
        }


def strip_patch(js: str) -> str:
    """移除 v1/v2 bootstrap，避免重複疊加。"""
    for start, end in (
        (START, END),
        ("\n;/* AGY_ZH_TW_PATCH:v1:START */\n", "\n;/* AGY_ZH_TW_PATCH:v1:END */\n"),
    ):
        if start not in js:
            continue
        pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
        js = pattern.sub("\n", js)
        if start in js:
            js = js.split(start, 1)[0]
    return js.rstrip() + "\n"


def build_preload_bootstrap(runtime: Path) -> str:
    path_json = json.dumps(str(runtime), ensure_ascii=False)
    return (
        "(() => {\n"
        "  try {\n"
        "    const fs = require('fs');\n"
        "    const path = require('path');\n"
        f"    const runtimeDir = {path_json};\n"
        "    const boot = path.join(runtimeDir, 'bootstrap_preload.js');\n"
        "    if (fs.existsSync(boot)) require(boot);\n"
        "  } catch (e) { console.error('[AGY zh-TW] preload bootstrap failed', e); }\n"
        "})();\n"
    )


def build_main_bootstrap(runtime: Path) -> str:
    path_json = json.dumps(str(runtime), ensure_ascii=False)
    return (
        "(() => {\n"
        "  try {\n"
        "    const fs = require('fs');\n"
        "    const path = require('path');\n"
        f"    const runtimeDir = {path_json};\n"
        "    const boot = path.join(runtimeDir, 'bootstrap_main.js');\n"
        "    if (fs.existsSync(boot)) require(boot);\n"
        "  } catch (e) { console.error('[AGY zh-TW] main bootstrap failed', e); }\n"
        "})();\n"
    )


def build_patched_js(original: str, bootstrap: str) -> str:
    base = strip_patch(original)
    return base + START + bootstrap + END


def _node_check(js: str, label: str) -> list[str]:
    """用 Node 做語法檢查；沒有 Node 時回傳警告而不是失敗。"""
    node = shutil.which("node")
    if not node:
        return ["找不到 Node.js，略過語法檢查。"]
    fd, name = tempfile.mkstemp(prefix=f"agyzh_{label}_", suffix=".js")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(js)
        cp = subprocess.run([node, "--check", name], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if cp.returncode != 0:
            raise PatchError(f"{label} 語法檢查失敗：{cp.stderr.strip()[:800]}")
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    return []


# ---------------------------------------------------------------------------
# 備份
# ---------------------------------------------------------------------------

@dataclass
class BackupInfo:
    path: Path
    manifest: dict[str, Any]

    @property
    def created_at(self) -> str:
        return str(self.manifest.get("created_at", ""))

    @property
    def version(self) -> str:
        return str(self.manifest.get("agy_version", ""))

    @property
    def original_hash(self) -> str:
        return str(self.manifest.get("original_sha256", ""))

    @property
    def patched_hash(self) -> str:
        return str(self.manifest.get("patched_sha256", ""))

    def label(self) -> str:
        return f"{self.version or '?'} · {self.created_at[:19]} · {short_hash(self.original_hash, 8)}"


class BackupManager:
    def __init__(self, root: Path | None = None):
        self.root = root or backups_dir()
        ensure_dir(self.root)

    def create(self, install: AgyInstall, original_hash: str, patched_hash: str, patched_size: int) -> BackupInfo:
        ensure_layout()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        name = f"{install.version or 'unknown'}_{stamp}_{short_hash(original_hash, 8)}"
        target = self.root / name
        suffix = 1
        while target.exists():
            target = self.root / f"{name}_{suffix}"
            suffix += 1
        target.mkdir(parents=True, exist_ok=False)
        try:
            dest = target / "app.asar"
            shutil.copy2(install.app_asar, dest)
            copied_hash = sha256_file(dest)
            if copied_hash != original_hash:
                raise PatchError("備份檔雜湊與原始檔不符，已中止。")

            files_dir = target / "files"
            ensure_dir(files_dir)
            preload_hash = main_hash = ""
            try:
                with AsarArchive(install.app_asar) as arc:
                    pre = arc.read(PRELOAD)
                    main = arc.read(MAIN)
                    (files_dir / "preload.js").write_bytes(pre)
                    (files_dir / "main.js").write_bytes(main)
                    preload_hash = sha256_bytes(pre)
                    main_hash = sha256_bytes(main)
                    try:
                        (files_dir / "package.json").write_bytes(arc.read("package.json"))
                    except KeyError:
                        pass
            except (AsarError, OSError):
                pass

            manifest = {
                "schema": PATCH_SCHEMA,
                "created_at": now_iso(),
                "agy_version": install.version,
                "electron_version": install.electron_version,
                "install_root": str(install.root),
                "exe": str(install.exe),
                "app_asar": "app.asar",
                "original_sha256": original_hash,
                "original_size": install.app_asar.stat().st_size,
                "patched_sha256": patched_hash,
                "patched_size": patched_size,
                "patcher_version": PATCHER_VERSION,
                "files": {"preload_sha256": preload_hash, "main_sha256": main_hash},
            }
            atomic_write_json(target / "manifest.json", manifest)
            (target / "RESTORE.txt").write_text(
                "此資料夾是 AGY 繁體中文化工具自動建立的原始備份。\n"
                "請勿手動刪除。若要還原，請開啟工具按「一鍵還原英文」，或使用「更新與修復」頁的備份清單。\n"
                f"AGY 版本：{install.version}\n原始 app.asar SHA256：{original_hash}\n",
                encoding="utf-8",
            )
            return BackupInfo(target, manifest)
        except BaseException:
            # 失敗時清掉半成品，避免誤判為可用備份
            shutil.rmtree(target, ignore_errors=True)
            raise

    def list(self) -> list[BackupInfo]:
        out: list[BackupInfo] = []
        if not self.root.exists():
            return out
        for p in self.root.iterdir():
            if not p.is_dir():
                continue
            mf = p / "manifest.json"
            if not mf.exists():
                continue
            try:
                m = read_json(mf)
                if isinstance(m, dict) and m.get("original_sha256"):
                    out.append(BackupInfo(p, m))
            except ValueError:
                continue
        out.sort(key=lambda b: b.created_at, reverse=True)
        return out

    def find_by_patched_hash(self, value: str) -> BackupInfo | None:
        for b in self.list():
            if b.patched_hash == value:
                return b
        return None

    def find_by_original_hash(self, value: str) -> BackupInfo | None:
        for b in self.list():
            if b.original_hash == value:
                return b
        return None

    def restore(self, install: AgyInstall, backup: BackupInfo) -> str:
        if is_running():
            raise PatchError("Antigravity 正在執行，請先完全關閉後再還原。")
        if not can_write(install.resources):
            raise PatchError("沒有寫入安裝目錄的權限。請以管理員身分執行，或確認資料夾權限。")
        current = sha256_file(install.app_asar)
        m = backup.manifest
        original = str(m.get("original_sha256", ""))
        patched = str(m.get("patched_sha256", ""))
        src = backup.path / "app.asar"
        if not src.exists():
            raise PatchError(f"備份檔不存在：{src}")
        if sha256_file(src) != original:
            raise PatchError("備份檔雜湊驗證失敗，為避免損毀已中止。")
        if current == original:
            return "already_original"
        if patched and current != patched:
            raise PatchError(
                "目前的 app.asar 與這個備份所記錄的已中文化版本不符。\n"
                "這通常表示 AGY 已更新，或檔案被其他程式修改。為避免降級或損毀，已中止還原。\n"
                "請使用「更新與修復」重新檢查。"
            )
        # 複製到同目錄再原子替換
        fd, tmp_name = tempfile.mkstemp(prefix=".app.asar.restore.", suffix=".tmp", dir=str(install.resources))
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            shutil.copy2(src, tmp)
            if sha256_file(tmp) != original:
                raise PatchError("暫存還原檔雜湊不符。")
            retry_call(lambda: os.replace(tmp, install.app_asar), attempts=10, delay=0.3)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        final = sha256_file(install.app_asar)
        if final != original:
            raise PatchError(f"還原後雜湊不符：{short_hash(final)} != {short_hash(original)}")
        return "restored"


# ---------------------------------------------------------------------------
# 套用
# ---------------------------------------------------------------------------

def write_runtime_config(
    *,
    runtime: Path | None = None,
    enabled: bool = True,
    collector_url: str = "",
    token: str = "",
    report_missing: bool = True,
    max_length: int = 300,
    debug: bool = False,
) -> Path:
    target = Path(runtime) if runtime is not None else runtime_dir()
    target.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 1,
        "enabled": bool(enabled),
        "locale": "zh-TW",
        "updated_at": now_iso(),
        "collector": {"url": collector_url, "token": token},
        "report_missing": bool(report_missing),
        "max_report_length": int(max_length),
        "debug": bool(debug),
    }
    atomic_write_json(target / "config.json", payload)
    return target / "config.json"


def prepare_runtime(glossary: Glossary, runtime: Path | None = None, *, enabled: bool = True, collector_url: str = "", token: str = "", report_missing: bool = True, max_length: int = 300) -> None:
    target = Path(runtime) if runtime is not None else runtime_dir()
    install_runtime_files(force=True, target=target)
    glossary.compile_runtime(target / "glossary.runtime.json")
    write_runtime_config(
        runtime=target,
        enabled=enabled,
        collector_url=collector_url,
        token=token,
        report_missing=report_missing,
        max_length=max_length,
    )


def apply_patch(
    install: AgyInstall,
    glossary: Glossary,
    *,
    runtime: Path | None = None,
    allow_macos: bool = False,
    launch_after: bool = False,
    state: dict[str, Any] | None = None,
    collector_url: str = "",
    collector_token: str = "",
    report_missing: bool = True,
    max_report_length: int = 300,
    dry_run: bool = False,
    auto_close: bool = False,
) -> ApplyResult:
    t0 = time.time()
    state = state or {}
    runtime = runtime or runtime_dir()
    warnings: list[str] = []
    original_hash = sha256_file(install.app_asar)
    version = install.version

    if auto_close and is_running():
        if not close_antigravity():
            raise PatchError("無法自動關閉 Antigravity，請手動關閉後再試。")
    if is_running():
        raise PatchError("Antigravity 正在執行。請先完全關閉 Antigravity（含背景的 language_server）再套用。")
    if is_file_locked(install.app_asar):
        raise PatchError("app.asar 目前被其他程序占用，無法寫入。請關閉 Antigravity 後再試。")
    if not can_write(install.resources):
        raise PatchError("沒有寫入安裝目錄的權限。請以管理員身分執行，或確認 resources 資料夾權限。")
    if is_macos() and not allow_macos:
        raise PatchError(
            "macOS 修改 app.asar 會破壞既有程式碼簽章，可能導致 Gatekeeper 拒絕啟動。\n"
            "若確定要繼續，請在設定中開啟「允許 macOS 實驗性修補」，並準備好重新簽章。"
        )

    fuse = detect_fuse(install.exe)
    if fuse.get("asar_integrity"):
        raise PatchError(
            "此 Antigravity 啟用了 ASAR 完整性驗證（Electron fuse），直接修改 app.asar 會導致無法啟動。\n"
            "請改用「執行期注入」模式，或等待工具支援。"
        )

    # 先讀取原始內容；dry run 不寫入任何檔案
    with AsarArchive(install.app_asar) as arc:
        try:
            original_preload = arc.read(PRELOAD).decode("utf-8", errors="replace")
            original_main = arc.read(MAIN).decode("utf-8", errors="replace")
            original_utils = arc.read(UTILS).decode("utf-8", errors="replace")
        except KeyError as exc:
            raise PatchError(f"這個 AGY 版本的 app.asar 缺少必要檔案：{exc}") from exc

    already = MARKER in original_preload and MARKER in original_main
    last = state.get("last_patch") or {}
    if already:
        if last.get("patched_asar_sha256") == original_hash and last.get("agy_version") == version:
            prepare_runtime(
                glossary,
                runtime,
                enabled=True,
                collector_url=collector_url,
                token=collector_token,
                report_missing=report_missing,
                max_length=max_report_length,
            )
            return ApplyResult(
                status="already_patched",
                version=version,
                original_hash=last.get("original_asar_sha256", ""),
                patched_hash=original_hash,
                backup_dir=last.get("backup_dir", ""),
                duration=time.time() - t0,
                warnings=["目前已是最新中文化狀態，僅同步了詞庫與執行期檔案。"],
            )
        existing = BackupManager().find_by_patched_hash(original_hash)
        if existing:
            # 狀態檔遺失，但找到對應備份：只同步詞庫，不重寫 ASAR
            prepare_runtime(
                glossary,
                runtime,
                enabled=True,
                collector_url=collector_url,
                token=collector_token,
                report_missing=report_missing,
                max_length=max_report_length,
            )
            return ApplyResult(
                status="already_patched",
                version=version,
                original_hash=existing.original_hash,
                patched_hash=original_hash,
                backup_dir=str(existing.path),
                duration=time.time() - t0,
                warnings=["狀態檔與目前 patch 不一致，但已找到對應備份；僅同步詞庫，未重寫 app.asar。"],
            )
        raise PatchError(
            "偵測到 app.asar 內有舊的中文化痕跡，但找不到對應的原始備份。\n"
            "為避免把已修改的檔案當成原始檔備份，已中止。\n"
            "請先使用「更新與修復」頁的備份清單還原，或重新安裝 AGY。"
        )

    patched_preload = build_patched_js(original_preload, build_preload_bootstrap(runtime))
    patched_main = build_patched_js(original_main, build_main_bootstrap(runtime))
    # Electron 44 預設 sandbox=true，preload 無法 require('fs')；
    # 關閉 Hub 視窗的 sandbox 才能讀取外部詞庫與收集器設定。
    if SANDBOX_NEW in original_utils:
        patched_utils = original_utils
    elif SANDBOX_OLD in original_utils:
        patched_utils = original_utils.replace(SANDBOX_OLD, SANDBOX_NEW, 1)
    else:
        warnings.append("找不到 utils.js 的 sandbox 注入點；若介面未翻譯，請回報此版本。")
        patched_utils = original_utils
    _node_check(patched_preload, "preload")
    _node_check(patched_main, "main")
    _node_check(patched_utils, "utils")

    if dry_run:
        return ApplyResult(
            status="dry_run",
            version=version,
            original_hash=original_hash,
            patched_hash="",
            duration=time.time() - t0,
            warnings=["Dry run：已通過檢查，未寫入任何檔案。"],
        )

    # 實際寫入前才準備 runtime 與詞庫
    prepare_runtime(
        glossary,
        runtime,
        enabled=True,
        collector_url=collector_url,
        token=collector_token,
        report_missing=report_missing,
        max_length=max_report_length,
    )

    replacements = {
        PRELOAD: patched_preload.encode("utf-8"),
        MAIN: patched_main.encode("utf-8"),
        UTILS: patched_utils.encode("utf-8"),
    }
    tmp_new = install.resources / f".app.asar.new.{os.getpid()}"
    try:
        repack(install.app_asar, tmp_new, replacements)
        problems = verify_repack(install.app_asar, tmp_new, replacements)
        if problems:
            raise PatchError("重建 ASAR 後驗證失敗：\n" + "\n".join(problems[:10]))
        patched_hash = sha256_file(tmp_new)
        patched_size = tmp_new.stat().st_size

        # 先建立可驗證的備份，再替換
        backups = BackupManager()
        backup = backups.create(install, original_hash, patched_hash, patched_size)

        try:
            retry_call(lambda: os.replace(tmp_new, install.app_asar), attempts=10, delay=0.3)
        except OSError as exc:
            raise PatchError(f"寫入 app.asar 失敗（檔案可能被占用）：{exc}") from exc

        # 替換後立刻驗證；失敗則自動回滾
        try:
            final_hash = sha256_file(install.app_asar)
            if final_hash != patched_hash:
                raise PatchError("替換後雜湊不符。")
            with AsarArchive(install.app_asar) as arc:
                if MARKER not in arc.read_text(PRELOAD) or MARKER not in arc.read_text(MAIN):
                    raise PatchError("替換後找不到中文化標記。")
        except BaseException as exc:
            try:
                backups.restore(install, backup)
            except Exception as rollback_exc:
                raise PatchError(
                    f"套用後驗證失敗，且自動回滾也失敗：{exc}；回滾錯誤：{rollback_exc}\n"
                    f"請手動以備份還原：{backup.path}"
                ) from exc
            raise PatchError(f"套用後驗證失敗，已自動回滾：{exc}") from exc

        if launch_after:
            try:
                from .detector import open_agy

                open_agy(install)
            except Exception as exc:
                warnings.append(f"已套用，但自動啟動 AGY 失敗：{exc}")

        return ApplyResult(
            status="applied",
            version=version,
            original_hash=original_hash,
            patched_hash=patched_hash,
            backup_dir=str(backup.path),
            duration=time.time() - t0,
            warnings=warnings,
        )
    finally:
        try:
            tmp_new.unlink(missing_ok=True)
        except OSError:
            pass


def restore_patch(
    install: AgyInstall,
    *,
    backup: BackupInfo | None = None,
    current_hash: str | None = None,
    auto_close: bool = False,
) -> str:
    if auto_close and is_running():
        if not close_antigravity():
            raise PatchError("無法自動關閉 Antigravity，請手動關閉後再試。")
    if is_running():
        raise PatchError("Antigravity 正在執行，請先完全關閉後再還原。")
    if is_file_locked(install.app_asar):
        raise PatchError("app.asar 目前被其他程序占用，無法寫入。請關閉 Antigravity 後再試。")
    current_hash = current_hash or sha256_file(install.app_asar)
    backups = BackupManager()
    if backup is None:
        backup = backups.find_by_patched_hash(current_hash)
    if backup is None:
        # 若目前已是原始檔，回報 already_original，不亂猜備份
        if backups.find_by_original_hash(current_hash):
            return "already_original"
        raise PatchError(
            "找不到與目前 app.asar 對應的備份。\n"
            "為避免把舊版備份覆蓋到新版 AGY，已中止。請使用「更新與修復」重新檢查，"
            "或手動從備份資料夾還原。"
        )
    return backups.restore(install, backup)


def patch_status(install: AgyInstall, state: dict[str, Any]) -> str:
    return patch_state(install, state)
