"""Validation for the model's transparent teaching whiteboard.

The model supplies a small SVG vocabulary (no scripts, images, links, styles or
external resources).  Qt renders the sanitized markup onto the overlay only; it
never edits the application or document underneath.
"""

from __future__ import annotations

import copy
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
