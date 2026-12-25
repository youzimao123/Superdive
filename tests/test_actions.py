from __future__ import annotations

import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from superdive.actions import (
    ActionError, _post_message_error, find_start_menu_shortcut, normalize_action, scale_point,
)
from superdive.capture import Frame
from superdive.safety import blocked_reason


def make_frame() -> Frame:
    return Frame(
        index=1, captured_at=0.0, width=1280, height=800,
        screen_width=2560, screen_height=1600, cursor=(100, 200),
        digest="x", jpeg=b"\xff\xd8fake",
    )


class ActionTests(unittest.TestCase):
    def test_virtual_pointer_never_sends_physical_mouse_input(self):
        from superdive.actions import WindowsExecutor
        executor = WindowsExecutor.__new__(WindowsExecutor)
        with patch("superdive.actions._WindowPointer") as target, \
                patch("superdive.actions._send_inputs") as physical, patch("superdive.actions.time.sleep"):
            for kind in ("move", "click", "double_click"):
                executor.execute({"action": kind, "x": 10, "y": 20}, make_frame())
            executor.execute({"action": "drag", "from_x": 1, "from_y": 2,
                              "to_x": 3, "to_y": 4}, make_frame())
            target.return_value.send.assert_called_with(0x0202, 6, 8)
            executor.execute({"action": "scroll", "amount": -1}, make_frame())
            target.assert_called_with(100, 200)
            target.return_value.send.assert_called_with(0x020A, 100, 200, 0xff88 << 16)
            physical.assert_not_called()

    def test_chrome_hit_codes_only_allow_caption_and_resize_borders(self):
        from superdive.actions import _chrome_kind

        self.assertEqual(_chrome_kind(2), "caption")
        for code in (10, 11, 12, 13, 14, 15, 16, 17, 18):
            self.assertEqual(_chrome_kind(code), "border")
        for code in (0, 1, 3, 4, 8, 9, 20, 21):
            self.assertEqual(_chrome_kind(code), "")

    def test_titlebar_click_uses_window_chrome_instead_of_client_click(self):
        from unittest.mock import call

        from superdive.actions import WindowsExecutor

        executor = WindowsExecutor.__new__(WindowsExecutor)
        with patch("superdive.actions._WindowPointer") as pointer_cls, \
                patch("superdive.actions._send_inputs") as physical, \
                patch("superdive.actions.time.sleep"):
            pointer = pointer_cls.return_value
            pointer.non_client = True
            pointer.chrome_click.side_effect = ["activated window via title bar", "maximized window via title bar"]
            self.assertEqual(executor.execute({"action": "click", "x": 10, "y": 20}, make_frame()),
                             "activated window via title bar")
            pointer_cls.assert_called_with(20, 40, activate=True, allow_chrome=True)
            self.assertEqual(executor.execute({"action": "double_click", "x": 10, "y": 20}, make_frame()),
                             "maximized window via title bar")
            self.assertEqual(pointer.chrome_click.call_args_list, [call(1), call(2)])
            pointer.send.assert_not_called()
            physical.assert_not_called()

    def test_post_message_failure_names_elevated_target_and_keeps_diagnostics(self):
        error = _post_message_error(
            {"title": "Watt Toolkit", "process": "Steam++.exe", "elevated": True}, 5,
        )
        self.assertEqual(error.kind, "target_elevated")
        self.assertIn("管理员权限", str(error))
        self.assertIn("WinError 5", str(error))
        self.assertIn("管理员身份启动", error.hint)
        details = error.details()
        self.assertEqual(details["kind"], "target_elevated")
        self.assertEqual(details["winerror"], 5)
        self.assertEqual(details["target"]["title"], "Watt Toolkit")
        self.assertIn("hint", details)

        denied = _post_message_error({"title": "Other", "elevated": False}, 5)
        self.assertEqual(denied.kind, "target_access_denied")
        rejected = _post_message_error({"title": "Other", "elevated": False}, 1400)
        self.assertEqual(rejected.kind, "window_rejected")
        self.assertIn("WinError 1400", str(rejected))

    def test_click_is_normalized(self):
        action = normalize_action({"thought": "click", "action": "CLICK", "x": 10, "y": 20.5})
        self.assertEqual(action["action"], "click")
        self.assertEqual(action["x"], 10.0)
        self.assertEqual(action["y"], 20.5)

    def test_coordinates_are_scaled_from_screenshot_to_screen(self):
        self.assertEqual(scale_point(100, 200, make_frame()), (200, 400))
        self.assertEqual(scale_point(1279, 799, make_frame()), (2558, 1598))
        with self.assertRaises(ActionError):
            scale_point(1280, 10, make_frame())
        with self.assertRaises(ActionError):
            scale_point(-1, 10, make_frame())

    def test_key_chord_accepts_string_or_list(self):
        self.assertEqual(normalize_action({"action": "key", "keys": "Ctrl + L"})["keys"], ["ctrl", "l"])
        self.assertEqual(normalize_action({"action": "key", "key": ["ctrl", "shift", "s"]})["keys"], ["ctrl", "shift", "s"])
        with self.assertRaises(ActionError):
            normalize_action({"action": "key", "keys": ["a", "ctrl"]})
        with self.assertRaises(ActionError):
            normalize_action({"action": "key", "keys": ["ctrl", "notakey"]})

    def test_blocked_system_shortcuts(self):
        win_r = normalize_action({"action": "key", "keys": ["win", "r"]})
        self.assertIsNotNone(blocked_reason(win_r))
        self.assertIsNone(blocked_reason(normalize_action({"action": "key", "keys": ["ctrl", "l"]})))
        self.assertIsNotNone(blocked_reason(normalize_action({"action": "key", "keys": ["win", "l"]})))

    def test_type_limits(self):
        action = normalize_action({"action": "type", "text": "hello"})
        self.assertEqual(action["text"], "hello")
        with self.assertRaises(ActionError):
            normalize_action({"action": "type", "text": ""})
        with self.assertRaises(ActionError):
            normalize_action({"action": "type", "text": "x" * 4001})

    def test_wait_scroll_drag_bounds(self):
        self.assertEqual(normalize_action({"action": "wait", "seconds": 0.5})["seconds"], 0.5)
        with self.assertRaises(ActionError):
            normalize_action({"action": "wait", "seconds": 11})
        self.assertEqual(normalize_action({"action": "scroll", "amount": -3.2})["amount"], -3)
        with self.assertRaises(ActionError):
            normalize_action({"action": "scroll", "amount": 0})
        drag = normalize_action({"action": "drag", "from_x": 1, "from_y": 2, "to_x": 3, "to_y": 4})
        self.assertEqual(drag["to_y"], 4.0)
        with self.assertRaises(ActionError):
            normalize_action({"action": "drag", "from_x": 1})

    def test_done_and_unknown_action(self):
        self.assertEqual(normalize_action({"action": "done", "summary": "ok"})["summary"], "ok")
        with self.assertRaises(ActionError):
            normalize_action({"action": "screenshot_everything"})
        with self.assertRaises(ActionError):
            normalize_action("click")

    def test_launch_action_and_start_menu_matching(self):
        action = normalize_action({"action": "launch", "app": "WPS Office"})
        self.assertEqual(action["action"], "launch")
        self.assertEqual(action["app"], "WPS Office")
        with self.assertRaises(ActionError):
            normalize_action({"action": "launch"})
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "WPS Office.lnk").write_bytes(b"")
            (root / "Keil uVision5.lnk").write_bytes(b"")
            (root / "WPS PDF.lnk").write_bytes(b"")
            self.assertEqual(find_start_menu_shortcut("WPS", [root]).name, "WPS Office.lnk")
            self.assertEqual(find_start_menu_shortcut("wps office", [root]).name, "WPS Office.lnk")
            self.assertEqual(find_start_menu_shortcut("Keil", [root]).name, "Keil uVision5.lnk")
            self.assertIsNone(find_start_menu_shortcut("Photoshop", [root]))


if __name__ == "__main__":
    unittest.main()
