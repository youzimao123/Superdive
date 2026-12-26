"""Windows screen capture and a small background frame sampler.

The sampler keeps only the newest JPEG frame in memory. Nothing is written to disk
unless the caller explicitly asks to keep a frame for debugging.
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import os
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image, ImageGrab

_DPI_READY = False


def enable_dpi_awareness() -> None:
    """Make screenshots and cursor coordinates use the same physical pixel space."""

    global _DPI_READY
    if _DPI_READY:
        return
    _DPI_READY = True
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def _cursor_pos() -> tuple[int, int]:
    if os.name != "nt":
        return (0, 0)
    point = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
        return (int(point.x), int(point.y))
    return (0, 0)


def _screen_size() -> tuple[int, int]:
    if os.name != "nt":
        return (0, 0)
    user32 = ctypes.windll.user32
    return (int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("active", wintypes.HWND), ("focus", wintypes.HWND),
        ("capture", wintypes.HWND), ("menu", wintypes.HWND),
        ("move_size", wintypes.HWND), ("caret", wintypes.HWND),
        ("caret_rect", wintypes.RECT),
    ]


@dataclass(frozen=True)
class InputFocus:
    window: int
    control: int
    pid: int


def input_focus() -> InputFocus:
    """Identify the foreground app and its focused child, without stealing focus."""
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GuiThreadInfo)]
    window = u.GetForegroundWindow()
    pid = wintypes.DWORD()
    tid = u.GetWindowThreadProcessId(window, ctypes.byref(pid)) if window else 0
    info = _GuiThreadInfo()
    info.cbSize = ctypes.sizeof(info)
    if not tid or not u.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return InputFocus(0, 0, 0)
    return InputFocus(int(window), int(info.focus or 0), int(pid.value))


@dataclass(frozen=True)
class Frame:
    """One sampled frame of the primary desktop."""

    index: int
    captured_at: float
    width: int
    height: int
    screen_width: int
    screen_height: int
    cursor: tuple[int, int]
    digest: str
    jpeg: bytes
    focus: InputFocus | None = None

    def pointer_in_screenshot(self) -> tuple[int, int]:
        """Return the pointer position in screenshot pixel coordinates."""

        if self.screen_width <= 0 or self.screen_height <= 0:
            return (0, 0)
        px = round(self.cursor[0] * self.width / self.screen_width)
        py = round(self.cursor[1] * self.height / self.screen_height)
        return (max(0, min(self.width - 1, px)), max(0, min(self.height - 1, py)))


def capture_once(index: int = 0, max_width: int = 1280, jpeg_quality: int = 70) -> Frame:
    """Capture the primary screen once as a resized JPEG frame."""

    if os.name != "nt":
        raise RuntimeError("Superdive MVP only supports Windows screen capture.")
    enable_dpi_awareness()
    focus = input_focus()
    image = ImageGrab.grab(all_screens=False)
    if input_focus() != focus:
        raise RuntimeError("截屏时前台窗口或焦点切换，正在重新观察")
    if image.mode != "RGB":
        image = image.convert("RGB")
    screen_width, screen_height = _screen_size()
    if image.width > max_width:
        ratio = max_width / float(image.width)
        new_height = max(1, round(image.height * ratio))
        image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=jpeg_quality)
    jpeg = buffer.getvalue()
    return Frame(
        index=index,
        captured_at=time.time(),
        width=image.width,
        height=image.height,
        screen_width=screen_width or image.width,
        screen_height=screen_height or image.height,
        cursor=_cursor_pos(),
        digest=hashlib.blake2b(jpeg, digest_size=8).hexdigest(),
        jpeg=jpeg,
        focus=focus,
    )


class ScreenSampler:
    """Background thread that samples the screen at `fps` and keeps the latest frame."""

    def __init__(self, fps: float = 2.0, max_width: int = 1280, jpeg_quality: int = 70):
        self.fps = max(0.1, min(float(fps), 10.0))
        self.max_width = int(max_width)
        self.jpeg_quality = int(jpeg_quality)
        self._cond = threading.Condition()
        self._latest: Frame | None = None
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: str | None = None
        self._cancel: threading.Event | None = None

    def bind_stop_event(self, event: threading.Event) -> None:
        self._cancel = event

    def current_frame(self) -> Frame:
        """One local check immediately before input. Never injected into the sampler queue."""
        return capture_once(self._seq, self.max_width, self.jpeg_quality)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="superdive-capture", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        interval = 1.0 / self.fps
        next_sample = time.monotonic()
        while not self._stop.is_set():
            try:
                with self._cond:
                    seq = self._seq + 1
                frame = capture_once(seq, self.max_width, self.jpeg_quality)
                with self._cond:
                    self._seq = max(self._seq, seq)
                    self._latest = frame
                    self._error = None
                    self._cond.notify_all()
            except Exception as exc:  # keep the sampler alive; surface the last error
                with self._cond:
                    self._error = f"{type(exc).__name__}: {exc}"
                    self._cond.notify_all()
                self._stop.wait(min(0.5, interval))
            next_sample += interval
            delay = next_sample - time.monotonic()
            if delay < 0:
                next_sample = time.monotonic()
                delay = 0.0
            self._stop.wait(delay)

    def latest(self, after_seq: int | None = None, timeout: float = 5.0,
               not_before: float | None = None) -> Frame | None:
        """Return the newest frame.

        Wait until the frame is newer than after_seq and (optionally) was captured at or
        after not_before. The latter lets the loop skip frames taken while an animation
        (Start menu, menu, page transition) is still in progress.
        """

        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while True:
                if self._stop.is_set() or (self._cancel is not None and self._cancel.is_set()):
                    return None
                frame = self._latest
                if (frame is not None
                        and (after_seq is None or frame.index > after_seq)
                        and (not_before is None or frame.captured_at >= not_before)):
                    return frame
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(min(remaining, 0.03) if self._cancel is not None else remaining)

    @property
    def last_error(self) -> str | None:
        with self._cond:
            return self._error

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
