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

    def test_modern_window_classification_uses_real_mouse_only_for_uwp_and_winui(self):
        from superdive.actions import _is_modern_target

        self.assertTrue(_is_modern_target({"process": "SystemSettings.exe", "class": "ApplicationFrameWindow"}))
        self.assertTrue(_is_modern_target({"process": "ApplicationFrameHost.exe", "class": "ApplicationFrameWindow"}))
        self.assertTrue(_is_modern_target({"process": "SomeApp.exe", "class": "Windows.UI.Core.CoreWindow"}))
        self.assertTrue(_is_modern_target({"process": "SomeApp.exe", "class": "WinUIDesktopWin32WindowClass"}))
        self.assertFalse(_is_modern_target({"process": "notepad.exe", "class": "Notepad"}))
        self.assertFalse(_is_modern_target({"process": "msedge.exe", "class": "Chrome_WidgetWin_1"}))
        self.assertFalse(_is_modern_target({}))

    def test_modern_target_dispatches_real_mouse_click_and_scroll(self):
        from superdive.actions import WindowsExecutor

        executor = WindowsExecutor.__new__(WindowsExecutor)
        with patch("superdive.actions._WindowPointer") as pointer_cls, \
                patch("superdive.actions._real_mouse_click") as real_click, \
                patch("superdive.actions._real_mouse_scroll") as real_scroll, \
                patch("superdive.actions._send_inputs") as physical, \
                patch("superdive.actions.time.sleep"):
            pointer = pointer_cls.return_value
            pointer.non_client = False
            pointer.real_mouse = True
            pointer.target = {"process": "SystemSettings.exe", "class": "ApplicationFrameWindow"}
            result = executor.execute({"action": "click", "x": 10, "y": 20}, make_frame())
            real_click.assert_called_once_with(20, 40, 1)
            self.assertIn("via real mouse", result)
            self.assertIn("SystemSettings.exe", result)
            pointer.send.assert_not_called()
            result = executor.execute({"action": "scroll", "x": 10, "y": 20, "amount": -2}, make_frame())
            real_scroll.assert_called_once_with(20, 40, -2)
            self.assertIn("via real mouse", result)
            physical.assert_not_called()

    def test_real_mouse_fallback_is_remembered_for_the_same_window(self):
        from superdive.actions import WindowsExecutor

        action = {"action": "click", "x": 10, "y": 20}
        executor = WindowsExecutor.__new__(WindowsExecutor)
        with patch("superdive.actions._WindowPointer") as pointer_cls, \
                patch("superdive.actions._real_mouse_click") as real_click, \
                patch("superdive.actions.time.sleep"):
            pointer = pointer_cls.return_value
            pointer.non_client = False
            pointer.real_mouse = False
            pointer.root = 777
            pointer.target = {"process": "UnknownApp.exe", "class": "CustomControl"}
            first = executor.execute(action, make_frame())
            self.assertIn("via virtual mouse", first)
            real_click.assert_not_called()
            retry = executor.execute_real_mouse(action, make_frame())
            self.assertIn("via real mouse fallback", retry)
            real_click.assert_called_once_with(20, 40, 1)
            self.assertEqual(pointer.send.call_count, 3)
            real_click.reset_mock()
            later = executor.execute(action, make_frame())
            self.assertIn("via real mouse", later)
            self.assertNotIn("fallback", later)
            real_click.assert_called_once_with(20, 40, 1)
            self.assertEqual(pointer.send.call_count, 3)

    def test_real_mouse_click_sends_absolute_move_and_button_events(self):
        from superdive.actions import (
            _MOUSEEVENTF_ABSOLUTE, _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP,
            _MOUSEEVENTF_MOVE, _MOUSEEVENTF_VIRTUALDESK, _real_mouse_click,
        )

        with patch("superdive.actions._send_inputs") as send, patch("superdive.actions.time.sleep"):
            _real_mouse_click(100, 200, count=2)
        batches = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(batches), 5)
        items = [item for batch in batches for item in batch]
        flags = [item.u.mi.dwFlags for item in items]
        self.assertEqual(flags[0], _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK)
        self.assertEqual(flags[1:], [_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP,
                                    _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP])

    def test_launch_windows_settings_uses_ms_settings_uri(self):
        from superdive.actions import WindowsExecutor, _is_windows_settings_query

        self.assertTrue(_is_windows_settings_query("Windows Settings"))
        self.assertTrue(_is_windows_settings_query("设置"))
        self.assertFalse(_is_windows_settings_query("File Converter Settings"))
        window = {"hwnd": 123, "title": "设置", "class": "ApplicationFrameWindow", "pid": 456, "area": 900}
        executor = WindowsExecutor.__new__(WindowsExecutor)
        with patch("superdive.actions._list_candidate_windows", side_effect=[[], [window]]), \
                patch("superdive.actions._process_name", return_value="SystemSettings.exe"), \
                patch("superdive.actions._activate_window", return_value=True) as activate, \
                patch("superdive.actions.find_start_menu_shortcut") as shortcut, \
                patch("superdive.actions.os.startfile") as startfile, \
                patch("superdive.actions.time.sleep"):
            result = executor.execute({"action": "launch", "app": "Windows Settings"}, make_frame())
        startfile.assert_called_once_with("ms-settings:")
        shortcut.assert_not_called()
        activate.assert_called_once_with(123)
        self.assertIn("Windows Settings", result)
        self.assertIn("设置", result)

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

    def test_draw_action_validation(self):
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1280 800'>"
            "<circle cx='420' cy='330' r='86' fill='none' stroke='#FFB020' stroke-width='6'/>"
            "<text x='600' y='430' font-size='30'>为什么？</text></svg>"
        )
        action = normalize_action({
            "action": "draw", "title": "公式含义", "note": "两边同乘 c²。",
            "box": [760, 160, 420], "svg": svg,
        })
        self.assertEqual(action["action"], "draw")
        self.assertEqual(action["note"], "两边同乘 c²。")
        self.assertEqual(action["box"], [760.0, 160.0, 420.0])
        self.assertIn("<circle", action["svg"])
        self.assertIn("为什么？", action["svg"])
        cleared = normalize_action({"action": "draw", "clear": True})
        self.assertTrue(cleared["clear"])
        self.assertEqual(cleared["svg"], "")
        for bad in (
            {"action": "draw"},
            {"action": "draw", "clear": "yes", "note": "x"},
            {"action": "draw", "note": "x", "box": [1, 2]},
            {"action": "draw", "note": "x", "box": [1, 2, 0]},
            {"action": "draw", "note": "x", "box": [1, 2, True]},
            {"action": "draw", "svg": "<svg><script>alert(1)</script></svg>"},
            {"action": "draw", "svg": "<svg></svg>"},
            {"action": "draw", "note": "x" * 701},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ActionError):
                    normalize_action(bad)

    def test_draw_does_not_send_mouse_or_keyboard_input(self):
        from superdive.actions import WindowsExecutor

        executor = WindowsExecutor.__new__(WindowsExecutor)
        action = normalize_action({
            "action": "draw", "title": "公式含义", "note": "这个公式描述质量与能量的关系。",
            "box": [760, 160, 420],
            "svg": "<svg viewBox='0 0 1280 800'><path d='M 100 100 L 300 200' "
                   "fill='none' stroke='#FFB020' stroke-width='5'/></svg>",
        })
        with patch("superdive.actions._send_inputs") as physical, \
                patch("superdive.actions._WindowPointer") as pointer:
            result = executor.execute(action, make_frame())
        self.assertIn("drawing layer", result)
        self.assertIn("explanation card", result)
        self.assertIn("underlying apps untouched", result)
        physical.assert_not_called()
        pointer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
