"""Shared type, controls and window chrome. Dimensions are Qt logical pixels."""

from collections.abc import Callable

from PySide6.QtCore import Qt, QRectF, QSize, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QApplication, QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget, QGraphicsDropShadowEffect,
)

from .icons import app_icon, icon, pixmap

INK = "#102641"
BODY = "#334B66"
MUTED = "#61758D"
BLUE = "#155FEA"
PALE = "#EAF2FF"
LINE = "#E1EAF4"
PAPER = "#F7FAFE"
GREEN = "#008666"
RED = "#CF3446"
DARK = "#10233E"
WHITE = "#FFFFFF"
TRANSPARENT = "transparent"
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter
HAND = Qt.CursorShape.PointingHandCursor


def font(size: int, weight: int = 400, family: str = "") -> QFont:
    f = QFont(QApplication.font())
    if family:
        f.setFamily(family)
    f.setPixelSize(size)
    f.setWeight(QFont.Weight(weight))
    return f


def setup_style(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    available = set(QFontDatabase.families())
    families = [n for n in ("Segoe UI", "Noto Sans SC", "Microsoft YaHei UI", "Arial") if n in available]
    f = QFont()
    if families:
        f.setFamilies(families)
    f.setPixelSize(15)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(f)
    pal = app.palette()
    for key, value in {
        "Window": PAPER, "WindowText": INK, "Text": INK, "Button": WHITE,
        "ButtonText": INK, "Base": WHITE, "PlaceholderText": "#75879B",
        "Highlight": BLUE, "HighlightedText": WHITE, "ToolTipBase": DARK, "ToolTipText": WHITE,
    }.items():
        pal.setColor(getattr(QPalette.ColorRole, key), QColor(value))
    app.setPalette(pal)
    app.setStyleSheet("""
        QToolTip { background: #10233E; color: white; border: none; padding: 6px 8px; }
        QScrollBar:vertical { width: 7px; background: transparent; margin: 1px; }
        QScrollBar::handle:vertical { background: #C4D1E0; border-radius: 3px; min-height: 24px; }
        QScrollBar::handle:vertical:hover { background: #8DA7C2; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        QMenu { background: #FFFFFF; color: #203954; border: 1px solid #DCE5F3; padding: 6px; }
        QMenu::item { padding: 8px 25px 8px 12px; border-radius: 6px; }
        QMenu::item:selected { background: #EAF2FF; color: #155FEA; }
        QMenu::separator { background: #E1EAF4; height: 1px; margin: 5px; }
    """)


def row(parent=None, gap: int = 0, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def column(parent=None, gap: int = 0, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def label(text="", size=15, color=INK, weight=400, *, wrap=False) -> QLabel:
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setFont(font(size, weight))
    item.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    item.setWordWrap(wrap)
    return item


def glyph(name: str, color=BODY, size=20) -> QLabel:
    item = label()
    item.setFixedSize(size, size)
    item.setPixmap(pixmap(name, color, size))
    item.setScaledContents(True)
    return item


def rule(vertical=False, color=LINE) -> QFrame:
    bar = QFrame()
    bar.setStyleSheet(f"background: {color}; border: 0;")
    if vertical:
        bar.setFixedSize(1, 18)
    else:
        bar.setFixedHeight(1)
    return bar


def shadow(widget: QWidget, blur=24, dy=5, opacity=30) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    dpr = widget.devicePixelRatioF()
    effect.setBlurRadius(blur * dpr)
    effect.setOffset(0, dy * dpr)
    effect.setColor(QColor(28, 69, 119, opacity))
    widget.setGraphicsEffect(effect)


# Foreground, resting surface, hover and pressed colours.
_BUTTONS = {
    "primary": (WHITE, BLUE, "#0B51D9", "#0946BB"),
    "danger": (WHITE, "#D63A4D", "#BF2D40", "#A8293B"),
    "soft": (BLUE, PALE, "#DFEBFF", "#D6E6FF"),
    "quiet": (BODY, "#EDF2F8", "#E1EAF5", "#D9E5F5"),
    "flat": (BODY, TRANSPARENT, "#E9F0F9", "#DCE9F9"),
    "link": (MUTED, TRANSPARENT, "#E7F0FC", "#DBE9FB"),
    "glass": (BODY, TRANSPARENT, "rgba(255,255,255,155)", "rgba(255,255,255,215)"),
    "ink": ("#D7E6FB", TRANSPARENT, "#263F5F", "#354F70"),
    "night": ("#E9F3FF", "#243C5C", "#304D72", "#3D5D82"),
    "azure": (WHITE, "#266FF5", "#4185FF", "#145FE8"),
}


def tint(control: QPushButton, kind: str, name="", *, size=18, radius=10, pad=10) -> None:
    fg, bg, hover, press = _BUTTONS[kind]
    ring = "#A3CEFF" if kind in ("ink", "night", "primary", "danger", "azure") else "#66A4FF"
    control.setIcon(icon(name, fg, size) if name else QIcon())
    control.setIconSize(QSize(size, size))
    control.setStyleSheet(f"""
        QPushButton {{ color: {fg}; background: {bg}; padding: 0 {pad}px;
            border: 1px solid transparent; border-radius: {radius}px; }}
        QPushButton:hover {{ background: {hover}; }}
        QPushButton:pressed {{ background: {press}; padding-top: 2px; }}
        QPushButton:focus {{ border-color: {ring}; }}
        QPushButton:disabled {{ color: #92A3B7; background: #EFF3F9; }}
    """)


def button(text: str, callback: Callable, kind="flat", name="", *, tip="", height=36, width=None,
           size=18, fs=14, weight=500, radius=10, pad=10, right=False) -> QPushButton:
    b = QPushButton(text)
    b.setAutoDefault(False)
    b.setCursor(HAND)
    b.setFixedHeight(height)
    if not text and width is None:
        width = height
    if width:
        b.setFixedWidth(width)
    b.setFont(font(fs, weight))
    if tip:
        b.setToolTip(tip)
    b.setAccessibleName(text or tip)
    if right:
        b.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    tint(b, kind, name, size=size, radius=radius, pad=pad if text else 0)
    b.clicked.connect(callback)
    return b


def rounded(painter: QPainter, rect: QRectF, radius: float, color: str, border: str = "") -> QPainterPath:
    """Paint the frame and subtle edge shadow of a native translucent window."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    for spread, opacity in ((12, 3), (10, 3), (8, 5), (6, 6), (4, 7), (2, 10), (1, 12)):
        painter.setBrush(QColor(9, 39, 75, opacity))
        painter.drawRoundedRect(rect.adjusted(-spread, -spread + 4, spread, spread + 4),
                                radius + spread, radius + spread)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    painter.fillPath(path, QColor(color))
    if border:
        painter.setPen(QPen(QColor(border), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
    return path


class Switch(QAbstractButton):
    """Label and switch are one focusable, keyboard-operable target."""

    def __init__(self, title: str, name: str, initial: bool):
        super().__init__()
        self.setText(title)
        self.setAccessibleName(title)
        self.setFont(font(14, 500))
        self.setCursor(HAND)
        self.setCheckable(True)
        self.setChecked(initial)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(self.fontMetrics().horizontalAdvance(title) + 78, 36)
        self._name = name
        self._value = float(initial)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(155)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._changed)
        self.toggled.connect(self._slide)

    def _slide(self, checked):
        self._animation.stop()
        self._animation.setStartValue(self._value)
        self._animation.setEndValue(float(checked))
        self._animation.start()

    def _changed(self, value):
        self._value = value
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = BLUE if self.underMouse() or self.hasFocus() else BODY
        p.drawPixmap(3, 9, pixmap(self._name, fg, 18))
        p.setPen(QColor(fg))
        p.drawText(self.rect().adjusted(27, 0, 0, 0), LEFT, self.text())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(BLUE if self.isChecked() else "#B0BFD1"))
        x = self.width() - 37
        p.drawRoundedRect(QRectF(x, 8.5, 34, 19), 9.5, 9.5)
        p.setBrush(QColor(WHITE))
        p.drawEllipse(QRectF(x + 2.5 + self._value * 15, 11, 14, 14))
        if self.hasFocus():
            p.setPen(QColor(BLUE))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 7, 7)


class Elided(QLabel):
    """A single line that can shrink to any width without pushing controls away."""

    def __init__(self, text="", size=14, color=BODY, weight=500):
        super().__init__()
        self.setFont(font(size, weight))
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(self.fontMetrics().height() + 3)
        self.setStyleSheet(f"background: transparent; color: {color};")
        self.setText(text)

    def setText(self, text):
        self.full_text = " ".join(str(text).split())
        self._fit()

    def _fit(self):
        short = self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideRight, self.width())
        super().setText(short)
        self.setToolTip(self.full_text if short != self.full_text else "")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()
