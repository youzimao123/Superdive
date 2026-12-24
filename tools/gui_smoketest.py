"""Drive the real Superdive GUI in-process: M1 shell, preview, live mock run, settings.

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

import superdive.gui as gui  # noqa: E402  (sys.path is set above)
from superdive.capture import enable_dpi_awareness  # noqa: E402


class SlowMockPlanner:
    name = "mock"

    def plan(self, task, frame, history, *, dry_run=False):
        if len(history) == 0:
            return {"thought": "GUI 自测：等待一秒，展示顶部小框和观察框。", "action": "wait", "seconds": 1.0}
        return {"thought": "GUI 自测：完成。", "action": "done", "summary": "GUI 自测完成：顶部小框、观察框、动作和结果展示都正常。"}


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


def wait_session(app: gui.SuperdiveApp, root: tk.Tk, timeout: float = 15.0, on_poll=None) -> None:
    deadline = time.time() + timeout
    while app.session_active and time.time() < deadline:
        root.update()
        if on_poll is not None:
            on_poll()
        time.sleep(0.03)
    root.update()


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
    results["default_preview_only"] = bool(app.preview_only.get())
    results["overlay_available"] = bool(app.overlay is not None and app.overlay.available)
    results["hotkey_label"] = app.hotkey.label if app.hotkey is not None else None
    results["tray_available"] = bool(app.tray is not None and app.tray.available)
    if tb is not None:
        grab(tb.win, out / "gui-smoke-topbar.png")
        # Regression: typed text is real Entry content (white), never grey placeholder text.
        tb.entry_var.set("打开")
        root.update()
        results["placeholder_real_text"] = tb._task_text()
        results["gray_input_fixed"] = (
            tb._task_text() == "打开"
            and not tb.placeholder_label.winfo_ismapped()
            and str(tb.entry.cget("fg")).upper() == "#F8FAFC"
        )
        results["placeholder_hidden_when_typed"] = not bool(tb.placeholder_label.winfo_ismapped())
        tb.entry_var.set("")
        root.update()
        results["placeholder_visible_when_empty"] = bool(tb.placeholder_label.winfo_ismapped())

    # 0) M1 proof: observation border + agent cursor (capture exclusion temporarily lifted for the screenshot).
    overlay_proof = False
    if app.overlay is not None and app.overlay.available and tb is not None:
        app.overlay.show_for_session()
        rx, ry = root.winfo_rootx(), root.winfo_rooty()
        rw, rh = root.winfo_width(), root.winfo_height()
        app.overlay._last_rect = (rx + 4, ry + 30, rx + rw - 4, ry + rh - 4)
        app.overlay._draw_border(force=True)
        app.overlay.show_agent_cursor(rx + rw // 2, ry + rh // 2)
        tb.win.lift()
        app.overlay.set_capturable(True)
        pump(root, 0.3)
        try:
            ImageGrab.grab(bbox=(rx - 70, ry - 70, rx + rw + 70, ry + rh + 70)).save(out / "gui-smoke-overlay-proof.png")
        finally:
            app.overlay.set_capturable(False)
            results["overlay_capture_excluded"] = bool(app.overlay._capture_excluded)
            app.overlay.hide_for_session()
        overlay_proof = True
        pump(root, 0.1)
    results["overlay_proof"] = overlay_proof

    # 1) Preview with the offline mock planner.
    app.planner_mode.set("mock")
    app._refresh_model_status()
    app.preview_only.set(True)
    app._on_mode_toggle()
    app.task_text.delete("1.0", "end")
    app.task_text.insert("1.0", "打开记事本，输入 hello")
    app._placeholder_on = False
    app.on_run()
    wait_session(app, root)
    results["preview_status"] = app.last_result.status if app.last_result else None
    results["preview_log"] = app.log_text.get("1.0", "end-1c").strip()
    results["preview_execute_button"] = str(tb.continue_btn.cget("text"))
    results["preview_result_text"] = tb.result_var.get()
    results["overlay_hidden_after_preview"] = not bool(app.overlay and app.overlay._visible)
    grab(root, out / "gui-smoke-preview.png")
    grab(tb.win, out / "gui-smoke-topbar-preview-result.png")

    # 2) One-click "执行任务" from preview -> live; consent already granted in memory for this test.
    app.control_consent = True  # do NOT write consent.json from the smoke test
    app._make_planner = lambda *a, **k: SlowMockPlanner()
    tb.continue_btn.invoke()
    root.update()
    captured_bar = False
    overlay_during_run = False

    def capture_running() -> None:
        nonlocal captured_bar, overlay_during_run
        if app.session_active and not captured_bar:
            time.sleep(0.25)
            root.update()
            grab(tb.win, out / "gui-smoke-topbar-running.png")
            overlay_during_run = bool(app.overlay and app.overlay._visible)
            captured_bar = True

    wait_session(app, root, on_poll=capture_running)
    results["live_status"] = app.last_result.status if app.last_result else None
    results["live_captured_bar"] = captured_bar
    results["overlay_visible_during_run"] = overlay_during_run
    results["live_log"] = app.log_text.get("1.0", "end-1c").strip()
    results["live_new_task_button"] = str(tb.continue_btn.cget("text"))
    results["preview_only_after_live"] = bool(app.preview_only.get())
    grab(tb.win, out / "gui-smoke-topbar-result.png")
    grab(root, out / "gui-smoke-live-result.png")

    # 3) Back to idle, submit a preview directly from the top bar entry.
    tb.continue_btn.invoke()
    root.update()
    app.preview_only.set(True)
    app._on_mode_toggle()
    tb.entry_var.set("顶部小框预览测试")
    tb._submit()
    root.update()
    wait_session(app, root)
    results["topbar_submit_status"] = app.last_result.status if app.last_result else None
    results["topbar_submit_text"] = tb.result_var.get()

    # 4) Settings dialog opens and closes cleanly.
    app.open_settings()
    pump(root, 0.6)
    excluded = {w for w in (tb.win, app.overlay.win if app.overlay is not None else None) if w is not None}
    dialogs = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w not in excluded]
    results["settings_dialogs"] = len(dialogs)
    if dialogs:
        grab(dialogs[0], out / "gui-smoke-settings.png")
        dialogs[0].destroy()
    root.update()

    # 5) Global hotkey message-loop round trip: hide the pill, post WM_HOTKEY, pill comes back.
    tb.hide()
    root.update()
    results["hotkey_hidden"] = not bool(tb.win.winfo_viewable())
    results["hotkey_posted"] = bool(app.hotkey and app.hotkey.trigger())
    pump(root, 0.5)
    results["hotkey_restored"] = bool(tb.win.winfo_viewable())
    results["hotkey_fallback_error"] = getattr(app.hotkey, "last_error", None) if app.hotkey else None

    print("DEFAULT PREVIEW ONLY:", results["default_preview_only"])
    print("OVERLAY:", results["overlay_available"], "proof=", results["overlay_proof"],
          "capture_excluded=", results.get("overlay_capture_excluded"),
          "visible_during_run=", results["overlay_visible_during_run"])
    print("HOTKEY:", results["hotkey_label"], "posted=", results["hotkey_posted"], "restored=", results["hotkey_restored"])
    print("TRAY:", results["tray_available"])
    print("PLACEHOLDER:", "real_text=", results.get("placeholder_real_text"),
          "gray_input_fixed=", results.get("gray_input_fixed"),
          "placeholder_hidden_when_typed=", results.get("placeholder_hidden_when_typed"))
    print("PREVIEW:", results["preview_status"], "button=", results["preview_execute_button"])
    print("PREVIEW TEXT:", results["preview_result_text"])
    print("LIVE:", results["live_status"], "bar_captured=", captured_bar, "button=", results["live_new_task_button"],
          "preview_only_after_live=", results["preview_only_after_live"])
    print("TOPBAR SUBMIT:", results["topbar_submit_status"], "text=", results["topbar_submit_text"])
    print("SETTINGS_DIALOGS:", results["settings_dialogs"])
    print("--- preview log ---")
    print(results["preview_log"])
    print("--- live log ---")
    print(results["live_log"])
    ok = (
        results["topbar_exists"]
        and results["default_preview_only"] is False
        and results["overlay_available"]
        and results["overlay_proof"]
        and results.get("overlay_capture_excluded")
        and results["overlay_hidden_after_preview"]
        and bool(results["hotkey_label"])
        and results["hotkey_posted"]
        and results["hotkey_restored"]
        and results["tray_available"]
        and results["gray_input_fixed"]
        and results["placeholder_visible_when_empty"]
        and results["preview_status"] == "preview"
        and results["preview_execute_button"] == "执行任务"
        and results["live_status"] == "done"
        and captured_bar
        and results["overlay_visible_during_run"]
        and results["live_new_task_button"] == "新任务"
        and results["preview_only_after_live"] is False
        and results["topbar_submit_status"] == "preview"
        and results["settings_dialogs"] == 1
    )
    try:
        app.quit_app()
    except tk.TclError:
        pass
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
