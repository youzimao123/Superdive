"""Desktop UI regression tests. No real screen sampling, key input or API calls."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from superdive.gui import SuperdiveApp
from superdive.ui.dialogs import SettingsDialog
from superdive.ui.main_window import MainWindow
from superdive.ui.style import setup_style


class DesktopUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)
        setup_style(cls.qt)

    def setUp(self):
        self.profile = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "SUPERDIVE_PLANNER": "mock", "SUPERDIVE_VOICE_INPUT": "0", "SUPERDIVE_VOICE_OUTPUT": "0",
            "SUPERDIVE_BASE_URL": "https://example.com/v1", "SUPERDIVE_MODEL": "vision",
            "SUPERDIVE_API_KEY": "fake", "SUPERDIVE_REALTIME_API_KEY": "fake-rt",
            "SUPERDIVE_REALTIME_MODEL": "test-realtime", "SUPERDIVE_REALTIME_WORKSPACE": "",
        }))
        self.client = SuperdiveApp(app_dir=self.profile, desktop=False)
        self.addCleanup(self.client.shutdown)
        self.window = self.client.window
        self.bar = self.client.topbar

    def test_shared_draft_preserves_line_breaks_and_never_auto_runs(self):
        self.window.editor.setPlainText("第一行\n第二行")
        self.assertEqual(self.bar.entry.text(), "第一行 第二行")
        self.assertEqual(self.window.editor.toPlainText(), "第一行\n第二行")
        self.bar.entry.selectAll()
        self.bar.entry.insert("新的任务")
        self.assertEqual(self.window.editor.toPlainText(), "新的任务")
        self.window.activity.examples[0].click()
        self.assertEqual(self.window.editor.toPlainText(), self.window.activity.examples[0].text())
        self.assertFalse(self.client.session_active)
        self.assertFalse((self.profile / "runs").exists())

    def test_preview_and_execute_in_both_windows(self):
        self.window.mode_buttons[1].click()
        self.assertTrue(self.window.preview)
        self.assertIn("预览", self.bar.mode.text())
        self.bar.mode.click()
        self.assertFalse(self.window.preview)
        self.assertEqual(self.window.run_button.text(), "开始执行")
        self.window.editor.setPlainText("中文")
        with patch.object(self.client, "_ensure_consent", return_value=False), \
                patch.object(self.client, "_begin") as begin:
            self.assertFalse(self.client.start_task())
            begin.assert_not_called()
            self.assertFalse(self.client.session_active)

    def test_dictation_is_a_draft_and_voice_preferences_persist(self):
        self.window.voice_input.click()
        self.assertFalse(self.bar.mic.isHidden())
        self.client._voice_state("recognizing")
        self.assertFalse(self.window.run_button.isEnabled())
        self.client._transcribed("明天的计划", "")
        self.assertTrue(self.window.run_button.isEnabled())
        self.assertEqual(self.bar.entry.text(), "明天的计划")
        self.assertFalse(self.client.session_active)
        self.assertIn("SUPERDIVE_VOICE_INPUT=1", self.client.env_path.read_text("utf-8"))

    def test_settings_are_validated_before_saving_only_active_provider(self):
        cfg = SettingsDialog(self.window, "openai", self.client.env_path)
        self.assertEqual(cfg.fields["API_KEY"].echoMode(), QLineEdit.EchoMode.Password)
        for bad_url in ("https://console.example.com", "https://example.com/v1/chat/completions", "oops"):
            cfg.fields["BASE_URL"].setText(bad_url)
            cfg.accept()
            self.assertTrue(cfg.error.text())
            self.assertFalse(self.client.env_path.exists())
        cfg.select("qwen_realtime")
        cfg.region.setCurrentIndex(1)
        cfg.accept()
        self.assertEqual(cfg.result(), QDialog.DialogCode.Accepted)
        data = self.client.env_path.read_text("utf-8")
        self.assertIn("SUPERDIVE_REALTIME_REGION=ap-southeast-1", data)
        self.assertNotIn("SUPERDIVE_BASE_URL", data)

    def test_log_escapes_markup_and_does_not_print_typed_text(self):
        activity = self.window.activity
        activity.begin("检查 <b> 标记", "mock", False)
        activity.update_step({"step": 1, "action": {"action": "type", "text": "private"}}, False)
        text = activity.feed.toPlainText()
        self.assertIn("<b>", text)
        self.assertIn("输入 7 个字符", text)
        self.assertNotIn("private", text)

    def test_layout_keeps_action_in_view(self):
        for width, height in [(911, 470), (1092, 579), (1280, 695), (1707, 1019)]:
            with self.subTest(available=(width, height)):
                w = MainWindow(voice_input=True, available=QRect(0, 0, width, height))
                w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                w.set_model("very-long-model-name-" * 8)
                w.show_keys("Ctrl+Shift+Space")
                w.show()
                self.qt.processEvents()
                self.assertFalse(w.art.isNull())
                self.assertFalse(w.mic.geometry().intersects(w.run_button.geometry()))
                self.assertTrue(w.card.rect().contains(w.run_button.geometry()))
                self.assertTrue(w.card.rect().contains(w.model_button.geometry()))
                self.assertTrue(w.rect().contains(w.activity.geometry()))
                w.hide()
                w.deleteLater()
