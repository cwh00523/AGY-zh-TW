from __future__ import annotations

from tkinter import filedialog

import customtkinter as ctk

from core.llm import LlmClient, LlmConfig
from ..widgets import Card, Page
from ..theme import COLORS, font


class SettingsPage(Page):
    def __init__(self, master, app):
        super().__init__(master, "設定", "安裝路徑、LLM 補翻、收集器與安全選項")
        self.app = app
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        body.grid_columnconfigure(0, weight=1)

        card = Card(body)
        card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(card, text="Antigravity 安裝路徑", font=font(14, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 12))
        self.path_var = ctk.StringVar(value=self.app.settings.agy_path)
        ctk.CTkEntry(row, textvariable=self.path_var, width=520).pack(side="left", padx=(0, 8))
        ctk.CTkButton(row, text="瀏覽", width=80, command=self._browse).pack(side="left", padx=(0, 8))
        ctk.CTkButton(row, text="自動偵測", width=90, command=self._detect).pack(side="left")
        ctk.CTkLabel(card, text="可直接指定安裝資料夾（含 resources/app.asar）。", font=font(11), text_color=COLORS["muted"]).pack(anchor="w", padx=20, pady=(0, 12))

        card2 = Card(body)
        card2.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(card2, text="行為與安全", font=font(14, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        self.auto_reapply_var = ctk.BooleanVar(value=self.app.settings.auto_reapply)
        ctk.CTkCheckBox(card2, text="AGY 更新後自動重新套用（AGY 關閉時）", variable=self.auto_reapply_var).pack(anchor="w", padx=20, pady=4)
        self.launch_after_var = ctk.BooleanVar(value=self.app.settings.launch_after_apply)
        ctk.CTkCheckBox(card2, text="套用後自動啟動 Antigravity", variable=self.launch_after_var).pack(anchor="w", padx=20, pady=4)
        self.deep_hash_var = ctk.BooleanVar(value=self.app.settings.deep_hash)
        ctk.CTkCheckBox(card2, text="深層雜湊 language_server.exe（較慢但更可靠）", variable=self.deep_hash_var).pack(anchor="w", padx=20, pady=4)
        self.collector_autostart_var = ctk.BooleanVar(value=self.app.settings.collector_autostart)
        ctk.CTkCheckBox(card2, text="啟動工具時自動啟動未翻譯字串收集器", variable=self.collector_autostart_var).pack(anchor="w", padx=20, pady=4)
        self.report_missing_var = ctk.BooleanVar(value=self.app.settings.report_missing)
        ctk.CTkCheckBox(card2, text="回報未翻譯字串到收集器", variable=self.report_missing_var).pack(anchor="w", padx=20, pady=4)

        card3 = Card(body)
        card3.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(card3, text="LLM 補翻（OpenAI 相容 API，可選）", font=font(14, "bold"), text_color=COLORS["text"]).pack(anchor="w", padx=20, pady=(16, 8))
        grid = ctk.CTkFrame(card3, fg_color="transparent")
        grid.pack(fill="x", padx=20, pady=(0, 12))
        self.llm_url_var = ctk.StringVar(value=self.app.settings.llm_base_url)
        self.llm_model_var = ctk.StringVar(value=self.app.settings.llm_model)
        self.llm_key_var = ctk.StringVar(value=self.app.settings.llm_api_key)
        self.llm_temp_var = ctk.StringVar(value=str(self.app.settings.llm_temperature))
        self.llm_batch_var = ctk.StringVar(value=str(self.app.settings.llm_batch_size))
        self.llm_timeout_var = ctk.StringVar(value=str(self.app.settings.llm_timeout))
        self._form_row(grid, "Base URL", self.llm_url_var, 0)
        self._form_row(grid, "Model", self.llm_model_var, 1)
        self._form_row(grid, "API Key", self.llm_key_var, 2, show="*")
        self._form_row(grid, "Temperature", self.llm_temp_var, 3)
        self._form_row(grid, "Batch size", self.llm_batch_var, 4)
        self._form_row(grid, "Timeout (s)", self.llm_timeout_var, 5)
        test_row = ctk.CTkFrame(card3, fg_color="transparent")
        test_row.pack(fill="x", padx=20, pady=(0, 12))
        ctk.CTkButton(test_row, text="測試連線", width=110, command=self._test_llm).pack(side="left")
        self.llm_status = ctk.CTkLabel(test_row, text="", font=font(11), text_color=COLORS["muted"])
        self.llm_status.pack(side="left", padx=(10, 0))

        save_row = ctk.CTkFrame(body, fg_color="transparent")
        save_row.pack(fill="x", pady=(8, 0))
        ctk.CTkButton(save_row, text="儲存設定", width=120, fg_color=COLORS["accent"], command=self._save).pack(side="left")
        self.save_status = ctk.CTkLabel(save_row, text="", font=font(11), text_color=COLORS["success"])
        self.save_status.pack(side="left", padx=(10, 0))

        from core.paths import app_data_dir

        ctk.CTkLabel(body, text=f"資料目錄：{app_data_dir()}", font=font(11), text_color=COLORS["muted"]).pack(anchor="w", pady=(12, 0))

    def _form_row(self, parent, label, var, row, show=None):
        ctk.CTkLabel(parent, text=label, font=font(12), text_color=COLORS["muted"], width=120, anchor="w").grid(row=row, column=0, sticky="w", pady=4)
        kwargs = {}
        if show:
            kwargs["show"] = show
        ctk.CTkEntry(parent, textvariable=var, width=360, **kwargs).grid(row=row, column=1, sticky="w", pady=4)

    def _browse(self):
        path = filedialog.askdirectory(parent=self, title="選擇 Antigravity 安裝資料夾")
        if path:
            self.path_var.set(path)

    def _detect(self):
        try:
            from core.detector import find_installations

            installs = find_installations()
            if installs:
                self.path_var.set(str(installs[0].root))
                self.app.log(f"自動偵測到：{installs[0].root}")
            else:
                self.app.log("未偵測到 Antigravity 安裝。", "WARNING")
        except Exception as exc:
            self.app.log(f"偵測失敗：{exc}", "ERROR")

    def _test_llm(self):
        self.llm_status.configure(text="測試中…", text_color=COLORS["muted"])

        def work():
            cfg = LlmConfig(
                base_url=self.llm_url_var.get().strip(),
                model=self.llm_model_var.get().strip(),
                api_key=self.llm_key_var.get().strip(),
                temperature=float(self.llm_temp_var.get() or 0.2),
                timeout=int(self.llm_timeout_var.get() or 60),
                batch_size=int(self.llm_batch_var.get() or 20),
            )
            client = LlmClient(cfg)
            return client.test_connection()

        def done(result):
            ok, msg = result
            self.llm_status.configure(text=msg, text_color=COLORS["success"] if ok else COLORS["danger"])

        def err(exc):
            self.llm_status.configure(text=str(exc), text_color=COLORS["danger"])

        self.app.run_async(work, on_done=done, on_error=err)

    def _save(self):
        s = self.app.settings
        s.agy_path = self.path_var.get().strip()
        s.auto_reapply = bool(self.auto_reapply_var.get())
        s.launch_after_apply = bool(self.launch_after_var.get())
        s.deep_hash = bool(self.deep_hash_var.get())
        s.collector_autostart = bool(self.collector_autostart_var.get())
        s.report_missing = bool(self.report_missing_var.get())
        s.llm_base_url = self.llm_url_var.get().strip()
        s.llm_model = self.llm_model_var.get().strip()
        s.llm_api_key = self.llm_key_var.get().strip()
        try:
            s.llm_temperature = float(self.llm_temp_var.get())
        except ValueError:
            s.llm_temperature = 0.2
        try:
            s.llm_batch_size = int(self.llm_batch_var.get())
        except ValueError:
            s.llm_batch_size = 20
        try:
            s.llm_timeout = int(self.llm_timeout_var.get())
        except ValueError:
            s.llm_timeout = 60
        s.save()
        if s.agy_path:
            self.app.set_install_path(s.agy_path)
        from core.patcher import write_runtime_config

        token = self.app._read_collector_token()
        write_runtime_config(
            enabled=True,
            collector_url=self.app.collector.url if self.app.collector else "",
            token=token,
            report_missing=s.report_missing,
            max_length=s.max_report_length,
        )
        self.save_status.configure(text="已儲存")
        self.app.log("設定已儲存。")
