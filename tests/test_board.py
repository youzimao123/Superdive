from __future__ import annotations

import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from superdive.board import BoardError, MAX_BOARD_ELEMENTS, draw_marks_to_svg, sanitize_svg
from superdive.capture import Frame
from superdive.overlay import ObservationOverlay


GOOD_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1280 800'>"
    "<circle cx='420' cy='330' r='86' fill='none' stroke='#FFB020' stroke-width='6'/>"
    "<path d='M 515 405 Q 560 390 590 360' fill='none' stroke='#FFD166' stroke-width='5'/>"
    "<text x='600' y='430' font-family='Microsoft YaHei' font-size='30' fill='#FFD166'>质量 m · c²</text>"
    "</svg>"
)


def make_frame() -> Frame:
    return Frame(
        index=1, captured_at=0.0, width=640, height=400,
        screen_width=640, screen_height=400, cursor=(10, 20),
        digest="x", jpeg=b"\xff\xd8fake",
    )


class BoardSanitizerTests(unittest.TestCase):
    def test_valid_svg_is_whitelisted_and_text_survives(self):
        cleaned = sanitize_svg(GOOD_SVG)
        self.assertIn("<circle", cleaned)
        self.assertIn("质量 m · c²", cleaned)
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', cleaned)
        self.assertNotIn("viewBox", cleaned)
        # Short SVG labels get a sticker plate and a contrasting outline so they
        # stay readable above printed document text.
        self.assertIn('fill-opacity="0.93"', cleaned)
        self.assertGreaterEqual(cleaned.count("质量 m · c²"), 2)

    def test_dangerous_or_unsupported_markup_is_rejected(self):
        bad_values = (
            "<svg><script>alert(1)</script></svg>",
            "<svg><circle cx='1' cy='2' r='3' onclick='x'/></svg>",
            "<svg><image href='https://example.com/x.png'/></svg>",
            "<svg><circle r='3' fill='url(#gradient)'/></svg>",
            "<svg><foreignObject/></svg>",
            "<svg><style>circle{fill:red}</style></svg>",
            "<!DOCTYPE svg [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><svg><text>&xxe;</text></svg>",
            "<svg></svg>",
            "<svg><circle r='3'",
            "<not-svg><circle r='3'/></not-svg>",
        )
        for svg in bad_values:
            with self.subTest(svg=svg):
                with self.assertRaises(BoardError):
                    sanitize_svg(svg)

    def test_element_count_and_length_limits_are_enforced(self):
        too_many = "<svg>" + ("<circle cx='10' cy='10' r='2'/>" * (MAX_BOARD_ELEMENTS + 1)) + "</svg>"
        with self.assertRaises(BoardError):
            sanitize_svg(too_many)
        with self.assertRaises(BoardError):
            sanitize_svg("<svg><path d='" + ("M0 0 " * 6000) + "'/></svg>")

    def test_realtime_marks_are_converted_with_normalized_coordinates(self):
        marks = [
            {"type": "circle", "x": 500, "y": 500, "r": 80, "color": "orange"},
            {"type": "arrow", "from_x": 650, "from_y": 500, "to_x": 580, "to_y": 450, "color": "blue"},
            {"type": "text", "x": 700, "y": 250, "text": "质量 m", "size": 32, "color": "blue"},
            {"type": "pen", "points": [[100, 800], [200, 720], [300, 700]], "color": "green"},
            {"type": "box", "x": 50, "y": 100, "w": 200, "h": 100},
        ]
        cleaned = sanitize_svg(draw_marks_to_svg(marks, 1280, 800))
        self.assertIn('<ellipse cx="640.00" cy="400.00" rx="64.00" ry="64.00"', cleaned)
        self.assertIn("<polygon", cleaned)
        self.assertIn("质量 m", cleaned)
        self.assertIn("<path", cleaned)
        self.assertIn("<rect", cleaned)
        self.assertIn('fill-opacity="0.93"', cleaned)
        self.assertNotIn("viewBox", cleaned)

    def test_realtime_marks_reject_bad_input(self):
        bad = (
            [],
            [{"type": "text", "x": 1, "y": 2, "text": ""}],
            [{"type": "circle", "x": 1001, "y": 100, "r": 20}],
            [{"type": "circle", "x": 100, "y": 100, "r": 0}],
            [{"type": "arrow", "from_x": 1, "from_y": 1, "to_x": 2000, "to_y": 2000}],
            [{"type": "pen", "points": [[1, 2]]}],
            [{"type": "text", "x": 100, "y": 100, "text": "x" * 81}],
            [{"type": "unknown", "x": 100, "y": 100}],
            [{"type": "circle", "x": 100, "y": 100, "r": 20, "color": "pink"}],
            [{"type": "circle", "x": 100, "y": 100, "r": 20}] * 41,
        )
        for marks in bad:
            with self.subTest(marks=marks):
                with self.assertRaises(BoardError):
                    draw_marks_to_svg(marks, 1280, 800)


class OverlayBoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def new_overlay(self) -> ObservationOverlay:
        overlay = ObservationOverlay()
        overlay.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        overlay.setGeometry(0, 0, 640, 400)
        self.addCleanup(overlay.hide_for_session)
        return overlay

    def test_draw_adds_layers_and_board_survives_task_finish(self):
        overlay = self.new_overlay()
        frame = make_frame()
        overlay.apply_draw({
            "action": "draw", "clear": False, "svg": sanitize_svg(GOOD_SVG),
            "note": "这个公式描述了质量与能量的关系。", "title": "公式含义",
            "box": [360, 50, 240],
        }, frame)
        self.assertTrue(overlay.has_board())
        self.assertEqual(len(overlay.board_renderers), 1)
        self.assertTrue(overlay.isVisible())
        image = overlay.grab().toImage()
        self.assertTrue(any(image.pixelColor(x, y).alpha() > 0
                            for y in range(0, image.height(), 4) for x in range(0, image.width(), 4)))
        overlay.finish_session()
        self.assertTrue(overlay.isVisible())
        self.assertTrue(overlay.has_board())
        overlay.apply_draw({
            "action": "draw", "clear": False, "svg": sanitize_svg(GOOD_SVG),
            "note": "", "title": "",
        }, frame)
        self.assertEqual(len(overlay.board_renderers), 2)
        overlay.apply_draw({"action": "draw", "clear": True}, frame)
        self.assertFalse(overlay.has_board())
        overlay.finish_session()
        self.assertFalse(overlay.isVisible())

    def test_note_only_draw_shows_text_card(self):
        overlay = self.new_overlay()
        overlay.apply_draw({
            "action": "draw", "clear": True,
            "note": "这一步只是在两边同乘 m，所以等式仍然成立。",
            "title": "为什么可以这样", "box": [330, 70, 280],
        }, make_frame())
        self.assertTrue(overlay.has_board())
        self.assertEqual(len(overlay.board_renderers), 0)
        self.assertIn("两边同乘", overlay.board_note)
        self.assertTrue(overlay.isVisible())

    def test_later_note_is_appended_and_missing_box_keeps_card_position(self):
        overlay = self.new_overlay()
        overlay.apply_draw({
            "action": "draw", "clear": True, "title": "公式含义",
            "note": "第一段解释。", "box": [350, 55, 250],
        }, make_frame())
        overlay.apply_draw({
            "action": "draw", "clear": False, "title": "举个例子",
            "note": "第二段补充。",
        }, make_frame())
        self.assertIn("第一段解释。", overlay.board_note)
        self.assertIn("举个例子：第二段补充。", overlay.board_note)
        self.assertEqual(overlay.board_box, (350.0, 55.0, 250.0))
        self.assertEqual(overlay.board_title, "公式含义")


if __name__ == "__main__":
    unittest.main()
