"""Validation for the model's transparent teaching whiteboard.

The model supplies a small SVG vocabulary (no scripts, images, links, styles or
external resources).  Qt renders the sanitized markup onto the overlay only; it
never edits the application or document underneath.
"""

from __future__ import annotations

import copy
import math
import re
import xml.etree.ElementTree as ET


MAX_BOARD_SVG_CHARS = 20_000
MAX_BOARD_NOTE_CHARS = 700
MAX_BOARD_TITLE_CHARS = 60
MAX_BOARD_ELEMENTS = 240

_ALLOWED_TAGS = {
    "svg", "g", "path", "line", "polyline", "polygon", "rect",
    "circle", "ellipse", "text", "tspan",
}
_DRAWABLE_TAGS = _ALLOWED_TAGS - {"g", "svg"}
_ALLOWED_ATTRS = {
    "d", "points", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "transform", "fill", "fill-opacity", "fill-rule", "stroke",
    "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-opacity",
    "stroke-dasharray", "opacity", "font-size", "font-family", "font-weight",
    "font-style", "text-anchor", "dominant-baseline", "dx", "dy", "letter-spacing",
    "rotate",
}
_ROOT_ATTRS = {"viewBox", "preserveAspectRatio", "version", "width", "height", "xmlns"}
_DANGEROUS_VALUE = re.compile(r"(url\s*\(|javascript\s*:|data\s*:|expression\s*\()", re.IGNORECASE)


class BoardError(ValueError):
    """The model's whiteboard markup is malformed or uses disallowed features."""


def _local_name(name: str) -> str:
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _is_dark_fill(value: str) -> bool:
    color = value.strip().lower()
    if color in ("white", "#fff", "#ffffff", "yellow", "cyan", "gold"):
        return False
    if color in ("black", "#000", "#000000", "navy", "darkblue"):
        return True
    if color.startswith("#"):
        digits = color[1:7] if len(color) >= 7 else "".join(ch * 2 for ch in color[1:4])
        try:
            r, g, b = (int(digits[index:index + 2], 16) for index in (0, 2, 4))
        except ValueError:
            return True
        return (0.299 * r + 0.587 * g + 0.114 * b) < 145
    return False


def _text_width_units(text: str) -> float:
    total = 0.0
    for char in text:
        if char.isspace():
            total += 0.32
        elif ord(char) >= 0x2E80:
            total += 1.0
        elif char.isupper():
            total += 0.68
        else:
            total += 0.56
    return total


def sanitize_svg(svg: str) -> str:
    """Return a whitelisted SVG document or raise ``BoardError``."""

    if not isinstance(svg, str) or not svg.strip():
        raise BoardError("svg must be non-empty text")
    if len(svg) > MAX_BOARD_SVG_CHARS:
        raise BoardError("svg is longer than %d characters" % MAX_BOARD_SVG_CHARS)
    upper = svg.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise BoardError("DOCTYPE and ENTITY declarations are not allowed")
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        raise BoardError("svg is not valid XML: %s" % exc) from exc
    if _local_name(str(root.tag)).lower() != "svg":
        raise BoardError("svg root must be <svg>")
    for key in root.attrib:
        if _local_name(key) not in _ROOT_ATTRS:
            raise BoardError("SVG root attribute %r is not allowed" % _local_name(key))

    cleaned = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg"})
    state = {"count": 1, "drawable": 0}

    def copy_children(source: ET.Element, target: ET.Element) -> None:
        for child in list(source):
            if not isinstance(child.tag, str):
                continue
            tag = _local_name(child.tag).lower()
            if tag not in _ALLOWED_TAGS or tag == "svg":
                raise BoardError("SVG element <%s> is not allowed" % tag)
            state["count"] += 1
            if state["count"] > MAX_BOARD_ELEMENTS:
                raise BoardError("svg has more than %d elements" % MAX_BOARD_ELEMENTS)
            if tag in _DRAWABLE_TAGS:
                state["drawable"] += 1
            attrs: dict[str, str] = {}
            for key, value in child.attrib.items():
                name = _local_name(key)
                if name not in _ALLOWED_ATTRS:
                    raise BoardError("SVG attribute %r is not allowed" % name)
                if len(value) > 4000 or _DANGEROUS_VALUE.search(value):
                    raise BoardError("SVG attribute %r has a disallowed value" % name)
                attrs[name] = value
            node = ET.Element(tag, attrs)
            if tag in ("text", "tspan") and child.text:
                node.text = child.text
            copy_children(child, node)
            if tag == "text":
                fill = str(node.attrib.get("fill") or "#000000").strip().lower()
                if fill not in ("none", "transparent"):
                    text_content = "".join(node.itertext()).strip()
                    dark_text = _is_dark_fill(fill)
                    try:
                        font_size = float(str(node.attrib.get("font-size", "30")).replace("px", ""))
                    except ValueError:
                        font_size = 30.0
                    plate_color = "#FFFCF4" if dark_text else "#091627"
                    # A small sticker-like plate keeps a short chalk label readable
                    # above already printed document text.
                    try:
                        tx = float(str(node.attrib.get("x", "")).split()[0])
                        ty = float(str(node.attrib.get("y", "")).split()[0])
                    except (ValueError, IndexError):
                        tx = ty = None
                    if text_content and tx is not None and ty is not None:
                        text_width = _text_width_units(text_content) * font_size
                        anchor = str(node.attrib.get("text-anchor", "start")).strip().lower()
                        if anchor == "middle":
                            tx -= text_width / 2.0
                        elif anchor == "end":
                            tx -= text_width
                        pad_x = max(5.0, font_size * 0.32)
                        pad_y = max(3.0, font_size * 0.16)
                        plate_attrs = {
                            "x": "%.2f" % (tx - pad_x),
                            "y": "%.2f" % (ty - font_size * 0.88 - pad_y),
                            "width": "%.2f" % (text_width + pad_x * 2),
                            "height": "%.2f" % (font_size * 1.14 + pad_y * 2),
                            "rx": "%.2f" % max(4.0, font_size * 0.27),
                            "fill": plate_color,
                            "fill-opacity": "0.93",
                        }
                        if "transform" in node.attrib:
                            plate_attrs["transform"] = node.attrib["transform"]
                        target.append(ET.Element("rect", plate_attrs))
                    halo = copy.deepcopy(node)
                    halo_color = "#FFFCF4" if dark_text else "#0B1424"
                    halo.set("fill", halo_color)
                    halo.set("stroke", halo_color)
                    halo.set("stroke-width", "%.2f" % max(2.4, min(6.0, font_size * 0.14)))
                    halo.set("stroke-linejoin", "round")
                    target.append(halo)
            if child.tail and child.tail.strip() and target.tag in ("text", "tspan"):
                node.tail = child.tail
            target.append(node)

    copy_children(root, cleaned)
    if state["drawable"] == 0:
        raise BoardError("svg contains no drawable elements")
    return ET.tostring(cleaned, encoding="unicode")


_MARK_COLORS = {
    "orange": "#D9480F", "blue": "#0B5CAD", "red": "#B42318",
    "green": "#16794B", "white": "#FFFDF5",
}
_MARK_TEXT_COLORS = {
    "orange": "#9A3412", "blue": "#0B5CAD", "red": "#B42318",
    "green": "#166534", "white": "#FFFDF5",
}


def _mark_number(mark: dict, key: str, default: float | None = None) -> float:
    value = mark.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BoardError("draw mark field %r must be a number in normalized 0–1000 space" % key)
    value = float(value)
    if not math.isfinite(value) or value < 0 or value > 1000:
        raise BoardError("实时 draw 的 %s=%s 超出 0–1000 归一化范围" % (key, value))
    return value


def draw_marks_to_svg(marks: list, frame_width: int, frame_height: int) -> str:
    """Convert Qwen's normalized teaching marks into the shared SVG board format.

    Positions use Qwen's normal 0..1000 convention (x by width, y by height).
    Circle ``r`` and text ``size`` are in y units so circles stay round on wide
    screens.  Each mark may reuse the action's ``color`` palette.
    """

    if not isinstance(marks, list) or not marks:
        raise BoardError("'marks' must be a non-empty array for a realtime draw")
    if len(marks) > 40:
        raise BoardError("at most 40 marks are allowed in one realtime draw")
    fw = float(max(1, frame_width))
    fh = float(max(1, frame_height))
    stroke_px = max(3.5, min(9.0, fh * 0.007))
    root = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg",
                              "viewBox": "0 0 %d %d" % (int(fw), int(fh))})

    def add(tag: str, attrs: dict[str, object]) -> ET.Element:
        node = ET.SubElement(root, tag, {key: str(value) for key, value in attrs.items()})
        return node

    def num(value: float) -> str:
        return "%.2f" % value

    for raw_mark in marks:
        if not isinstance(raw_mark, dict):
            raise BoardError("each draw mark must be an object")
        kind = str(raw_mark.get("type") or "").strip().lower()
        color_name = str(raw_mark.get("color") or "orange").strip().lower()
        if color_name not in _MARK_COLORS:
            raise BoardError("unknown draw mark color %r (use orange, blue, red, green or white)" % color_name)
        stroke = _MARK_COLORS[color_name]
        if kind in ("circle", "ellipse"):
            x = _mark_number(raw_mark, "x") / 1000.0 * fw
            y = _mark_number(raw_mark, "y") / 1000.0 * fh
            if kind == "circle":
                radius = _mark_number(raw_mark, "r")
                if radius <= 0:
                    raise BoardError("draw mark circle r must be positive")
                rx = ry = radius / 1000.0 * fh
                tag = "ellipse"
            else:
                rx = _mark_number(raw_mark, "rx") / 1000.0 * fw
                ry = _mark_number(raw_mark, "ry") / 1000.0 * fh
                if rx <= 0 or ry <= 0:
                    raise BoardError("draw mark ellipse rx and ry must be positive")
                tag = "ellipse"
            add(tag, {"cx": num(x), "cy": num(y), "rx": num(rx), "ry": num(ry),
                      "fill": "none", "stroke": stroke, "stroke-width": num(stroke_px)})
        elif kind in ("line", "arrow", "underline"):
            x1 = _mark_number(raw_mark, "from_x") / 1000.0 * fw
            y1 = _mark_number(raw_mark, "from_y") / 1000.0 * fh
            x2 = _mark_number(raw_mark, "to_x") / 1000.0 * fw
            y2 = _mark_number(raw_mark, "to_y") / 1000.0 * fh
            add("line", {"x1": num(x1), "y1": num(y1), "x2": num(x2), "y2": num(y2),
                         "stroke": stroke, "stroke-width": num(stroke_px), "stroke-linecap": "round"})
            if kind == "arrow":
                angle = math.atan2(y2 - y1, x2 - x1)
                length = math.hypot(x2 - x1, y2 - y1)
                head = max(13.0, min(30.0, length * 0.22))
                wing = math.radians(24)
                points = [
                    (x2, y2),
                    (x2 - head * math.cos(angle - wing), y2 - head * math.sin(angle - wing)),
                    (x2 - head * math.cos(angle + wing), y2 - head * math.sin(angle + wing)),
                ]
                add("polygon", {"points": " ".join("%.2f,%.2f" % point for point in points),
                                "fill": stroke})
        elif kind == "box":
            x = _mark_number(raw_mark, "x") / 1000.0 * fw
            y = _mark_number(raw_mark, "y") / 1000.0 * fh
            width = _mark_number(raw_mark, "w") / 1000.0 * fw
            height = _mark_number(raw_mark, "h") / 1000.0 * fh
            if width <= 0 or height <= 0:
                raise BoardError("draw mark box w and h must be positive")
            add("rect", {"x": num(x), "y": num(y), "width": num(width), "height": num(height),
                         "rx": num(min(12.0, stroke_px * 2)), "fill": "none",
                         "stroke": stroke, "stroke-width": num(stroke_px)})
        elif kind == "text":
            x = _mark_number(raw_mark, "x") / 1000.0 * fw
            y = _mark_number(raw_mark, "y") / 1000.0 * fh
            size = _mark_number(raw_mark, "size", 32.0) / 1000.0 * fh
            label = str(raw_mark.get("text") or "").strip()
            if not label:
                raise BoardError("draw mark text is required")
            if len(label) > 80:
                raise BoardError("draw mark text is longer than 80 characters")
            add("text", {"x": num(x), "y": num(y + size * 0.86), "font-family": "Microsoft YaHei",
                         "font-size": num(max(10.0, min(100.0, size))),
                         "fill": _MARK_TEXT_COLORS[color_name], "font-weight": "500"})
            root[-1].text = label
        elif kind == "pen":
            raw_points = raw_mark.get("points")
            if not isinstance(raw_points, list) or not 2 <= len(raw_points) <= 80:
                raise BoardError("draw mark pen needs 2–80 [x, y] points in normalized 0–1000 space")
            converted = []
            for point in raw_points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise BoardError("each pen point must be [x, y]")
                px = _mark_number({"x": point[0]}, "x") / 1000.0 * fw
                py = _mark_number({"y": point[1]}, "y") / 1000.0 * fh
                converted.append((px, py))
            path_data = "M " + " L ".join("%.2f %.2f" % point for point in converted)
            add("path", {"d": path_data, "fill": "none", "stroke": stroke,
                         "stroke-width": num(stroke_px), "stroke-linecap": "round",
                         "stroke-linejoin": "round"})
        else:
            raise BoardError("unknown draw mark type %r (use circle, ellipse, line, arrow, underline, box, text or pen)" % kind)
    return ET.tostring(root, encoding="unicode")
