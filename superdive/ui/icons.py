"""Small, scalable line icons and the two-colour Superdive fluke."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# All icons share the same 24-unit grid. The mark also works without a tile on the bar.
_PATHS = {
    "up": "M12 20V4M5 11l7-7 7 7",
    "send": "M5 12h14m-6-6 6 6-6 6",
    "insert": "M19 18 6 5M6 16V5h11",
    "expand": "M14 4h6v6M20 4l-7 7M4 14v6h6M4 20l7-7",
    "collapse": "M20 10h-6V4m6 0-6 6M10 20v-6H4m0 6 6-6",
    "minus": "M5 12h14",
    "close": "m6 6 12 12M18 6 6 18",
    "check": "m4.5 12 5 5 10-10",
    "down": "m6 9 6 6 6-6",
    "bolt": "M13.8 2 4 13.6h7L10.1 22 20 10.4h-7.1z",
    "eye": "M2 12Q12 -4 22 12 12 28 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    "hide": "M3 3l18 18M9 5q8-2 13 7l-3 3M5 7l-3 5q6 9 14 6m-6-8q-3 5 4 4",
    "mic": "M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4",
    "sound": "M3 9h4l5-5v16l-5-5H3zM16 8q4 4 0 8m3-11q7 7 0 14",
    "folder": "M3 8V5a1 1 0 0 1 1-1h5l2 2h8a1 1 0 0 1 1 1v2M3 9h18l-2 10H3L2 9Z",
    "layers": "M2 7.5 12 2l10 5.5L12 13zM2 12l10 5.5L22 12M2 16.5 12 22l10-5.5",
    "sliders": "M3 7h4m5 0h9M3 17h9m5 0h4M7 7a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0"
               "M12 17a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0",
    "monitor": "M3 4h18a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1M12 17v4m-4 0h8",
    "pointer": "M4 3 21 11l-7.5 2.5L11 21Z",
    "keyboard": "M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2"
                "M6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15h8",
    "note": "M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10ZM13 3v7h7M8 14h8M8 17h5",
    "search": "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
    "world": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2Q4 12 12 22 20 12 12 2",
    "calendar": "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2"
                "M8 3v4M16 3v4M3 10h18M8 14h1m3 0h1m3 0h1m-9 3h1m3 0h1",
    "clock": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
    "history": "M3 9a9 9 0 1 1 .8 8M3 4v5h5M12 7v5l3 2",
    "refresh": "M3 10a9 9 0 0 1 16-4l2 3V4m0 5h-5M21 14a9 9 0 0 1-16 4l-2-3v5m0-5h5",
    "stop": "M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z",
    "power": "M12 2v10M6 5a9 9 0 1 0 12 0",
    "shield": "M12 2 3.5 5.5V11Q4 18 12 22q8-4 8.5-11V5.5ZM8 12l3 3 5-6",
    "lock": "M6 10V7a6 6 0 0 1 12 0v3M5 10h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1M12 14v3",
    "alert": "M12 7v6m0 4v.1M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0",
    "plus": "M12 5v14M5 12h14",
    "wave": "M3 10v4m4.5-8v12M12 3v18m4.5-13v8m4.5-6v4",
    "cube": "M12 2 3 7v10l9 5 9-5V7ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
    "camera": "M4 9V5h5m6 0h5v4M4 15v4h5m6 0h5v-4M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    "cloud": "M7 18H6a4 4 0 0 1-1-8 7 7 0 0 1 13.7-1 4.5 4.5 0 0 1-.2 9H17M12 21V10m-4 4 4-4 4 4",
    "bar": "M4 6h16a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2M6 10v4m4-2h6",
}


def _mark(light: bool, tile: bool) -> str:
    left, right = ("#82DFFF", "#FFFFFF") if light or tile else ("#0B9CFF", "#1559E9")
    background = '<rect width="32" height="32" rx="8.5" fill="#115BE9"/>' if tile else ""
    transform = 'translate(3.2 3.2) scale(.80)' if tile else ''
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{background}
    <g transform="{transform}">
    <path fill="{left}" d="M.8 5C6.4 6.1 12.3 4.9 16.3 11.1C13.9 13.3 13.1 16.1 12.6 20
        C11.1 16.6 9.8 15.6 6.7 14.4C2.4 12.6 1.3 9.7 .8 5Z"/>
    <path fill="{right}" d="M31.4 3.2C30.5 9.1 29.6 12.7 24.4 15C20.2 16.9 18.6 18.8 18 22.8
        C17.4 26.1 14.6 28.2 9.3 28.6C12.9 26.3 14 23.3 14.6 18.6C16 7.6 22.3 6.5 31.4 3.2Z"/>
    </g></svg>"""


def _svg(name: str, color: str) -> str:
    if name in ("mark", "fluke", "app"):
        return _mark(name == "fluke", name == "app")
    if name == "more":
        shapes = "".join(f'<circle cx="{x}" cy="12" r="1.8" fill="{color}"/>' for x in (5, 12, 19))
    else:
        fill = color if name == "stop" else "none"
        shapes = (f'<path d="{_PATHS[name]}" fill="{fill}" stroke="{color}" '
                  'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{shapes}</svg>'


@lru_cache(maxsize=256)
def pixmap(name: str, color: str, size: int, scale: float = 2.0) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(_svg(name, color).encode()))
    physical = round(size * scale)
    pix = QPixmap(physical, physical)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    renderer.render(painter)
    painter.end()
    pix.setDevicePixelRatio(scale)
    return pix


@lru_cache(maxsize=128)
def icon(name: str, color: str = "#52667F", size: int = 20) -> QIcon:
    result = QIcon()
    for scale in (1, 1.5, 2):
        result.addPixmap(pixmap(name, color, size, scale))
    return result


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        result.addPixmap(pixmap("app", "", size, 1))
    return result
