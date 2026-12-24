from __future__ import annotations

import threading
import time
import unittest
import io

from PIL import Image

from superdive.capture import Frame
from superdive.loop import _screens_visually_same, run_task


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


class FakeExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, action, frame, stop_event=None):
        self.calls.append(action["action"])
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
        self.assertEqual(result.status, "done")
        self.assertEqual(result.message, "second")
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


if __name__ == "__main__":
    unittest.main()
