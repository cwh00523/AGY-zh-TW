from __future__ import annotations

from tkinter import filedialog

import customtkinter as ctk

from ..widgets import Card, DataTable, Page
from ..theme import COLORS, font


class PendingPage(Page):
    def __init__(self, master, app):
        super().__init__(master, "待翻譯", "執行期自動收集的未翻譯字串；可手動或用 LLM 補翻")
        self.app = app
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)

        toolbar = Card(body)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        t = ctk.CTkFrame(toolbar, fg_color="transparent")
        t.pack(fill="x", padx=16, pady=12)
        ctk.CTkButton(t, text="重新整理", width=90, command=self.refresh).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="翻譯選取", width=90, command=self._translate_selected).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="LLM 補翻全部", width=110, fg_color=COLORS["accent"], command=self._llm_all).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="加入詞庫", width=90, fg_color=COLORS["success"], command=self._add_to_glossary).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="忽略", width=70, fg_color=COLORS["panel_2"], command=self._ignore_selected).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="匯出", width=70, command=self._export).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="清除全部", width=80, fg_color=COLORS["danger"], command=self._clear).pack(side="left", padx=(0, 6))
        self.status_label = ctk.CTkLabel(t, text="", font=font(11), text_color=COLORS["muted"])
        self.status_label.pack(side="right")

        self.table = DataTable(body, columns=[("text", "未翻譯字串", 420), ("count", "次數", 60), ("context", "來源", 160), ("last_seen", "最後出現", 150)])
        self.table.grid(row=1, column=0, sticky="nsew")

        self.progress = ctk.CTkProgressBar(body, height=8)
        self.progress.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.progress.set(0)
        self.progress.grid_remove()

        self.refresh()

    def on_show(self):
        self.refresh()

    def on_collector(self, added):
        self.refresh()

    def refresh(self):
        self.table.clear()
        items = self.app.pending.all()
        for text, rec in sorted(items.items(), key=lambda kv: (-int(kv[1].get("count", 1)), kv[0])):
            self.table.insert((text, rec.get("count", 1), rec.get("context", ""), str(rec.get("last_seen", ""))[:19]))
        self.status_label.configure(text=f"共 {len(items)} 條待翻譯字串")

    def _selected_texts(self) -> list[str]:
        return [str(v[0]) for v in self.table.selected_values()]

    def _translate_selected(self):
        texts = self._selected_texts()
        if not texts:
            self.app.log("請先選取待翻譯字串。")
            return
        self.app.log("請在詞庫管理頁編輯所選詞條的翻譯。")

    def _llm_all(self):
        items = self.app.pending.all()
        texts = list(items.keys())
        if not texts:
            self.app.log("沒有待翻譯字串。")
            return
        if not self.app.settings.llm_api_key:
            self.app.log("請先在設定頁填寫 LLM API 金鑰。", "ERROR")
            return
        self.progress.grid()
        self.progress.set(0)
        self.app.log(f"開始 LLM 補翻 {len(texts)} 條…")

        def work():
            from core.llm import LlmConfig, translate_pending

            cfg = LlmConfig(
                base_url=self.app.settings.llm_base_url,
                model=self.app.settings.llm_model,
                api_key=self.app.settings.llm_api_key,
                temperature=self.app.settings.llm_temperature,
                timeout=self.app.settings.llm_timeout,
                batch_size=self.app.settings.llm_batch_size,
            )

            def progress(done, total, msg):
                self.app.ui(lambda d=done, t=total: self.progress.set(d / max(1, t)))

            translations, errors = translate_pending(self.app.glossary, cfg, texts, progress)
            return translations, errors

        def done(result):
            translations, errors = result
            for en, zh in translations.items():
                self.app.glossary.upsert(en, zh, "translated", "llm")
                self.app.pending.remove([en])
            self.app.save_glossary(sync_runtime=True)
            self.progress.grid_remove()
            self.refresh()
            self.app.log(f"LLM 補翻完成：{len(translations)} 條成功，{len(errors)} 條失敗。")
            for e in errors[:10]:
                self.app.log(e, "WARNING")

        def err(exc):
            self.progress.grid_remove()
            self.app.log(f"LLM 補翻失敗：{exc}", "ERROR")

        self.app.run_async(work, on_done=done, on_error=err)

    def _add_to_glossary(self):
        texts = self._selected_texts()
        if not texts:
            texts = list(self.app.pending.all().keys())
        if not texts:
            return
        n = self.app.glossary.add_missing(texts, "pending")
        self.app.save_glossary(sync_runtime=True)
        self.app.pending.remove(texts)
        self.refresh()
        self.app.log(f"已加入詞庫 {n} 條（狀態：待翻譯）。")

    def _ignore_selected(self):
        for text in self._selected_texts():
            self.app.glossary.ignore(text)
            self.app.pending.remove([text])
        self.app.save_glossary(sync_runtime=True)
        self.refresh()

    def _export(self):
        path = filedialog.asksaveasfilename(parent=self, title="匯出待翻譯", defaultextension=".csv", filetypes=[("CSV", "*.csv"), ("JSON", "*.json")])
        if not path:
            return
        try:
            items = self.app.pending.all().items()
            if path.endswith(".json"):
                from core.utils import atomic_write_json

                atomic_write_json(path, {"updated_at": __import__("core.utils", fromlist=["now_iso"]).now_iso(), "items": dict(items)})
            else:
                from core.extractor import export_pending_csv

                export_pending_csv(path, items)
            self.app.log(f"已匯出 {len(items)} 條至 {path}")
        except Exception as exc:
            self.app.log(f"匯出失敗：{exc}", "ERROR")

    def _clear(self):
        from tkinter import messagebox

        if not messagebox.askyesno("清除", "確定清除所有待翻譯字串？", parent=self):
            return
        self.app.pending.clear()
        self.refresh()
