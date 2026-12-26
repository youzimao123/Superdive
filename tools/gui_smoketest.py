"""Exercise the Windows UI using a temporary profile and only the offline planner.

The snapshots contain the test windows, not the user's desktop. No network,
live input, microphone, saved credentials or existing consent are needed.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from superdive.capture import Frame  # noqa: E402
from superdive.gui import SuperdiveApp  # noqa: E402
from superdive.ui.dialogs import ConsentDialog, SettingsDialog  # noqa: E402
from superdive.ui.main_window import MainWindow  # noqa: E402
from superdive.ui.style import setup_style  # noqa: E402


class TestSampler:
    def __init__(self, **kwargs):
        self.i = 0

    def start(self):
        pass

    def latest(self, **kwargs):
        self.i += 1
        return Frame(self.i, time.time(), 1280, 800, 2560, 1600, (0, 0), "static", b"")

    def stop(self):
        pass


def wait_for(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("UI did not reach the expected state")
        QTest.qWait(25)


def snapshot(widget, name, area=None):
    QApplication.processEvents()
    path = ROOT / "runs" / "ui-preview" / (name + ".png")
    path.parent.mkdir(parents=True, exist_ok=True)
    assert widget.grab(area or widget.rect()).save(str(path)), path


def exercise(client: SuperdiveApp):
    w, b, overlay = client.window, client.topbar, client.overlay
    client.show()
    QTest.qWait(200)
    assert w.isVisible() and b.isVisible() and not w.art.isNull() and not w.preview
    assert client.hotkey.active and client.tray.isVisible()
    assert not b.entry.text() and not w.editor.toPlainText()
    assert not client.control_consent and client.planner_mode == "mock"
    snapshot(w, "main")
    snapshot(b, "topbar")
    print("window, tray, hotkey", client.hotkey.label)

    # All form values and body text come from a temporary test profile.
    def inspect_settings():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, SettingsDialog):
            return
        for mode in ("openai", "qwen_realtime", "mock"):
            dialog.buttons[mode].click()
            snapshot(dialog, "settings-" + mode)
        dialog.reject()

    QTimer.singleShot(100, inspect_settings)
    QTimer.singleShot(3000, lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
    w.model_button.click()
    assert client.planner_mode == "mock"

    w.activity.examples[0].click()
    assert b.entry.text() == w.editor.toPlainText() and not client.session_active
    w.mode_buttons[1].click()
    assert w.preview and b.mode.text().endswith("预览")
    w.run_button.click()
    assert client.session_active and w.isHidden()
    wait_for(lambda: not client.session_active)
    assert client.last_result.status == "preview" and w.isVisible()
    assert b.continue_button.text() == "执行任务" and "未执行" in b.result_title.text()
    assert not overlay.isVisible() and not client.consent_path.exists()
    snapshot(b, "bar-preview")
    snapshot(w, "preview")
    print("preview and synchronised draft")

    def refuse():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, ConsentDialog):
            snapshot(dialog, "consent")
            dialog.reject()

    QTimer.singleShot(120, refuse)
    b.continue_button.click()
    assert not client.session_active and w.preview and not client.control_consent
    client.control_consent = True  # authorised only in this isolated test process
    b.continue_button.click()
    assert client.session_active and b.pages.currentWidget() == b.progress
    QTest.qWait(130)
    assert overlay.isVisible() and overlay.capture_excluded
    user32 = ctypes.windll.user32
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    xy = wintypes.POINT(220, 220)
    overlay.show_agent_cursor(xy.x, xy.y)
    QTest.qWait(30)
    assert user32.WindowFromPoint(xy) != int(overlay.winId())
    pos = overlay.point
    assert abs(pos.x() * overlay.devicePixelRatioF() - xy.x) < 1
    snapshot(overlay, "pointer", QRect(int(pos.x())-17, int(pos.y())-17, 58, 58))
    snapshot(b, "bar-running")
    wait_for(lambda: not client.session_active)
    assert client.last_result.status == "done" and not w.preview
    assert not w.isVisible(), "completion should not cover the user's target window"
    assert b.continue_button.text() == "新任务"
    assert not overlay.isVisible() and not client.consent_path.exists()
    records = [json.loads(line) for line in client.current_log.read_text(encoding="utf-8").splitlines()]
    assert [r["action"]["action"] for r in records] == ["wait", "done"]
    assert "model_seconds" in records[0]
    snapshot(w, "complete")
    snapshot(b, "bar-complete")
    print("decline, mock execution, JSON log, click-through overlay, capture exclusion")

    b.continue_button.click()
    b.entry.insert("打开图表")
    QTest.keyClick(b.entry, Qt.Key.Key_Return)
    thread_id = client._session_thread.thread_id
    assert b.revise_button.isVisible() and client.hotkey.trigger()
    wait_for(lambda: not client.session_active and b.entry.isVisible())
    assert client.last_result.status == "paused" and b.resume_go.isVisible()
    assert not b.entry.text()
    b.entry.insert("换成折线图")
    snapshot(b, "bar-revise")
    QTest.keyClick(b.entry, Qt.Key.Key_Return)
    assert client.session_active and "换成折线图" in client._last_task
    b.stop_button.click()
    wait_for(lambda: not client.session_active)
    assert b.resume_button.text() == "接着做" and b.change_button.isVisible()
    snapshot(b, "bar-stopped")
    b.resume_button.click()
    assert client.session_active and client._session_thread.thread_id == thread_id
    wait_for(lambda: not client.session_active)
    assert client.last_result.status == "done" and len(client._task_thread.rounds) == 3
    print("hotkey pause, keyboard revision, stop, explicit resume on the same thread")

    b.continue_button.click()
    assert not w.editor.toPlainText()
    b.mode.click()
    QTest.keyClicks(b.entry, "test")
    assert w.editor.toPlainText() == "test"
    QTest.keyClick(b.entry, Qt.Key.Key_Return)
    assert client.session_active
    b.stop_button.click()
    wait_for(lambda: not client.session_active)
    assert client.last_result.status == "stopped" and not overlay.isVisible()
    b.hide()
    assert client.hotkey.trigger()
    wait_for(b.isVisible)
    assert b.entry.text() == "test"
    b.expand_button.click()
    wait_for(w.isVisible)
    w.voice_input.click()
    assert b.mic.isHidden() and w.mic.isHidden()
    w.voice_input.click()
    assert b.mic.isVisible() and w.mic.isVisible()
    print("submit, stop, summon, voice controls")
    small = MainWindow(voice_input=True, available=QRect(0, 0, 1092, 579))
    small.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    small.set_model("qwen3.8-omni-flash-realtime")
    small.show_keys("Ctrl+Alt+Space")
    small.show()
    snapshot(small, "compact")
    assert small.minimumSizeHint().height() <= small.height()
    small.hide()


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    setup_style(app)
    exceptions = []
    original = sys.excepthook

    def exception_hook(kind, error, tb):
        exceptions.append(error)
        original(kind, error, tb)
        modal = QApplication.activeModalWidget()
        if isinstance(modal, QDialog):
            modal.reject()

    sys.excepthook = exception_hook
    profile = {k: v for k, v in os.environ.items() if not k.startswith("SUPERDIVE_")}
    profile.update(SUPERDIVE_PLANNER="mock", SUPERDIVE_VOICE_INPUT="1", SUPERDIVE_VOICE_OUTPUT="0")
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, profile, clear=True), \
            patch("superdive.gui.ScreenSampler", TestSampler):
        client = SuperdiveApp(app_dir=Path(tmp))
        try:
            exercise(client)
        finally:
            client.shutdown()
            app.processEvents()
            sys.excepthook = original
    assert not exceptions, exceptions
    print("GUI smoke test passed")


if __name__ == "__main__":
    main()
