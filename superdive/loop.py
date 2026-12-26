"""The observe → plan → act loop (plus a safe one-step preview mode)."""

from __future__ import annotations

import io
import json
import os
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from .actions import ActionError, InputInterrupted, check_input, normalize_action, scale_point
from .capture import Frame
from .safety import blocked_reason, completion_status, confirmation_reason


_LOOP_GUARD_ACTIONS = {"click", "double_click", "type", "key", "launch", "scroll", "drag"}
_NAV_GUARD_ACTIONS = {"click", "double_click", "scroll", "drag"}
_TARGET_ACTIONS = ("click", "double_click", "drag", "scroll", "type", "key")
_MOUSE_TARGET_ACTIONS = {"click", "double_click", "drag", "scroll"}
_TARGET_REOBSERVE_LIMIT = 2


def _action_signature(action: dict[str, Any]) -> str | None:
    """Identity of a state-changing action, ignoring model commentary."""

    name = action.get("action")
    if name not in _LOOP_GUARD_ACTIONS:
        return None
    payload = {k: v for k, v in action.items() if k not in ("thought", "summary")}
    return name + ":" + json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _cycle_signature(action: dict[str, Any]) -> str | None:
    """Scroll direction is enough for cycle detection; amounts often vary."""

    if action.get("action") == "scroll":
        try:
            amount = float(action.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0
        return "scroll:" + ("up" if amount > 0 else "down" if amount < 0 else "flat")
    return _action_signature(action)


def _repeated_navigation_cycle(signatures: list[str]) -> list[str]:
    """Return the repeating block of a 2-4 action navigation ping-pong."""

    for size in (2, 3, 4):
        needed = size * 3
        if len(signatures) < needed:
            continue
        window = signatures[-needed:]
        if (len(set(window[:size])) > 1
                and all(window[index] == window[index % size] for index in range(needed))):
            return window[:size]
    return []


def _cycle_label(signature: str) -> str:
    kind = signature.split(":", 1)[0]
    if kind == "click":
        return "点击"
    if kind == "double_click":
        return "双击"
    if kind == "scroll":
        return "向上滚动" if signature.endswith(":up") else "向下滚动"
    if kind == "drag":
        return "拖动"
    return kind


def _failure_details(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, ActionError):
        return exc.details()
    return {"kind": type(exc).__name__}


def _failure_key(exc: Exception) -> str:
    """Group repeated failures by kind and target, ignoring model commentary."""

    if isinstance(exc, ActionError):
        target = exc.target or {}
        anchor = str(target.get("root_hwnd") or target.get("hwnd") or target.get("pid") or "")
        if exc.kind in (
            "target_elevated", "target_access_denied", "window_rejected", "window_chrome",
            "window_not_found", "focus_failed",
        ):
            return exc.kind + ":" + anchor
        return exc.kind + ":" + str(exc)
    return type(exc).__name__ + ":" + str(exc)


def _screens_visually_same(before: Frame, after: Frame) -> bool:
    """True when two screenshots are effectively the same.

    The JPEG digest changes for tiny things like a clock tick, so when the
    digests differ we compare 64x40 grayscale thumbnails.  A meaningful UI
    change (new message, dialog, page) moves the mean difference or changes
    at least 0.2% of thumbnail pixels by >=16 levels; a clock tick does not.
    Falls back to digest equality for synthetic frames that cannot be decoded.
    """

    if before.digest == after.digest:
        return True
    try:
        from PIL import Image, ImageChops

        with Image.open(io.BytesIO(before.jpeg)) as img:
            left = img.convert("L").resize((64, 40))
        with Image.open(io.BytesIO(after.jpeg)) as img:
            right = img.convert("L").resize((64, 40))
        diff = ImageChops.difference(left, right)
        hist = diff.histogram()
        total = sum(hist)
        if total <= 0:
            return True
        changed = sum(hist[16:])
        mean = sum(i * count for i, count in enumerate(hist)) / float(total)
        return mean < 0.6 and (changed / float(total)) < 0.002
    except Exception:
        return before.digest == after.digest


def _screens_meaningfully_changed(before: Frame, after: Frame,
                                  action: dict[str, Any] | None = None) -> bool:
    """For repeated clicks: did anything more than a tiny focus/caret blink change?

    The regular loop guard is deliberately sensitive, so a hover tint or a
    blinking caret can keep it from firing. This check uses forgiving full-screen
    thresholds and also looks at a box around the clicked point. Real progress
    (a dialog closing, a page changing) still counts; tiny cosmetic changes do not.
    """

    if before.digest == after.digest:
        return False
    try:
        from PIL import Image, ImageChops

        with Image.open(io.BytesIO(before.jpeg)) as img:
            left_full = img.convert("L")
        with Image.open(io.BytesIO(after.jpeg)) as img:
            right_full = img.convert("L")

        def changed(left, right, mean_limit: float, fraction_limit: float) -> bool:
            hist = ImageChops.difference(left, right).histogram()
            total = sum(hist)
            if total <= 0:
                return False
            mean = sum(i * count for i, count in enumerate(hist)) / float(total)
            fraction = sum(hist[16:]) / float(total)
            return mean >= mean_limit or fraction >= fraction_limit

        if changed(left_full.resize((64, 40)), right_full.resize((64, 40)), 1.2, 0.006):
            return True
        if action and action.get("action") in ("click", "double_click") and "x" in action and "y" in action:
            # x/y are in the screenshot's coordinate space, which can differ from
            # the JPEG dimensions slightly; scale them before cropping.
            x = int(round(float(action["x"]) * left_full.width / max(1, before.width)))
            y = int(round(float(action["y"]) * left_full.height / max(1, before.height)))
            half_w = max(24, int(round(left_full.width * 0.08)))
            half_h = max(18, int(round(left_full.height * 0.06)))
            box = (max(0, x - half_w), max(0, y - half_h),
                   min(left_full.width, x + half_w), min(left_full.height, y + half_h))
            if box[2] > box[0] and box[3] > box[1]:
                left_roi = left_full.crop(box).resize((32, 20))
                right_roi = right_full.crop(box).resize((32, 20))
                if changed(left_roi, right_roi, 2.0, 0.02):
                    return True
        return False
    except Exception:
        return before.digest != after.digest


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


def _plan_step(planner, task, frame, history, dry_run, stop):
    """Only the loop owns the executor. A slow network reply can never issue input."""
    ready = threading.Event()
    reply = Future()

    def request():
        try:
            check_input(stop)
            reply.set_result(planner.plan(task, frame, history, dry_run=dry_run))
        except Exception as exc:
            reply.set_exception(exc)
        finally:
            ready.set()

    threading.Thread(target=request, name="superdive-plan", daemon=True).start()
    while not ready.wait(0.025):
        check_input(stop)
    check_input(stop)
    return reply.result()


def _target_issue(before: Frame, now: Frame, action: dict[str, Any]) -> str | None:
    """Return the kind of target change, or None when the action is still safe.

    Dynamic apps redraw by themselves (loading pages, address-bar suggestions,
    hover/focus tints, blinking carets).  Those changes should make the loop
    re-observe and re-plan, not interrogate the user on every step.  Only a
    different foreground window is a hard pause; same-window changes are
    handed back to the loop by the caller.
    """

    if (before.width != now.width or before.height != now.height
            or before.screen_width != now.screen_width or before.screen_height != now.screen_height):
        return "window"
    if before.focus != now.focus:
        if before.focus is None or now.focus is None:
            return "window"
        if before.focus.pid != now.focus.pid:
            # Submitting from Superdive's own entry hands the foreground back
            # to the target window.  For mouse input that handoff is harmless;
            # for typing/keys, re-observe before trusting a different focus.
            if before.focus.pid == os.getpid() and now.focus.pid != os.getpid():
                if action["action"] in _MOUSE_TARGET_ACTIONS:
                    pass
                else:
                    return "control"
            else:
                return "window"
        elif (before.focus.window != now.focus.window or before.focus.control != now.focus.control):
            # WPS and other editors create/swap internal top-level windows,
            # selection toolbars and focus handles while staying the same
            # application.  That must re-observe, not look like an app switch.
            if action["action"] in ("type", "key"):
                return "control"
    if before.digest == now.digest:
        return None
    if action["action"] in ("type", "key"):
        return "visual" if _screens_meaningfully_changed(before, now) else None
    if action["action"] == "drag":
        points = [(action["from_x"], action["from_y"]), (action["to_x"], action["to_y"])]
    elif "x" in action:
        points = [(action["x"], action["y"])]
    else:
        points = [before.pointer_in_screenshot()]
    from PIL import Image, ImageChops

    with Image.open(io.BytesIO(before.jpeg)) as a, Image.open(io.BytesIO(now.jpeg)) as b:
        for x, y in points:
            x, y = int(x), int(y)
            bounds = (max(0, x-36), max(0, y-24), min(a.width, x+37), min(a.height, y+25))
            left = a.crop(bounds).convert("L")
            right = b.crop(bounds).convert("L")
            hist = ImageChops.difference(left, right).histogram()
            # Ignore tint/focus/caret noise.  A real content change in the
            # target box still has plenty of strong (>=48) pixel differences.
            total = sum(hist)
            if total and sum(hist[48:]) / float(total) >= 0.20:
                return "visual"
    return None


def _target_changed(before: Frame, now: Frame, action: dict[str, Any]) -> bool:
    return _target_issue(before, now, action) is not None


def _check_target(sampler, frame, action, stop) -> str | None:
    check_input(stop)
    current = getattr(sampler, "current_frame", None)
    if callable(current) and action["action"] in _TARGET_ACTIONS:
        try:
            issue = _target_issue(frame, current(), action)
        except Exception as exc:
            raise InputInterrupted("无法重新核对目标，请检查窗口后继续") from exc
        if issue:
            return issue
    check_input(stop)
    return None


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
    initial_history: list[dict[str, Any]] | None = None,
    confirm_action: Callable[[str], bool] | None = None,
) -> LoopResult:
    """Run one task.

    dry_run=True is a one-step preview: the planner is asked for the next action,
    but the action is never executed. dry_run=False requires an executor.
    ``initial_history`` seeds the text history of a continued task; it does not
    count against this round's max_steps or activate the previous round's guards.
    """

    started = time.monotonic()
    stop_event = stop_event or threading.Event()
    bind_sampler = getattr(sampler, "bind_stop_event", None)
    if callable(bind_sampler):
        bind_sampler(stop_event)
    bind_stop = getattr(planner, "bind_stop_event", None)
    if callable(bind_stop):
        try:
            bind_stop(stop_event)
        except Exception:
            pass
    history: list[dict[str, Any]] = list(initial_history or [])
    next_frame_not_before: float | None = None
    previous_action: dict[str, Any] | None = None
    last_executed_action: dict[str, Any] | None = None
    last_observation_changed: bool | None = None
    repeated_no_change_key: str | None = None
    repeated_no_change_count = 0
    repeated_click_key: str | None = None
    repeated_click_count = 0
    real_retry_used_keys: set[str] = set()
    done_guard_used = False
    failure_state: dict[str, Any] = {"counts": {}, "total": 0}
    first_action_at: float | None = None
    target_retries = 0
    recent_navigation: list[str] = []

    def elapsed() -> float:
        return time.monotonic() - started

    def timing_fields(model_seconds: float, step_started: float) -> dict[str, Any]:
        return {
            "step_end_ms": round(elapsed() * 1000),
            "first_action_ms": first_action_at,
            "model_seconds": round(model_seconds, 3),
            "step_seconds": round(time.monotonic() - step_started, 3),
            "planner_timing": getattr(planner, "last_timing", None),
        }

    def record_failure(exc: Exception, step: int) -> LoopResult | None:
        key = _failure_key(exc)
        counts = failure_state["counts"]
        counts[key] = counts.get(key, 0) + 1
        failure_state["total"] += 1
        repeated = counts[key]
        total = failure_state["total"]
        if repeated < 2 and total < 4:
            return None
        if repeated >= 2:
            summary = "连续 %d 次同类操作失败：%s" % (repeated, exc)
        else:
            summary = "连续 %d 次操作失败，最后一次：%s" % (total, exc)
        hint = _failure_details(exc).get("hint") or ""
        message = summary + ("。" + hint if hint else "")
        return LoopResult("stalled", step, message, history, elapsed())

    if stop_event.is_set():
        return LoopResult("stopped", 0, "已急停", history, elapsed())
    frame: Frame | None = sampler.latest(timeout=6.0)
    if stop_event.is_set():
        return LoopResult("stopped", 0, "已急停", history, elapsed())
    if frame is None:
        detail = getattr(sampler, "last_error", None) or "未采集到画面"
        return LoopResult("error", 0, "截屏失败：%s" % detail, history, elapsed())

    if dry_run:
        plan_started = time.monotonic()
        try:
            raw = _plan_step(planner, task, frame, history, True, stop_event)
        except Exception as exc:
            if stop_event.is_set():
                return LoopResult("stopped", 0, "已取消预览", history, elapsed())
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

    virtual_cursor = frame.cursor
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
            if stop_event.is_set():
                return LoopResult("stopped", step - 1, "已急停", history, elapsed())
            if previous_action is not None:
                unchanged = _screens_visually_same(frame, next_frame)
                last_observation_changed = not unchanged
                if history:
                    note = "[observation after previous action: %s]" % (
                        "screen unchanged" if unchanged else "screen changed")
                    prior = str(history[-1].get("result") or "")
                    if note not in prior:
                        history[-1]["result"] = (prior + " " + note).strip()
                signature = _action_signature(previous_action)
                if signature is not None and previous_action.get("action") in ("click", "double_click"):
                    if _screens_meaningfully_changed(frame, next_frame, previous_action):
                        repeated_click_key = None
                        repeated_click_count = 0
                    else:
                        if signature == repeated_click_key:
                            repeated_click_count += 1
                        else:
                            repeated_click_key = signature
                            repeated_click_count = 1
                        if repeated_click_count >= 2:
                            retry_execute = getattr(executor, "execute_real_mouse", None)
                            last_result = str(history[-1].get("result") or "") if history else ""
                            already_real = "via real mouse" in last_result
                            already_retried = signature in real_retry_used_keys
                            if (callable(retry_execute) and not already_real and not already_retried
                                    and not confirmation_reason(previous_action, task)):
                                real_retry_used_keys.add(signature)
                                retry_started = time.monotonic()
                                try:
                                    issue = _check_target(sampler, next_frame, previous_action, stop_event)
                                    if issue:
                                        raise InputInterrupted(
                                            "窗口、焦点或目标区域已变化，已暂停本步"
                                        )
                                    retry_result = retry_execute(previous_action, next_frame, stop_event)
                                except InputInterrupted as exc:
                                    return LoopResult("stopped" if stop_event.is_set() else "paused",
                                                      step - 1, str(exc), history, elapsed())
                                except Exception as exc:
                                    details = _failure_details(exc)
                                    result = "ERROR: %s: %s" % (type(exc).__name__, exc)
                                    _notify(on_step, step=step - 1, frame=next_frame,
                                            action_raw=previous_action, action=previous_action,
                                            result=result, error=str(exc), error_details=details,
                                            retry=True, **timing_fields(0.0, retry_started))
                                    history.append({"action": previous_action, "result": result,
                                                    "error_details": details, "retry": True})
                                    if stop_event.is_set():
                                        return LoopResult("stopped", step - 1, "已急停", history, elapsed())
                                    return LoopResult("error", step - 1,
                                                      "真实鼠标重试失败：%s" % exc, history, elapsed())
                                if stop_event.is_set():
                                    return LoopResult("stopped", step - 1, "已急停", history, elapsed())
                                _notify(on_step, step=step - 1, frame=next_frame,
                                        action_raw=previous_action, action=previous_action,
                                        result=retry_result, error=None, retry=True,
                                        **timing_fields(0.0, retry_started))
                                retry_note = "REAL-MOUSE RETRY: " + str(retry_result)
                                history.append({"action": previous_action, "result": retry_note, "retry": True})
                                # Give the UI an extra beat after the real click before judging it.
                                retry_not_before = time.time() + max(0.45, float(settle_seconds)) + 0.35
                                retry_frame = sampler.latest(after_seq=next_frame.index, timeout=6.0,
                                                             not_before=retry_not_before)
                                next_frame_not_before = None
                                if retry_frame is None:
                                    if stop_event.is_set():
                                        return LoopResult("stopped", step - 1, "已急停", history, elapsed())
                                    return LoopResult("error", step - 1,
                                                      "真实鼠标重试后等待新画面超时", history, elapsed())
                                if stop_event.is_set():
                                    return LoopResult("stopped", step - 1, "已急停", history, elapsed())
                                retry_changed = _screens_meaningfully_changed(
                                    next_frame, retry_frame, previous_action)
                                retry_obs = "[observation after real-mouse retry: %s]" % (
                                    "screen changed" if retry_changed else "screen unchanged")
                                history[-1]["result"] = (retry_note + " " + retry_obs).strip()
                                if not retry_changed:
                                    return LoopResult(
                                        "loop", step - 1,
                                        "同一位置连续 %d 次虚拟点击后画面没有明显变化（%s, %s），"
                                        "改用真实鼠标重试一次仍没有变化，已停止。"
                                        "可能点偏了，或控件无效；不再重试。"
                                        % (repeated_click_count, previous_action.get("x"), previous_action.get("y")),
                                        history, elapsed(),
                                    )
                                last_executed_action = previous_action
                                last_observation_changed = True
                                previous_action = None
                                repeated_click_key = None
                                repeated_click_count = 0
                                repeated_no_change_key = None
                                repeated_no_change_count = 0
                                unchanged = False
                                next_frame = retry_frame
                            else:
                                reason = "虚拟鼠标和真实鼠标都已试过，不再重试。" if (already_real or already_retried) else ""
                                return LoopResult(
                                    "loop", step - 1,
                                    "连续 %d 次点击同一位置（%s, %s）后画面没有变化或变化很小，已停止以免循环。"
                                    "%s可能点偏了，请检查后重试。"
                                    % (repeated_click_count, previous_action.get("x"), previous_action.get("y"), reason),
                                    history, elapsed(),
                                )
                else:
                    repeated_click_key = None
                    repeated_click_count = 0
                if unchanged and signature is not None:
                    if signature == repeated_no_change_key:
                        repeated_no_change_count += 1
                    else:
                        repeated_no_change_key = signature
                        repeated_no_change_count = 1
                    if repeated_no_change_count >= 2:
                        return LoopResult(
                            "loop", step - 1,
                            "连续 %d 次相同动作（%s）后画面没有变化，已停止以免循环。请检查是否点偏或控件无效。"
                            % (repeated_no_change_count, previous_action.get("action")),
                            history, elapsed(),
                        )
                else:
                    repeated_no_change_key = None
                    repeated_no_change_count = 0
                previous_action = None
            frame = replace(next_frame, cursor=virtual_cursor)
        if elapsed() >= max_seconds:
            return LoopResult("timeout", step - 1, "超过最长运行时间 %.0fs" % max_seconds, history, elapsed())

        step_started = time.monotonic()
        plan_started = step_started
        try:
            raw = _plan_step(planner, task, frame, history, False, stop_event)
        except Exception as exc:
            model_seconds = time.monotonic() - plan_started
            if stop_event.is_set():
                return LoopResult("stopped", step - 1, "已急停", history, elapsed())
            _notify(on_step, step=step, frame=frame, action_raw=None, action=None, result="", error=str(exc),
                    **timing_fields(model_seconds, step_started))
            return LoopResult("error", step, "模型调用失败：%s" % exc, history, elapsed())
        model_seconds = time.monotonic() - plan_started
        if stop_event.is_set():
            return LoopResult("stopped", step - 1, "已急停", history, elapsed())

        try:
            action = normalize_action(raw)
        except ActionError as exc:
            details = exc.details()
            result = "REJECTED: " + str(exc)
            _notify(on_step, step=step, frame=frame, action_raw=raw, action=None, result=result, error=str(exc),
                    error_details=details,
                    **timing_fields(model_seconds, step_started))
            history.append({"action": raw, "result": result, "error_details": details})
            stalled = record_failure(exc, step)
            if stalled is not None:
                return stalled
            continue

        if action["action"] == "done":
            status = completion_status(action)
            if status != "done":
                summary = action.get("summary", status)
                _notify(on_step, step=step, frame=frame, action_raw=raw, action=action,
                        result=status + ": " + summary, error=None, **timing_fields(model_seconds, step_started))
                history.append({"action": action, "result": status + ": " + summary})
                return LoopResult(status, step, summary, history, elapsed())
            if done_guard_used and last_observation_changed is False:
                return LoopResult("unverified", step, "画面仍未变化，无法确认上一步是否生效。", history, elapsed())
            # A send/click/type often needs a moment before the UI shows its
            # result. Reject the first "done" if the last state-changing action
            # left the screen unchanged; ask the model to wait and verify.
            if (not done_guard_used and last_observation_changed is False
                    and last_executed_action is not None
                    and _action_signature(last_executed_action) is not None):
                done_guard_used = True
                result = (
                    "NEEDS_VERIFICATION: your previous action did not visibly change the screen. "
                    "Do not claim done yet: use wait (0.5-1s) and inspect the next screenshot, "
                    "or fix the action. Call done again only after seeing the intended result."
                )
                _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result,
                        error="需要确认画面变化", **timing_fields(model_seconds, step_started))
                history.append({"action": action, "result": result})
                continue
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

        reason = confirmation_reason(action, task)
        if reason and (confirm_action is None or not confirm_action(reason)):
            if stop_event.is_set():
                return LoopResult("stopped", step - 1, "已急停", history, elapsed())
            return LoopResult("needs_confirmation", step - 1, "尚未执行：" + reason, history, elapsed())
        if elapsed() >= max_seconds:
            return LoopResult("timeout", step - 1, "超过最长运行时间 %.0fs" % max_seconds, history, elapsed())
        try:
            issue = _check_target(sampler, frame, action, stop_event)
            if issue:
                target_retries += 1
                if issue == "window" or target_retries > _TARGET_REOBSERVE_LIMIT:
                    raise InputInterrupted("窗口、焦点或目标区域已变化，已暂停本步")
                # Same-window updates (page loading, address-bar suggestions,
                # focus refreshes) are normal.  Discard this stale action,
                # take a fresh frame and let the model plan again.
                changed_part = "输入焦点或画面" if action["action"] in ("type", "key") else "目标区域"
                note = "NOT EXECUTED: %s在规划后发生变化，已自动重新观察；这一步没有执行，不要当作完成。" % changed_part
                history.append({"action": action, "result": note})
                _notify(
                    on_step, step=step, frame=frame, action_raw=raw, action=action,
                    result=note, error=None, reobserve=True,
                    **timing_fields(model_seconds, step_started),
                )
                next_frame_not_before = time.time() + 0.15
                continue
            if first_action_at is None and action["action"] != "wait":
                first_action_at = round(elapsed() * 1000)
            result = executor.execute(action, frame, stop_event)
            target_retries = 0
            if "x" in action:
                virtual_cursor = scale_point(action["x"], action["y"], frame)
            elif action["action"] == "drag":
                virtual_cursor = scale_point(action["to_x"], action["to_y"], frame)
        except InputInterrupted as exc:
            status = "stopped" if stop_event.is_set() else "paused"
            partial = dict(action)
            if action["action"] == "type":
                partial["text"] = action["text"][:exc.typed or 0]
            note = "INTERRUPTED: " + str(exc) + "。请先检查当前画面，不要重复已完成的部分。"
            history.append({"action": partial, "result": note})
            _notify(on_step, step=step, frame=frame, action_raw=partial, action=partial,
                    result=note, error=None, interrupted=True, **timing_fields(model_seconds, step_started))
            return LoopResult(status, step if exc.typed else step - 1, str(exc), history, elapsed())
        except Exception as exc:
            details = _failure_details(exc)
            result = "ERROR: %s: %s" % (type(exc).__name__, exc)
            _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result, error=str(exc),
                    error_details=details,
                    **timing_fields(model_seconds, step_started))
            history.append({"action": action, "result": result, "error_details": details})
            stalled = record_failure(exc, step)
            if stalled is not None:
                return stalled
            continue

        _notify(on_step, step=step, frame=frame, action_raw=raw, action=action, result=result, error=None,
                **timing_fields(model_seconds, step_started))
        history.append({"action": action, "result": result})
        previous_action = action
        last_executed_action = action
        if action["action"] not in ("wait", "move"):
            done_guard_used = False
            failure_state["counts"].clear()
            failure_state["total"] = 0
        if action["action"] in _NAV_GUARD_ACTIONS:
            signature = _cycle_signature(action)
            if signature is not None:
                recent_navigation.append(signature)
                recent_navigation = recent_navigation[-12:]
                cycle = _repeated_navigation_cycle(recent_navigation)
                if cycle:
                    labels = " ⇄ ".join(_cycle_label(item) for item in cycle)
                    return LoopResult(
                        "loop", step,
                        "检测到同样的 %d 步操作来回重复了 3 次（%s），期间没有输入新内容或推进任务，"
                        "已停止以免空转。请告诉我现在具体要它做哪一步。" % (len(cycle), labels),
                        history, elapsed(),
                    )
        elif action["action"] not in ("wait", "move"):
            recent_navigation.clear()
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
