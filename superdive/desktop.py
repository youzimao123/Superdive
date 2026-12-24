"""Windows desktop integration: global summon hotkey and notification-area icon."""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from typing import Any, Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 0x5344  # 'SD'


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", _POINT),
    ]


class HotkeyListener:
    """Register a system-wide key chord in a tiny message-loop thread.

    RegisterHotKey is thread-affine, so the thread that registers also pumps
    WM_HOTKEY. The callback must be thread-safe (the GUI uses a queue).
    """

    DEFAULT_COMBOS = (
        (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x20, "Ctrl+Shift+Space"),
        (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x20, "Ctrl+Alt+Space"),
    )

    def __init__(self, callback: Callable[[], None], combos: tuple[tuple[int, int, str], ...] | None = None) -> None:
        self.callback = callback
        self.combos = combos or self.DEFAULT_COMBOS
        self.label: str | None = None
        self.error: int | None = None
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()

    @property
    def active(self) -> bool:
        return bool(self.label) and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if os.name != "nt":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="superdive-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)

    def _run(self) -> None:
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            self._thread_id = int(kernel32.GetCurrentThreadId())
            for modifiers, vk, label in self.combos:
                if user32.RegisterHotKey(None, HOTKEY_ID, int(modifiers), int(vk)):
                    self.label = label
                    break
            else:
                self.error = int(kernel32.GetLastError())
                self._ready.set()
                return
            self._ready.set()
            msg = _MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if int(msg.message) == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                    try:
                        self.callback()
                    except Exception:
                        pass
            user32.UnregisterHotKey(None, HOTKEY_ID)
        except Exception as exc:  # keep the GUI usable without a global shortcut
            self.error = -1
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
            self._ready.set()

    def trigger(self) -> bool:
        """Test helper: post the registered hotkey message to our message loop."""
        if os.name != "nt" or not self.active or not self._thread_id:
            return False
        return bool(ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_HOTKEY, HOTKEY_ID, 0))

    def stop(self) -> None:
        thread = self._thread
        thread_id = self._thread_id
        self._thread = None
        self._thread_id = None
        self.label = None
        if os.name == "nt" and thread is not None and thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=1.5)


class TrayIcon:
    """Best-effort notification-area icon backed by pystray."""

    def __init__(
        self,
        image: Any,
        title: str,
        *,
        on_open: Callable[[], None],
        on_summon: Callable[[], None],
        on_reset_consent: Callable[[], None],
        on_quit: Callable[[], None],
        hotkey_label: str | None = None,
    ) -> None:
        self.icon: Any = None
        self.error: str | None = None
        self._pystray: Any = None
        try:
            import pystray
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            return

        def wrap(callback: Callable[[], None]):
            def handler(_icon: Any, _item: Any) -> None:
                try:
                    callback()
                except Exception:
                    pass

            return handler

        summon = "唤起顶部小框" + ("  " + hotkey_label if hotkey_label else "")
        menu = pystray.Menu(
            pystray.MenuItem("打开 Superdive 主窗口", wrap(on_open), default=True),
            pystray.MenuItem(summon, wrap(on_summon)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("重置控制授权…", wrap(on_reset_consent)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 Superdive", wrap(on_quit)),
        )
        self._pystray = pystray
        self.icon = pystray.Icon("superdive", image, title, menu)

    @property
    def available(self) -> bool:
        return self.icon is not None

    def start(self) -> None:
        if self.icon is None:
            return
        try:
            self.icon.run_detached()
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self.icon = None

    def stop(self) -> None:
        icon, self.icon = self.icon, None
        if icon is None:
            return
        try:
            icon.stop()
        except Exception:
            pass
