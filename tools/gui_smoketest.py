"""Drive the real Superdive GUI in-process: preview, live mock run, floating bar, settings dialog.

Run from the project root:
    .venv\\Scripts\\python.exe tools\\gui_smoketest.py
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path

from PIL import ImageGrab

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import superdive.gui as gui
from superdive.capture import enable_dpi_awareness


class SlowMockPlanner:
    name = "mock"

    def plan(self, task, frame, history, *, dry_run=False):
        if len(history) == 0:
            return {"thought": "GUI 自测：等待一秒，展示悬浮条。", "action": "wait", "seconds": 1.0}
        return {"thought": "GUI 自测：完成。", "action": "done", "summary": "GUI 自测完成：悬浮条、动作和结果展示都正常。"}


def grab(widget: tk.Misc, path: Path) -> None:
    widget.update_idletasks()
    widget.update()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    w, h = widget.winfo_width(), widget.winfo_height()
    ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(path)


def pump(root: tk.Tk, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.03)


def main() -> int:
    enable_dpi_awareness()
    root = tk.Tk()
    app = gui.SuperdiveApp(root)
    root.update()
    out = ROOT / "runs"
    out.mkdir(exist_ok=True)
    results = {}
    tb = app.topbar
    results["topbar_exists"] = tb is not None
    if tb is not None:
        grab(tb.win, out / "gui-smoke-topbar.png")

    # 1) Preview with the offline mock planner.
    app.planner_mode.set("mock")
    app._refresh_model_status()
    app.preview_only.set(True)
    app._on_mode_toggle()
    app.task_text.delete("1.0", "end")
    app.task_text.insert("1.0", "打开记事本，输入 hello")
    app._placeholder_on = False
    app.on_run()
    deadline = time.time() + 15
    while app.session_active and time.time() < deadline:
        root.update()
        time.sleep(0.03)
    root.update()
    results["preview_status"] = app.last_result.status if app.last_result else None
    results["preview_log"] = app.log_text.get("1.0", "end-1c").strip()
    grab(root, out / "gui-smoke-preview.png")

    # 2) Live run submitted from the persistent top bar (slow mock planner for screenshots).
    original_ask = gui.messagebox.askyesno
    gui.messagebox.askyesno = lambda *a, **k: True
    app._make_planner = lambda *a, **k: SlowMockPlanner()
    app.preview_only.set(False)
    app._on_mode_toggle()
    tb.show_idle()
    tb._placeholder_active = False
    tb.entry_var.set("GUI 自测：只等待，不输入")
    tb.entry.configure(fg="#F8FAFC")
    tb._submit()
    root.update()
    captured_bar = False
    deadline = time.time() + 15
    while app.session_active and time.time() < deadline:
        root.update()
        if app.session_active and not captured_bar:
            time.sleep(0.25)
            root.update()
            grab(tb.win, out / "gui-smoke-topbar-running.png")
            captured_bar = True
        time.sleep(0.03)
    root.update()
    gui.messagebox.askyesno = original_ask
    results["live_status"] = app.last_result.status if app.last_result else None
    results["live_captured_bar"] = captured_bar
    results["live_log"] = app.log_text.get("1.0", "end-1c").strip()
    grab(tb.win, out / "gui-smoke-topbar-result.png")
    grab(root, out / "gui-smoke-live-result.png")

    # 3) Settings dialog opens and closes cleanly.
    app.open_settings()
    pump(root, 0.6)
    dialogs = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w is not tb.win]
    results["settings_dialogs"] = len(dialogs)
    if dialogs:
        grab(dialogs[0], out / "gui-smoke-settings.png")
        dialogs[0].destroy()
    root.update()

    print("PREVIEW:", results["preview_status"])
    print("LIVE:", results["live_status"], "bar_captured=", captured_bar)
    print("TOPBAR:", results["topbar_exists"])
    print("SETTINGS_DIALOGS:", results["settings_dialogs"])
    print("--- preview log ---")
    print(results["preview_log"])
    print("--- live log ---")
    print(results["live_log"])
    ok = (
        results["preview_status"] == "preview"
        and results["topbar_exists"]
        and results["live_status"] == "done"
        and captured_bar
        and results["settings_dialogs"] == 1
    )
    root.destroy()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
