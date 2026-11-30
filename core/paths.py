"""平台路徑與執行期檔案配置。"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "AgyZhTw"
APP_DISPLAY_NAME = "AGY 繁體中文化工具"
LOCALE = "zh-TW"


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def project_root() -> Path:
    """原始碼執行時是專案根；PyInstaller 凍結時是 _MEIPASS。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    return project_root().joinpath(*parts)


def app_data_dir() -> Path:
    override = os.environ.get("AGYZH_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if is_windows():
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / APP_NAME
    if is_macos():
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "agy-zh-tw"


def runtime_dir() -> Path:
    return app_data_dir() / "runtime"


def backups_dir() -> Path:
    return app_data_dir() / "backups"


def logs_dir() -> Path:
    return app_data_dir() / "logs"


def cache_dir() -> Path:
    return app_data_dir() / "cache"


def exports_dir() -> Path:
    return app_data_dir() / "exports"


def live_glossary_path() -> Path:
    return app_data_dir() / "glossary_zh_TW.json"


def runtime_glossary_path() -> Path:
    return runtime_dir() / "glossary.runtime.json"


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def state_path() -> Path:
    return app_data_dir() / "state.json"


def pending_path() -> Path:
    return app_data_dir() / "pending.json"


def runtime_config_path() -> Path:
    return runtime_dir() / "config.json"


def collector_token_path() -> Path:
    return runtime_dir() / "collector.token"


def log_file_path() -> Path:
    return logs_dir() / "app.log"


def seed_glossary_path() -> Path:
    return resource_path("data", "glossary_zh_TW.json")


def seed_protected_path() -> Path:
    return resource_path("data", "protected_terms.json")


def ensure_layout() -> None:
    for path in (app_data_dir(), runtime_dir(), backups_dir(), logs_dir(), cache_dir(), exports_dir()):
        path.mkdir(parents=True, exist_ok=True)


def install_runtime_files(force: bool = False, target = None) -> None:
    """把 runtime/*.js 與種子詞庫複製到目標目錄（預設使用者資料目錄）。"""
    dst = Path(target) if target is not None else runtime_dir()
    dst.mkdir(parents=True, exist_ok=True)
    src = resource_path("runtime")
    for name in ("bootstrap_preload.js", "bootstrap_main.js", "translator.js", "main-hook.js"):
        s = src / name
        d = dst / name
        if not s.exists():
            continue
        try:
            if force or not d.exists() or s.stat().st_mtime > d.stat().st_mtime:
                shutil.copy2(s, d)
        except OSError:
            # 檔案被占用時略過，不阻斷啟動
            pass

    # 種子詞庫只在使用者資料目錄不存在時複製，避免覆蓋使用者翻譯。
    if target is None:
        try:
            ensure_layout()
            if not live_glossary_path().exists() and seed_glossary_path().exists():
                shutil.copy2(seed_glossary_path(), live_glossary_path())
        except OSError:
            pass
    try:
        if not (dst / "protected_terms.json").exists() and seed_protected_path().exists():
            shutil.copy2(seed_protected_path(), dst / "protected_terms.json")
    except OSError:
        pass


def user_antigravity_data_dirs() -> list[Path]:
    """AGY / Chromium 的使用者資料目錄（快取、Code Cache 所在）。"""
    out: list[Path] = []
    if is_windows():
        appdata = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        out += [appdata / "Antigravity", appdata / "antigravity"]
    elif is_macos():
        out += [Path.home() / "Library" / "Application Support" / "Antigravity"]
    else:
        out += [
            Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Antigravity",
            Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "antigravity",
        ]
    return [p for p in out if p.exists()]
