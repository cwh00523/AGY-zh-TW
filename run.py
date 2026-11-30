#!/usr/bin/env python3
"""AGY 繁體中文化工具 — GUI 啟動器。"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.paths import ensure_layout, install_runtime_files, logs_dir
from core.utils import ensure_dir


def _crash_log(exc: BaseException) -> Path:
    try:
        ensure_layout()
        target = logs_dir() / "crash.log"
        target.write_text(traceback.format_exc(), encoding="utf-8")
        return target
    except Exception:
        return Path("crash.log")


def main() -> int:
    try:
        ensure_layout()
        install_runtime_files(force=True)
        ensure_dir(logs_dir())
    except Exception as exc:
        path = _crash_log(exc)
        _show_error(f"初始化失敗：{exc}\n詳細：{path}")
        return 1

    # 先設定 logging 到檔案
    import logging

    log_file = logs_dir() / "app.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )

    try:
        from gui.app import App
    except Exception as exc:
        path = _crash_log(exc)
        _show_error(f"載入介面失敗：{exc}\n詳細：{path}")
        return 1

    try:
        app = App()
        app.protocol("WM_DELETE_WINDOW", app.on_close)
        app.mainloop()
        return 0
    except Exception as exc:
        path = _crash_log(exc)
        _show_error(f"程式執行失敗：{exc}\n詳細：{path}")
        return 1


def _show_error(message: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("AGY 繁體中文化工具", message)
        root.destroy()
    except Exception:
        try:
            print(message, file=sys.stderr)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())