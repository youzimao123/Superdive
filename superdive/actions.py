"""Action protocol validation and Windows input execution."""

from __future__ import annotations

import ctypes
import math
import os
import re
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .capture import Frame

SUPPORTED_ACTIONS = (
    "click",
    "double_click",
    "move",
    "type",
    "key",
    "launch",
    "scroll",
    "drag",
    "wait",
    "done",
)

MAX_TYPE_CHARS = 4000
MAX_SUMMARY_CHARS = 2000
MAX_THOUGHT_CHARS = 500

_MODIFIERS = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "windows": 0x5B,
}

_NAMED_KEYS = {
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "spacebar": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "arrowleft": 0x25,
    "arrowup": 0x26,
    "arrowright": 0x27,
    "arrowdown": 0x28,
    "plus": 0xBB,
    "equals": 0xBB,
    "equal": 0xBB,
    "minus": 0xBD,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "backslash": 0xDC,
    "semicolon": 0xBA,
    "quote": 0xDE,
    "bracketleft": 0xDB,
    "bracketright": 0xDD,
    "backtick": 0xC0,
    "grave": 0xC0,
}
for _i in range(1, 13):
    _NAMED_KEYS[f"f{_i}"] = 0x6F + _i

_PUNCTUATION_VK = {
    "=": 0xBB,
    "-": 0xBD,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    "[": 0xDB,
    "]": 0xDD,
    "`": 0xC0,
}


class ActionError(ValueError):
    """The planner produced an action that is malformed or not safe to execute."""


def _number(payload: dict[str, Any], key: str) -> float:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ActionError(f"{key!r} must be a number")
    value = float(value)
    if not math.isfinite(value):
        raise ActionError(f"{key!r} must be finite")
    return value


def _text(payload: dict[str, Any], key: str, limit: int, *, required: bool = False) -> str:
    value = payload.get(key)
    if value is None:
        if required:
            raise ActionError(f"{key!r} is required")
        return ""
    if not isinstance(value, str):
        raise ActionError(f"{key!r} must be a string")
    if len(value) > limit:
        raise ActionError(f"{key!r} is longer than {limit} characters")
    if required and value == "":
        raise ActionError(f"{key!r} must not be empty")
    return value


def _key_names(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("keys", payload.get("key"))
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace(",", "+").split("+") if p.strip()]
    elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        parts = [item.strip() for item in raw if item.strip()]
    else:
        raise ActionError("'keys' must be a string like 'ctrl+l' or a list of strings")
    if not parts:
        raise ActionError("'keys' must not be empty")
    if len(parts) > 5:
        raise ActionError("at most 5 keys are allowed in one chord")
    names: list[str] = []
    for part in parts:
        name = part.lower()
        if name in _MODIFIERS:
            name = "ctrl" if name == "control" else "win" if name == "windows" else name
        elif name in ("return", "escape", "spacebar", "del", "arrowleft", "arrowup", "arrowright", "arrowdown"):
            name = {"return": "enter", "escape": "esc", "spacebar": "space", "del": "delete",
                    "arrowleft": "left", "arrowup": "up", "arrowright": "right", "arrowdown": "down"}[name]
        if name not in _MODIFIERS and name not in _NAMED_KEYS and len(name) == 1:
            if name.isascii() and name.isalnum():
                pass
            elif name in _PUNCTUATION_VK:
                pass
            else:
                raise ActionError(f"unknown key {part!r}")
        elif name not in _MODIFIERS and name not in _NAMED_KEYS:
            raise ActionError(f"unknown key {part!r}")
        names.append(name)
    for name in names[:-1]:
        if name not in _MODIFIERS:
            raise ActionError("only the last key in a chord may be a non-modifier key")
    return names


def normalize_action(payload: Any) -> dict[str, Any]:
    """Validate a planner JSON object and return a normalized action dict."""

    if not isinstance(payload, dict):
        raise ActionError("action must be a JSON object")
    name = str(payload.get("action", "")).strip().lower()
    if name not in SUPPORTED_ACTIONS:
        raise ActionError("unsupported action %r; expected one of: %s" % (name, ", ".join(SUPPORTED_ACTIONS)))
    out: dict[str, Any] = {
        "action": name,
        "thought": _text(payload, "thought", MAX_THOUGHT_CHARS),
    }
    if name in ("click", "double_click", "move"):
        out["x"] = _number(payload, "x")
        out["y"] = _number(payload, "y")
    elif name == "type":
        out["text"] = _text(payload, "text", MAX_TYPE_CHARS, required=True)
    elif name == "key":
        out["keys"] = _key_names(payload)
    elif name == "launch":
        if "app" in payload:
            app = _text(payload, "app", 120, required=True)
        elif "name" in payload:
            app = _text(payload, "name", 120, required=True)
        else:
            raise ActionError("'app' is required for launch")
        out["app"] = app.strip()
    elif name == "scroll":
        amount = _number(payload, "amount")
        if amount == 0:
            raise ActionError("'amount' must not be zero")
        if abs(amount) > 50:
            raise ActionError("'amount' must be between -50 and 50 notches")
        out["amount"] = int(round(amount))
        if "x" in payload or "y" in payload:
            out["x"] = _number(payload, "x")
            out["y"] = _number(payload, "y")
    elif name == "drag":
        out["from_x"] = _number(payload, "from_x")
        out["from_y"] = _number(payload, "from_y")
        out["to_x"] = _number(payload, "to_x")
        out["to_y"] = _number(payload, "to_y")
    elif name == "wait":
        seconds = _number(payload, "seconds")
        if seconds < 0 or seconds > 10:
            raise ActionError("'seconds' must be between 0 and 10")
        out["seconds"] = seconds
    elif name == "done":
        out["summary"] = _text(payload, "summary", MAX_SUMMARY_CHARS) or "done"
    return out


def scale_point(x: float, y: float, frame: Frame) -> tuple[int, int]:
    """Scale a point from screenshot pixel space to primary-screen pixel space."""

    if not (0 <= x < frame.width and 0 <= y < frame.height):
        raise ActionError(
            "point (%.1f, %.1f) is outside the screenshot %dx%d" % (x, y, frame.width, frame.height)
        )
    sx = round(x * frame.screen_width / float(frame.width))
    sy = round(y * frame.screen_height / float(frame.height))
    return (max(0, min(frame.screen_width - 1, sx)), max(0, min(frame.screen_height - 1, sy)))


def _start_menu_roots() -> list[Path]:
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA")
    programdata = os.environ.get("ProgramData")
    if appdata:
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if programdata:
        roots.append(Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return roots


def _name_key(name: str) -> str:
    return re.sub(r"[^\w]+", " ", name.lower()).strip()


def find_start_menu_shortcut(query: str, roots: list[Path] | None = None) -> Path | None:
    """Find the best Start-menu .lnk whose name matches a human app name (e.g. 'WPS')."""

    wanted = _name_key(query)
    if not wanted:
        return None
    candidates: list[tuple[int, Path]] = []
    for root in (roots if roots is not None else _start_menu_roots()):
        root = Path(root)
        if not root.is_dir():
            continue
        try:
            files = list(root.rglob("*"))
        except OSError:
            continue
        for path in files:
            if path.suffix.lower() != ".lnk":
                continue
            stem = _name_key(path.stem)
            if not stem:
                continue
            stem_words = stem.split()
            wanted_words = wanted.split()
            if stem == wanted:
                score = 100
            elif wanted in stem_words:
                score = 95
            elif stem.startswith(wanted + " "):
                score = 90
            elif all(any(word.startswith(part) for word in stem_words) for part in wanted_words):
                score = 80
            elif wanted in stem:
                score = 70
            else:
                continue
            candidates.append((score, path))
    if not candidates:
        return None
    best_score = max(score for score, _ in candidates)
    finalists = [path for score, path in candidates if score == best_score]
    finalists.sort(key=lambda p: (p.stem.lower(), len(p.stem), str(p).lower()))
    return finalists[0]


# ---------------------------------------------------------------------------
# Windows input execution
# ---------------------------------------------------------------------------

if os.name == "nt":
    _ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_WHEEL = 0x0800
_VK_RETURN = 0x0D
_VK_TAB = 0x09


def _vk_for(name: str) -> int:
    if name in _MODIFIERS:
        return _MODIFIERS[name]
    if name in _NAMED_KEYS:
        return _NAMED_KEYS[name]
    if len(name) == 1:
        if name.isalnum():
            return ord(name.upper())
        if name in _PUNCTUATION_VK:
            return _PUNCTUATION_VK[name]
    raise ActionError(f"unknown key {name!r}")


def _mouse_input(flags: int, dx: int = 0, dy: int = 0, mouse_data: int = 0) -> "_INPUT":
    item = _INPUT()
    item.type = _INPUT_MOUSE
    item.u.mi = _MOUSEINPUT(dx, dy, mouse_data & 0xFFFFFFFF, flags, 0, 0)
    return item


def _keyboard_input(vk: int = 0, scan: int = 0, flags: int = 0) -> "_INPUT":
    item = _INPUT()
    item.type = _INPUT_KEYBOARD
    item.u.ki = _KEYBDINPUT(vk, scan, flags, 0, 0)
    return item


def _send_inputs(items: list["_INPUT"]) -> None:
    if not items:
        return
    array = (_INPUT * len(items))(*items)
    sent = ctypes.windll.user32.SendInput(len(items), array, ctypes.sizeof(_INPUT))
    if sent != len(items):
        raise OSError("SendInput failed (returned %d of %d); input may be blocked" % (sent, len(items)))


def _move_cursor(x: int, y: int) -> None:
    if not ctypes.windll.user32.SetCursorPos(int(x), int(y)):
        raise OSError("SetCursorPos failed")
    time.sleep(0.04)


def _click(x: int, y: int, count: int = 1) -> None:
    _move_cursor(x, y)
    for _ in range(count):
        _send_inputs([_mouse_input(_MOUSEEVENTF_LEFTDOWN)])
        time.sleep(0.035)
        _send_inputs([_mouse_input(_MOUSEEVENTF_LEFTUP)])
        if count > 1:
            time.sleep(0.07)


def _drag(x1: int, y1: int, x2: int, y2: int) -> None:
    _move_cursor(x1, y1)
    _send_inputs([_mouse_input(_MOUSEEVENTF_LEFTDOWN)])
    try:
        steps = 14
        for i in range(1, steps + 1):
            t = i / steps
            ctypes.windll.user32.SetCursorPos(int(round(x1 + (x2 - x1) * t)), int(round(y1 + (y2 - y1) * t)))
            time.sleep(0.015)
    finally:
        _send_inputs([_mouse_input(_MOUSEEVENTF_LEFTUP)])


def _scroll(amount: int) -> None:
    delta = int(amount) * 120
    _send_inputs([_mouse_input(_MOUSEEVENTF_WHEEL, mouse_data=delta)])


def _key_down(vk: int) -> None:
    _send_inputs([_keyboard_input(vk=vk)])


def _key_up(vk: int) -> None:
    _send_inputs([_keyboard_input(vk=vk, flags=_KEYEVENTF_KEYUP)])


def _press_combo(keys: list[str]) -> None:
    vks = [_vk_for(name) for name in keys]
    for vk in vks:
        _key_down(vk)
        time.sleep(0.02)
    for vk in reversed(vks):
        _key_up(vk)
        time.sleep(0.02)


def _type_text(text: str) -> None:
    for char in text:
        if char == "\n" or char == "\r":
            _key_down(_VK_RETURN)
            _key_up(_VK_RETURN)
        elif char == "\t":
            _key_down(_VK_TAB)
            _key_up(_VK_TAB)
        else:
            units = char.encode("utf-16-le")
            for offset in range(0, len(units), 2):
                unit = int.from_bytes(units[offset:offset + 2], "little")
                _send_inputs([
                    _keyboard_input(scan=unit, flags=_KEYEVENTF_UNICODE),
                    _keyboard_input(scan=unit, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP),
                ])
        time.sleep(0.002)


def _sleep_interruptible(seconds: float, stop_event: Any) -> bool:
    """Sleep for up to `seconds`; return True if stopped early."""

    deadline = time.monotonic() + max(0.0, float(seconds))
    while True:
        if stop_event is not None and stop_event.is_set():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        if stop_event is not None:
            stop_event.wait(min(0.05, remaining))
        else:
            time.sleep(min(0.05, remaining))


class WindowsExecutor:
    """Turn normalized actions into real Windows mouse/keyboard input."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise RuntimeError("Superdive MVP only supports Windows input.")

    def execute(self, action: dict[str, Any], frame: Frame, stop_event: Any = None) -> str:
        name = action["action"]
        if name == "done":
            raise ActionError("done actions do not execute")
        if name in ("click", "double_click"):
            x, y = scale_point(action["x"], action["y"], frame)
            _click(x, y, count=2 if name == "double_click" else 1)
            return "clicked screen (%d, %d)%s" % (x, y, " twice" if name == "double_click" else "")
        if name == "move":
            x, y = scale_point(action["x"], action["y"], frame)
            _move_cursor(x, y)
            return "moved pointer to screen (%d, %d)" % (x, y)
        if name == "drag":
            x1, y1 = scale_point(action["from_x"], action["from_y"], frame)
            x2, y2 = scale_point(action["to_x"], action["to_y"], frame)
            _drag(x1, y1, x2, y2)
            return "dragged screen (%d, %d) -> (%d, %d)" % (x1, y1, x2, y2)
        if name == "type":
            _type_text(action["text"])
            return "typed %d characters" % len(action["text"])
        if name == "key":
            _press_combo(action["keys"])
            return "pressed " + "+".join(action["keys"])
        if name == "launch":
            shortcut = find_start_menu_shortcut(action["app"])
            if shortcut is None:
                raise ActionError("no Start-menu shortcut matches %r (try a shorter app name such as 'WPS Office')" % action["app"])
            try:
                os.startfile(str(shortcut))  # type: ignore[attr-defined]
            except OSError as exc:
                raise OSError("could not launch shortcut %s: %s" % (shortcut.name, exc)) from exc
            time.sleep(0.35)
            return "launched Start-menu shortcut %s" % shortcut.name
        if name == "scroll":
            if "x" in action and "y" in action:
                x, y = scale_point(action["x"], action["y"], frame)
                _move_cursor(x, y)
            _scroll(action["amount"])
            return "scrolled %s %d notch(es)" % ("up" if action["amount"] > 0 else "down", abs(action["amount"]))
        if name == "wait":
            interrupted = _sleep_interruptible(action["seconds"], stop_event)
            return "interrupted during wait" if interrupted else "waited %.2fs" % action["seconds"]
        raise ActionError(f"unsupported action {name!r}")
