from __future__ import annotations

from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from ..widgets import Card, DataTable, Page
from ..theme import COLORS, font


STATUS_FILTERS = ["全部", "已翻譯", "待翻譯", "審核中", "已忽略", "新增"]


class GlossaryPage(Page):
    def __init__(self, master, app):
        super().__init__(master, "詞庫管理", "編輯 zh-TW 詞條；僅精確匹配的介面字串會被翻譯")
        self.app = app
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._filter = "全部"
        self._search = ""

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)

        toolbar = Card(body)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        t = ctk.CTkFrame(toolbar, fg_color="transparent")
        t.pack(fill="x", padx=16, pady=12)
        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._on_search())
        ctk.CTkEntry(t, placeholder_text="搜尋英文或中文…", textvariable=self.search_var, width=260).pack(side="left", padx=(0, 8))
        self.filter_menu = ctk.CTkOptionMenu(t, values=STATUS_FILTERS, width=110, command=self._set_filter)
        self.filter_menu.pack(side="left", padx=(0, 8))
        self.filter_menu.set("全部")
        ctk.CTkButton(t, text="新增", width=80, command=self._add).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="編輯", width=80, command=self._edit_selected).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="刪除", width=80, fg_color=COLORS["danger"], hover_color="#D94A4A", command=self._delete_selected).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="匯入", width=80, command=self._import).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="匯出", width=80, command=self._export).pack(side="left", padx=(0, 6))
        ctk.CTkButton(t, text="同步詞庫", width=90, fg_color=COLORS["success"], hover_color="#2FB875", command=self._sync).pack(side="left", padx=(0, 6))

        self.stats_label = ctk.CTkLabel(t, text="", font=font(11), text_color=COLORS["muted"])
        self.stats_label.pack(side="right")

        self.table = DataTable(body, columns=[("en", "英文原文", 360), ("zh", "繁體中文", 360), ("status", "狀態", 90), ("context", "來源", 120), ("updated", "更新時間", 150)])
        self.table.grid(row=1, column=0, sticky="nsew")

        bottom = ctk.CTkFrame(body, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        ctk.CTkLabel(bottom, text="雙擊列可編輯；翻譯時會自動驗證佔位符與專有名詞。", font=font(11), text_color=COLORS["muted"]).pack(side="left")
        self.table.tree.bind("<Double-1>", lambda _e: self._edit_selected())

        self.refresh()

    def on_show(self):
        self.refresh()

    def _status_key(self, label: str) -> str:
        return {
            "全部": "all",
            "已翻譯": "translated",
            "待翻譯": "new",
            "審核中": "review",
            "已忽略": "ignored",
            "新增": "new",
        }.get(label, "all")

    def _set_filter(self, value):
        self._filter = value
        self.refresh()

    def _on_search(self):
        self._search = self.search_var.get()
        self.refresh()

    def refresh(self):
        self.table.clear()
        status = self._status_key(self._filter)
        rows = self.app.glossary.search(self._search, status)
        for en, e in rows:
            self.table.insert((
                en,
                e.get("zh", ""),
                e.get("status", ""),
                e.get("context", ""),
                str(e.get("updated_at", ""))[:19],
            ))
        stats = self.app.glossary.stats()
        self.stats_label.configure(text=f"總計 {stats['total']} · 已翻譯 {stats['translated']} · 待翻譯 {stats['pending']}")

    def _selected_en(self) -> str | None:
        vals = self.table.selected_values()
        if not vals:
            return None
        return str(vals[0][0])

    def _add(self):
        self._open_editor(None)

    def _edit_selected(self):
        en = self._selected_en()
        if en:
            self._open_editor(en)

    def _open_editor(self, en: str | None):
        dialog = ctk.CTkToplevel(self)
        dialog.title("編輯詞條" if en else "新增詞條")
        dialog.geometry("620x420")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="英文原文", font=font(12, "bold")).pack(anchor="w", padx=20, pady=(16, 4))
        en_box = ctk.CTkTextbox(dialog, height=70, font=font(11))
        en_box.pack(fill="x", padx=20)
        if en:
            en_box.insert("1.0", en)
            en_box.configure(state="disabled")

        ctk.CTkLabel(dialog, text="繁體中文翻譯", font=font(12, "bold")).pack(anchor="w", padx=20, pady=(12, 4))
        zh_box = ctk.CTkTextbox(dialog, height=90, font=font(11))
        zh_box.pack(fill="x", padx=20)
        if en:
            zh_box.insert("1.0", self.app.glossary.entries[en].get("zh", ""))

        ctk.CTkLabel(dialog, text="狀態", font=font(12, "bold")).pack(anchor="w", padx=20, pady=(12, 4))
        status_menu = ctk.CTkOptionMenu(dialog, values=["translated", "review", "new", "ignored"])
        status_menu.pack(anchor="w", padx=20)
        if en:
            status_menu.set(self.app.glossary.entries[en].get("status", "translated"))
        else:
            status_menu.set("translated")

        ctk.CTkLabel(dialog, text="來源 / 備註", font=font(12, "bold")).pack(anchor="w", padx=20, pady=(12, 4))
        ctx_entry = ctk.CTkEntry(dialog, width=260, placeholder_text="context")
        ctx_entry.pack(anchor="w", padx=20)
        note_entry = ctk.CTkEntry(dialog, width=560, placeholder_text="note")
        note_entry.pack(anchor="w", padx=20, pady=(4, 0))
        if en:
            ctx_entry.insert(0, self.app.glossary.entries[en].get("context", ""))
            note_entry.insert(0, self.app.glossary.entries[en].get("note", ""))

        msg = ctk.CTkLabel(dialog, text="", font=font(11), text_color=COLORS["danger"], wraplength=560)
        msg.pack(anchor="w", padx=20, pady=(8, 0))

        def save():
            en_val = en_box.get("1.0", "end").strip() if not en else en
            zh_val = zh_box.get("1.0", "end").strip()
            st = status_menu.get()
            res = self.app.glossary.validate(en_val, zh_val, st)
            if not res.ok:
                msg.configure(text="；".join(res.errors), text_color=COLORS["danger"])
                return
            if res.warnings:
                msg.configure(text="；".join(res.warnings), text_color=COLORS["warning"])
            self.app.glossary.upsert(en_val, zh_val, st, ctx_entry.get().strip(), note_entry.get().strip())
            self.app.save_glossary(sync_runtime=True)
            dialog.destroy()
            self.refresh()

        btns = ctk.CTkFrame(dialog, fg_color="transparent")
        btns.pack(fill="x", padx=20, pady=16)
        ctk.CTkButton(btns, text="取消", fg_color=COLORS["panel_2"], command=dialog.destroy).pack(side="right", padx=(6, 0))
        ctk.CTkButton(btns, text="儲存", fg_color=COLORS["accent"], command=save).pack(side="right")

    def _delete_selected(self):
        en = self._selected_en()
        if not en:
            return
        from tkinter import messagebox

        if not messagebox.askyesno("刪除詞條", f"確定刪除：\n{en}", parent=self):
            return
        self.app.glossary.delete(en)
        self.app.save_glossary(sync_runtime=True)
        self.refresh()

    def _import(self):
        path = filedialog.askopenfilename(parent=self, title="匯入詞庫", filetypes=[("JSON/CSV", "*.json *.csv"), ("All", "*.*")])
        if not path:
            return
        try:
            stats = self.app.glossary.import_file(path, overwrite=False)
            self.app.save_glossary(sync_runtime=True)
            self.refresh()
            self.app.log(f"匯入完成：新增 {stats['added']}、更新 {stats['updated']}、跳過 {stats['skipped']}")
        except Exception as exc:
            self.app.log(f"匯入失敗：{exc}", "ERROR")

    def _export(self):
        path = filedialog.asksaveasfilename(parent=self, title="匯出詞庫", defaultextension=".json", filetypes=[("JSON", "*.json"), ("CSV", "*.csv")])
        if not path:
            return
        try:
            if path.endswith(".csv"):
                n = self.app.glossary.export_csv(path, status="all")
            else:
                n = self.app.glossary.export_json(path, status="all")
            self.app.log(f"已匯出 {n} 條詞條至 {path}")
        except Exception as exc:
            self.app.log(f"匯出失敗：{exc}", "ERROR")

    def _sync(self):
        self.app.save_glossary(sync_runtime=True)
        self.refresh()

    def on_collector(self, added):
        self.refresh()
