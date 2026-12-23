"""Minimal safety guards for the Superdive MVP."""

from __future__ import annotations

import ctypes
import os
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


class KillSwitch(threading.Thread):
    """Watches for two Esc taps within ~0.9s and sets stop_event.

    Uses GetAsyncKeyState polling only; it never swallows the user's keys.
    """

    def __init__(self) -> None:
        super().__init__(name="superdive-killswitch", daemon=True)
        self.stop_event = threading.Event()
        self._monitor_stop = threading.Event()
        self._armed_at = time.monotonic()
        self._prev_down = False
        self._presses: list[float] = []

    def run(self) -> None:
        if os.name != "nt":
            return
        user32 = ctypes.windll.user32
        while not self._monitor_stop.is_set() and not self.stop_event.is_set():
            down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)  # VK_ESCAPE
            if down and not self._prev_down:
                now = time.monotonic()
                if now - self._armed_at >= 0.35:  # ignore a key that was already held at startup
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
