from __future__ import annotations

import threading
from typing import Any

import customtkinter as ctk

from core.detector import is_running, running_processes
from core.paths import app_data_dir, backups_dir
from core.utils import human_size, short_hash
from core.patcher import ApplyResult
from ..widgets import Card, KVGrid, Page
from ..theme import COLORS, font, mono, STATUS_COLORS, STATUS_LABELS


class DashboardPage(Page):
    def __init__(self, master, app):
        super().__init__(master, "儀表板", "一鍵完整繁體中文化、還原與更新檢查")
        self.app = app
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        body.grid_columnconfigure(0, weight=1)

        hero = Card(body)
        hero.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(hero, text="Antigravity 繁體中文化（zh-TW）", font=font(20, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(18, 4))
        ctk.CTkLabel(
            hero,
            text="透過執行期注入與詞庫，完整翻譯主介面、選單與設定面板；支援 AGY 更新後自動重新同步。",
            font=font(12),
            text_color=COLORS["muted"],
            wraplength=900,
            justify="left",
        ).pack(anchor="w", padx=20, pady=(0, 12))
        btn_row = ctk.CTkFrame(hero, fg_color="transparent")
        btn_row.pack(anchor="w", padx=20, pady=(0, 18))
        self.apply_btn = ctk.CTkButton(btn_row, text="一鍵中文化", width=150, height=40, font=font(14, "bold"), fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"], command=self._apply)
        self.apply_btn.pack(side="left", padx=(0, 10))
        self.restore_btn = ctk.CTkButton(btn_row, text="還原英文", width=120, height=40, font=font(13), fg_color=COLORS["panel_2"], hover_color=COLORS["border"], command=self._restore)
        self.restore_btn.pack(side="left", padx=(0, 10))
        self.reapply_btn = ctk.CTkButton(btn_row, text="檢查更新 / 重新套用", width=170, height=40, font=font(13), fg_color=COLORS["panel_2"], hover_color=COLORS["border"], command=self._reapply)
        self.reapply_btn.pack(side="left", padx=(0, 10))
        self.open_agy_btn = ctk.CTkButton(btn_row, text="啟動 Antigravity", width=140, height=40, font=font(13), fg_color=COLORS["panel_2"], hover_color=COLORS["border"], command=self._open_agy)
        self.open_agy_btn.pack(side="left")

        status_card = Card(body)
        status_card.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(status_card, text="系統狀態", font=font(15, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        self.kv = KVGrid(status_card)
        self.kv.pack(fill="x", padx=20, pady=(0, 16))
        self.kv.add("安裝路徑", "—")
        self.kv.add("AGY 版本", "—")
        self.kv.add("Electron 版本", "—")
        self.kv.add("中文化狀態", "—")
        self.kv.add("app.asar 雜湊", "—")
        self.kv.add("AGY 執行中", "—")
        self.kv.add("詞庫條目", "—")
        self.kv.add("已翻譯 / 待翻譯", "—")
        self.kv.add("備份數量", "—")
        self.kv.add("資料目錄", str(app_data_dir()))

        safety = Card(body)
        safety.grid(row=2, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(safety, text="安全機制", font=font(15, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        for txt in [
            "執行前自動檢查 Antigravity 是否正在執行，避免檔案被占用。",
            "首次修改前自動備份原始 app.asar 至獨立備份目錄，並記錄版本與校驗碼。",
            "使用原子性寫入（暫存檔 → fsync → os.replace），失敗時自動回滾。",
            "所有翻譯只替換詞庫精確命中的介面字串，保留指令、快捷鍵與專有名詞。",
            "支援一鍵還原原始英文，並可依備份清單精確回復。",
        ]:
            ctk.CTkLabel(safety, text="• " + txt, font=font(12), text_color=COLORS["muted"], wraplength=900, justify="left").pack(anchor="w", padx=20, pady=2)
        ctk.CTkFrame(safety, fg_color="transparent", height=8).pack()

        log_card = Card(body)
        log_card.grid(row=3, column=0, sticky="ew", pady=(0, 16))
        ctk.CTkLabel(log_card, text="近期日誌", font=font(15, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        self.log_view = ctk.CTkTextbox(log_card, font=mono(10), text_color=COLORS["text"], fg_color=COLORS["panel"], height=160)
        self.log_view.pack(fill="x", padx=20, pady=(0, 16))
        self.log_view.configure(state="disabled")

        self.on_show()

    def pump_logs(self):
        pass

    def on_show(self):
        self._refresh()

    def _refresh(self):
        app = self.app
        install = app.install
        if install is None:
            self.kv.set_value(0, app._install_error or "未找到")
            self.kv.set_value(1, "—")
            self.kv.set_value(2, "—")
            self.kv.set_value(3, "—")
            self.kv.set_value(4, "—")
            self.kv.set_value(5, "是" if is_running() else "否")
            return
        self.kv.set_value(0, str(install.root))
        self.kv.set_value(1, install.version or "—")
        self.kv.set_value(2, install.electron_version or "—")
        try:
            from core.patcher import patch_status

            st = {"last_patch": app.app_state.last_patch, "previously_patched": app.app_state.previously_patched}
            status = patch_status(install, st)
            self.kv.set_value(3, STATUS_LABELS.get(status, status))
        except Exception:
            self.kv.set_value(3, "未知")
        try:
            from core.utils import sha256_file

            self.kv.set_value(4, short_hash(sha256_file(install.app_asar), 16))
        except Exception:
            self.kv.set_value(4, "—")
        self.kv.set_value(5, "是" if is_running() else "否")
        stats = app.glossary.stats()
        self.kv.set_value(6, str(stats["total"]))
        self.kv.set_value(7, f"{stats['translated']} / {stats['total'] - stats['translated'] - stats['ignored']}")
        try:
            backups = app._backup_manager().list()
            self.kv.set_value(8, str(len(backups)))
        except Exception:
            self.kv.set_value(8, "—")

    def _apply(self):
        if self.app.install is None:
            self.app.log("找不到 AGY 安裝路徑。", "ERROR")
            return
        if not self.app.ensure_agy_closed(self):
            return
        self.apply_btn.configure(state="disabled", text="套用中…")

        def work():
            from core.patcher import apply_patch

            install = self.app.install
            glossary = self.app.glossary
            state = {"last_patch": self.app.app_state.last_patch, "previously_patched": self.app.app_state.previously_patched}
            token = self.app._read_collector_token()
            result = apply_patch(
                install,
                glossary,
                runtime=None,
                launch_after=self.app.settings.launch_after_apply,
                state=state,
                collector_url=self.app.collector.url if self.app.collector else "",
                collector_token=token,
                report_missing=self.app.settings.report_missing,
                max_report_length=self.app.settings.max_report_length,
            )
            return result

        def done(result):
            self.apply_btn.configure(state="normal", text="一鍵中文化")
            if isinstance(result, ApplyResult):
                self.app.log(f"中文化完成：{result.status}，備份：{result.backup_dir}")
                if result.warnings:
                    for w in result.warnings:
                        self.app.log(w, "WARNING")
                self.app.app_state.previously_patched = True
                self.app.app_state.last_patch = result.to_dict() if hasattr(result, "to_dict") else {}
                self.app.app_state.last_patch.setdefault("original_asar_sha256", result.original_hash)
                self.app.app_state.last_patch.setdefault("patched_asar_sha256", result.patched_hash)
                self.app.app_state.last_patch.setdefault("agy_version", result.version)
                self.app.app_state.last_backup = result.backup_dir
                self.app.app_state.last_apply = __import__("core.utils", fromlist=["now_iso"]).now_iso()
                self.app.app_state.save()
                self.app.save_glossary(sync_runtime=True)
                self._refresh()

        def error(exc):
            self.apply_btn.configure(state="normal", text="一鍵中文化")
            self.app.log(f"中文化失敗：{exc}", "ERROR")

        self.app.run_async(work, on_done=done, on_error=error)

    def _restore(self):
        if self.app.install is None:
            return
        if not self.app.ensure_agy_closed(self):
            return
        self.restore_btn.configure(state="disabled", text="還原中…")

        def work():
            from core.patcher import restore_patch
            from core.utils import sha256_file

            install = self.app.install
            current = sha256_file(install.app_asar)
            return restore_patch(install, current_hash=current)

        def done(status):
            self.restore_btn.configure(state="normal", text="還原英文")
            self.app.log(f"還原結果：{status}")
            if status in ("restored", "already_original"):
                self.app.app_state.previously_patched = False
                self.app.app_state.last_patch = {}
                self.app.app_state.last_restore = __import__("core.utils", fromlist=["now_iso"]).now_iso()
                self.app.app_state.save()
            self._refresh()

        def err(exc):
            self.restore_btn.configure(state="normal", text="還原英文")
            self.app.log(f"還原失敗：{exc}", "ERROR")

        self.app.run_async(work, on_done=done, on_error=err)

    def _reapply(self):
        self.app.show_page("updates")

    def _open_agy(self):
        if self.app.install is None:
            return
        try:
            from core.detector import open_agy

            open_agy(self.app.install)
            self.app.log("已啟動 Antigravity。")
        except Exception as exc:
            self.app.log(f"啟動失敗：{exc}", "ERROR")

    def _backup_manager(self):
        from core.patcher import BackupManager

        return BackupManager()
