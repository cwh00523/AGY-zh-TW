from __future__ import annotations

import customtkinter as ctk

from ..widgets import Page
from ..theme import COLORS, font, mono


class LogsPage(Page):
    def __init__(self, master, app):
        super().__init__(master, "執行日誌", "即時操作與背景任務紀錄")
        self.app = app
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)

        self.text = ctk.CTkTextbox(body, font=mono(11), text_color=COLORS["text"], fg_color=COLORS["panel"])
        self.text.grid(row=0, column=0, sticky="nsew")
        self.text.configure(state="disabled")

        ops = ctk.CTkFrame(body, fg_color="transparent")
        ops.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        ctk.CTkButton(ops, text="清除畫面", width=90, command=self.clear).pack(side="left", padx=(0, 6))
        ctk.CTkButton(ops, text="複製全部", width=90, command=self.copy).pack(side="left", padx=(0, 6))
        ctk.CTkButton(ops, text="開啟日誌檔", width=110, command=self.open_file).pack(side="left")

        self._lines = []

    def on_show(self):
        pass

    def append(self, line: str):
        self._lines.append(line)
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n")
        self.text.see("end")
        self.text.configure(state="disabled")

    def clear(self):
        self._lines.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append("\n".join(self._lines))

    def open_file(self):
        from core.paths import log_file_path
        from core.utils import open_in_explorer

        open_in_explorer(log_file_path().parent)
