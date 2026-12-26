"""Desktop UI regression tests. No real screen sampling, key input or API calls."""

import io
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit
from PIL import Image

from superdive.capture import Frame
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

    def _offline_run(self):
        from superdive.safety import StopSignal
        from tests.test_loop import FakeExecutor, FakeSampler

        sampler = FakeSampler()
        sampler.start = sampler.stop = lambda: None
        self.enterContext(patch("superdive.gui.ScreenSampler", return_value=sampler))
        self.enterContext(patch("superdive.gui.KillSwitch", side_effect=lambda: Mock(stop_event=StopSignal())))
        self.enterContext(patch.object(self.client.overlay, "show_for_session"))
        executor = FakeExecutor()
        self.enterContext(patch("superdive.gui.WindowsExecutor", return_value=executor))
        self.client.control_consent = True
        self.client.planner_mode = "openai"
        self.client._launch_timer.setInterval(5)
        self.window.editor.setPlainText("把图改成柱状图")
        return executor

    def _wait_for(self, predicate):
        end = time.monotonic() + 1.5
        while not predicate() and time.monotonic() < end:
            self.qt.processEvents()
            time.sleep(0.003)
        self.qt.processEvents()
        self.assertTrue(predicate())

    def test_pause_before_capture_edit_keyboard_and_resume_with_latest_instruction(self):
        from tests.test_loop import RecordingPlanner

        self._offline_run()
        planner = RecordingPlanner([{"action": "done", "summary": "已切换到折线图"}])
        with patch.object(self.client, "_make_planner", return_value=planner):
            self.assertTrue(self.client.start_task())
            self.assertFalse(self.bar.revise_button.isHidden())
            first_id = self.client._session_thread.thread_id
            self.client.summoned.emit()
            self._wait_for(lambda: not self.client.session_active)
            self.assertEqual(self.client.last_result.status, "paused")
            self.assertEqual(self.bar.pages.currentWidget(), self.bar.idle)
            self.assertFalse(self.bar.entry.isHidden())
            self.assertTrue(self.bar.resuming)
            self.assertFalse(self.window.editor.isReadOnly())
            self.assertEqual(planner.calls, 0)
            self.bar.entry.insert("换折线图，图例放右边")
            QTest.keyClick(self.bar.entry, Qt.Key.Key_Return)
            self.assertTrue(self.client.session_active)
            self.assertEqual(self.client._session_thread.thread_id, first_id)
            self.assertIn("柱状图", self.client._last_task)
            self.assertIn("【用户最新指令】\n换折线图，图例放右边", self.client._last_task)
            self.assertIn("【中断处】", self.client._last_task)
            self._wait_for(lambda: not self.client.session_active)
            self.assertEqual(planner.calls, 1)
            self.assertEqual(self.client.last_result.status, "done")

    def test_slow_old_plan_and_signals_do_not_overwrite_corrected_run(self):
        from superdive.loop import LoopResult
        from tests.test_loop import ScriptedPlanner

        executor = self._offline_run()
        entered, release, returned = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow(*args, **kwargs):
            entered.set()
            release.wait(3)
            returned.set()
            return {"action": "click", "x": 11, "y": 12}

        new = ScriptedPlanner([{"action": "done", "summary": "已改成折线图"}])
        with patch.object(self.client, "_make_planner", side_effect=[Mock(plan=slow), new]):
            self.client.start_task()
            self._wait_for(entered.is_set)
            old = self.client._generation
            self.bar.revise_button.click()
            self._wait_for(lambda: not self.client.session_active)
            recorded = json.loads(self.client.current_log.with_name("result.json").read_text("utf-8"))
            self.assertEqual(recorded["status"], "paused")
            self.assertIsInstance(recorded["stop_ack_ms"], int)
            self.bar.entry.insert("换折线图")
            self.bar.resume_go.click()
            self.client.step_ready.emit(old, {"bad": "stale"})
            self.client.finished.emit(old, LoopResult("done", 5, "旧结果"))
            release.set()
            self._wait_for(lambda: returned.is_set() and not self.client.session_active)
            self.assertEqual(self.bar.summary.text(), "已改成折线图")
            self.assertEqual(executor.calls, [])
            self.assertEqual(len(self.client._task_thread.rounds), 2)

    def test_editing_replaces_continuous_voice_with_one_shot_draft(self):
        self._offline_run()
        self.window.voice_input.setChecked(True)
        self.window.voice_continuous.setChecked(True)
        with patch.object(self.client, "_make_planner", return_value=object()), \
                patch("superdive.gui.MicrophoneRecorder") as recorder, \
                patch("superdive.gui.ContinuousListener") as listener:
            self.client.start_task()
            self.bar.revise_button.click()
            self.bar.mic.click()
            recorder.return_value.start.assert_called_once()
            listener.assert_not_called()
            self.bar.edit_stop.click()
            recorder.return_value.cancel.assert_called_once()
            self.assertFalse(self.client.session_active)
            self.assertFalse(self.client._resume_timer.isActive())
            self.assertEqual(self.bar.result_title.text(), "已停止")

    def test_old_model_confirmation_summary_is_not_labeled_success(self):
        from tests.test_loop import ScriptedPlanner

        executor = self._offline_run()
        planner = ScriptedPlanner([{"action": "done", "summary": "需要你确认后才能发送，目前还没有发送。"}])
        with patch.object(self.client, "_make_planner", return_value=planner):
            self.client.start_task()
            self._wait_for(lambda: not self.client.session_active)
            self.assertEqual(self.bar.result_title.text(), "等你确认")
            self.assertEqual(executor.calls, [])

    def test_first_stop_preserves_progress_never_auto_resumes(self):
        from tests.test_loop import ScriptedPlanner

        self._offline_run()
        planner = ScriptedPlanner([{"action": "done", "summary": "ok"}])
        with patch.object(self.client, "_make_planner", return_value=planner):
            self.client.start_task()
            self.client._continuous_active = True
            self.bar.stop_button.click()
            self.assertFalse(self.client._continuous_active)
            self.assertFalse(self.client._resume_timer.isActive())
            self.assertEqual(self.client._task_thread.rounds[0]["status"], "stopped")
            self.assertEqual(self.bar.resume_button.text(), "接着做")
            self.assertFalse(self.bar.change_button.isHidden())
            QTest.qWait(40)
            self.assertEqual(planner.calls, 0)
            self.bar.resume_button.click()
            self.assertTrue(self.client.session_active)
            self.assertIn("只做剩下的步骤", self.client._last_task)
            self._wait_for(lambda: not self.client.session_active)
            self.assertEqual(planner.calls, 1)
            self.bar.continue_button.click()
            self.assertIsNone(self.client._task_thread)
            self.assertFalse(self.bar.resuming)

    def test_approval_does_not_execute_until_button_clicked(self):
        from tests.test_loop import ScriptedPlanner

        executor = self._offline_run()
        planner = ScriptedPlanner([{"action": "key", "keys": ["delete"]},
                                   {"action": "done", "summary": "ok"}])
        with patch.object(self.client, "_make_planner", return_value=planner):
            self.client.start_task()
            self._wait_for(lambda: self.client._approval is not None)
            self.assertEqual(self.bar.phase.text(), "等你确认")
            self.assertEqual(executor.calls, [])
            self.bar.approve_button.click()
            self._wait_for(lambda: not self.client.session_active)
            self.assertEqual(executor.calls, ["key"])

    def test_pause_during_review_invalidates_approval_and_escape_stops_editing(self):
        from tests.test_loop import ScriptedPlanner

        executor = self._offline_run()
        planner = ScriptedPlanner([{"action": "key", "keys": ["delete"]}])
        with patch.object(self.client, "_make_planner", return_value=planner):
            self.client.start_task()
            self._wait_for(lambda: self.client._approval is not None)
            self.bar.revise_button.click()
            self.bar.approve_button.click()
            self._wait_for(lambda: not self.client.session_active)
            self.assertEqual(executor.calls, [])
            self.assertIsNone(self.client._approval)
            self.bar.entry.insert("换个要求")
            QTest.keyClick(self.bar.entry, Qt.Key.Key_Escape)
            self.qt.processEvents()
            self.assertEqual(self.bar.result_title.text(), "已停止")
            self.assertFalse(self.window.editor.toPlainText())
            self.assertFalse(self.client.session_active)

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
        self.client._transcribed("明天的计划", "", self.client._voice_generation)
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

    def test_failure_frame_is_saved_with_click_marker(self):
        buffer = io.BytesIO()
        Image.new("RGB", (320, 200), (30, 70, 120)).save(buffer, format="JPEG", quality=80)
        frame = Frame(
            index=1, captured_at=0.0, width=320, height=200,
            screen_width=320, screen_height=200, cursor=(0, 0),
            digest="failure-frame", jpeg=buffer.getvalue(),
        )
        self.client.current_log = self.profile / "runs" / "probe" / "steps.jsonl"
        self.client.current_log.parent.mkdir(parents=True, exist_ok=True)
        shot = self.client._save_failure_frame(
            frame, {"action": "click", "x": 160, "y": 100}, "step-07",
        )
        self.assertIsNotNone(shot)
        self.assertEqual(shot.name, "failure-step-07.png")
        self.assertTrue(shot.is_file())
        with Image.open(shot) as saved:
            self.assertEqual(saved.size, (320, 200))
            raw = saved.convert("RGB").tobytes()
            red_pixels = sum(
                1 for index in range(0, len(raw), 3)
                if raw[index] > 200 and raw[index + 1] < 120 and raw[index + 2] < 120
            )
        self.assertGreater(red_pixels, 20)

    def test_continuous_voice_listens_runs_and_carries_context(self):
        from superdive.loop import LoopResult

        class FakeListener:
            instances = []

            def __init__(self, *args, **kwargs):
                self.started = False
                self.cancelled = False
                self.pending = []
                FakeListener.instances.append(self)

            def start(self):
                self.started = True

            def cancel(self):
                self.cancelled = True

            def poll(self):
                out, self.pending = self.pending, []
                return out

        self.window.voice_input.setChecked(True)
        self.client._save_voice()
        self.window.voice_continuous.setChecked(True)
        self.client._save_voice()
        self.assertIn("SUPERDIVE_VOICE_CONTINUOUS=1", self.client.env_path.read_text("utf-8"))
        self.window.editor.clear()
        with patch("superdive.gui.ContinuousListener", FakeListener), \
                patch("superdive.gui.transcribe_wav", side_effect=["打开记事本", "再输入你好"]), \
                patch.object(self.client, "start_task", return_value=True) as start:
            self.client.toggle_voice("main")
            self.assertEqual(len(FakeListener.instances), 1)
            self.assertTrue(FakeListener.instances[0].started)
            self.assertEqual(self.window.voice_state, "listening")
            self.assertEqual(self.bar.voice_status.text(), "正在聆听…")
            self.assertFalse(self.window.run_button.isEnabled())
            self.assertFalse(self.bar.go.isVisible())

            FakeListener.instances[0].pending.append(b"wav-1")
            self.client._poll_mic()
            self.assertEqual(self.window.voice_state, "recognizing")
            self.assertTrue(FakeListener.instances[0].cancelled)
            deadline = time.monotonic() + 2
            while not start.called and time.monotonic() < deadline:
                self.qt.processEvents()
                time.sleep(0.01)
            self.assertTrue(start.called)
            self.assertEqual(self.window.editor.toPlainText(), "打开记事本")
            self.assertEqual(start.call_args.args[0], "打开记事本")
            self.assertEqual(start.call_args.kwargs["display_task"], "打开记事本")

            self.client.planner_mode = "qwen_realtime"
            self.client._finish(LoopResult("done", 1, "已打开记事本"))
            self.assertEqual(len(self.client._voice_conversation), 1)
            self.client._resume_timer.stop()
            self.client._resume_continuous()
            self.assertEqual(len(FakeListener.instances), 2)
            self.assertEqual(self.window.voice_state, "listening")

            FakeListener.instances[1].pending.append(b"wav-2")
            self.client._poll_mic()
            deadline = time.monotonic() + 2
            while start.call_count < 2 and time.monotonic() < deadline:
                self.qt.processEvents()
                time.sleep(0.01)
            self.assertEqual(start.call_count, 2)
            task_arg = start.call_args.args[0]
            self.assertEqual(task_arg, "再输入你好")
            self.assertEqual(start.call_args.kwargs["display_task"], "再输入你好")
            self.assertEqual(self.window.editor.toPlainText(), "再输入你好")

            self.client._end_continuous()
            self.assertEqual(self.window.voice_state, "idle")
            self.assertFalse(self.client._continuous_active)

    def test_disabling_voice_input_also_disables_continuous_mode(self):
        self.window.voice_input.setChecked(True)
        self.client._save_voice()
        self.window.voice_continuous.setChecked(True)
        self.client._save_voice()
        self.assertTrue(self.window.voice_continuous.isEnabled())
        self.assertIn("SUPERDIVE_VOICE_CONTINUOUS=1", self.client.env_path.read_text("utf-8"))

        self.window.voice_input.setChecked(False)
        self.assertFalse(self.window.voice_continuous.isChecked())
        self.assertFalse(self.window.voice_continuous.isEnabled())
        self.assertIn("SUPERDIVE_VOICE_CONTINUOUS=0", self.client.env_path.read_text("utf-8"))

    def test_continued_task_uses_thread_context_and_seed_history(self):
        from superdive.thread import TaskThread

        thread = TaskThread(goal="写项目方案")
        thread.add_round("先写一版方案", "已完成初稿。")
        thread.set_steps([{"action": {"action": "type", "text": "初稿"}, "result": "typed 2 characters"}])
        self.client._task_thread = thread
        self.client.planner_mode = "openai"
        self.window.editor.setPlainText("再补一段风险说明")
        with patch.object(self.client, "_make_planner", return_value=object()), \
                patch.object(self.client, "_ensure_consent", return_value=True), \
                patch.object(self.client, "_begin") as begin:
            self.assertTrue(self.client.start_task())
            prompt = begin.call_args.args[0]
            self.assertIn("写项目方案", prompt)
            self.assertIn("已完成初稿", prompt)
            self.assertIn("再补一段风险说明", prompt)
            self.assertEqual(begin.call_args.kwargs["display_task"], "再补一段风险说明")
            self.assertEqual(begin.call_args.kwargs["seed_history"], thread.steps)
            self.assertTrue(begin.call_args.kwargs["continuing"])
            self.assertIn("初稿", str(begin.call_args.kwargs["seed_history"]))

            self.client.planner_mode = "qwen_realtime"
            self.assertTrue(self.client.start_task())
            self.assertEqual(begin.call_args.kwargs["seed_history"], [])
            self.assertIn("已完成初稿", begin.call_args.args[0])

    def test_continue_button_keeps_thread_and_new_task_clears_it(self):
        from superdive.thread import TaskThread

        thread = TaskThread(goal="整理文档")
        thread.add_round("整理文档", "已经整理好。")
        self.client._task_thread = thread
        self.bar.show_result("已完成", "已经整理好。", can_continue=True)
        self.assertFalse(self.bar.resume_button.isHidden())
        self.bar.continue_button.click()  # "新任务" clears the active thread
        self.assertIsNone(self.client._task_thread)
        self.bar.show_result("已完成", "已经整理好。", can_continue=True)
        self.client._task_thread = thread
        self.window.editor.setPlainText("旧任务")
        with patch.object(self.bar, "edit") as edit:
            self.client._continue_task()
        self.assertTrue(edit.called)
        self.assertEqual(self.window.editor.toPlainText(), "")
        self.assertIs(self.client._task_thread, thread)
        with patch.object(self.bar, "edit"):
            self.client._new_task()
        self.assertIsNone(self.client._task_thread)

    def test_step_status_shows_thought_before_action(self):
        self.client.session_active = True
        self.client._preview = False
        self.client.current_log = None
        frame = Frame(index=1, captured_at=0.0, width=640, height=400,
                      screen_width=640, screen_height=400, cursor=(10, 20),
                      digest="x", jpeg=b"\xff\xd8fake")
        action = {"action": "key", "keys": ["esc"], "thought": "先关掉这个弹窗"}
        self.client._on_step({
            "step": 2, "frame": frame, "action": action, "action_raw": action,
            "result": "pressed esc", "error": None,
        })
        status = self.bar.status.text()
        self.assertTrue(status.startswith("第 2 步"))
        self.assertIn("想：先关掉这个弹窗", status)
        self.assertIn("按下 ESC", status)
        self.assertIn("先关掉这个弹窗", self.bar.status.toolTip())

    def test_draw_step_keeps_board_and_records_explanation_after_finish(self):
        from superdive.actions import normalize_action
        from superdive.loop import LoopResult
        from superdive.overlay import ObservationOverlay

        self.assertIsInstance(self.client.overlay, ObservationOverlay)
        self.client.overlay.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.addCleanup(self.client.overlay.hide_for_session)
        self.client.session_active = True
        self.client._preview = False
        self.client._session_display_task = "讲一下这个公式"
        from superdive.thread import TaskThread
        self.client._session_thread = TaskThread(goal="讲一下这个公式")
        self.client.current_log = None
        frame = Frame(index=1, captured_at=0.0, width=640, height=400,
                      screen_width=640, screen_height=400, cursor=(10, 20),
                      digest="x", jpeg=b"\xff\xd8fake")
        action = normalize_action({
            "action": "draw", "title": "公式含义",
            "note": "它描述质量与能量的关系。", "box": [340, 60, 260],
            "svg": "<svg viewBox='0 0 640 400'><circle cx='220' cy='190' r='60' "
                   "fill='none' stroke='#FFB020' stroke-width='5'/></svg>",
        })
        self.client._on_step({
            "step": 1, "frame": frame, "action": action, "action_raw": action,
            "result": "added a drawing layer; shown an explanation card", "error": None,
        })
        self.assertTrue(self.client.overlay.has_board())
        self.assertEqual(len(self.client.overlay.board_renderers), 1)
        self.client._finish(LoopResult("done", 1, "已讲解"))
        self.assertTrue(self.client.overlay.has_board())
        self.assertTrue(self.client.overlay.isVisible())
        self.assertEqual(self.client._task_thread.rounds[-1]["assistant"], "它描述质量与能量的关系。")

        self.window.editor.setPlainText("擦掉")
        self.client.session_active = True
        self.client._preview = False
        self.client._session_display_task = "擦掉"
        self.client._session_thread = self.client._task_thread
        self.client._on_step({
            "step": 1, "frame": frame,
            "action": {"action": "draw", "clear": True},
            "action_raw": {"action": "draw", "clear": True},
            "result": "cleared the whiteboard", "error": None,
        })
        self.assertFalse(self.client.overlay.has_board())
        self.client._finish(LoopResult("done", 1, "已擦掉"))
        self.assertEqual(len(self.client._task_thread.rounds), 2)
        self.assertEqual(self.client._task_thread.rounds[-1]["user"], "擦掉")
