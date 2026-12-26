"""Minimal safety guards for the Superdive MVP."""

from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from typing import Any

_BLOCKED_COMBOS: dict[frozenset[str], str] = {
    frozenset({"win", "r"}): "Win+R (Run dialog) is blocked in the MVP",
    frozenset({"win", "l"}): "Win+L (lock screen) is blocked in the MVP",
    frozenset({"ctrl", "alt", "delete"}): "Ctrl+Alt+Delete cannot be synthesized and is blocked",
}


def blocked_reason(action: dict[str, Any]) -> str | None:
    """Return a reason if this action is refused by the static safety policy."""

    if action.get("action") != "key":
        return None
    combo = frozenset(action.get("keys", []))
    return _BLOCKED_COMBOS.get(combo)


def completion_status(action: dict[str, Any]) -> str:
    """Old planners sometimes encode a request for help only in the summary."""
    status = action.get("status", "done")
    if status != "done":
        return status
    summary = action.get("summary", "")
    if action.get("requires_confirmation") or re.search(
        r"(?:请|需要|等待|是否|待).{0,14}(?:确认|授权|批准)|确认后|"
        r"(?:please confirm|need.{0,20}(?:confirmation|approval)|awaiting (?:confirmation|approval))",
        summary, re.I,
    ):
        return "needs_confirmation"
    if re.search(r"无法(?:继续|完成|操作)|操作受阻|未能完成|cannot (?:proceed|complete)", summary, re.I):
        return "blocked"
    if re.search(r"未能确认|尚未核实|无法验证|未能验证|could not verify", summary, re.I):
        return "unverified"
    return "done"


_SENSITIVE = re.compile(
    r"发送|发给|删除|清空回收站|付款|支付|转账|下单|发布|更改权限|授予权限|"
    r"\b(?:send|delete|publish|pay|purchase|transfer money|grant access)\b", re.I,
)


def confirmation_reason(action: dict[str, Any], task: str) -> str | None:
    """Require a local, single-action review. Screen pixels alone do not identify every button."""
    kind = action["action"]
    if kind in ("draw", "wait", "move", "done"):
        return None
    keys = action.get("keys", [])
    if kind == "key" and ("delete" in keys or set(keys) == {"ctrl", "enter"}):
        return "确认按下 " + "+".join(keys)
    thought = str(action.get("thought", ""))
    current = task.rsplit("【用户最新指令】", 1)[-1]
    if "【中断处】" in task:
        current = task
    submit = (kind in ("click", "double_click", "drag")
              or (kind == "key" and "enter" in keys)
              or (kind == "type" and any(c in action["text"] for c in "\r\n")))
    if (action.get("requires_confirmation") or _SENSITIVE.search(thought)
            or (submit and _SENSITIVE.search(current))):
        if kind in ("click", "double_click"):
            label = ("双击" if kind == "double_click" else "点击") + f" ({action['x']:.0f}, {action['y']:.0f})"
        elif kind == "key":
            label = "+".join(keys)
        elif kind == "type":
            label = f"输入 {len(action['text'])} 个字符"
        else:
            label = kind
        return label + " · " + (thought.strip() or "可能涉及敏感操作，请核对目标")
    return None


class StopSignal(threading.Event):
    """Time the first request, including an Esc detected outside the GUI thread."""

    requested_at: float | None = None

    def set(self):
        if self.requested_at is None:
            self.requested_at = time.monotonic()
        super().set()


class KillSwitch(threading.Thread):
    """Watches for two Esc taps within ~0.9s and sets stop_event.

    Uses GetAsyncKeyState polling only; it never swallows the user's keys.
    """

    def __init__(self) -> None:
        super().__init__(name="superdive-killswitch", daemon=True)
        self.stop_event = StopSignal()
        self._monitor_stop = threading.Event()
        self._prev_down = False
        self._presses: list[float] = []

    def run(self) -> None:
        if os.name != "nt":
            return
        user32 = ctypes.windll.user32
        self._prev_down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
        while not self._monitor_stop.is_set() and not self.stop_event.is_set():
            down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)  # VK_ESCAPE
            if down and not self._prev_down:
                now = time.monotonic()
                self._presses = [t for t in self._presses if now - t <= 0.9]
                self._presses.append(now)
                if len(self._presses) >= 2:
                    self.stop_event.set()
                    break
            self._prev_down = down
            time.sleep(0.02)

    def stop(self) -> None:
        self._monitor_stop.set()
        if self.is_alive():
            self.join(timeout=0.5)
