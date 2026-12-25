"""Click-through, capture-excluded Windows overlay. All inputs use physical pixels."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, QTimer, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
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
        self.board_renderers: list[QSvgRenderer] = []
        self.board_note = ""
        self.board_title = ""
        self.board_box: tuple[float, float, float] | None = None
        self.board_frame: tuple[int, int] | None = None
        self.capture_excluded = False
        self._observing = False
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
        self._observing = True
        if os.name == "nt":
            self.capture_excluded = bool(_user32.SetWindowDisplayAffinity(int(self.winId()), 0x11))
        self._poll()
        self._timer.start()

    def has_board(self) -> bool:
        return bool(self.board_renderers or self.board_note.strip() or self.board_title.strip())

    def _clear_board_state(self):
        self.board_renderers.clear()
        self.board_note = ""
        self.board_title = ""
        self.board_box = None
        self.board_frame = None

    def apply_draw(self, action: dict, frame) -> None:
        """Apply a validated draw action from the model on the UI thread."""

        frame_w = max(1, int(getattr(frame, "width", self.width())))
        frame_h = max(1, int(getattr(frame, "height", self.height())))
        if action.get("clear"):
            self._clear_board_state()
        svg = str(action.get("svg") or "")
        if svg:
            renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            if not renderer.isValid():
                raise ValueError("SVG drawing layer could not be rendered")
            renderer.setViewBox(QRectF(0, 0, frame_w, frame_h))
            self.board_renderers.append(renderer)
            if len(self.board_renderers) > 16:
                self.board_renderers = self.board_renderers[-16:]
        note = str(action.get("note") or "").strip()
        title = str(action.get("title") or "").strip()
        box = action.get("box")
        box_values = (tuple(float(v) for v in box)
                      if isinstance(box, (list, tuple)) and len(box) == 3 else None)
        if action.get("clear"):
            self.board_note = note
            self.board_title = title
            self.board_box = box_values
            self.board_frame = (frame_w, frame_h)
        elif note or title:
            if note and self.board_note and note not in self.board_note:
                prefix = title + "：" if title and title != self.board_title else ""
                self.board_note = self.board_note + "\n\n" + prefix + note
            elif note and not self.board_note:
                self.board_note = note
            if title and not self.board_title:
                self.board_title = title
            if box_values is not None:
                self.board_box = box_values
            self.board_frame = (frame_w, frame_h)
        elif box_values is not None and self.board_note:
            self.board_box = box_values
        self.update()
        if self.has_board() and not self.isVisible():
            self.show()

    def clear_board(self):
        self._clear_board_state()
        self.update()
        if not self.has_board() and not self._timer.isActive():
            self._observing = False
            self.border = None
            self.point = None
            self.hide()

    def hide_for_session(self):
        self._timer.stop()
        self._motion.stop()
        self._observing = False
        self.hide()
        self.point = None
        self.border = None
        self._clear_board_state()

    def finish_session(self):
        """Stop the live observation layer but leave a teaching board readable."""

        self._timer.stop()
        self._motion.stop()
        self._observing = False
        self.border = None
        self.point = None
        if self.has_board():
            self.show()
            self.update()
        else:
            self.hide()

    def _paint_board(self, p: QPainter):
        if not self.has_board():
            return
        for renderer in self.board_renderers:
            renderer.render(p, QRectF(self.rect()))
        if self.board_note or self.board_title:
            self._paint_note(p)

    def _paint_note(self, p: QPainter):
        if not self.board_frame:
            return
        frame_w, frame_h = self.board_frame
        sx = self.width() / float(max(1, frame_w))
        sy = self.height() / float(max(1, frame_h))
        pad = max(14.0, self.width() * 0.014)
        font_scale = max(0.86, min(1.35, self.width() / 1280.0))
        box = self.board_box
        if box is not None and box[2] > 0:
            x, y, w = box[0] * sx, box[1] * sy, box[2] * sx
            min_w = min(220.0 * font_scale, self.width() * 0.25)
            w = max(min_w, min(w, self.width() * 0.5))
        else:
            w = min(self.width() * 0.37, 560.0 * font_scale)
            x = self.width() - w - pad * 1.6
            y = self.height() * 0.64
        w = min(w, self.width() - pad * 2)
        x = max(pad, min(x, self.width() - pad - w))
        inner_w = max(40.0, w - pad * 2)

        title = self.board_title.strip()
        note = self.board_note.strip()
        body_size = max(12, int(round(17 * font_scale)))
        title_size = max(12, int(round(15 * font_scale)))
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)
        body_font = QFont("Microsoft YaHei UI")
        title_font = QFont("Microsoft YaHei UI")
        title_font.setBold(True)
        title_font.setPixelSize(title_size)
        title_metrics = QFontMetricsF(title_font)

        for _ in range(5):
            body_font.setPixelSize(body_size)
            metrics = QFontMetricsF(body_font)
            title_h = (title_metrics.height() + pad * 0.4) if title else 0.0
            if title:
                title_rect = title_metrics.boundingRect(QRectF(0, 0, inner_w, 10000), flags, title)
                title_h = title_rect.height() + pad * 0.4
            body_rect = metrics.boundingRect(QRectF(0, 0, inner_w, 10000), flags, note) if note else QRectF()
            total_h = pad * 1.35 + title_h + body_rect.height() + pad * 1.15
            if total_h <= self.height() * 0.68:
                break
            body_size -= 1
            if body_size < 12:
                body_size = 12
                break

        if title:
            title_rect = title_metrics.boundingRect(QRectF(0, 0, inner_w, 10000), flags, title)
            title_h = title_rect.height() + pad * 0.4
        else:
            title_h = 0.0
        body_font.setPixelSize(body_size)
        metrics = QFontMetricsF(body_font)
        body_rect = metrics.boundingRect(QRectF(0, 0, inner_w, 10000), flags, note) if note else QRectF()
        h = pad * 1.35 + title_h + body_rect.height() + pad * 1.15
        # If the note is extremely long, keep the card inside the screen and elide the tail.
        while h > self.height() * 0.68 and len(note) > 24:
            note = note[:max(24, int(len(note) * 0.82))].rstrip() + "…"
            body_rect = metrics.boundingRect(QRectF(0, 0, inner_w, 10000), flags, note)
            h = pad * 1.35 + title_h + body_rect.height() + pad * 1.15
        y = max(pad, min(y, self.height() - pad - h))

        card = QRectF(x, y, w, h)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shadow = QPainterPath()
        shadow.addRoundedRect(card.translated(0, 5), 15, 15)
        p.fillPath(shadow, QColor(2, 10, 22, 95))
        path = QPainterPath()
        path.addRoundedRect(card, 15, 15)
        p.fillPath(path, QColor(10, 23, 43, 239))
        p.setPen(QPen(QColor(255, 176, 32, 180), 1.35))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setPen(QPen(QColor(255, 176, 32, 215), 3.0))
        p.drawLine(QPointF(x + 15, y + 11), QPointF(x + 15 + min(52.0, w * 0.18), y + 11))

        cursor_y = y + pad * 0.75
        if title:
            p.setFont(title_font)
            p.setPen(QColor("#FFC857"))
            p.drawText(QRectF(x + pad, cursor_y, inner_w, title_h + 2), flags, title)
            cursor_y += title_h
        if note:
            p.setFont(body_font)
            p.setPen(QColor("#F7FBFF"))
            p.drawText(QRectF(x + pad, cursor_y, inner_w, body_rect.height() + 2), flags, note)
        p.restore()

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
        if self._observing:
            rect = self.border.adjusted(-3, -3, 3, 3).intersected(limit) if self.border else limit
            if not event.rect().isEmpty() and not rect.adjusted(6, 6, -6, -6).contains(QRectF(event.rect())):
                for width, color in ((7, QColor(41, 140, 255, 41)), (2.2, QColor(33, 128, 255, 230)),
                                     (.75, QColor(162, 226, 255))):
                    p.setPen(QPen(color, width))
                    p.drawRoundedRect(rect, 11, 11)
        self._paint_board(p)
        if self.point is not None:
            draw_pointer(p, self.point)
