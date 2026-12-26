"""Offline takeover tests. No desktop, microphone, network or real input."""

import io
import hashlib
import os
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from superdive.actions import InputInterrupted, WindowsExecutor
from superdive.capture import Frame, InputFocus, ScreenSampler
from superdive.loop import _target_changed, _target_issue, run_task
from superdive.thread import TaskThread
from tests.test_loop import FakeExecutor, FakeSampler, ScriptedPlanner, make_frame


def jpeg_frame(image: Image.Image, index: int, focus: InputFocus) -> Frame:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=95)
    jpeg = buffer.getvalue()
    return Frame(
        index, 0.0, image.width, image.height, image.width, image.height,
        (0, 0), hashlib.blake2b(jpeg, digest_size=8).hexdigest(), jpeg, focus=focus,
    )


class QueueSampler:
    """Screens returned to the model and the fresh checks made before acting."""

    def __init__(self, screens, checks):
        self.screens = screens
        self.checks = checks
        self.position = -1
        self.last_error = None

    def latest(self, after_seq=None, timeout=5.0, not_before=None):
        self.position += 1
        return self.screens[min(self.position, len(self.screens) - 1)]

    def current_frame(self):
        return self.checks[min(self.position, len(self.checks) - 1)]


class InterruptionTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.executor = WindowsExecutor.__new__(WindowsExecutor)

    def test_interrupt_long_text_reports_only_prefix_to_both_planners(self):
        def send(batch):
            if sent.call_count == 5:
                self.stop.set()

        planner = ScriptedPlanner([{"action": "type", "text": "前五个汉字" + "后" * 95}])
        with patch("superdive.actions._send_inputs", side_effect=send) as sent:
            result = run_task("模拟输入", planner, FakeSampler(), executor=self.executor,
                              stop_event=self.stop, dry_run=False)
        self.assertEqual(sent.call_count, 5)
        self.assertEqual(result.status, "stopped")
        self.assertIn("已输入 5/100", result.message)
        self.assertEqual(result.history[-1]["action"]["text"], "前五个汉字")
        thread = TaskThread("模拟输入")
        thread.add_round("模拟输入", result.message, status="stopped")
        thread.set_steps(result.history)
        for chat in (True, False):
            prompt, history = thread.prepare("换成另一段", include_steps=chat)
            self.assertIn("前五个汉字", prompt)
            self.assertIn("换成另一段", prompt)
            self.assertNotIn("后后", str(history))

    def test_switching_control_or_window_mid_typing_stops_before_next_character(self):
        original = InputFocus(101, 102, 1234567)
        for new in (InputFocus(101, 103, 1234567), InputFocus(301, 302, 7654321)):
            with self.subTest(new=new), patch("superdive.actions.input_focus",
                                               side_effect=[original, original, new]), \
                    patch("superdive.actions._send_inputs") as send:
                with self.assertRaises(InputInterrupted) as error:
                    self.executor.execute({"action": "type", "text": "测试"},
                                          replace(make_frame(1), focus=original), self.stop)
                self.assertEqual(send.call_count, 1)
                self.assertEqual(error.exception.typed, 1)

    def test_drag_releases_at_current_point_on_stop(self):
        def send(msg, x, y, *args):
            if msg == 0x200 and args:
                self.stop.set()

        with patch("superdive.actions._WindowPointer") as ptr:
            ptr.return_value.send.side_effect = send
            with self.assertRaises(InputInterrupted):
                self.executor.execute({"action": "drag", "from_x": 1, "from_y": 2,
                                       "to_x": 71, "to_y": 72}, make_frame(1), self.stop)
            calls = ptr.return_value.send.call_args_list
            self.assertEqual(calls[-1].args, (0x202, *calls[-2].args[1:3]))
            self.assertNotEqual(calls[-1].args[1:], (142, 144))

    def test_combo_releases_only_keys_that_went_down(self):
        with patch("superdive.actions._key_down", side_effect=lambda vk: self.stop.set()) as down, \
                patch("superdive.actions._key_up") as up:
            with self.assertRaises(InputInterrupted):
                self.executor.execute({"action": "key", "keys": ["ctrl", "shift", "a"]},
                                      make_frame(1), self.stop)
            down.assert_called_once_with(0x11)
            up.assert_called_once_with(0x11)

    def test_cancel_launch_never_forces_new_window_to_foreground(self):
        with patch("superdive.actions.find_start_menu_shortcut", return_value=Path("stub.lnk")), \
                patch("superdive.actions._list_candidate_windows", return_value=[]), \
                patch("superdive.actions.os.startfile", side_effect=lambda _: self.stop.set(), create=True), \
                patch("superdive.actions._activate_window") as activate:
            with self.assertRaises(InputInterrupted):
                self.executor.execute({"action": "launch", "app": "WPS"}, make_frame(1), self.stop)
            activate.assert_not_called()

    def test_launch_and_scroll_ignore_stale_focus_before_acting(self):
        frame = replace(make_frame(1), focus=InputFocus(11, 22, 33))
        with patch("superdive.actions.find_start_menu_shortcut", return_value=Path("stub.lnk")), \
                patch("superdive.actions._list_candidate_windows", return_value=[]), \
                patch("superdive.actions.os.startfile", create=True), \
                patch("superdive.actions._wait_for_launched_window",
                      return_value={"hwnd": 1, "title": "Target"}), \
                patch("superdive.actions._activate_window", return_value=True), \
                patch("superdive.actions.input_focus", return_value=InputFocus(99, 88, 77)):
            result = self.executor.execute({"action": "launch", "app": "WPS"}, frame, None)
        self.assertIn("focused window", result)
        with patch("superdive.actions._WindowPointer") as pointer_cls, \
                patch("superdive.actions.input_focus", return_value=InputFocus(99, 88, 77)):
            pointer = pointer_cls.return_value
            pointer.real_mouse = False
            pointer.root = 0
            result = self.executor.execute(
                {"action": "scroll", "x": 10, "y": 20, "amount": -2}, frame, None,
            )
        pointer.send.assert_called_once()
        self.assertIn("scrolled down 2", result)

    def test_blocking_model_cannot_hold_loop_or_apply_late_response(self):
        started, release, returned = threading.Event(), threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            started.set()
            release.wait(3)
            returned.set()
            return {"action": "click", "x": 1, "y": 2}

        executor = FakeExecutor()
        planner = Mock(plan=slow)
        outcomes = []
        worker = threading.Thread(target=lambda: outcomes.append(run_task(
            "改柱状图", planner, FakeSampler(), executor=executor, dry_run=False, stop_event=self.stop)))
        worker.start()
        try:
            self.assertTrue(started.wait(1))
            self.stop.set()
            worker.join(0.6)
            self.assertFalse(worker.is_alive())
            self.assertEqual(outcomes[0].status, "stopped")
        finally:
            release.set()
        self.assertTrue(returned.wait(1))
        self.assertEqual(executor.calls, [])

    def test_cancel_waiting_for_first_screenshot(self):
        sampler = ScreenSampler()
        timer = threading.Timer(0.04, self.stop.set)
        timer.start()
        started = time.monotonic()
        result = run_task("test", ScriptedPlanner([]), sampler, executor=FakeExecutor(),
                          dry_run=False, stop_event=self.stop)
        timer.join()
        self.assertEqual(result.status, "stopped")
        self.assertLess(time.monotonic() - started, 0.6)

    def test_click_is_rechecked_after_confirmation(self):
        executor = FakeExecutor()
        sampler = FakeSampler()
        sampler.current_frame = lambda: replace(make_frame(1), focus=InputFocus(11, 22, 33))
        planner = ScriptedPlanner([{"action": "click", "x": 5, "y": 1, "requires_confirmation": True}])
        confirm = Mock(return_value=True)
        outcome = run_task("test", planner, sampler, executor=executor, confirm_action=confirm, dry_run=False)
        confirm.assert_called_once()
        self.assertEqual(outcome.status, "paused")
        self.assertEqual(executor.calls, [])

    def test_local_change_ignores_clock_but_rejects_popup(self):
        def screen(image, name):
            f = io.BytesIO()
            image.save(f, format="JPEG")
            return Frame(0, 0, 320, 180, 320, 180, (0, 0), name, f.getvalue())

        image = Image.new("RGB", (320, 180), "white")
        original = screen(image, "1")
        image.paste("black", (285, 160, 319, 179))
        click = {"action": "click", "x": 100, "y": 90}
        self.assertFalse(_target_changed(original, screen(image, "2"), click))
        image.paste("black", (65, 65, 155, 115))
        self.assertTrue(_target_changed(original, screen(image, "3"), click))

    def test_confirmation_is_explicit_and_only_good_for_one_action(self):
        key = {"action": "key", "keys": ["delete"]}
        executor = FakeExecutor()
        result = run_task("test", ScriptedPlanner([key]), FakeSampler(), executor=executor, dry_run=False)
        self.assertEqual(result.status, "needs_confirmation")
        self.assertEqual(executor.calls, [])
        decisions = Mock(side_effect=[True, False])
        result = run_task("test", ScriptedPlanner([key, key]), FakeSampler(), executor=executor,
                          dry_run=False, confirm_action=decisions)
        self.assertEqual(result.status, "needs_confirmation")
        self.assertEqual(executor.calls, ["key"])
        self.assertEqual(decisions.call_count, 2)

    def test_request_for_confirmation_is_not_completion(self):
        for cmd in ({"action": "done", "summary": "需要你确认后才能发送，目前还没有发送。"},
                    {"action": "done", "status": "needs_confirmation", "summary": "确认一下"},
                    {"action": "key", "keys": ["enter"], "thought": "发送消息"},
                    {"action": "click", "x": 124, "y": 80, "thought": "Delete this file"}):
            with self.subTest(cmd=cmd):
                executor = FakeExecutor()
                result = run_task("test", ScriptedPlanner([cmd]), FakeSampler(), executor=executor,
                                  dry_run=False)
                self.assertEqual(result.status, "needs_confirmation")
                self.assertEqual(executor.calls, [])

    def test_same_window_visual_change_reobserves_then_executes(self):
        focus = InputFocus(10, 11, 12)
        base = Image.new("RGB", (320, 180), "white")
        changed = base.copy()
        changed.paste("black", (65, 65, 155, 115))
        after = changed.copy()
        after.paste("black", (10, 10, 60, 30))
        a = jpeg_frame(base, 1, focus)
        b = jpeg_frame(changed, 2, focus)
        c = jpeg_frame(after, 3, focus)
        sampler = QueueSampler([a, b, c], [b, b, c])
        executor = FakeExecutor()
        planner = ScriptedPlanner([
            {"action": "click", "x": 100, "y": 90},
            {"action": "click", "x": 100, "y": 90},
            {"action": "done", "summary": "done"},
        ])
        result = run_task("test", planner, sampler, executor=executor, dry_run=False, max_steps=6)
        self.assertEqual(result.status, "done")
        self.assertEqual(executor.calls, ["click"])
        self.assertEqual(planner.calls, 3)
        self.assertTrue(any("NOT EXECUTED" in item["result"] for item in result.history))

    def test_self_focus_handoff_does_not_block_mouse_click(self):
        own = InputFocus(1, 2, os.getpid())
        target = InputFocus(3, 4, os.getpid() + 100000)
        base = Image.new("RGB", (320, 180), "white")
        after_image = base.copy()
        after_image.paste("black", (10, 10, 60, 30))
        a = jpeg_frame(base, 1, own)
        b = jpeg_frame(base, 2, target)
        c = jpeg_frame(after_image, 3, target)
        sampler = QueueSampler([a, c, c], [b, b, c])
        executor = FakeExecutor()
        planner = ScriptedPlanner([
            {"action": "click", "x": 100, "y": 90},
            {"action": "done", "summary": "done"},
        ])
        result = run_task("test", planner, sampler, executor=executor, dry_run=False, max_steps=4)
        self.assertEqual(result.status, "done")
        self.assertEqual(executor.calls, ["click"])

    def test_focused_control_change_is_ignored_for_click_but_rechecked_for_typing(self):
        base = Image.new("RGB", (320, 180), "white")
        before = jpeg_frame(base, 1, InputFocus(10, 11, 12))
        after = jpeg_frame(base, 2, InputFocus(10, 22, 12))
        self.assertIsNone(_target_issue(before, after, {"action": "click", "x": 100, "y": 90}))
        self.assertEqual(
            _target_issue(before, after, {"action": "type", "text": "x"}), "control",
        )
        own = InputFocus(1, 2, os.getpid())
        target = InputFocus(3, 4, os.getpid() + 100000)
        self.assertEqual(
            _target_issue(jpeg_frame(base, 3, own), jpeg_frame(base, 4, target),
                          {"action": "type", "text": "x"}),
            "control",
        )
        same_app_other_panel = InputFocus(77, 88, 12)
        panel = jpeg_frame(base, 5, same_app_other_panel)
        self.assertEqual(
            _target_issue(before, panel, {"action": "key", "keys": ["delete"]}), "control",
        )
        self.assertIsNone(_target_issue(before, panel, {"action": "click", "x": 100, "y": 90}))

    def test_hover_tint_and_caret_are_not_strong_target_changes(self):
        base = Image.new("RGB", (320, 180), "white")
        tinted = base.copy()
        draw = ImageDraw.Draw(tinted)
        draw.rectangle((64, 66, 136, 114), fill=(235, 235, 235))
        draw.rectangle((100, 80, 102, 95), fill=(120, 120, 120))
        before = jpeg_frame(base, 1, InputFocus(10, 11, 12))
        after = jpeg_frame(tinted, 2, InputFocus(10, 11, 12))
        click = {"action": "click", "x": 100, "y": 90}
        self.assertIsNone(_target_issue(before, after, click))
        self.assertFalse(_target_changed(before, after, click))

    def test_repeated_same_window_changes_pause_after_two_reobserves(self):
        focus = InputFocus(10, 11, 12)
        base = Image.new("RGB", (320, 180), "white")
        changed = base.copy()
        changed.paste("black", (65, 65, 155, 115))
        a = jpeg_frame(base, 1, focus)
        b = jpeg_frame(changed, 2, focus)
        sampler = QueueSampler([a, b, a, b, a], [b, a, b, a, b])
        executor = FakeExecutor()
        planner = ScriptedPlanner([{"action": "click", "x": 100, "y": 90}] * 6)
        result = run_task("test", planner, sampler, executor=executor, dry_run=False, max_steps=8)
        self.assertEqual(result.status, "paused")
        self.assertEqual(executor.calls, [])
        self.assertEqual(planner.calls, 3)
