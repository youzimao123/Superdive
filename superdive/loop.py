"""The observe → plan → act loop (plus a safe one-step preview mode)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .actions import ActionError, normalize_action
from .capture import Frame
from .safety import blocked_reason


@dataclass
class LoopResult:
    status: str
    steps: int
    message: str
    history: list[dict[str, Any]] = field(default_factory=list)
    elapsed: float = 0.0


def _notify(callback: Callable[[dict[str, Any]], None] | None, **event: Any) -> None:
    if callback is not None:
        callback(event)


def run_task(
    task: str,
    planner: Any,
    sampler: Any,
    *,
    executor: Any | None = None,
    dry_run: bool = True,
    max_steps: int = 12,
    max_seconds: float = 120.0,
    settle_seconds: float = 0.45,
    stop_event: threading.Event | None = None,
    on_step: Callable[[dict[str, Any]], None] | None = None,
) -> LoopResult:
    """Run one task.

    dry_run=True is a one-step preview: the planner is asked for the next action,
    but the action is never executed. dry_run=False requires an executor.
    """

    started = time.monotonic()
    stop_event = stop_event or threading.Event()
    history: list[dict[str, Any]] = []
    next_frame_not_before: float | None = None

    def elapsed() -> float:
        return time.monotonic() - started

    def timing_fields(model_seconds: float, step_started: float) -> dict[str, Any]:
        return {
            "model_seconds": round(model_seconds, 3),
            "step_seconds": round(time.monotonic() - step_started, 3),
            "planner_timing": getattr(planner, "last_timing", None),
        }

    frame: Frame | None = sampler.latest(timeout=6.0)
    if frame is None:
        detail = getattr(sampler, "last_error", None) or "未采集到画面"
        return LoopResult("error", 0, "截屏失败：%s" % detail, history, elapsed())

    if dry_run:
        plan_started = time.monotonic()
        try:
            raw = planner.plan(task, frame, [], dry_run=True)
        except Exception as exc:
            model_seconds = time.monotonic() - plan_started
            _notify(on_step, step=1, frame=frame, action_raw=None, action=None, result="", error=str(exc),
                    **timing_fields(model_seconds, plan_started))
            return LoopResult("error", 1, "模型调用失败：%s" % exc, history, elapsed())
        model_seconds = time.monotonic() - plan_started
        action = None
        error = None
        try:
            action = normalize_action(raw)
        except ActionError as exc:
            error = str(exc)
        if error is not None:
            result = "REJECTED: " + error
            message = "模型给出的下一步不合适：" + error + "（预览，未执行）"
        elif action["action"] == "done":
            result = "done: " + action.get("summary", "")
            message = action.get("summary", "done")
        else:
            result = "DRY-RUN: not executed (preview only)"
            message = "这是模型建议的下一步；加 --live 才会真正执行。"
        _notify(
            on_step,
            step=1,
            frame=frame,
            action_raw=raw,
            action=action,
            result=result,
            error=error,
            **timing_fields(model_seconds, plan_started),
        )
        history.append({"action": action if action is not None else raw, "result": result})
        return LoopResult("preview", 1, message, history, elapsed())

    if executor is None:
        raise ValueError("executor is required when dry_run=False")

    for step in range(1, max_steps + 1):
        if stop_event.is_set():
            return LoopResult("stopped", step - 1, "已急停", history, elapsed())
        if step > 1:
            next_frame = sampler.latest(after_seq=frame.index, timeout=6.0,
                                        not_before=next_frame_not_before)
            next_frame_not_before = None
            if next_frame is None:
                if stop_event.is_set():
                    return LoopResult("stopped", step - 1, "已急停", history, elapsed())
                return LoopResult("error", step - 1, "等待新画面超时", history, elapsed())
            frame = next_frame
            if stop_event.is_set():
                return LoopResult("stopped", step - 1, "已急停", history, elapsed())
        if elapsed() >= max_seconds:
            return LoopResult("timeout", step - 1, "超过最长运行时间 %.0fs" % max_seconds, history, elapsed())

        step_started = time.monotonic()
        plan_started = step_started
        try:
            raw = planner.plan(task, frame, history, dry_run=False)
        except Exception as exc:
            model_seconds = time.monotonic() - plan_started
            _notify(on_step, step=step, frame=frame, action_raw=None, action=None, result="", error=str(exc),
                    **timing_fields(model_seconds, step_started))
            return LoopResult("error", step, "模型调用失败：%s" % exc, history, elapsed())
        model_seconds = time.monotonic() - plan_started
        if stop_event.is_set():
            return LoopResult("stopped", step - 1, "已急停", history, elapsed())

        try:
            action = normalize_action(raw)
        except ActionError as exc:
            result = "REJECTED: " + str(exc)
            _notify(on_step, step=step, frame=frame, action_raw=raw, action=None, result=result, error=str(exc),
                    **timing_fields(model_seconds, step_started))
            history.append({"action": raw, "result": result})
            continue

        if action["action"] == "done":
            summary = action.get("summary", "done")
            result = "done: " + summary
            _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result, error=None,
                    **timing_fields(model_seconds, step_started))
            history.append({"action": action, "result": result})
            return LoopResult("done", step, summary, history, elapsed())

        reason = blocked_reason(action)
        if reason is not None:
            result = "BLOCKED: " + reason
            _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result, error=reason,
                    **timing_fields(model_seconds, step_started))
            history.append({"action": action, "result": result})
            continue

        try:
            result = executor.execute(action, frame, stop_event)
        except Exception as exc:
            result = "ERROR: %s: %s" % (type(exc).__name__, exc)
            _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result, error=str(exc),
                    **timing_fields(model_seconds, step_started))
            history.append({"action": action, "result": result})
            continue

        _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result, error=None,
                **timing_fields(model_seconds, step_started))
        history.append({"action": action, "result": result})
        if stop_event.is_set():
            return LoopResult("stopped", step, "已急停", history, elapsed())
        if elapsed() >= max_seconds:
            return LoopResult("timeout", step, "超过最长运行时间 %.0fs" % max_seconds, history, elapsed())
        # Give fast models a settled screenshot: a frame captured right after an action
        # can still show a closing/opening menu, which makes the model toggle it back.
        settle = max(0.0, float(settle_seconds))
        if action["action"] == "wait":
            settle = min(settle, 0.05)
        elif action["action"] == "move":
            settle = 0.0
        if settle > 0:
            next_frame_not_before = time.time() + settle

    return LoopResult("max_steps", max_steps, "达到最大步数 %d" % max_steps, history, elapsed())
