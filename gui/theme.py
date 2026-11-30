"""GUI 主題：深色介面、清晰狀態色，不使用彩色 emoji。"""

from __future__ import annotations

import customtkinter as ctk

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

FONT_FAMILY = "Microsoft JhengHei UI"
FONT_MONO = "Consolas"

COLORS = {
    "bg": "#0F1218",
    "panel": "#171B24",
    "panel_2": "#1F2430",
    "border": "#2A3140",
    "text": "#E8ECF4",
    "muted": "#9AA7BF",
    "accent": "#4C8DFF",
    "accent_hover": "#6FA3FF",
    "success": "#3DD68C",
    "warning": "#F2C94C",
    "danger": "#F26A6A",
    "info": "#6FB1FF",
}

STATUS_COLORS = {
    "pristine": COLORS["warning"],
    "patched": COLORS["success"],
    "patched_unrecorded": COLORS["info"],
    "needs_reapply": COLORS["warning"],
    "unknown": COLORS["muted"],
    "already_original": COLORS["success"],
}

STATUS_LABELS = {
    "pristine": "尚未中文化",
    "patched": "已中文化",
    "patched_unrecorded": "已中文化（未記錄）",
    "needs_reapply": "AGY 已更新，需要重新套用",
    "unknown": "狀態未知",
    "already_original": "原始英文",
}


def font(size: int = 13, weight: str = "normal", family: str | None = None) -> ctk.CTkFont:
    return ctk.CTkFont(family=family or FONT_FAMILY, size=size, weight=weight)


def mono(size: int = 11) -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_MONO, size=size)
