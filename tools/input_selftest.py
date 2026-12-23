"""Manual self-test for the real Windows input executor.

Shows a small top-most window for ~2 seconds, clicks its own button and types
into its own entry. Nothing outside the Superdive test window is targeted.
Run: .venv\\Scripts\\python.exe tools\\input_selftest.py
"""

from __future__ import annotations

import json
import sys
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from superdive.actions import WindowsExecutor
from superdive.capture import capture_once, enable_dpi_awareness

TYPED_TEXT = "hello Superdive 你好"
REPLACEMENT_TEXT = "hotkey works 快捷键正常"


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    enable_dpi_awareness()
    root = tk.Tk()
    root.title("Superdive input self-test — closes automatically")
    root.geometry("620x300+300+220")
    root.attributes("-topmost", True)
    result = {"clicked": False, "typed": "", "typed_after_select_all": "", "error": None,
              "started": time.strftime("%Y-%m-%d %H:%M:%S")}

    title = tk.Label(root, text="Superdive 输入自测：会点击下面的按钮，然后在输入框打字，2 秒后自动关闭",
                     font=("Segoe UI", 11), wraplength=580)
    title.pack(pady=(16, 8))
    status = tk.Label(root, text="准备中…", font=("Segoe UI", 9))
    status.pack(pady=(0, 8))

    def on_click():
        result["clicked"] = True
        status.config(text="按钮被点击了 ✓")

    button = tk.Button(root, text="点击目标（Superdive 自测按钮）", command=on_click,
                       font=("Segoe UI", 12), width=34, height=2)
    button.pack(pady=6)
    entry = tk.Entry(root, font=("Segoe UI", 15), width=36)
    entry.pack(pady=14)

    def finish_error(exc):
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        finish()

    def finish():
        try:
            final_text = entry.get()
            result["typed"] = final_text
            result["typed_after_select_all"] = final_text
        except Exception:
            pass
        out = Path(__file__).resolve().parents[1] / "runs" / "input-selftest.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        root.destroy()

    def after_select_all():
        try:
            result["typed"] = entry.get()
            WindowsExecutor().execute({"action": "type", "text": REPLACEMENT_TEXT}, frame_holder[0])
            root.after(700, finish)
        except Exception as exc:
            finish_error(exc)

    def type_phase():
        try:
            frame = capture_once(max_width=1280, jpeg_quality=70)
            frame_holder[0] = frame
            WindowsExecutor().execute({"action": "type", "text": TYPED_TEXT}, frame)
            root.after(500, select_all_phase)
        except Exception as exc:
            finish_error(exc)

    def select_all_phase():
        try:
            result["typed_before_select_all"] = entry.get()
            WindowsExecutor().execute({"action": "key", "keys": ["ctrl", "a"]}, frame_holder[0])
            root.after(300, after_select_all)
        except Exception as exc:
            finish_error(exc)

    frame_holder = [None]

    def after_click():
        result["clicked_after_wait"] = result["clicked"]
        entry.focus_set()
        root.update()
        root.after(150, type_phase)

    def click_phase():
        try:
            root.update_idletasks()
            root.update()
            root.focus_force()
            root.update()
            frame = capture_once(max_width=1280, jpeg_quality=70)
            bx = button.winfo_rootx() + button.winfo_width() // 2
            by = button.winfo_rooty() + button.winfo_height() // 2
            ix = bx * frame.width / frame.screen_width
            iy = by * frame.height / frame.screen_height
            status.config(text="正在点击屏幕 (%d, %d) → 截图坐标 (%.1f, %.1f)" % (bx, by, ix, iy))
            root.update_idletasks()
            WindowsExecutor().execute({"action": "click", "x": ix, "y": iy}, frame)
            root.after(500, after_click)
        except Exception as exc:
            finish_error(exc)

    root.after(500, click_phase)
    root.mainloop()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    ok = (
        result["clicked"]
        and result.get("typed_before_select_all") == TYPED_TEXT
        and result["typed_after_select_all"] == REPLACEMENT_TEXT
        and not result["error"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
