"""Click-through, capture-excluded Windows overlay. All inputs use physical pixels."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget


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


def draw_pointer(painter: QPainter, tip: QPointF) -> None:
    """Rounded black pointer with a white keyline and a soft drop shadow."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(tip)
    path = QPainterPath()
    path.moveTo(0.1, 3.1)
    path.cubicTo(-0.5, 0.8, 0.9, -0.5, 3.1, 0.1)
    path.lineTo(20.1, 5.1)
    path.cubicTo(23.6, 6.1, 23.7, 9.8, 20.4, 11.2)
    path.lineTo(15.6, 13.1)
    path.quadTo(13.8, 13.8, 13.1, 15.6)
    path.lineTo(11.2, 20.4)
    path.cubicTo(9.8, 23.7, 6.1, 23.6, 5.1, 20.1)
    path.closeSubpath()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for width, opacity in ((8, 10), (6, 16), (4, 35)):
        painter.setPen(QPen(QColor(0, 0, 0, opacity), width))
        painter.drawPath(path.translated(0, 1.3))
    painter.setPen(QPen(QColor("#FFFFFF"), 1.45))
    painter.setBrush(QColor("#08080A"))
    painter.drawPath(path)
    painter.restore()


class ObservationOverlay(QWidget):
    """The window border and the agent pointer never take focus or accept clicks."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setGeometry(QApplication.primaryScreen().geometry())
        self.border: QRectF | None = None
        self.point: QPointF | None = None
        self.capture_excluded = False
        self._timer = QTimer(self, interval=170)
        self._timer.timeout.connect(self._poll)
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(170)
        self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._motion.valueChanged.connect(self._place)

    def _poll(self):
        dpr = self.devicePixelRatioF()
        raw = external_foreground_rect(round(self.width() * dpr), round(self.height() * dpr))
        if raw:
            x1, y1, x2, y2 = raw
            rect = QRectF(x1/dpr, y1/dpr, (x2-x1)/dpr, (y2-y1)/dpr)
            if rect != self.border:
                self.border = rect
                self.update()

    def show_for_session(self):
        self.setGeometry(QApplication.primaryScreen().geometry())
        self.show()
        if os.name == "nt":
            self.capture_excluded = bool(_user32.SetWindowDisplayAffinity(int(self.winId()), 0x11))
        self._poll()
        self._timer.start()

    def hide_for_session(self):
        self._timer.stop()
        self._motion.stop()
        self.hide()
        self.point = None
        self.border = None

    def show_agent_cursor(self, screen_x: int, screen_y: int):
        if not self.isVisible():
            return
        dpr = self.devicePixelRatioF()
        target = QPointF(min(self.width()-1, max(0, screen_x / dpr)),
                         min(self.height()-1, max(0, screen_y / dpr)))
        self._motion.stop()
        if self.point is None or self.point == target or not QApplication.isEffectEnabled(Qt.UIEffect.UI_AnimateMenu):
            self._place(target)
            return
        self._motion.setStartValue(self.point)
        self._motion.setEndValue(target)
        self._motion.start()

    def _place(self, point):
        for pos in (self.point, point):
            if pos is not None:
                self.update(QRectF(pos.x()-6, pos.y()-6, 38, 38).toAlignedRect())
        self.point = point

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        limit = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        rect = self.border.adjusted(-3, -3, 3, 3).intersected(limit) if self.border else limit
        if not event.rect().isEmpty() and not rect.adjusted(6, 6, -6, -6).contains(QRectF(event.rect())):
            for width, color in ((7, QColor(41, 140, 255, 41)), (2.2, QColor(33, 128, 255, 230)),
                                 (.75, QColor(162, 226, 255))):
                p.setPen(QPen(color, width))
                p.drawRoundedRect(rect, 11, 11)
        if self.point is not None:
            draw_pointer(p, self.point)
