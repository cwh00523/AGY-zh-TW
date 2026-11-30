from __future__ import annotations

from tkinter import filedialog

import customtkinter as ctk

from core.detector import fingerprint, is_running
from core.extractor import diff_corpus
from core.utils import human_size, short_hash
from ..widgets import Card, DataTable, Page
from ..theme import COLORS, font


class UpdatesPage(Page):
    def __init__(self, master, app):
        super().__init__(master, "更新與修復", "偵測 AGY 版本變更、重新套用與備份管理")
        self.app = app
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        body.grid_rowconfigure(3, weight=1)
        body.grid_columnconfigure(0, weight=1)

        self.banner = Card(body)
        self.banner.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.banner_label = ctk.CTkLabel(self.banner, text="檢查中…", font=font(14, "bold"), text_color=COLORS["text"])
        self.banner_label.pack(anchor="w", padx=20, pady=16)

        fp_card = Card(body)
        fp_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(fp_card, text="版本指紋", font=font(14, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        self.fp_table = DataTable(fp_card, columns=[("component", "元件", 180), ("version", "版本", 120), ("hash", "雜湊", 220), ("changed", "狀態", 100)])
        self.fp_table.pack(fill="x", padx=12, pady=(0, 12))

        ops = ctk.CTkFrame(body, fg_color="transparent")
        ops.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ctk.CTkButton(ops, text="重新檢查", width=110, command=self.check).pack(side="left", padx=(0, 6))
        ctk.CTkButton(ops, text="重新套用", width=110, fg_color=COLORS["accent"], command=self.reapply).pack(side="left", padx=(0, 6))
        ctk.CTkButton(ops, text="還原英文", width=110, fg_color=COLORS["panel_2"], command=self.restore).pack(side="left", padx=(0, 6))
        ctk.CTkButton(ops, text="掃描介面字串", width=130, command=self.scan).pack(side="left", padx=(0, 6))

        bk_card = Card(body)
        bk_card.grid(row=3, column=0, sticky="nsew", pady=(0, 0))
        ctk.CTkLabel(bk_card, text="備份清單", font=font(14, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        self.backup_table = DataTable(bk_card, columns=[("name", "備份", 260), ("version", "AGY 版本", 110), ("created", "建立時間", 170), ("original", "原始雜湊", 160)])
        self.backup_table.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        bk_ops = ctk.CTkFrame(bk_card, fg_color="transparent")
        bk_ops.pack(fill="x", padx=12, pady=(0, 12))
        ctk.CTkButton(bk_ops, text="還原所選備份", width=130, command=self.restore_selected_backup).pack(side="left", padx=(0, 6))
        ctk.CTkButton(bk_ops, text="刪除所選備份", width=130, fg_color=COLORS["danger"], command=self.delete_selected_backup).pack(side="left", padx=(0, 6))
        ctk.CTkButton(bk_ops, text="開啟備份資料夾", width=140, command=lambda: self._open_backups()).pack(side="left")

        self.on_show()

    def on_show(self):
        self.check()

    def check(self):
        if self.app.install is None:
            self.banner_label.configure(text="找不到 AGY 安裝路徑。", text_color=COLORS["danger"])
            return
        self.app.run_async(self._collect, on_done=self._render)

    def _collect(self):
        install = self.app.install
        fp = fingerprint(install, deep_hash=self.app.settings.deep_hash)
        backups = self.app._backup_manager().list()
        state = self.app.app_state
        last = state.last_patch or {}
        return fp, backups, last

    def _render(self, data):
        fp, backups, last = data
        install = self.app.install
        self.fp_table.clear()
        comp_rows = [
            ("app.asar", install.version, fp["app_asar"]["sha256"], fp["app_asar"]["sha256"] != last.get("patched_asar_sha256") and fp["app_asar"]["sha256"] != last.get("original_asar_sha256")),
            ("language_server", install.version, fp["language_server"].get("sha256", "size:" + str(fp["language_server"].get("size"))), fp["language_server"].get("sha256") != last.get("language_server_sha256")),
            ("Antigravity.exe", install.version, fp["exe"]["sha256_head_tail"], False),
        ]
        for comp, ver, h, changed in comp_rows:
            self.fp_table.insert((comp, ver, short_hash(str(h), 20), "已變更" if changed else "未變更"))
        self.backup_table.clear()
        for b in backups:
            self.backup_table.insert((b.path.name, b.version, b.created_at[:19], short_hash(b.original_hash, 12)), iid=str(b.path))
        patched = fp.get("patched", False)
        last_patched = last.get("patched_asar_sha256", "")
        current = fp["app_asar"]["sha256"]
        if patched and last_patched == current:
            status = "已中文化且與記錄一致"
            color = COLORS["success"]
        elif not patched and last_patched and last_patched != current:
            status = "AGY 已更新或被覆蓋：需要重新套用"
            color = COLORS["warning"]
        elif not patched:
            status = "尚未中文化"
            color = COLORS["warning"]
        else:
            status = "已中文化但記錄不一致"
            color = COLORS["info"]
        self.banner_label.configure(text=f"{status} · AGY {install.version} · app.asar {short_hash(current, 12)}", text_color=color)
        self.app.app_state.last_check = __import__("core.utils", fromlist=["now_iso"]).now_iso()
        self.app.app_state.last_fingerprint = fp
        self.app.app_state.save()

    def reapply(self):
        if self.app.install is None:
            return
        if not self.app.ensure_agy_closed(self):
            return
        self.app.log("開始重新套用中文化…")

        def work():
            from core.patcher import apply_patch

            install = self.app.install
            glossary = self.app.glossary
            state = {"last_patch": self.app.app_state.last_patch, "previously_patched": self.app.app_state.previously_patched}
            token = self.app._read_collector_token()
            return apply_patch(
                install,
                glossary,
                launch_after=self.app.settings.launch_after_apply,
                state=state,
                collector_url=self.app.collector.url if self.app.collector else "",
                collector_token=token,
                report_missing=self.app.settings.report_missing,
                max_report_length=self.app.settings.max_report_length,
            )

        def done(result):
            self.app.log(f"重新套用結果：{result.status}")
            self.app.app_state.previously_patched = True
            self.app.app_state.last_patch = result.to_dict() if hasattr(result, "to_dict") else {}
            self.app.app_state.last_patch.setdefault("original_asar_sha256", result.original_hash)
            self.app.app_state.last_patch.setdefault("patched_asar_sha256", result.patched_hash)
            self.app.app_state.last_patch.setdefault("agy_version", result.version)
            self.app.app_state.last_backup = result.backup_dir
            self.app.app_state.last_apply = __import__("core.utils", fromlist=["now_iso"]).now_iso()
            self.app.app_state.save()
            self.app.save_glossary(sync_runtime=True)
            self.check()

        def err(exc):
            self.app.log(f"重新套用失敗：{exc}", "ERROR")

        self.app.run_async(work, on_done=done, on_error=err)

    def restore(self):
        self.app.show_page("dashboard")
        self.app.pages["dashboard"]._restore()

    def scan(self):
        self.app.log("開始掃描 AGY 介面字串（可能需要數秒）…")

        def work():
            from core.extractor import scan_install

            install = self.app.install
            corpus = scan_install(install.app_asar if install else None, max_bundles=6)
            diff = diff_corpus(corpus, self.app.glossary, min_score=0)
            return corpus, diff

        def done(result):
            corpus, diff = result
            n = self.app.glossary.add_missing(diff.new, "scan")
            self.app.save_glossary(sync_runtime=True)
            self.app.log(f"掃描完成：語料 {len(corpus.items)} 條，新增 {n} 條待翻譯。")
            self.app.show_page("glossary")

        def err(exc):
            self.app.log(f"掃描失敗：{exc}", "ERROR")

        self.app.run_async(work, on_done=done, on_error=err)

    def restore_selected_backup(self):
        sel = self.backup_table.selected_iids()
        if not sel:
            self.app.log("請先選取一個備份。")
            return
        from pathlib import Path
        from core.patcher import BackupManager, restore_patch

        path = Path(sel[0])
        backup = next((b for b in BackupManager().list() if b.path == path), None)
        if backup is None:
            self.app.log("找不到所選備份。", "ERROR")
            return
        if not self.app.ensure_agy_closed(self):
            return

        def work():
            return restore_patch(self.app.install, backup=backup)

        def done(status):
            self.app.log(f"還原結果：{status}")
            if status in ("restored", "already_original"):
                self.app.app_state.previously_patched = False
                self.app.app_state.last_patch = {}
                self.app.app_state.save()
            self.check()

        def err(exc):
            self.app.log(f"還原失敗：{exc}", "ERROR")

        self.app.run_async(work, on_done=done, on_error=err)

    def delete_selected_backup(self):
        sel = self.backup_table.selected_iids()
        if not sel:
            return
        from pathlib import Path
        from tkinter import messagebox

        if not messagebox.askyesno("刪除備份", "確定刪除所選備份？此操作無法復原。", parent=self):
            return
        path = Path(sel[0])
        import shutil

        try:
            shutil.rmtree(path)
            self.app.log(f"已刪除備份：{path.name}")
            self.check()
        except Exception as exc:
            self.app.log(f"刪除失敗：{exc}", "ERROR")

    def _open_backups(self):
        from core.paths import backups_dir
        from core.utils import open_in_explorer

        open_in_explorer(backups_dir())
