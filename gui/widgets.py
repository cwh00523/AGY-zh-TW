"""可重用元件：頁面容器、狀態卡片、日誌視窗、表格。"""

from __future__ import annotations

import queue
import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable

import customtkinter as ctk

from .theme import COLORS, FONT_FAMILY, font, mono

PAGE_BG = COLORS["bg"]
PANEL_BG = COLORS["panel"]


class Page(ctk.CTkFrame):
    def __init__(self, master, title: str = "", subtitle: str = "", **kwargs):
        super().__init__(master, fg_color=PAGE_BG, corner_radius=0, **kwargs)
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 8))
        if title:
            ctk.CTkLabel(header, text=title, font=font(22, "bold"), text_color=COLORS["text"]).pack(anchor="w")
        if subtitle:
            ctk.CTkLabel(header, text=subtitle, font=font(12), text_color=COLORS["muted"]).pack(anchor="w", pady=(2, 0))


class Card(ctk.CTkFrame):
    def __init__(self, master, **kwargs):
        super().__init__(master, fg_color=COLORS["panel"], corner_radius=12, border_width=1, border_color=COLORS["border"], **kwargs)


class StatusDot(ctk.CTkCanvas):
    def __init__(self, master, color: str = COLORS["muted"], size: int = 12, **kwargs):
        super().__init__(master, width=size, height=size, bg=COLORS["panel"], highlightthickness=0, **kwargs)
        self._color = color
        self._size = size
        self._draw()

    def _draw(self):
        self.delete("all")
        r = self._size - 2
        self.create_oval(1, 1, r + 1, r + 1, fill=self._color, outline="")

    def set_color(self, color: str):
        self._color = color
        self._draw()


class KVGrid(ctk.CTkFrame):
    def __init__(self, master, rows: Iterable[tuple[str, str]] = (), **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self._rows: list[tuple[ctk.CTkLabel, ctk.CTkLabel]] = []
        for label, value in rows:
            self.add(label, value)

    def add(self, label: str, value: str = "—", width: int | None = None):
        r = len(self._rows)
        l = ctk.CTkLabel(self, text=label, font=font(12), text_color=COLORS["muted"], anchor="w")
        v = ctk.CTkLabel(self, text=value, font=font(12, "bold"), text_color=COLORS["text"], anchor="w")
        l.grid(row=r, column=0, sticky="w", padx=(0, 16), pady=4)
        v.grid(row=r, column=1, sticky="w", pady=4)
        self._rows.append((l, v))

    def set_value(self, index: int, value: str):
        if 0 <= index < len(self._rows):
            self._rows[index][1].configure(text=value)


class LogView(ctk.CTkFrame):
    def __init__(self, master, height: int = 220, **kwargs):
        super().__init__(master, fg_color=COLORS["panel"], corner_radius=12, border_width=1, border_color=COLORS["border"], **kwargs)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.text = ctk.CTkTextbox(self, font=mono(11), text_color=COLORS["text"], fg_color=COLORS["panel"], corner_radius=0)
        self.text.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.text.configure(state="disabled")
        self._queue: queue.Queue[str] = queue.Queue()
        self._auto = True

    def append(self, line: str):
        self._queue.put(line)

    def pump(self):
        try:
            while True:
                line = self._queue.get_nowait()
                self.text.configure(state="normal")
                self.text.insert("end", line + "\n")
                if self._auto:
                    self.text.see("end")
                self.text.configure(state="disabled")
        except queue.Empty:
            pass

    def clear(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")


class DataTable(ctk.CTkFrame):
    """以 ttk.Treeview 包裝的表格，支援排序、搜尋由外部控制。"""

    def __init__(self, master, columns: list[tuple[str, str, int]], show_headings: bool = True, **kwargs):
        super().__init__(master, fg_color=COLORS["panel"], corner_radius=12, border_width=1, border_color=COLORS["border"], **kwargs)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Agy.Treeview", background=COLORS["panel"], foreground=COLORS["text"], fieldbackground=COLORS["panel"], rowheight=24, font=(FONT_FAMILY, 11))
        style.configure("Agy.Treeview.Heading", background=COLORS["panel_2"], foreground=COLORS["text"], font=(FONT_FAMILY, 11, "bold"))
        style.map("Agy.Treeview", background=[("selected", COLORS["accent"])], foreground=[("selected", "#FFFFFF")])
        self.tree = ttk.Treeview(self, columns=[c[0] for c in columns], show="headings" if show_headings else "tree", style="Agy.Treeview")
        for key, heading, width in columns:
            self.tree.heading(key, text=heading, command=lambda k=key: self._sort(k, False))
            self.tree.column(key, width=width, minwidth=60, anchor="w")
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8)
        vsb.grid(row=0, column=1, sticky="ns", pady=8, padx=(0, 8))
        self._sort_col = None
        self._sort_reverse = False

    def _sort(self, col, reverse):
        try:
            data = [(self.tree.set(k, col), k) for k in self.tree.get_children("")]
        except Exception:
            return
        # 嘗試數字排序
        def keyfunc(item):
            v = item[0]
            try:
                return (0, float(v))
            except (ValueError, TypeError):
                return (1, str(v).lower())
        data.sort(key=keyfunc, reverse=reverse)
        for index, (_, k) in enumerate(data):
            self.tree.move(k, "", index)
        self.tree.heading(col, command=lambda c=col: self._sort(c, not reverse))

    def clear(self):
        for k in self.tree.get_children(""):
            self.tree.delete(k)

    def insert(self, values: tuple, iid: str | None = None, tags: tuple = ()):
        return self.tree.insert("", "end", iid=iid, values=values, tags=tags)

    def selected_iids(self) -> list[str]:
        return list(self.tree.selection())

    def selected_values(self) -> list[tuple]:
        return [self.tree.item(i, "values") for i in self.tree.selection()]


def confirm(master, title: str, message: str) -> bool:
    from tkinter import messagebox

    return bool(messagebox.askyesno(title, message, parent=master))
