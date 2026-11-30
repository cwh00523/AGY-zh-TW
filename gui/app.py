"""主視窗：導覽列、各頁面、服務協調。"""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Any, Callable

import customtkinter as ctk

from core import PATCHER_VERSION
from core.collector import Collector, PendingStore
from core.detector import AgyInstall, find_installation, fingerprint, is_running, running_processes
from core.extractor import Corpus, diff_corpus, scan_install
from core.llm import LlmConfig, translate_pending
from core.paths import ensure_layout, install_runtime_files, app_data_dir, live_glossary_path, runtime_dir, seed_glossary_path
from core.patcher import BackupManager, BackupInfo, ApplyResult, apply_patch, restore_patch
from core.state import AppState, Settings, PendingStore as _PS
from core.translator import Glossary
from core.utils import now_iso, open_in_explorer
from .pages.dashboard import DashboardPage
from .pages.glossary import GlossaryPage
from .pages.pending import PendingPage
from .pages.updates import UpdatesPage
from .pages.logs import LogsPage
from .pages.settings import SettingsPage
from .theme import COLORS, font
from .widgets import LogView, Page


NAV = [
    ("dashboard", "儀表板", "●"),
    ("glossary", "詞庫管理", "■"),
    ("pending", "待翻譯", "▲"),
    ("updates", "更新與修復", "◆"),
    ("logs", "執行日誌", "≡"),
    ("settings", "設定", "⚙"),
]


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("AGY 繁體中文化工具")
        self.geometry("1280x800")
        self.minsize(1080, 680)
        self.configure(fg_color=COLORS["bg"])

        ensure_layout()
        install_runtime_files(force=False)

        self.settings = Settings.load()
        self.app_state = AppState.load()
        self.glossary = Glossary(live_glossary_path())
        # 合併種子詞庫中新條目，避免舊版安裝目錄缺少新翻譯
        try:
            seed = Glossary(seed_glossary_path())
            added = 0
            for en, entry in seed.entries.items():
                if en not in self.glossary.entries:
                    self.glossary.entries[en] = entry
                    added += 1
            if added:
                self.glossary.save()
                self.log(f"已從種子詞庫補入 {added} 條新翻譯。")
        except Exception as exc:
            self.log(f"合併種子詞庫失敗：{exc}", "WARNING")
        self.pending = PendingStore()
        self.collector: Collector | None = None
        self.install: AgyInstall | None = None
        self._log_queue: queue.Queue[str] = queue.Queue()
        self._recent_logs: list[str] = []
        self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._closing = False
        self._install_error: str | None = None

        self._detect_install()
        self._start_collector_if_enabled()
        self._build_ui()
        self._schedule_pump()
        self._refresh_install_status_async()

    # ---------------------------------------------------------------- install
    def _detect_install(self) -> None:
        try:
            self.install = find_installation(self.settings.agy_path or None)
            if self.settings.agy_path != str(self.install.root):
                self.settings.agy_path = str(self.install.root)
        except Exception as exc:
            self._install_error = str(exc)
            self.install = None

    def set_install_path(self, path: str) -> None:
        self.settings.agy_path = path
        self.settings.save()
        try:
            self.install = find_installation(path)
            self._install_error = None
            self.log(f"已設定 AGY 安裝路徑：{path}")
        except Exception as exc:
            self.install = None
            self._install_error = str(exc)
            self.log(f"安裝路徑無效：{exc}")
        self._refresh_install_status()

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        sidebar = ctk.CTkFrame(self, fg_color=COLORS["panel"], corner_radius=0, width=230)
        sidebar.grid(row=0, column=0, sticky="nsw")
        sidebar.grid_propagate(False)

        ctk.CTkLabel(sidebar, text="AGY 繁體中文化", font=font(16, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(20, 2))
        ctk.CTkLabel(sidebar, text="zh-TW · 一鍵中文化", font=font(11), text_color=COLORS["muted"]).pack(anchor="w", padx=20, pady=(0, 16))

        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        for key, label, icon in NAV:
            btn = ctk.CTkButton(
                sidebar,
                text=f"  {icon}  {label}",
                anchor="w",
                fg_color="transparent",
                hover_color=COLORS["panel_2"],
                text_color=COLORS["text"],
                font=font(13),
                height=40,
                corner_radius=8,
                command=lambda k=key: self.show_page(k),
            )
            btn.pack(fill="x", padx=12, pady=3)
            self._nav_buttons[key] = btn

        # 底部狀態
        foot = ctk.CTkFrame(sidebar, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=16, pady=16)
        self.status_dot = ctk.CTkLabel(foot, text="●", font=font(14), text_color=COLORS["muted"])
        self.status_dot.pack(side="left")
        self.status_text = ctk.CTkLabel(foot, text="檢查中…", font=font(11), text_color=COLORS["muted"])
        self.status_text.pack(side="left", padx=(6, 0))

        self.content = ctk.CTkFrame(self, fg_color=COLORS["bg"], corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

        self.pages: dict[str, Page] = {}
        self._page_factories = {
            "dashboard": lambda: DashboardPage(self.content, self),
            "glossary": lambda: GlossaryPage(self.content, self),
            "pending": lambda: PendingPage(self.content, self),
            "updates": lambda: UpdatesPage(self.content, self),
            "logs": lambda: LogsPage(self.content, self),
            "settings": lambda: SettingsPage(self.content, self),
        }
        self.current_page: str | None = None
        self.show_page("dashboard")

    def show_page(self, key: str):
        if key not in self._page_factories:
            return
        for k, btn in self._nav_buttons.items():
            btn.configure(fg_color=COLORS["accent"] if k == key else "transparent")
        if self.current_page and self.current_page in self.pages:
            self.pages[self.current_page].grid_forget()
        if key not in self.pages:
            self.pages[key] = self._page_factories[key]()
        self.pages[key].grid(row=0, column=0, sticky="nsew")
        self.current_page = key
        if hasattr(self.pages[key], "on_show"):
            self.pages[key].on_show()

    # ---------------------------------------------------------------- services
    def log(self, message: str, level: str = "INFO"):
        line = f"[{now_iso()}] [{level}] {message}"
        self._log_queue.put(line)
        # 檔案日誌
        try:
            from core.utils import ensure_dir
            from core.paths import logs_dir

            ensure_dir(logs_dir())
            with open(logs_dir() / "app.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def _schedule_pump(self):
        try:
            while True:
                cb = self._ui_queue.get_nowait()
                try:
                    cb()
                except Exception as exc:
                    self.log(f"UI 回呼失敗：{exc}", "ERROR")
        except Exception:
            pass
        # 轉發日誌
        try:
            while True:
                line = self._log_queue.get_nowait()
                self._recent_logs.append(line)
                if len(self._recent_logs) > 2000:
                    self._recent_logs = self._recent_logs[-1000:]
                logs_page = self.pages.get("logs")
                if logs_page is not None and hasattr(logs_page, "append"):
                    try:
                        logs_page.append(line)
                    except Exception:
                        pass
        except Exception:
            pass
        if not self._closing:
            self.after(120, self._schedule_pump)

    def ui(self, callback: Callable[[], None]):
        self._ui_queue.put(callback)

    def run_async(self, func: Callable[[], Any], on_done: Callable[[Any], None] | None = None, on_error: Callable[[Exception], None] | None = None):
        def worker():
            try:
                result = func()
                if on_done:
                    self.ui(lambda r=result: on_done(r))
            except Exception as exc:
                self.log(f"背景任務失敗：{exc}", "ERROR")
                if on_error:
                    self.ui(lambda e=exc: on_error(e))
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        self._threads.append(t)

    def _refresh_install_status(self):
        if self.install is None:
            self.status_dot.configure(text_color=COLORS["danger"])
            self.status_text.configure(text=self._install_error or "找不到 AGY")
            return
        st = self.app_state
        state_dict = {
            "last_patch": st.last_patch,
            "previously_patched": st.previously_patched,
        }
        try:
            from core.patcher import patch_status

            status = patch_status(self.install, state_dict)
        except Exception:
            status = "unknown"
        from .theme import STATUS_COLORS, STATUS_LABELS

        self.status_dot.configure(text_color=STATUS_COLORS.get(status, COLORS["muted"]))
        self.status_text.configure(text=f"AGY {self.install.version} · {STATUS_LABELS.get(status, status)}")

    def _refresh_install_status_async(self):
        self.run_async(lambda: None, on_done=lambda _r: self._refresh_install_status())

    def ensure_agy_closed(self, parent=None) -> bool:
        from core.detector import is_running, close_antigravity, blocking_processes
        from tkinter import messagebox

        if not is_running():
            return True
        names = ", ".join(p.label() for p in blocking_processes())
        if not messagebox.askyesno(
            "Antigravity 正在執行",
            f"偵測到 Antigravity 正在執行（{names}）。\n要自動關閉後繼續嗎？未儲存的工作可能會遺失。",
            parent=parent or self,
        ):
            return False
        self.log("正在關閉 Antigravity…")
        ok = close_antigravity()
        if not ok:
            self.log("無法自動關閉 Antigravity，請手動關閉後再試。", "ERROR")
            return False
        self.log("Antigravity 已關閉。")
        return True

    # ---------------------------------------------------------------- collector
    def _start_collector_if_enabled(self):
        if not self.settings.collector_autostart:
            return
        self._ensure_collector()

    def _ensure_collector(self) -> bool:
        if self.collector and self.collector.running:
            return True
        try:
            from core.collector import Collector

            port = self.settings.collector_port
            token = self._read_collector_token()
            if not token:
                import secrets

                token = secrets.token_urlsafe(24)
                self._write_collector_token(token)
            self.collector = Collector(
                store=self.pending,
                glossary_keys=lambda: set(self.glossary.entries.keys()),
                on_items=self._on_collector_items,
                on_log=lambda m: self.log(m),
            )
            self.collector.token = token
            actual = self.collector.start(port)
            self.settings.collector_port = actual
            self.settings.save()
            self._write_collector_token(token)
            # 同步 runtime 設定
            from core.patcher import write_runtime_config

            write_runtime_config(
                enabled=True,
                collector_url=self.collector.url,
                token=token,
                report_missing=self.settings.report_missing,
                max_length=self.settings.max_report_length,
            )
            self.log(f"收集器啟動於埠 {actual}")
            return True
        except Exception as exc:
            self.log(f"無法啟動收集器：{exc}", "ERROR")
            return False

    def _read_collector_token(self) -> str:
        from core.paths import runtime_dir

        p = runtime_dir() / "collector.token"
        try:
            return p.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _write_collector_token(self, token: str):
        from core.paths import runtime_dir
        from core.utils import ensure_dir

        ensure_dir(runtime_dir())
        (runtime_dir() / "collector.token").write_text(token, encoding="utf-8")

    def _on_collector_items(self, items, added):
        self.log(f"收集到 {len(items)} 條未翻譯字串（新增 {added}）")
        self.ui(lambda: self._notify_pages_collector(added))

    def _notify_pages_collector(self, added):
        for page in self.pages.values():
            if hasattr(page, "on_collector"):
                try:
                    page.on_collector(added)
                except Exception:
                    pass

    def stop_collector(self):
        if self.collector:
            self.collector.stop()
            self.collector = None

    # ---------------------------------------------------------------- glossary
    def save_glossary(self, sync_runtime: bool = True):
        self.glossary.save()
        if sync_runtime:
            from core.patcher import prepare_runtime

            try:
                prepare_runtime(
                    self.glossary,
                    enabled=True,
                    collector_url=self.collector.url if self.collector else "",
                    token=self._read_collector_token(),
                    report_missing=self.settings.report_missing,
                    max_length=self.settings.max_report_length,
                )
                self.log("詞庫已儲存並同步至執行期。")
            except Exception as exc:
                self.log(f"同步執行期詞庫失敗：{exc}", "ERROR")
        self._refresh_install_status()

    def glossary_keys(self) -> set[str]:
        return set(self.glossary.entries.keys())

    def _backup_manager(self):
        from core.patcher import BackupManager

        return BackupManager()

    # ---------------------------------------------------------------- lifecycle
    def on_close(self):
        self._closing = True
        try:
            self.stop_collector()
        except Exception:
            pass
        try:
            self.settings.save()
            self.app_state.save()
        except Exception:
            pass
        self.destroy()

    def __del__(self):
        pass
