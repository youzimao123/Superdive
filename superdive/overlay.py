"""A click-through Skydive-style observation border and an agent-owned cursor.

The overlay is visible on the desktop but excluded from Superdive's own screen
captures (WDA_EXCLUDEFROMCAPTURE), so the planner never sees our annotation
layer. If the OS/driver ignores capture exclusion the overlay still works; it
is just visible in screenshots.
"""

from __future__ import annotations

import ctypes
import os
import tkinter as tk
from ctypes import wintypes
from tkinter import font as tkfont

ACCENT = "#3B82F6"
ACCENT_LIGHT = "#93C5FD"
INK = "#0B1220"


def _top_level_hwnd(window: tk.Wm) -> int:
    """Return the outermost Win32 ancestor of a Tk window handle."""

    hwnd = int(window.winfo_id())
    user32 = ctypes.windll.user32
    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    for _ in range(6):
        parent = user32.GetParent(hwnd)
        if not parent:
            break
        hwnd = int(parent)
    return hwnd


if os.name == "nt":
    _user32 = ctypes.windll.user32
    _dwmapi = ctypes.windll.dwmapi
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _user32.SetWindowLongW.restype = ctypes.c_long
    _dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def external_foreground_rect(width: int, height: int, own_pid: int | None = None) -> tuple[int, int, int, int] | None:
    """Bounds of the foreground window when it belongs to another process."""

    if os.name != "nt":
        return None
    own_pid = os.getpid() if own_pid is None else own_pid
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if int(pid.value) == own_pid or not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
        return None
    cls = ctypes.create_unicode_buffer(128)
    _user32.GetClassNameW(hwnd, cls, 128)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"):
        return None
    rect = wintypes.RECT()
    result = _dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))  # extended frame bounds
    if result != 0:
        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
    x1, y1, x2, y2 = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(width, x2), min(height, y2)
    if x2 - x1 < 60 or y2 - y1 < 40:
        return None
    return (x1, y1, x2, y2)


class ObservationOverlay:
    """Topmost transparent canvas: observation border + the agent's own cursor."""

    TRANSPARENT_KEY = "#010203"

    def __init__(self, root: tk.Tk, family: str) -> None:
        self.root = root
        self.family = family
        self.width = int(root.winfo_screenwidth())
        self.height = int(root.winfo_screenheight())
        self._last_rect: tuple[int, int, int, int] | None = None
        self._drawn_rect: tuple[int, int, int, int] | None = None
        self._visible = False
        self._transparent = False
        self._capture_excluded = False
        self._cursor: tuple[int, int] | None = None
        self._closed = False

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.geometry("%dx%d+0+0" % (self.width, self.height))
        try:
            self.win.configure(bg=self.TRANSPARENT_KEY)
            self.win.attributes("-transparentcolor", self.TRANSPARENT_KEY)
            self._transparent = True
        except tk.TclError:
            # Without click-through support an opaque full-screen overlay would block input.
            self.win.destroy()
            self.win = None  # type: ignore[assignment]
            self.canvas = None  # type: ignore[assignment]
            return
        self.canvas = tk.Canvas(
            self.win, width=self.width, height=self.height, bg=self.TRANSPARENT_KEY,
            highlightthickness=0, bd=0,
        )
        self.canvas.pack(fill="both", expand=True)
        self._label_font = tkfont.Font(family=family, size=-12, weight="bold")
        self._label_text = "SUPERDIVE  ·  正在观察"
        self.win.update_idletasks()
        self._make_click_through()
        self.set_capturable(False)
        self.root.after(160, self._poll_foreground)

    # ----------------------------------------------------------- capture mode
    def _make_click_through(self) -> None:
        """Never intercept pointer input or take foreground focus (WS_EX_TRANSPARENT/NOACTIVATE)."""

        if self.win is None or os.name != "nt":
            return
        try:
            hwnd = _top_level_hwnd(self.win)
            gwl_exstyle = -20
            style = int(_user32.GetWindowLongW(hwnd, gwl_exstyle))
            style |= 0x00000020  # WS_EX_TRANSPARENT
            style |= 0x00080000  # WS_EX_LAYERED
            style |= 0x00000080  # WS_EX_TOOLWINDOW
            style |= 0x08000000  # WS_EX_NOACTIVATE
            _user32.SetWindowLongW(hwnd, gwl_exstyle, style)
        except Exception:
            pass

    def _set_affinity(self, enabled: bool) -> None:
        if self.win is None or os.name != "nt":
            return
        try:
            hwnd = _top_level_hwnd(self.win)
            ok = bool(_user32.SetWindowDisplayAffinity(hwnd, 0x11 if enabled else 0))  # WDA_EXCLUDEFROMCAPTURE
            self._capture_excluded = bool(enabled and ok)
        except Exception:
            self._capture_excluded = False

    def set_capturable(self, capturable: bool) -> None:
        """Test helper: lift capture exclusion so a screenshot can include the overlay."""
        self._set_affinity(not capturable)

    @property
    def available(self) -> bool:
        return self.win is not None and self._transparent

    # ----------------------------------------------------------- foreground
    def _poll_foreground(self) -> None:
        if self._closed:
            return
        try:
            rect = external_foreground_rect(self.width, self.height)
            if rect is not None and rect != self._last_rect:
                self._last_rect = rect
                if self._visible:
                    self._draw_border(force=True)
            self.root.after(170, self._poll_foreground)
        except tk.TclError:
            pass
        except Exception:
            try:
                self.root.after(400, self._poll_foreground)
            except tk.TclError:
                pass

    def show_for_session(self) -> None:
        if not self.available or self._closed:
            return
        rect = external_foreground_rect(self.width, self.height)
        if rect is not None:
            self._last_rect = rect
        self._visible = True
        self._drawn_rect = None
        try:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.lift()
            self._draw_border(force=True)
        except tk.TclError:
            pass

    def hide_for_session(self) -> None:
        self._visible = False
        self._cursor = None
        self._drawn_rect = None
        if not self.available or self._closed:
            return
        try:
            self.canvas.delete("all")
            self.win.withdraw()
        except tk.TclError:
            pass

    def raise_overlay(self) -> None:
        """Re-assert topmost stacking before a session (the top bar is lifted by its owner)."""
        if self._visible and self.available:
            try:
                self.win.lift()
            except tk.TclError:
                pass

    # --------------------------------------------------------------- drawing
    def _draw_border(self, force: bool = False) -> None:
        if not self._visible or not self.available:
            return
        rect = self._last_rect or (10, 70, self.width - 10, self.height - 10)
        if not force and rect == self._drawn_rect:
            return
        self._drawn_rect = rect
        c = self.canvas
        try:
            c.delete("obs")
            x1, y1, x2, y2 = rect
            pad = 5
            left, top = max(2, x1 - pad), max(2, y1 - pad)
            right, bottom = min(self.width - 2, x2 + pad), min(self.height - 2, y2 + pad)
            c.create_rectangle(left - 2, top - 2, right + 2, bottom + 2, outline="#1E40AF", width=3, tags="obs")
            c.create_rectangle(left, top, right, bottom, outline="#60A5FA", width=2, tags="obs")
            # Tiny corner ticks make the frame read as an active observation window.
            tick = 22
            for (ax, ay, bx, by) in (
                (left, top, left + tick, top), (left, top, left, top + tick),
                (right, top, right - tick, top), (right, top, right, top + tick),
                (left, bottom, left + tick, bottom), (left, bottom, left, bottom - tick),
                (right, bottom, right - tick, bottom), (right, bottom, right, bottom - tick),
            ):
                c.create_line(ax, ay, bx, by, fill="#E0F2FE", width=3, tags="obs")
            text_w = self._label_font.measure(self._label_text) + 22
            text_x = min(max(left + 10, 12), max(12, right - text_w - 8))
            text_y = top + 9 if top < 40 else top - 31
            text_y = max(6, text_y)
            c.create_rectangle(text_x, text_y, text_x + text_w, text_y + 24, fill=INK, outline="#3B82F6", tags="obs")
            c.create_oval(text_x + 8, text_y + 9, text_x + 14, text_y + 15, fill="#22C55E", outline="", tags="obs")
            c.create_text(text_x + 20, text_y + 12, text=self._label_text, anchor="w", fill="#E0F2FE",
                          font=self._label_font, tags="obs")
            if self._cursor is not None:
                self._draw_cursor()
        except tk.TclError:
            pass

    def _draw_cursor(self) -> None:
        if self._cursor is None or not self._visible or not self.available:
            return
        c = self.canvas
        x, y = self._cursor
        try:
            c.delete("agent")
            outline = [(0, 0), (0, 27), (7, 21), (12, 33), (17, 31), (12, 19), (22, 19)]
            polygon = [(x + px, y + py) for px, py in outline]
            # Soft target ring plus an outlined arrow that stays legible on any app.
            c.create_oval(x - 20, y - 20, x + 20, y + 20, outline="#38BDF8", width=2, tags="agent")
            c.create_oval(x - 27, y - 27, x + 27, y + 27, outline="#1D4ED8", width=1, tags="agent")
            c.create_polygon(polygon, fill=INK, outline="#0F172A", width=5, tags="agent")
            c.create_polygon(polygon, fill="#38BDF8", outline="#FFFFFF", width=2, tags="agent")
        except tk.TclError:
            pass

    def show_agent_cursor(self, screen_x: int, screen_y: int) -> None:
        """Place the visual agent cursor at a primary-screen pixel (clipped to bounds)."""

        if not self._visible or not self.available:
            return
        self._cursor = (max(0, min(self.width - 1, int(screen_x))), max(0, min(self.height - 1, int(screen_y))))
        self._draw_cursor()

    def destroy(self) -> None:
        self._closed = True
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
