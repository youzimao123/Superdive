from __future__ import annotations

import threading
import time
import unittest
import io

from PIL import Image

from superdive.actions import ActionError
from superdive.capture import Frame
from superdive.loop import _screens_meaningfully_changed, _screens_visually_same, run_task


def make_frame(index: int) -> Frame:
    return Frame(
        index=index, captured_at=0.0, width=1280, height=800,
        screen_width=2560, screen_height=1600, cursor=(100, 100),
        digest=str(index), jpeg=b"\xff\xd8fake",
    )


class FakeSampler:
    def __init__(self):
        self.next_index = 0
        self.last_error = None

    def latest(self, after_seq=None, timeout=5.0, not_before=None):
        if after_seq is None:
            if self.next_index == 0:
                self.next_index = 1
        else:
            self.next_index = max(self.next_index, after_seq) + 1
        return make_frame(self.next_index)


class RecordingSampler(FakeSampler):
    def __init__(self):
        super().__init__()
        self.not_before = []

    def latest(self, after_seq=None, timeout=5.0, not_before=None):
        self.not_before.append(not_before)
        return super().latest(after_seq, timeout, not_before)


class DigestSampler:
    """Return frames whose visual-change result is controlled by their digest."""

    def __init__(self, digests):
        self.digests = list(digests)
        self.position = 0
        self.last_error = None

    def latest(self, after_seq=None, timeout=5.0, not_before=None):
        index = min(self.position, len(self.digests) - 1)
        self.position += 1
        frame = make_frame(index + 1)
        return Frame(
            index=frame.index, captured_at=0.0, width=1280, height=800,
            screen_width=2560, screen_height=1600, cursor=(100, 100),
            digest=self.digests[index], jpeg=b"\xff\xd8fake",
        )


class ScriptedPlanner:
    name = "scripted"

    def __init__(self, steps):
        self.steps = list(steps)
        self.index = 0
        self.calls = 0
        self.saw_dry_run = []

    def plan(self, task, frame, history, *, dry_run=False):
        self.calls += 1
        self.saw_dry_run.append(dry_run)
        step = self.steps[min(self.index, len(self.steps) - 1)]
        self.index += 1
        return dict(step)


class RecordingPlanner(ScriptedPlanner):
    def __init__(self, steps):
        super().__init__(steps)
        self.histories = []

    def plan(self, task, frame, history, *, dry_run=False):
        self.histories.append([dict(item) for item in history])
        return super().plan(task, frame, history, dry_run=dry_run)


class FakeExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, action, frame, stop_event=None):
        self.calls.append(action["action"])
        return "did " + action["action"]


class RealMouseFallbackExecutor(FakeExecutor):
    """Unknown app: virtual first; after an explicit retry, remember the window."""

    def __init__(self):
        super().__init__()
        self.real_retry_calls = 0
        self.learned = False

    def execute(self, action, frame, stop_event=None):
        if self.learned:
            self.calls.append("real")
            return "clicked screen via real mouse [UnknownApp.exe/CustomControl]"
        self.calls.append("virtual")
        return "clicked screen via virtual mouse [UnknownApp.exe/CustomControl]"

    def execute_real_mouse(self, action, frame, stop_event=None):
        self.real_retry_calls += 1
        self.learned = True
        self.calls.append("fallback-real")
        return "clicked screen via real mouse fallback [UnknownApp.exe/CustomControl]"


class ElevatedTargetExecutor(FakeExecutor):
    """Fails every click the way an elevated window does, after a wait can pass."""

    def execute(self, action, frame, stop_event=None):
        self.calls.append(action["action"])
        if action["action"] == "wait":
            return "waited"
        raise ActionError(
            "无法操作“Watt Toolkit”：它正在以管理员权限运行（WinError 5）",
            kind="target_elevated",
            hint="请以管理员身份启动 Superdive 后重试，或关闭这个程序的加速/提权进程；不要反复重试。",
            target={"root_hwnd": 123, "title": "Watt Toolkit", "process": "Steam++.exe", "elevated": True},
            winerror=5,
        )


class OnceSuccessfulExecutor(FakeExecutor):
    """Fail the first and fourth click; the click between them makes progress."""

    def __init__(self):
        super().__init__()
        self.click_count = 0

    def execute(self, action, frame, stop_event=None):
        self.calls.append(action["action"])
        if action["action"] == "click":
            self.click_count += 1
            if self.click_count in (1, 4):
                raise ActionError("窗口拒绝了点击", kind="window_rejected", hint="请换个控件。",
                                  target={"root_hwnd": 7}, winerror=5)
        return "did " + action["action"]


class LoopTests(unittest.TestCase):
    def test_preview_does_not_execute(self):
        planner = ScriptedPlanner([{"action": "click", "x": 5, "y": 6, "thought": "preview"}])
        events = []
        result = run_task("task", planner, FakeSampler(), dry_run=True, on_step=events.append)
        self.assertEqual(result.status, "preview")
        self.assertEqual(result.steps, 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action"]["action"], "click")
        self.assertIn("DRY-RUN", events[0]["result"])
        self.assertEqual(planner.saw_dry_run, [True])

    def test_initial_history_reaches_planner_without_counting_as_new_steps(self):
        seed = [
            {"action": {"action": "click", "x": 1, "y": 2}, "result": "clicked"},
            {"action": {"action": "type", "text": "初稿"}, "result": "typed 2 characters"},
        ]
        planner = RecordingPlanner([{"action": "done", "summary": "补好了"}])
        result = run_task("再补一段风险说明", planner, DigestSampler(["a"]),
                          executor=FakeExecutor(), dry_run=False, max_steps=1,
                          initial_history=seed)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps, 1)
        self.assertEqual(result.history[:2], seed)
        self.assertEqual(planner.histories[0][:2], seed)

    def test_live_loop_executes_and_finishes(self):
        planner = ScriptedPlanner([
            {"action": "click", "x": 5, "y": 6},
            {"action": "wait", "seconds": 0.01},
            {"action": "done", "summary": "all done"},
        ])
        executor = FakeExecutor()
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False, max_steps=5)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps, 3)
        self.assertEqual(result.message, "all done")
        self.assertEqual(executor.calls, ["click", "wait"])
        self.assertEqual(planner.calls, 3)

    def test_blocked_shortcut_is_not_sent_to_executor(self):
        planner = ScriptedPlanner([
            {"action": "key", "keys": ["win", "r"]},
            {"action": "done", "summary": "blocked"},
        ])
        executor = FakeExecutor()
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False, max_steps=4)
        self.assertEqual(result.status, "done")
        self.assertEqual(executor.calls, [])
        self.assertTrue(result.history[0]["result"].startswith("BLOCKED"))

    def test_invalid_action_is_rejected_and_loop_can_recover(self):
        planner = ScriptedPlanner([
            {"action": "teleport"},
            {"action": "done", "summary": "recovered"},
        ])
        executor = FakeExecutor()
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False, max_steps=3)
        self.assertEqual(result.status, "done")
        self.assertEqual(executor.calls, [])
        self.assertTrue(result.history[0]["result"].startswith("REJECTED"))

    def test_preview_rejects_invalid_action(self):
        planner = ScriptedPlanner([{"action": "nope"}])
        events = []
        result = run_task("task", planner, FakeSampler(), dry_run=True, on_step=events.append)
        self.assertEqual(result.status, "preview")
        self.assertIn("REJECTED", events[0]["result"])

    def test_stop_event_before_start(self):
        planner = ScriptedPlanner([{"action": "click", "x": 1, "y": 1}])
        stop = threading.Event()
        stop.set()
        result = run_task("task", planner, FakeSampler(), executor=FakeExecutor(), dry_run=False, stop_event=stop)
        self.assertEqual(result.status, "stopped")
        self.assertEqual(planner.calls, 0)

    def test_max_steps(self):
        planner = ScriptedPlanner([{"action": "click", "x": 1, "y": 1}])
        executor = FakeExecutor()
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False, max_steps=3)
        self.assertEqual(result.status, "max_steps")
        self.assertEqual(result.steps, 3)
        self.assertEqual(len(executor.calls), 3)

    def test_action_settle_is_applied_after_execution(self):
        sampler = RecordingSampler()
        planner = ScriptedPlanner([
            {"action": "click", "x": 1, "y": 1},
            {"action": "done", "summary": "ok"},
        ])
        started = time.time()
        result = run_task(
            "task", planner, sampler, executor=FakeExecutor(), dry_run=False,
            max_steps=3, settle_seconds=0.05,
        )
        self.assertEqual(result.status, "done")
        self.assertEqual(len(sampler.not_before), 2)
        self.assertIsNone(sampler.not_before[0])
        self.assertIsNotNone(sampler.not_before[1])
        self.assertGreaterEqual(sampler.not_before[1], started + 0.05)

    def test_repeated_identical_action_with_unchanged_screen_stops_the_loop(self):
        action = {"action": "click", "x": 5, "y": 6}
        planner = ScriptedPlanner([action, action, action, {"action": "done", "summary": "never"}])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler(["same", "same", "same"]),
                          executor=executor, dry_run=False, max_steps=6, settle_seconds=0.0)
        self.assertEqual(result.status, "loop")
        self.assertEqual(result.steps, 2)
        self.assertEqual(executor.calls, ["click", "click"])
        self.assertIn("画面没有变化", result.message)
        self.assertIn("screen unchanged", result.history[0]["result"])

    def test_same_action_is_allowed_when_the_screen_changes(self):
        action = {"action": "click", "x": 5, "y": 6}
        planner = ScriptedPlanner([action, action, action])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler(["a", "b", "c", "d"]),
                          executor=executor, dry_run=False, max_steps=3, settle_seconds=0.0)
        self.assertEqual(result.status, "max_steps")
        self.assertEqual(result.steps, 3)
        self.assertEqual(executor.calls, ["click", "click", "click"])

    def test_alternating_click_cycle_stops_after_three_round_trips(self):
        first = {"action": "click", "x": 5, "y": 6}
        second = {"action": "click", "x": 50, "y": 60}
        planner = ScriptedPlanner([first, second] * 3 + [{"action": "done", "summary": "never"}])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler([f"d{i}" for i in range(20)]),
                          executor=executor, dry_run=False, max_steps=12, settle_seconds=0.0)
        self.assertEqual(result.status, "loop")
        self.assertEqual(result.steps, 6)
        self.assertEqual(executor.calls, ["click"] * 6)
        self.assertIn("来回重复", result.message)
        self.assertIn("点击 ⇄ 点击", result.message)

    def test_scroll_ping_pong_is_detected_even_when_amounts_vary(self):
        planner = ScriptedPlanner([
            {"action": "scroll", "amount": 5}, {"action": "scroll", "amount": -3},
            {"action": "scroll", "amount": 7}, {"action": "scroll", "amount": -4},
            {"action": "scroll", "amount": 6}, {"action": "scroll", "amount": -2},
            {"action": "done", "summary": "never"},
        ])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler([f"d{i}" for i in range(20)]),
                          executor=executor, dry_run=False, max_steps=12, settle_seconds=0.0)
        self.assertEqual(result.status, "loop")
        self.assertEqual(executor.calls, ["scroll"] * 6)
        self.assertIn("向上滚动", result.message)
        self.assertIn("向下滚动", result.message)

    def test_productive_action_breaks_the_navigation_cycle(self):
        first = {"action": "click", "x": 5, "y": 6}
        second = {"action": "click", "x": 50, "y": 60}
        typing = {"action": "type", "text": "new content"}
        planner = ScriptedPlanner([first, second, first, second, typing, first, second,
                                   {"action": "done", "summary": "finished"}])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler([f"d{i}" for i in range(30)]),
                          executor=executor, dry_run=False, max_steps=12, settle_seconds=0.0)
        self.assertEqual(result.status, "done")
        self.assertEqual(executor.calls, ["click", "click", "click", "click", "type", "click", "click"])

    def test_repeated_click_stops_when_only_a_tiny_blink_changes(self):
        def frame(image, digest):
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=80)
            return Frame(index=1, captured_at=0.0, width=320, height=200,
                         screen_width=320, screen_height=200, cursor=(0, 0),
                         digest=digest, jpeg=buffer.getvalue())

        action = {"action": "click", "x": 160, "y": 100}
        base = Image.new("RGB", (320, 200), (28, 70, 120))
        blink = base.copy()
        blink.paste((235, 235, 235), (4, 4, 16, 12))
        real = base.copy()
        real.paste((240, 240, 240), (110, 70, 210, 130))
        first, tiny, big = frame(base, "first"), frame(blink, "blink"), frame(real, "real")
        self.assertFalse(_screens_visually_same(first, tiny))
        self.assertFalse(_screens_meaningfully_changed(first, tiny, action))
        self.assertTrue(_screens_meaningfully_changed(first, big, action))

        class ListSampler:
            def __init__(self, frames):
                self.frames = list(frames)
                self.position = 0
                self.last_error = None

            def latest(self, after_seq=None, timeout=5.0, not_before=None):
                index = min(self.position, len(self.frames) - 1)
                self.position += 1
                return self.frames[index]

        planner = ScriptedPlanner([action, action, action, {"action": "done", "summary": "never"}])
        executor = FakeExecutor()
        result = run_task("task", planner, ListSampler([first, tiny, tiny, tiny]),
                          executor=executor, dry_run=False, max_steps=5, settle_seconds=0.0)
        self.assertEqual(result.status, "loop")
        self.assertEqual(result.steps, 2)
        self.assertEqual(executor.calls, ["click", "click"])
        self.assertIn("可能点偏了", result.message)

    def test_two_unchanged_virtual_clicks_retry_once_with_real_mouse(self):
        action = {"action": "click", "x": 5, "y": 6}
        planner = ScriptedPlanner([action, action, {"action": "done", "summary": "clicked after retry"}])
        executor = RealMouseFallbackExecutor()
        events = []
        result = run_task("task", planner, DigestSampler(["a", "a", "a", "b", "b"]),
                          executor=executor, dry_run=False, max_steps=5, settle_seconds=0.0,
                          on_step=events.append)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps, 3)
        self.assertEqual(executor.calls, ["virtual", "virtual", "fallback-real"])
        self.assertEqual(executor.real_retry_calls, 1)
        self.assertEqual(planner.calls, 3)
        retries = [item for item in result.history if item.get("retry")]
        self.assertEqual(len(retries), 1)
        self.assertIn("observation after real-mouse retry: screen changed", retries[0]["result"])
        self.assertTrue(any(event.get("retry") and event.get("step") == 2 for event in events))

    def test_real_mouse_retry_that_also_does_nothing_stops_without_more_attempts(self):
        action = {"action": "click", "x": 5, "y": 6}
        planner = ScriptedPlanner([action, action, action, action])
        executor = RealMouseFallbackExecutor()
        result = run_task("task", planner, DigestSampler(["a", "a", "a", "a"]),
                          executor=executor, dry_run=False, max_steps=5, settle_seconds=0.0)
        self.assertEqual(result.status, "loop")
        self.assertEqual(result.steps, 2)
        self.assertEqual(executor.calls, ["virtual", "virtual", "fallback-real"])
        self.assertEqual(executor.real_retry_calls, 1)
        self.assertEqual(planner.calls, 2)
        self.assertIn("真实鼠标重试一次仍没有变化", result.message)

    def test_successful_retry_remembers_window_and_never_retries_again(self):
        action = {"action": "click", "x": 5, "y": 6}
        planner = ScriptedPlanner([action, action, action, action, {"action": "done", "summary": "never"}])
        executor = RealMouseFallbackExecutor()
        result = run_task("task", planner, DigestSampler(["a", "a", "a", "b", "b", "b", "b"]),
                          executor=executor, dry_run=False, max_steps=6, settle_seconds=0.0)
        self.assertEqual(result.status, "loop")
        self.assertEqual(result.steps, 4)
        self.assertEqual(executor.calls, ["virtual", "virtual", "fallback-real", "real", "real"])
        self.assertEqual(executor.real_retry_calls, 1)
        self.assertEqual(planner.calls, 4)
        self.assertIn("虚拟鼠标和真实鼠标都已试过", result.message)

    def test_real_mouse_is_not_used_when_virtual_click_changes_screen(self):
        action = {"action": "click", "x": 5, "y": 6}
        planner = ScriptedPlanner([action, {"action": "done", "summary": "done"}])
        executor = RealMouseFallbackExecutor()
        result = run_task("task", planner, DigestSampler(["a", "b", "b"]),
                          executor=executor, dry_run=False, max_steps=3, settle_seconds=0.0)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps, 2)
        self.assertEqual(executor.calls, ["virtual"])
        self.assertEqual(executor.real_retry_calls, 0)

    def test_done_is_rejected_once_when_last_action_left_screen_unchanged(self):
        planner = ScriptedPlanner([
            {"action": "click", "x": 1, "y": 2},
            {"action": "done", "summary": "premature"},
            {"action": "wait", "seconds": 0.01},
            {"action": "done", "summary": "verified done"},
        ])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler(["a", "a", "a", "b"]),
                          executor=executor, dry_run=False, max_steps=6, settle_seconds=0.0)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.message, "verified done")
        self.assertEqual(executor.calls, ["click", "wait"])
        self.assertTrue(result.history[1]["result"].startswith("NEEDS_VERIFICATION"))
        self.assertEqual(result.steps, 4)

    def test_done_is_not_accepted_twice_after_first_rejection(self):
        planner = ScriptedPlanner([
            {"action": "click", "x": 1, "y": 2},
            {"action": "done", "summary": "first"},
            {"action": "done", "summary": "second"},
        ])
        executor = FakeExecutor()
        result = run_task("task", planner, DigestSampler(["a", "a", "a"]),
                          executor=executor, dry_run=False, max_steps=6, settle_seconds=0.0)
        self.assertEqual(result.status, "unverified")
        self.assertIn("无法确认", result.message)
        self.assertEqual(executor.calls, ["click"])

    def test_real_jpeg_screen_comparison_ignores_reencode_noise_but_sees_ui_change(self):
        def frame(jpeg, digest):
            return Frame(index=1, captured_at=0.0, width=320, height=200,
                         screen_width=320, screen_height=200, cursor=(0, 0), digest=digest, jpeg=jpeg)

        def encode(image, quality=80):
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=quality)
            return buffer.getvalue()

        base = Image.new("RGB", (320, 200), (28, 70, 120))
        changed = base.copy()
        changed.paste((240, 240, 240), (40, 40, 180, 100))
        first = frame(encode(base, 80), "first")
        reencoded = frame(encode(base, 70), "second")
        changed_frame = frame(encode(changed, 80), "third")
        self.assertTrue(_screens_visually_same(first, reencoded))
        self.assertFalse(_screens_visually_same(first, changed_frame))

    def test_stop_event_binds_to_planner_and_converts_plan_error_to_stopped(self):
        class StopAwarePlanner:
            name = "stop-aware"

            def __init__(self):
                self.bound = None
                self.stop_event = None

            def bind_stop_event(self, event):
                self.bound = event

            def plan(self, task, frame, history, *, dry_run=False):
                self.stop_event.set()
                raise RuntimeError("已取消当前模型响应")

        planner = StopAwarePlanner()
        stop = threading.Event()
        planner.stop_event = stop
        result = run_task("task", planner, FakeSampler(), executor=FakeExecutor(),
                          dry_run=False, stop_event=stop, max_steps=3)
        self.assertIs(planner.bound, stop)
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.steps, 0)
        self.assertEqual(result.message, "已急停")

    def test_repeated_same_failure_stops_even_when_successful_waits_separate_attempts(self):
        planner = ScriptedPlanner([
            {"action": "click", "x": 5, "y": 6},
            {"action": "wait", "seconds": 0.01},
            {"action": "click", "x": 7, "y": 8},
            {"action": "wait", "seconds": 0.01},
            {"action": "click", "x": 9, "y": 10},
        ])
        executor = ElevatedTargetExecutor()
        events = []
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False,
                          max_steps=6, settle_seconds=0.0, on_step=events.append)
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.steps, 3)
        self.assertEqual(executor.calls, ["click", "wait", "click"])
        self.assertEqual(planner.calls, 3)
        self.assertIn("连续 2 次同类操作失败", result.message)
        self.assertIn("管理员身份启动", result.message)
        self.assertEqual(events[-1]["error_details"]["kind"], "target_elevated")
        self.assertEqual(events[-1]["error_details"]["winerror"], 5)
        self.assertEqual(events[-1]["error_details"]["target"]["title"], "Watt Toolkit")

    def test_failure_streak_resets_after_a_successful_state_changing_action(self):
        planner = ScriptedPlanner([
            {"action": "click", "x": 1, "y": 1},
            {"action": "click", "x": 2, "y": 2},
            {"action": "wait", "seconds": 0.01},
            {"action": "click", "x": 3, "y": 3},
            {"action": "wait", "seconds": 0.01},
            {"action": "done", "summary": "recovered"},
        ])
        executor = OnceSuccessfulExecutor()
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False,
                          max_steps=6, settle_seconds=0.0)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps, 6)
        self.assertEqual(executor.calls, ["click", "click", "wait", "click", "wait"])

    def test_repeated_invalid_action_also_stops(self):
        planner = ScriptedPlanner([{"action": "teleport"}, {"action": "teleport"}])
        executor = FakeExecutor()
        result = run_task("task", planner, FakeSampler(), executor=executor, dry_run=False, max_steps=4)
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.steps, 2)
        self.assertEqual(executor.calls, [])
        self.assertIn("连续 2 次同类操作失败", result.message)
        self.assertTrue(result.history[-1]["result"].startswith("REJECTED"))


if __name__ == "__main__":
    unittest.main()
