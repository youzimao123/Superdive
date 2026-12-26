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

from .board import (
    BoardError, MAX_BOARD_NOTE_CHARS, MAX_BOARD_SVG_CHARS, MAX_BOARD_TITLE_CHARS,
    sanitize_svg,
)
from .capture import Frame, InputFocus, input_focus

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
    "draw",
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


class InputInterrupted(Exception):
    """Hand control back. Never retry a partially executed input automatically."""

    def __init__(self, message: str, *, typed: int | None = None):
        super().__init__(message)
        self.typed = typed


def check_input(stop_event: Any, focus: InputFocus | None = None) -> None:
    if stop_event is not None and stop_event.is_set():
        raise InputInterrupted("已停止")
    if focus is not None and (
        not focus.window or focus.pid == os.getpid() or input_focus() != focus
    ):
        raise InputInterrupted("窗口或输入焦点已切换，请检查目标后继续")


class ActionError(ValueError):
    """The planner produced an action that is malformed or not safe to execute."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "invalid_action",
        hint: str = "",
        target: dict[str, Any] | None = None,
        winerror: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.hint = hint
        self.target = dict(target) if target else {}
        self.winerror = winerror

    def details(self) -> dict[str, Any]:
        """Structured failure data for logs and UI; the message stays user-readable."""

        result: dict[str, Any] = {"kind": self.kind}
        if self.hint:
            result["hint"] = self.hint
        if self.target:
            result["target"] = self.target
        if self.winerror is not None:
            result["winerror"] = self.winerror
        return result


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
    elif name == "draw":
        clear = payload.get("clear", False)
        if not isinstance(clear, bool):
            raise ActionError("'clear' must be true or false")
        svg = _text(payload, "svg", MAX_BOARD_SVG_CHARS).strip()
        note = _text(payload, "note", MAX_BOARD_NOTE_CHARS).strip()
        title = _text(payload, "title", MAX_BOARD_TITLE_CHARS).strip()
        if svg:
            try:
                svg = sanitize_svg(svg)
            except BoardError as exc:
                raise ActionError("invalid 'svg' for draw: %s" % exc) from exc
        box = payload.get("box")
        if box is not None:
            if (not isinstance(box, (list, tuple)) or len(box) != 3
                    or any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in box)):
                raise ActionError("'box' must be [x, y, width] numbers for draw")
            box_values = [float(value) for value in box]
            if not all(math.isfinite(value) for value in box_values) or box_values[2] <= 0:
                raise ActionError("'box' must be finite with positive width")
            out["box"] = box_values
        if not (clear or svg or note):
            raise ActionError("'draw' needs 'svg' or 'note' (or clear=true to erase the board)")
        out.update({"clear": clear, "svg": svg, "note": note, "title": title})
    elif name == "done":
        out["summary"] = _text(payload, "summary", MAX_SUMMARY_CHARS) or "done"
        if "status" in payload:
            status = _text(payload, "status", 30)
            if status not in ("done", "needs_confirmation", "blocked", "unverified"):
                raise ActionError("unknown completion status")
            out["status"] = status
    if payload.get("requires_confirmation") is True:
        out["requires_confirmation"] = True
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


def find_start_menu_shortcut(query: str, roots: list[Path] | None = None, *, stop_event=None) -> Path | None:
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
            files = []
            for path in root.rglob("*"):
                check_input(stop_event)
                if path.suffix.lower() == ".lnk":
                    files.append(path)
        except OSError:
            continue
        for path in files:
            check_input(stop_event)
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


_SETTINGS_QUERIES = {
    "settings", "windows settings", "windows setting", "system settings", "windows system settings",
    "设置", "系统设置", "windows 设置", "windows设置", "windows 系统设置", "windows系统设置",
    "ms settings",
}


def _is_windows_settings_query(query: str) -> bool:
    return _name_key(query) in _SETTINGS_QUERIES


def _wait_for_settings_window(before: set[int], timeout: float = 5.0, stop_event=None) -> dict[str, Any] | None:
    """Find the real Windows Settings window (not File Converter Settings)."""

    deadline = time.monotonic() + max(0.2, timeout)
    while time.monotonic() < deadline:
        check_input(stop_event)
        found: list[dict[str, Any]] = []
        for window in _list_candidate_windows():
            try:
                process = _process_name(int(window.get("pid") or 0)).lower()
            except Exception:
                process = ""
            title = str(window.get("title") or "")
            if process == "systemsettings.exe" or title in ("设置", "Settings"):
                found.append(window)
        if found:
            new = [window for window in found if int(window.get("hwnd") or 0) not in before]
            return max(new or found, key=lambda item: int(item.get("area") or 0))
        _sleep_interruptible(0.15, stop_event)
    return None


def _launch_windows_settings(stop_event=None) -> str:
    before = {int(window["hwnd"]) for window in _list_candidate_windows()}
    check_input(stop_event)
    try:
        os.startfile("ms-settings:")  # type: ignore[attr-defined]
    except OSError as exc:
        raise ActionError(
            "无法打开 Windows 设置：%s" % exc,
            kind="settings_launch_failed",
            hint="请按 Win+I 或从开始菜单打开设置后再试。",
        ) from exc
    target = _wait_for_settings_window(before, stop_event=stop_event)
    check_input(stop_event)
    if target is None:
        return "opened Windows Settings via ms-settings: (window not found yet)"
    focused = _activate_window(int(target["hwnd"]))
    if focused:
        return "opened Windows Settings via ms-settings: and focused window %r" % target["title"]
    return "opened Windows Settings via ms-settings:; window %r was found but could not be focused" % target["title"]


_IGNORED_WINDOW_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow", "ForegroundStaging",
}


def _list_candidate_windows() -> list[dict[str, Any]]:
    """Visible, titled, non-trivial top-level windows belonging to other processes."""

    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    found: list[dict[str, Any]] = []
    own_pid = os.getpid()

    def callback(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return True
            title = ctypes.create_unicode_buffer(length + 2)
            user32.GetWindowTextW(hwnd, title, length + 2)
            if not title.value.strip():
                return True
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            if cls.value in _IGNORED_WINDOW_CLASSES:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) == own_pid:
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            width, height = int(rect.right - rect.left), int(rect.bottom - rect.top)
            if width < 80 or height < 60:
                return True
            found.append({
                "hwnd": int(hwnd), "title": title.value.strip(), "class": cls.value,
                "pid": int(pid.value), "rect": (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
                "area": width * height,
            })
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(proc_type(callback), 0)
    except Exception:
        pass
    return found


def _title_matches(title: str, hint: str) -> bool:
    title_key, hint_key = title.strip().lower(), hint.strip().lower()
    if not title_key or not hint_key:
        return False
    return hint_key in title_key or title_key in hint_key


def _wait_for_launched_window(before: set[int], title_hint: str, timeout: float = 5.0,
                              stop_event=None) -> dict[str, Any] | None:
    """Find the new main window (or an already-running window matching the app hint)."""

    deadline = time.monotonic() + max(0.2, timeout)
    started = time.monotonic()
    best: dict[str, Any] | None = None
    first_seen: float | None = None
    hint_window: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        check_input(stop_event)
        windows = _list_candidate_windows()
        new = [w for w in windows if w["hwnd"] not in before]
        if new:
            candidate = max(new, key=lambda w: w["area"])
            if best is None or candidate["area"] > best["area"]:
                best = candidate
            if first_seen is None:
                first_seen = time.monotonic()
            if time.monotonic() - first_seen >= 0.45:
                break
        matches = [w for w in windows if _title_matches(w["title"], title_hint)]
        if matches:
            hint_window = max(matches, key=lambda w: w["area"])
        if best is None and hint_window is not None and time.monotonic() - started >= 0.55:
            return hint_window
        _sleep_interruptible(0.12, stop_event)
    return best or hint_window


def _activate_window(hwnd: int) -> bool:
    """Bring a window to the foreground and make it the active window."""

    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetActiveWindow.argtypes = [wintypes.HWND]
    user32.SetActiveWindow.restype = wintypes.HWND
    user32.SetFocus.argtypes = [wintypes.HWND]
    user32.SetFocus.restype = wintypes.HWND
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    try:
        user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 5)  # SW_RESTORE / SW_SHOW
        flags = 0x0001 | 0x0002 | 0x0040  # NOSIZE | NOMOVE | SHOWWINDOW
        # Topmost->not-topmost is the classic foreground-lock-safe activation trick.
        user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, flags)
        user32.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, flags)
        fg = user32.GetForegroundWindow()
        dummy = wintypes.DWORD()
        fg_tid = int(user32.GetWindowThreadProcessId(fg, ctypes.byref(dummy))) if fg else 0
        current_tid = int(kernel32.GetCurrentThreadId())
        attached = False
        if fg_tid and fg_tid != current_tid:
            attached = bool(user32.AttachThreadInput(current_tid, fg_tid, True))
        try:
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            user32.SetActiveWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(current_tid, fg_tid, False)
        time.sleep(0.15)
        return int(user32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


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
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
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


def _process_name(pid: int) -> str:
    """Best-effort executable basename for a target window's process."""

    if not pid:
        return ""
    k = ctypes.windll.kernel32
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(520)
        path = ctypes.create_unicode_buffer(size.value)
        if k.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return Path(path.value).name
        return ""
    finally:
        k.CloseHandle(handle)


def _is_process_elevated(pid: int) -> bool | None:
    """True when the target has an elevated token, False for normal, None if unknown."""

    if not pid:
        return None
    k = ctypes.windll.kernel32
    advapi = ctypes.windll.advapi32
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(handle, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            return None
        try:
            elevated = wintypes.DWORD()
            size = wintypes.DWORD()
            if not advapi.GetTokenInformation(
                token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(size),  # TokenElevation
            ):
                return None
            return bool(elevated.value)
        finally:
            k.CloseHandle(token)
    finally:
        k.CloseHandle(handle)


def _window_details(hwnd: int) -> dict[str, Any]:
    """Describe the window and its top-level owner for logs and diagnostics."""

    u = ctypes.windll.user32
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetAncestor.restype = wintypes.HWND
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    root = int(u.GetAncestor(hwnd, 2) or hwnd)  # GA_ROOT
    title_buffer = ctypes.create_unicode_buffer(256)
    class_buffer = ctypes.create_unicode_buffer(128)
    if not u.GetWindowTextW(root, title_buffer, len(title_buffer)) or not title_buffer.value.strip():
        u.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    u.GetClassNameW(root, class_buffer, len(class_buffer))
    return {
        "hwnd": int(hwnd),
        "root_hwnd": root,
        "pid": int(pid.value),
        "title": title_buffer.value.strip(),
        "class": class_buffer.value,
        "process": _process_name(int(pid.value)),
    }


def _post_message_error(target: dict[str, Any], winerror: int | None) -> ActionError:
    """Turn a failed PostMessage into a specific, user-actionable error."""

    label = target.get("title") or target.get("process") or target.get("class") or "目标窗口"
    err = "（WinError %s）" % winerror if winerror is not None else ""
    if target.get("elevated") is True:
        return ActionError(
            "无法操作“%s”：它正在以管理员权限运行%s" % (label, err),
            kind="target_elevated",
            hint="请以管理员身份启动 Superdive 后重试，或关闭这个程序的加速/提权进程；不要反复重试。",
            target=target,
            winerror=winerror,
        )
    if winerror == 5:
        return ActionError(
            "没有权限向“%s”发送鼠标消息%s" % (label, err),
            kind="target_access_denied",
            hint="目标窗口可能需要更高权限；请确认它是否以管理员身份运行，并以相同权限启动 Superdive。",
            target=target,
            winerror=winerror,
        )
    return ActionError(
        "“%s”拒绝了虚拟鼠标消息%s" % (label, err),
        kind="window_rejected",
        hint="该窗口可能不接受这类鼠标消息；请换个内部控件或改用其它应用。",
        target=target,
        winerror=winerror,
    )


_CHROME_CAPTION_HIT = 2
_CHROME_BORDER_HITS = frozenset({10, 11, 12, 13, 14, 15, 16, 17, 18})


def _chrome_kind(hit_code: int) -> str:
    """Map WM_NCHITTEST codes to the window chrome we can handle safely."""

    if hit_code == _CHROME_CAPTION_HIT:
        return "caption"
    if hit_code in _CHROME_BORDER_HITS:
        return "border"
    return ""


_MODERN_WINDOW_CLASSES = {"applicationframewindow", "windows.ui.core.corewindow"}
_MODERN_PROCESSES = {"systemsettings.exe", "applicationframehost.exe"}


def _is_modern_target(info: dict[str, Any]) -> bool:
    """UWP/XAML windows ignore posted client mouse messages; use real input there."""

    process = str(info.get("process") or "").strip().lower()
    cls = str(info.get("class") or "").strip().lower()
    return process in _MODERN_PROCESSES or cls in _MODERN_WINDOW_CLASSES or cls.startswith("winui")


def _target_tag(info: dict[str, Any]) -> str:
    return "%s/%s" % (info.get("process") or "?", info.get("class") or "?")


class _WindowPointer:
    """Send client-area mouse messages without repositioning the system pointer.

    A click on the title bar or a resize border is a window-manager gesture, not
    a client click: activate the window there (double-click on the caption
    maximizes/restores it) instead of failing with a window_chrome error.
    """

    def __init__(self, x: int, y: int, *, activate: bool = False, allow_chrome: bool = False):
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.WindowFromPoint.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SendMessageTimeoutW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
        ]
        u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        self.u = u
        self.hwnd = int(u.WindowFromPoint(wintypes.POINT(x, y)) or 0)
        if not self.hwnd:
            raise ActionError("没有找到目标窗口", kind="window_not_found")
        self.target = _window_details(self.hwnd)
        if self.target.get("pid") == os.getpid():
            raise InputInterrupted("操作位置被 Superdive 遮挡，请移开悬浮条后继续")
        self.target["elevated"] = _is_process_elevated(self.target["pid"])
        self.root = int(u.GetAncestor(self.hwnd, 2) or self.hwnd)  # GA_ROOT
        self.root_details = _window_details(self.root) if self.root and self.root != self.hwnd else self.target
        self.real_mouse = _is_modern_target(self.target) or _is_modern_target(self.root_details)
        self.non_client = False
        self.chrome_kind = ""
        point = self.client(x, y)
        bounds = wintypes.RECT()
        in_client = bool(u.GetClientRect(self.hwnd, ctypes.byref(bounds))) and (
                0 <= point.x < bounds.right and 0 <= point.y < bounds.bottom)
        if not in_client:
            if not allow_chrome:
                raise ActionError(
                    "虚拟鼠标不支持系统标题栏和窗口边框",
                    kind="window_chrome",
                    hint="这个位置属于标题栏、边框或滚动条；请点击窗口内部的内容区域。",
                    target=self.target,
                )
            kind = _chrome_kind(self._chrome_hit(x, y))
            if not kind:
                raise ActionError(
                    "虚拟鼠标不支持标题栏按钮、滚动条或窗口边框",
                    kind="window_chrome",
                    hint="这个位置属于标题栏按钮、滚动条等系统控件；目前只支持标题栏空白处和边框点击来聚焦或最大化窗口。",
                    target=self.target,
                )
            self.non_client = True
            self.chrome_kind = kind
            return
        if activate:
            root = self.root
            u.GetForegroundWindow.restype = wintypes.HWND
            if root and u.GetForegroundWindow() != root:
                ctypes.set_last_error(0)
                if not u.SetForegroundWindow(root):
                    winerror = int(ctypes.get_last_error()) or None
                    raise ActionError(
                        "无法激活目标窗口，已取消点击%s" % ("（WinError %s）" % winerror if winerror else ""),
                        kind="focus_failed",
                        hint="目标窗口没有拿到前台焦点；请先手动点到该窗口，再重试。",
                        target=self.target,
                        winerror=winerror,
                    )

    def _chrome_hit(self, x: int, y: int) -> int:
        """Ask the root window what non-client part is under the screen point."""

        result = ctypes.c_size_t(0)
        lparam = ((int(y) & 0xffff) << 16) | (int(x) & 0xffff)
        try:
            ok = self.u.SendMessageTimeoutW(
                self.root, 0x0084, 0, lparam, 0x0002, 120, ctypes.byref(result),
            )  # WM_NCHITTEST, SMTO_ABORTIFHUNG
        except Exception:
            return 0
        return int(result.value) if ok else 0

    def _activate_chrome(self) -> None:
        if not _activate_window(self.root):
            raise ActionError(
                "无法激活目标窗口，已取消标题栏点击",
                kind="focus_failed",
                hint="目标窗口没有拿到前台焦点；请先手动点到该窗口，再重试。",
                target=self.target,
            )

    def chrome_click(self, count: int = 1) -> str:
        title = str(self.target.get("title") or "目标窗口")
        if count > 1 and self.chrome_kind == "caption":
            self.u.IsZoomed.argtypes = [wintypes.HWND]
            self.u.IsZoomed.restype = wintypes.BOOL
            self.u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            self.u.ShowWindow.restype = wintypes.BOOL
            maximized = bool(self.u.IsZoomed(self.root))
            self.u.ShowWindow(self.root, 9 if maximized else 3)  # SW_RESTORE / SW_MAXIMIZE
            self._activate_chrome()
            return ("restored" if maximized else "maximized") + " window %r via title bar" % title
        self._activate_chrome()
        return "activated window %r via title bar/border (no client click sent)" % title

    def client(self, x, y):
        pt = wintypes.POINT(x, y)
        if not self.u.ScreenToClient(self.hwnd, ctypes.byref(pt)):
            raise ActionError("无法换算窗口坐标")
        return pt

    def send(self, msg, x, y, flags=0):
        if msg != 0x020A:  # WM_MOUSEWHEEL uses screen coordinates
            pt = self.client(x, y)
            x, y = pt.x, pt.y
        packed = (x & 0xffff) | ((y & 0xffff) << 16)
        ctypes.set_last_error(0)
        if not self.u.PostMessageW(self.hwnd, msg, flags, packed):
            raise _post_message_error(self.target, int(ctypes.get_last_error()) or None)


def _real_mouse_move(x: int, y: int) -> None:
    """Move the physical pointer using normalized virtual-desktop coordinates."""

    user32 = ctypes.windll.user32
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    left = int(user32.GetSystemMetrics(76))
    top = int(user32.GetSystemMetrics(77))
    width = max(1, int(user32.GetSystemMetrics(78)))
    height = max(1, int(user32.GetSystemMetrics(79)))
    nx = int(round((x - left) * 65535 / max(1, width - 1)))
    ny = int(round((y - top) * 65535 / max(1, height - 1)))
    _send_inputs([_mouse_input(
        _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, nx, ny,
    )])


def _check_pointer(x: int, y: int, hwnd: int, stop_event: Any) -> None:
    check_input(stop_event)
    u = ctypes.windll.user32
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.WindowFromPoint.restype = wintypes.HWND
    pos = wintypes.POINT()
    if (not u.GetCursorPos(ctypes.byref(pos)) or abs(pos.x-x) > 2 or abs(pos.y-y) > 2
            or u.WindowFromPoint(pos) != hwnd):
        raise InputInterrupted("鼠标或目标窗口已移动，请检查后继续")


def _real_mouse_click(x: int, y: int, count: int = 1, *, stop_event=None, hwnd=None) -> None:
    """Click like a person would; required by UWP/XAML windows that ignore posted messages."""

    check_input(stop_event)
    _real_mouse_move(x, y)
    time.sleep(0.06)
    for index in range(count):
        check_input(stop_event)
        if hwnd:
            _check_pointer(x, y, hwnd, stop_event)
        _send_inputs([_mouse_input(_MOUSEEVENTF_LEFTDOWN)])
        try:
            time.sleep(0.035)
        finally:
            _send_inputs([_mouse_input(_MOUSEEVENTF_LEFTUP)])
        if index + 1 < count:
            time.sleep(0.08)


def _real_mouse_scroll(x: int, y: int, amount: int, *, stop_event=None, hwnd=None) -> None:
    check_input(stop_event)
    _real_mouse_move(x, y)
    time.sleep(0.04)
    check_input(stop_event)
    if hwnd:
        _check_pointer(x, y, hwnd, stop_event)
    _send_inputs([_mouse_input(_MOUSEEVENTF_WHEEL, 0, 0, int(amount) * 120)])


def _click(x: int, y: int, count: int = 1, *, force_real: bool = False,
           learned_roots: set[int] | None = None, stop_event=None) -> str:
    check_input(stop_event)
    target = _WindowPointer(x, y, activate=True, allow_chrome=True)
    check_input(stop_event)
    if getattr(target, "non_client", False) is True:
        return target.chrome_click(count)
    tag = _target_tag(getattr(target, "target", {}) or {})
    known_modern = getattr(target, "real_mouse", False) is True
    root = int(getattr(target, "root", 0) or 0)
    learned = bool(learned_roots and root in learned_roots)
    if force_real or known_modern or learned:
        checks = {"stop_event": stop_event, "hwnd": target.hwnd} if stop_event is not None else {}
        _real_mouse_click(x, y, count, **checks)
        if learned_roots is not None and root:
            learned_roots.add(root)
        mode = "real mouse fallback" if force_real and not known_modern and not learned else "real mouse"
        return "clicked screen (%d, %d)%s via %s [%s]" % (
            x, y, " twice" if count > 1 else "", mode, tag,
        )
    target.send(0x0200, x, y)
    for i in range(count):
        check_input(stop_event)
        target.send(0x0203 if i else 0x0201, x, y, 1)
        try:
            time.sleep(0.035)
        finally:
            target.send(0x0202, x, y)
        if count > 1:
            time.sleep(0.07)
    return "clicked screen (%d, %d)%s via virtual mouse [%s]" % (
        x, y, " twice" if count > 1 else "", tag,
    )


def _drag(x1: int, y1: int, x2: int, y2: int, stop_event=None) -> None:
    target = _WindowPointer(x1, y1, activate=True)
    check_input(stop_event)
    target.send(0x0200, x1, y1)
    x, y = x1, y1
    check_input(stop_event)
    target.send(0x0201, x1, y1, 1)
    try:
        for i in range(1, 15):
            check_input(stop_event)
            x, y = round(x1 + (x2-x1)*i/14), round(y1 + (y2-y1)*i/14)
            target.send(0x0200, x, y, 1)
            time.sleep(0.015)
    finally:
        target.send(0x0202, x, y)


def _key_down(vk: int) -> None:
    _send_inputs([_keyboard_input(vk=vk)])


def _key_up(vk: int) -> None:
    _send_inputs([_keyboard_input(vk=vk, flags=_KEYEVENTF_KEYUP)])


def _press_combo(keys: list[str], stop_event=None, focus: InputFocus | None = None) -> None:
    vks = [_vk_for(name) for name in keys]
    held = []
    try:
        for vk in vks:
            check_input(stop_event, focus)
            _key_down(vk)
            held.append(vk)
            time.sleep(0.02)
    finally:
        failed = None
        for vk in reversed(held):
            try:
                _key_up(vk)
            except OSError as exc:
                failed = exc
        if failed:
            raise failed


def _type_text(text: str, stop_event=None, focus: InputFocus | None = None) -> None:
    for index, char in enumerate(text):
        # One SendInput batch per character, including surrogate pairs and key-up.
        batch = []
        if char in "\n\r\t":
            vk = _VK_TAB if char == "\t" else _VK_RETURN
            batch = [_keyboard_input(vk=vk), _keyboard_input(vk=vk, flags=_KEYEVENTF_KEYUP)]
        else:
            units = char.encode("utf-16-le")
            for offset in range(0, len(units), 2):
                unit = int.from_bytes(units[offset:offset + 2], "little")
                batch.extend((
                    _keyboard_input(scan=unit, flags=_KEYEVENTF_UNICODE),
                    _keyboard_input(scan=unit, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP),
                ))
        try:
            check_input(stop_event, focus)
        except InputInterrupted as exc:
            raise InputInterrupted(f"已输入 {index}/{len(text)} 个字符，{exc}", typed=index) from exc
        _send_inputs(batch)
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
        self._real_mouse_roots: set[int] = set()

    def _learned_roots(self) -> set[int]:
        roots = getattr(self, "_real_mouse_roots", None)
        if not isinstance(roots, set):
            roots = set()
            self._real_mouse_roots = roots
        return roots

    def execute_real_mouse(self, action: dict[str, Any], frame: Frame,
                           stop_event: Any = None) -> str:
        """One fallback click after virtual clicks were proven ineffective."""

        name = action.get("action")
        if name not in ("click", "double_click"):
            raise ActionError("real-mouse retry only supports click/double_click")
        check_input(stop_event)
        x, y = scale_point(action["x"], action["y"], frame)
        return _click(x, y, count=2 if name == "double_click" else 1,
                      force_real=True, learned_roots=self._learned_roots(), stop_event=stop_event)

    def execute(self, action: dict[str, Any], frame: Frame, stop_event: Any = None) -> str:
        name = action["action"]
        # Focus is essential for typing/keys; mouse clicks and launches choose
        # their target by window/point and are already checked by the loop.
        # Requiring the old foreground handle here made a first click after
        # submitting from Superdive's own entry falsely fail as "focus switched".
        check_input(stop_event, frame.focus if name in ("type", "key") else None)
        if name == "done":
            raise ActionError("done actions do not execute")
        if name in ("click", "double_click"):
            x, y = scale_point(action["x"], action["y"], frame)
            return _click(x, y, count=2 if name == "double_click" else 1,
                          learned_roots=self._learned_roots(), stop_event=stop_event)
        if name == "draw":
            parts = []
            if action.get("clear"):
                parts.append("cleared the whiteboard")
            if action.get("svg"):
                parts.append("added a drawing layer")
            if action.get("note"):
                parts.append("shown an explanation card")
            return "; ".join(parts) + " on Superdive's transparent overlay (underlying apps untouched)"
        if name == "move":
            x, y = scale_point(action["x"], action["y"], frame)
            _WindowPointer(x, y).send(0x0200, x, y)
            return "moved pointer to screen (%d, %d)" % (x, y)
        if name == "drag":
            x1, y1 = scale_point(action["from_x"], action["from_y"], frame)
            x2, y2 = scale_point(action["to_x"], action["to_y"], frame)
            _drag(x1, y1, x2, y2, stop_event)
            return "dragged screen (%d, %d) -> (%d, %d)" % (x1, y1, x2, y2)
        if name == "type":
            _type_text(action["text"], stop_event, frame.focus)
            return "typed %d characters" % len(action["text"])
        if name == "key":
            _press_combo(action["keys"], stop_event, frame.focus)
            return "pressed " + "+".join(action["keys"])
        if name == "launch":
            if _is_windows_settings_query(action["app"]):
                return _launch_windows_settings(stop_event)
            shortcut = find_start_menu_shortcut(action["app"], stop_event=stop_event)
            check_input(stop_event, frame.focus)
            if shortcut is None:
                raise ActionError("no Start-menu shortcut matches %r (try a shorter app name such as 'WPS Office')" % action["app"])
            before = {w["hwnd"] for w in _list_candidate_windows()}
            check_input(stop_event, frame.focus)
            try:
                os.startfile(str(shortcut))  # type: ignore[attr-defined]
            except OSError as exc:
                raise OSError("could not launch shortcut %s: %s" % (shortcut.name, exc)) from exc
            target = _wait_for_launched_window(before, action["app"], stop_event=stop_event)
            check_input(stop_event)
            if target is not None:
                focused = _activate_window(target["hwnd"])
                if focused:
                    return "launched Start-menu shortcut %s and focused window %r" % (shortcut.name, target["title"])
                return "launched Start-menu shortcut %s; window %r was found but could not be focused" % (
                    shortcut.name, target["title"])
            _sleep_interruptible(0.35, stop_event)
            return "launched Start-menu shortcut %s (no visible app window became available yet)" % shortcut.name
        if name == "scroll":
            if "x" in action and "y" in action:
                x, y = scale_point(action["x"], action["y"], frame)
            else:
                x, y = frame.cursor
            pointer = _WindowPointer(x, y)
            check_input(stop_event, frame.focus)
            root = int(getattr(pointer, "root", 0) or 0)
            if getattr(pointer, "real_mouse", False) is True or root in self._learned_roots():
                checks = {"stop_event": stop_event, "hwnd": pointer.hwnd} if stop_event is not None else {}
                _real_mouse_scroll(x, y, action["amount"], **checks)
                return "scrolled %s %d notch(es) via real mouse" % (
                    "up" if action["amount"] > 0 else "down", abs(action["amount"]),
                )
            pointer.send(0x020A, x, y, ((action["amount"] * 120) & 0xffff) << 16)
            return "scrolled %s %d notch(es)" % ("up" if action["amount"] > 0 else "down", abs(action["amount"]))
        if name == "wait":
            interrupted = _sleep_interruptible(action["seconds"], stop_event)
            return "interrupted during wait" if interrupted else "waited %.2fs" % action["seconds"]
        raise ActionError(f"unsupported action {name!r}")
