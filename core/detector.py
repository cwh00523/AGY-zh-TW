"""Detect Antigravity installation, version, hashes, processes, and Electron fuse status."""

from __future__ import annotations

import json
import mmap
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .asar import AsarArchive, AsarError
from .paths import is_linux, is_macos, is_windows
from .utils import ensure_dir, human_size, now_iso, run_hidden, sha256_file, sha256_head_tail


FUSE_SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
PATCH_MARKER = "AGY_ZH_TW_PATCH:v2"


class DetectError(Exception):
    pass


@dataclass
class ProcessInfo:
    pid: int
    name: str
    exe: str = ""
    cmdline: str = ""
    blocking: bool = True

    def label(self) -> str:
        return f"{self.name} (PID {self.pid})"


@dataclass
class AgyInstall:
    root: Path
    exe: Path
    resources: Path
    app_asar: Path
    language_server: Path | None = None
    version: str = ""
    electron_version: str = ""
    source: str = "scan"
    warnings: list[str] = field(default_factory=list)

    @property
    def app_asar_unpacked(self) -> Path:
        return Path(str(self.app_asar) + ".unpacked")

    def display_path(self) -> str:
        return str(self.root)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "exe": str(self.exe),
            "resources": str(self.resources),
            "app_asar": str(self.app_asar),
            "language_server": str(self.language_server) if self.language_server else "",
            "version": self.version,
            "electron_version": self.electron_version,
            "source": self.source,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Install paths
# ---------------------------------------------------------------------------

def _candidate_roots() -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    home = Path.home()
    if is_windows():
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        pf = Path(os.environ.get("PROGRAMFILES") or "C:/Program Files")
        pf86 = Path(os.environ.get("PROGRAMFILES(X86)") or "C:/Program Files (x86)")
        out += [
            (local / "Programs" / "antigravity", "LOCALAPPDATA"),
            (local / "Programs" / "Antigravity", "LOCALAPPDATA"),
            (local / "Programs" / "agy", "LOCALAPPDATA"),
            (local / "Antigravity", "LOCALAPPDATA"),
            (pf / "Antigravity", "PROGRAMFILES"),
            (pf86 / "Antigravity", "PROGRAMFILES"),
            (roaming / "Antigravity" / ".." / "Programs" / "antigravity", "APPDATA"),
        ]
        programs = local / "Programs"
        if programs.exists():
            try:
                for child in programs.iterdir():
                    if child.is_dir() and "antigravity" in child.name.lower():
                        out.append((child, "scan"))
            except OSError:
                pass
    elif is_macos():
        out += [
            (Path("/Applications/Antigravity.app/Contents"), "APPLICATIONS"),
            (home / "Applications" / "Antigravity.app" / "Contents", "APPLICATIONS"),
            (Path("/Applications/Antigravity.app"), "APPLICATIONS"),
            (home / "Applications" / "Antigravity.app", "APPLICATIONS"),
        ]
    else:
        out += [
            (Path("/opt/Antigravity"), "OPT"),
            (Path("/opt/antigravity"), "OPT"),
            (Path("/usr/lib/antigravity"), "SYSTEM"),
            (Path("/usr/share/antigravity"), "SYSTEM"),
            (home / ".local" / "share" / "antigravity", "USER"),
            (home / ".local" / "opt" / "antigravity", "USER"),
        ]
    seen: set[str] = set()
    uniq: list[tuple[Path, str]] = []
    for path, src in out:
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key not in seen:
            seen.add(key)
            uniq.append((path, src))
    return uniq


def _registry_roots() -> list[tuple[Path, str]]:
    if not is_windows():
        return []
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    roots: list[tuple[Path, str]] = []
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in keys:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as sub:
                            display, _ = winreg.QueryValueEx(sub, "DisplayName")
                            if "antigravity" not in str(display).lower():
                                continue
                            loc = ""
                            for value_name in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                try:
                                    loc, _ = winreg.QueryValueEx(sub, value_name)
                                    if loc:
                                        break
                                except OSError:
                                    continue
                            if not loc:
                                continue
                            loc = str(loc).strip('"').split(",")[0]
                            p = Path(loc)
                            if p.suffix.lower() == ".exe":
                                p = p.parent
                            if p.exists():
                                roots.append((p, "registry"))
                    except OSError:
                        continue
        except OSError:
            continue
    return roots


def _make_install(root: Path, source: str) -> AgyInstall | None:
    root = root.expanduser()
    if not root.exists():
        return None
    candidates = [root]
    if root.name.endswith(".app"):
        candidates.append(root / "Contents")
    for base in candidates:
        resources = base / "resources"
        app_asar = resources / "app.asar"
        if not app_asar.exists():
            if (base / "app.asar").exists():
                resources = base
                app_asar = base / "app.asar"
            else:
                continue
        exe = _find_exe(base)
        if exe is None:
            continue
        ls = None
        for name in ("language_server.exe", "language_server"):
            p = resources / "bin" / name
            if p.exists():
                ls = p
                break
        install = AgyInstall(
            root=base,
            exe=exe,
            resources=resources,
            app_asar=app_asar,
            language_server=ls,
            source=source,
        )
        _read_versions(install)
        return install
    return None


def _find_exe(base: Path) -> Path | None:
    if is_macos():
        p = base / "MacOS" / "Antigravity"
        if p.exists():
            return p
        macos = base / "MacOS"
        if macos.exists():
            for child in macos.glob("*"):
                if child.is_file():
                    return child
    names = ["Antigravity.exe", "antigravity.exe", "Antigravity", "antigravity"]
    for name in names:
        p = base / name
        if p.exists() and p.is_file():
            return p
    try:
        exes = [p for p in base.iterdir() if p.is_file() and p.suffix.lower() == ".exe"]
        if len(exes) == 1:
            return exes[0]
    except OSError:
        pass
    return None


def _read_versions(install: AgyInstall) -> None:
    try:
        with AsarArchive(install.app_asar) as arc:
            pkg = json.loads(arc.read("package.json").decode("utf-8"))
        install.version = str(pkg.get("version") or "")
    except (AsarError, OSError, ValueError, KeyError):
        install.version = ""
    if not install.version:
        version_file = install.root / "version"
        try:
            install.electron_version = version_file.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    else:
        try:
            install.electron_version = (install.root / "version").read_text(encoding="utf-8").strip()
        except OSError:
            pass
    if not install.version:
        try:
            if is_windows():
                out = run_hidden([
                    "powershell", "-NoProfile", "-Command",
                    f"(Get-Item '{install.exe}').VersionInfo.ProductVersion",
                ], timeout=10)
                install.version = out.stdout.strip() or ""
        except Exception:
            pass


def find_installations() -> list[AgyInstall]:
    seen: set[str] = set()
    found: list[AgyInstall] = []
    for root, source in _registry_roots() + _candidate_roots():
        inst = _make_install(root, source)
        if inst is None:
            continue
        key = str(inst.app_asar.resolve())
        if key in seen:
            continue
        seen.add(key)
        found.append(inst)
    found.sort(key=lambda i: _version_key(i.version), reverse=True)
    return found


def _version_key(v: str) -> tuple:
    parts = re.split(r"[.\-+]", v or "0")
    out = []
    for p in parts[:4]:
        try:
            out.append(int(p))
        except ValueError:
            out.append(0)
    return tuple(out)


def find_installation(preferred: str | None = None) -> AgyInstall:
    if preferred:
        p = Path(preferred).expanduser()
        for candidate in (p, p.parent, p.parent.parent):
            inst = _make_install(candidate, "manual")
            if inst:
                return inst
        raise DetectError(f"specified path is not a valid Antigravity install: {preferred}")
    installs = find_installations()
    if not installs:
        raise DetectError("Antigravity desktop not found. Please set install path in settings.")
    return installs[0]


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

PROCESS_NAMES = {"antigravity", "antigravity.exe", "language_server", "language_server.exe"}

HELPER_MARKERS = ("sidecar_sdk", "register_loader.js", "main.mjs", "--import=")


def _is_blocking(name: str, cmdline: str) -> bool:
    low = (cmdline or "").lower()
    name_l = (name or "").lower()
    if any(marker in low for marker in HELPER_MARKERS):
        return False
    if name_l in ("language_server", "language_server.exe"):
        return False
    return True


def running_processes(include_helpers: bool = False) -> list[ProcessInfo]:
    out: list[ProcessInfo] = []
    try:
        import psutil  # type: ignore

        for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
            try:
                info = proc.info
                name = (info.get("name") or "").lower()
                if name not in PROCESS_NAMES:
                    continue
                cmdline_list = info.get("cmdline") or []
                cmdline = " ".join(cmdline_list) if isinstance(cmdline_list, (list, tuple)) else str(cmdline_list or "")
                blocking = _is_blocking(info.get("name") or name, cmdline)
                if not include_helpers and not blocking:
                    continue
                out.append(ProcessInfo(int(info["pid"]), info.get("name") or name, info.get("exe") or "", cmdline, blocking))
            except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
                continue
        return out
    except ImportError:
        pass
    try:
        if is_windows():
            cp = run_hidden(["tasklist", "/FO", "CSV", "/NH"], timeout=10)
            for line in cp.stdout.splitlines():
                cols = [c.strip('"') for c in line.split('","')]
                if len(cols) >= 2 and cols[0].lower() in PROCESS_NAMES:
                    nm = cols[0]
                    if nm.lower() in ("language_server", "language_server.exe"):
                        continue
                    out.append(ProcessInfo(int(cols[1]), nm, blocking=True))
        else:
            cp = run_hidden(["ps", "-eo", "pid=,comm="], timeout=10)
            for line in cp.stdout.splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and parts[1].lower() in PROCESS_NAMES:
                    nm = parts[1]
                    if nm.lower() in ("language_server", "language_server.exe"):
                        continue
                    out.append(ProcessInfo(int(parts[0]), nm, blocking=True))
    except Exception:
        pass
    return out


def blocking_processes() -> list[ProcessInfo]:
    return [p for p in running_processes(include_helpers=True) if p.blocking]


def is_running() -> bool:
    return bool(blocking_processes())


def wait_until_closed(timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_running():
            return True
        time.sleep(0.5)
    return not is_running()


def is_file_locked(path: str | Path) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    if is_windows():
        try:
            import ctypes

            GENERIC_READ = 0x80000000
            OPEN_EXISTING = 3
            FILE_SHARE_NONE = 0
            INVALID_HANDLE_VALUE = -1
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.CreateFileW(str(p), GENERIC_READ, FILE_SHARE_NONE, None, OPEN_EXISTING, 0, None)
            if handle == INVALID_HANDLE_VALUE:
                return True
            kernel32.CloseHandle(handle)
            return False
        except Exception:
            return False
    try:
        fd = os.open(str(p), os.O_RDONLY)
        os.close(fd)
        return False
    except OSError:
        return True


def close_antigravity(timeout: float = 10.0) -> bool:
    try:
        import psutil  # type: ignore
    except ImportError:
        return False
    procs = blocking_processes()
    for pi in procs:
        try:
            psutil.Process(pi.pid).terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    deadline = time.time() + timeout
    while time.time() < deadline and blocking_processes():
        time.sleep(0.5)
    for pi in blocking_processes():
        try:
            psutil.Process(pi.pid).kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    time.sleep(0.5)
    return not blocking_processes()


# ---------------------------------------------------------------------------
# Fingerprint and state
# ---------------------------------------------------------------------------

def _read_patch_markers(install: AgyInstall) -> dict[str, bool]:
    result = {"preload": False, "main": False}
    try:
        with AsarArchive(install.app_asar) as arc:
            for name, member in (("preload", "dist/preload.js"), ("main", "dist/main.js")):
                try:
                    data = arc.read(member)
                    result[name] = PATCH_MARKER.encode("ascii") in data
                except (KeyError, AsarError):
                    result[name] = False
    except (AsarError, OSError):
        pass
    return result


def detect_fuse(exe: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"found": False, "raw": "", "asar_integrity": None, "only_load_app_from_asar": None}
    try:
        size = exe.stat().st_size
        with open(exe, "rb") as f:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                idx = mm.find(FUSE_SENTINEL)
                if idx < 0:
                    return info
                info["found"] = True
                tail = bytes(mm[idx + len(FUSE_SENTINEL): idx + len(FUSE_SENTINEL) + 32])
    except (OSError, ValueError):
        return info
    if len(tail) < 3:
        return info
    version = tail[0]
    count = tail[1]
    states = tail[2: 2 + count].decode("ascii", errors="replace")
    info["raw"] = f"v{version} {states}"
    if len(states) >= 6:
        info["asar_integrity"] = states[4] == "1"
        info["only_load_app_from_asar"] = states[5] == "1"
    return info


def fingerprint(install: AgyInstall, deep_hash: bool = True) -> dict[str, Any]:
    app_hash = sha256_file(install.app_asar)
    ls_info: dict[str, Any] = {}
    if install.language_server and install.language_server.exists():
        st = install.language_server.stat()
        ls_info = {"size": st.st_size, "mtime": int(st.st_mtime)}
        if deep_hash:
            ls_info["sha256"] = sha256_file(install.language_server)
    exe_st = install.exe.stat()
    markers = _read_patch_markers(install)
    return {
        "checked_at": now_iso(),
        "agy_version": install.version,
        "electron_version": install.electron_version,
        "install_root": str(install.root),
        "app_asar": {
            "path": str(install.app_asar),
            "size": install.app_asar.stat().st_size,
            "mtime": int(install.app_asar.stat().st_mtime),
            "sha256": app_hash,
        },
        "language_server": ls_info,
        "exe": {
            "path": str(install.exe),
            "size": exe_st.st_size,
            "mtime": int(exe_st.st_mtime),
            "sha256_head_tail": sha256_head_tail(install.exe),
        },
        "patch_markers": markers,
        "patched": bool(markers.get("preload") or markers.get("main")),
        "fuse": detect_fuse(install.exe),
    }


def patch_state(install: AgyInstall, state: dict[str, Any] | None = None) -> str:
    state = state or {}
    markers = _read_patch_markers(install)
    patched = bool(markers.get("preload") or markers.get("main"))
    last = state.get("last_patch") or {}
    current = sha256_file(install.app_asar)
    if patched:
        if last.get("patched_asar_sha256") == current:
            return "patched"
        return "patched_unrecorded"
    if state.get("previously_patched"):
        if last.get("original_asar_sha256") == current:
            return "pristine"
        return "needs_reapply"
    return "pristine"


def can_write(path: Path) -> bool:
    try:
        ensure_dir(path if path.is_dir() else path.parent)
        probe = (path if path.is_dir() else path.parent) / f".agyzh_write_{os.getpid()}"
        with open(probe, "wb") as f:
            f.write(b"x")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def is_elevated() -> bool:
    if is_windows():
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0 if hasattr(os, "geteuid") else False


def open_agy(install: AgyInstall) -> subprocess.Popen:
    from .utils import launch_detached

    return launch_detached([str(install.exe)], cwd=str(install.root))