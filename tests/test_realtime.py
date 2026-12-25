import base64
import io
import json
import queue
import threading
import time
import unittest

from PIL import Image

from superdive.actions import normalize_action
from superdive.capture import Frame
from superdive.planner import PlannerError
from superdive.realtime import (
    DEFAULT_REALTIME_MODEL,
    QwenRealtimePlanner,
    TOOL_NAME,
    _MAX_IMAGE_B64_BYTES,
    _encode_screenshot,
)


def make_frame(width=1920, height=1200, noise=False):
    if noise:
        image = Image.effect_noise((width, height), 80).convert("RGB")
    else:
        image = Image.new("RGB", (width, height), (30, 80, 140))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    data = buffer.getvalue()
    return Frame(index=1, captured_at=time.time(), width=width, height=height,
                 screen_width=width, screen_height=height, cursor=(0, 0), digest="test", jpeg=data)


class FakeSession:
    def __init__(self, events):
        self.scripted = list(events)
        self.calls = []
        self.closed = False
        self.connected = False

    def connect(self):
        self.connected = True
        return self

    def events(self):
        for event in self.scripted:
            yield event

    def update_session(self, **kwargs):
        self.calls.append(("update_session", kwargs))

    def create_item(self, item):
        self.calls.append(("create_item", item))

    def append_audio(self, audio_b64):
        self.calls.append(("append_audio", audio_b64))

    def append_video(self, video_b64):
        self.calls.append(("append_video", video_b64))

    def commit(self):
        self.calls.append(("commit", None))

    def create_response(self, *args, **kwargs):
        self.calls.append(("create_response", (args, kwargs)))

    def close(self):
        self.closed = True

    def named(self, name):
        return [payload for kind, payload in self.calls if kind == name]


class BlockingCancelSession(FakeSession):
    """A session that stays in an active response until cancelled."""

    def __init__(self):
        super().__init__([])
        self.queue = queue.Queue()
        self.cancel_called = False
        self.started = False

    def events(self):
        yield {"type": "session.updated", "session": {}}
        while True:
            try:
                event = self.queue.get(timeout=5)
            except queue.Empty:
                return
            yield event
            if event.get("type") in ("response.done", "response.canceled"):
                return

    def create_response(self, *args, **kwargs):
        super().create_response(*args, **kwargs)
        self.started = True
        self.queue.put({"type": "response.created", "response": {"id": "resp-1"}})

    def cancel_response(self):
        self.cancel_called = True
        self.queue.put({"type": "response.canceled"})


def tool_done(call_id, payload):
    return {
        "type": "response.function_call_arguments.done",
        "call_id": call_id,
        "name": TOOL_NAME,
        "arguments": json.dumps(payload, ensure_ascii=False),
    }


class QwenRealtimePlannerTests(unittest.TestCase):
    def make_planner(self, events):
        session = FakeSession(events)
        planner = QwenRealtimePlanner(
            api_key="test-key", workspace="ws-test", session_factory=lambda: session,
        )
        return planner, session

    def test_first_plan_uses_text_image_tools_and_returns_action(self):
        events = [
            {"type": "session.created"},
            {"type": "session.updated", "session": {}},
            {"type": "response.created", "response": {"id": "r1"}},
            # Qwen3.8 returns normalized 0..1000 coordinates, not pixels.
            tool_done("call_1", {"thought": "Click the input box", "action": "click", "x": 550, "y": 622}),
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            {"type": "response.created", "response": {"id": "r2"}},
            tool_done("call_2", {"thought": "Done", "action": "done", "summary": "sent hello"}),
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        frame = make_frame()

        action = planner.plan("打开豆包发你好", frame, [], dry_run=False)
        self.assertEqual(normalize_action(action), {
            "action": "click", "thought": "Click the input box", "x": 1056.0, "y": 746.4,
        })
        self.assertEqual(planner.last_timing["image_width"], 1280)
        self.assertEqual(planner.last_timing["image_height"], 800)
        self.assertEqual(planner.name, "qwen-realtime:" + DEFAULT_REALTIME_MODEL)
        self.assertTrue(session.connected)
        update = session.named("update_session")[0]
        self.assertEqual(update["output_modalities"], ["text"])
        self.assertFalse(update["enable_turn_detection"])
        self.assertEqual(update["tools"][0]["function"]["name"], TOOL_NAME)
        self.assertEqual(update["tools"][0]["type"], "function")
        self.assertIn("action", update["tools"][0]["function"]["parameters"]["properties"])
        self.assertIn("computer_action", update["instructions"])
        self.assertFalse(update["enable_search"])

        task_item = session.named("create_item")[0]
        self.assertEqual(task_item["type"], "message")
        self.assertEqual(task_item["content"][0]["type"], "input_text")
        self.assertEqual(task_item["content"][0]["text"], "打开豆包发你好")

        kinds = [kind for kind, _ in session.calls]
        self.assertLess(kinds.index("append_audio"), kinds.index("append_video"))
        self.assertEqual(kinds.count("append_audio"), 1)
        first_video = session.named("append_video")[0]
        self.assertLessEqual(len(first_video), _MAX_IMAGE_B64_BYTES)
        self.assertEqual(base64.b64decode(first_video)[:2], b"\xff\xd8")
        self.assertEqual(kinds.count("commit"), 1)
        self.assertEqual(len(session.named("create_response")), 1)

        # Second turn sends the real action result and a fresh frame, not the task again.
        action2 = planner.plan("打开豆包发你好", make_frame(), [
            {"action": action, "result": "clicked screen (1333, 1240)"},
        ], dry_run=False)
        self.assertEqual(action2["action"], "done")
        items = session.named("create_item")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[1], {
            "type": "function_call_output",
            "call_id": "call_1",
            "output": "clicked screen (1333, 1240)",
        })
        self.assertEqual(len(session.named("append_video")), 2)
        self.assertEqual(len(session.named("append_audio")), 2)
        self.assertEqual(len(session.named("create_response")), 2)
        # The live service requires an audio append before EVERY image append.
        kinds = [kind for kind, _ in session.calls]
        video_positions = [i for i, kind in enumerate(kinds) if kind == "append_video"]
        self.assertEqual(kinds[video_positions[1] - 1], "append_audio")
        planner.close()
        self.assertTrue(session.closed)

    def test_realtime_draw_marks_and_box_use_normalized_coordinates(self):
        events = [
            {"type": "session.created"},
            {"type": "session.updated", "session": {}},
            {"type": "response.created", "response": {"id": "r-draw"}},
            tool_done("call_draw", {
                "thought": "Explain and circle the formula",
                "action": "draw",
                "title": "质能方程",
                "note": "这个公式说明质量和能量可以互相转化。",
                "box": [500, 300, 400],
                "marks": [
                    {"type": "circle", "x": 300, "y": 300, "r": 80},
                    {"type": "arrow", "from_x": 500, "from_y": 400, "to_x": 420, "to_y": 350, "color": "blue"},
                    {"type": "text", "x": 600, "y": 150, "text": "质量 m", "size": 32, "color": "blue"},
                ],
            }),
            {"type": "response.done", "response": {"id": "r-draw", "output": []}},
        ]
        planner, session = self.make_planner(events)
        frame = make_frame()  # 1920 x 1200 in this test; Qwen receives a resized image.
        raw = planner.plan("讲一下这个公式", frame, [], dry_run=False)
        self.assertEqual(raw["action"], "draw")
        self.assertNotIn("marks", raw)
        self.assertAlmostEqual(raw["box"][0], 960.0)
        self.assertAlmostEqual(raw["box"][1], 360.0)
        self.assertAlmostEqual(raw["box"][2], 768.0)
        action = normalize_action(raw)
        self.assertEqual(action["action"], "draw")
        self.assertIn("质量 m", action["svg"])
        self.assertIn('<ellipse cx="576.00" cy="360.00" rx="96.00" ry="96.00"', action["svg"])
        self.assertIn("<polygon", action["svg"])
        self.assertIn('fill-opacity="0.93"', action["svg"])
        update = session.named("update_session")[0]
        props = update["tools"][0]["function"]["parameters"]["properties"]
        self.assertIn("draw", props["action"]["enum"])
        self.assertIn("marks", props)
        self.assertIn("clear", props)
        self.assertIn("marks", update["instructions"])
        planner.close()

    def test_realtime_draw_marks_out_of_range_requests_normalized_retry(self):
        from superdive.planner import PlannerError
        from superdive.realtime import _normalized_coords_to_frame

        with self.assertRaises(PlannerError) as ctx:
            _normalized_coords_to_frame({
                "action": "draw", "note": "说明",
                "marks": [{"type": "circle", "x": 1500, "y": 300, "r": 50}],
            }, make_frame())
        self.assertIn("归一化", str(ctx.exception))
        self.assertIn("0–1000", str(ctx.exception))

    def test_text_only_reply_is_a_clear_error(self):
        events = [
            {"type": "session.updated", "session": {}},
            {"type": "response.text.delta", "delta": "I will click the input box."},
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            {"type": "response.text.delta", "delta": "I will click the input box."},
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        with self.assertRaises(PlannerError) as ctx:
            planner.plan("打开豆包发你好", make_frame(), [], dry_run=True)
        self.assertIn("没有调用", str(ctx.exception))
        self.assertIn("I will click", str(ctx.exception))
        self.assertEqual(len(session.named("create_response")), 2)
        correction = session.named("create_item")[-1]
        self.assertEqual(correction["type"], "message")
        self.assertIn("Do not answer with prose", correction["content"][0]["text"])
        planner.close()
        self.assertTrue(session.closed)

    def test_bare_json_reply_is_accepted_as_fallback_and_result_fed_back(self):
        events = [
            {"type": "session.updated", "session": {}},
            {"type": "response.text.delta", "delta": '{"thought":"Click input","action":"click","x":550,"y":622}'},
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            {"type": "response.text.delta", "delta": '{"thought":"Done","action":"done","summary":"sent"}'},
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        action = planner.plan("打开豆包发你好", make_frame(), [], dry_run=True)
        self.assertEqual(normalize_action(action)["action"], "click")
        self.assertEqual(action["x"], 1056.0)
        self.assertTrue(planner._pending_text_reply)

        action2 = planner.plan("打开豆包发你好", make_frame(), [
            {"action": action, "result": "clicked screen (1418, 1251)"},
        ], dry_run=True)
        self.assertEqual(action2["action"], "done")
        message = session.named("create_item")[-1]
        self.assertEqual(message["type"], "message")
        self.assertIn("Result of your previous action: clicked screen (1418, 1251)",
                      message["content"][0]["text"])
        self.assertEqual(len([i for i in session.named("create_item") if i["type"] == "function_call_output"]), 0)
        planner.close()

    def test_error_event_surfaces_code_and_message(self):
        events = [
            {"type": "session.updated", "session": {}},
            {"type": "error", "error": {"code": "InvalidParameter", "message": "tools is invalid"}},
        ]
        planner, session = self.make_planner(events)
        with self.assertRaises(PlannerError) as ctx:
            planner.plan("打开豆包", make_frame(), [], dry_run=True)
        self.assertIn("InvalidParameter", str(ctx.exception))
        self.assertIn("tools is invalid", str(ctx.exception))
        planner.close()

    def test_invalid_tool_arguments_are_rejected(self):
        events = [
            {"type": "session.updated", "session": {}},
            {"type": "response.function_call_arguments.done", "call_id": "c1",
             "name": TOOL_NAME, "arguments": "{not json"},
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            {"type": "response.function_call_arguments.done", "call_id": "c2",
             "name": TOOL_NAME, "arguments": "{still not json"},
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        with self.assertRaises(PlannerError) as ctx:
            planner.plan("打开豆包", make_frame(), [], dry_run=True)
        self.assertIn("不是合法 JSON", str(ctx.exception))
        self.assertEqual(len(session.named("create_response")), 2)
        correction = session.named("create_item")[-1]
        self.assertEqual(correction["type"], "function_call_output")
        self.assertEqual(correction["call_id"], "c1")
        self.assertIn("No action was executed", correction["output"])
        planner.close()

    def test_invalid_arguments_get_one_retry_then_valid_action(self):
        events = [
            {"type": "session.updated", "session": {}},
            {"type": "response.function_call_arguments.done", "call_id": "c1", "name": TOOL_NAME,
             "arguments": '{"action":"click","x":305, 194}'},
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            tool_done("c2", {"thought": "点击新建按钮", "action": "click", "x": 305, "y": 194}),
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        action = planner.plan("打开WPS新建文档", make_frame(), [], dry_run=True)
        # For x-missing-y shorthand we repair locally without spending a retry.
        self.assertEqual(action["x"], 585.6)
        self.assertEqual(planner._turns_in_session, 1)
        self.assertEqual(len(session.named("create_response")), 1)
        self.assertNotIn("retries", planner.last_timing)
        self.assertEqual(planner._pending_call_id, "c1")
        planner.close()

        events2 = [
            {"type": "session.updated", "session": {}},
            {"type": "response.function_call_arguments.done", "call_id": "c1", "name": TOOL_NAME,
             "arguments": "{not json"},
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            tool_done("c2", {"thought": "点击新建按钮", "action": "click", "x": 305, "y": 194}),
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events2)
        action = planner.plan("打开WPS新建文档", make_frame(), [], dry_run=True)
        self.assertEqual(action["x"], 585.6)
        self.assertEqual(planner.last_timing.get("retries"), 1)
        self.assertEqual(planner._turns_in_session, 2)
        self.assertEqual(len(session.named("create_response")), 2)
        pending_items = [i for i in session.named("create_item") if i["type"] == "function_call_output"]
        # retry output for bad call c1; no execute result yet
        self.assertEqual(pending_items[0]["call_id"], "c1")
        self.assertIn("ERROR", pending_items[0]["output"])
        self.assertEqual(planner._pending_call_id, "c2")
        planner.close()

    def test_coordinate_shorthand_missing_y_key_is_repaired(self):
        events = [
            {"type": "session.updated", "session": {}},
            {"type": "response.function_call_arguments.done", "call_id": "c1", "name": TOOL_NAME,
             "arguments": '{"thought":"点击新建按钮","action":"click","x":305, 194}'},
            {"type": "response.done", "response": {"id": "r1", "output": []}},
        ]
        planner, session = self.make_planner(events)
        action = planner.plan("打开WPS新建文档", make_frame(), [], dry_run=True)
        self.assertEqual(normalize_action(action), {
            "action": "click", "thought": "点击新建按钮", "x": 585.6, "y": 232.8,
        })
        self.assertTrue(planner.last_timing.get("arguments_repaired"))
        planner.close()

    def test_out_of_range_normalized_coordinate_is_rejected(self):
        events = [
            {"type": "session.updated", "session": {}},
            tool_done("c1", {"action": "click", "x": 1500, "y": 500}),
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            tool_done("c2", {"action": "click", "x": 1500, "y": 500}),
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        with self.assertRaises(PlannerError) as ctx:
            planner.plan("打开豆包", make_frame(), [], dry_run=True)
        self.assertIn("0–1000", str(ctx.exception))
        self.assertIn("原始参数", str(ctx.exception))
        self.assertEqual(len(session.named("create_response")), 2)
        correction = session.named("create_item")[-1]
        self.assertEqual(correction["type"], "function_call_output")
        self.assertIn("NOT image pixels", correction["output"])
        planner.close()

    def test_out_of_range_coordinates_retry_with_normalized_hint_then_succeed(self):
        events = [
            {"type": "session.updated", "session": {}},
            tool_done("c1", {"thought": "点击行距按钮", "action": "click", "x": 1082.0, "y": 162.0}),
            {"type": "response.done", "response": {"id": "r1", "output": []}},
            tool_done("c2", {"thought": "点击行距按钮", "action": "click", "x": 562, "y": 162}),
            {"type": "response.done", "response": {"id": "r2", "output": []}},
        ]
        planner, session = self.make_planner(events)
        action = planner.plan("打开WPS设置行距", make_frame(), [], dry_run=True)
        self.assertEqual(action["action"], "click")
        self.assertEqual(action["x"], round(562 / 1000.0 * 1920, 2))
        self.assertEqual(action["y"], round(162 / 1000.0 * 1200, 2))
        self.assertEqual(planner.last_timing.get("retries"), 1)
        correction = session.named("create_item")[-1]
        self.assertEqual(correction["type"], "function_call_output")
        self.assertEqual(correction["call_id"], "c1")
        self.assertIn("NORMALIZED to 0..1000", correction["output"])
        self.assertIn("NOT image pixels", correction["output"])
        self.assertEqual(planner._pending_call_id, "c2")
        planner.close()

    def test_rotates_session_and_carries_history_after_turn_limit(self):
        sessions = []

        def factory():
            prefix = "s%d" % len(sessions)
            events = [{"type": "session.updated", "session": {}}]
            for index in range(2):
                events.append(tool_done("%s-c%d" % (prefix, index), {"action": "wait", "seconds": 0.2}))
                events.append({"type": "response.done", "response": {"id": "%s-r%d" % (prefix, index), "output": []}})
            session = FakeSession(events)
            sessions.append(session)
            return session

        planner = QwenRealtimePlanner(
            api_key="key", workspace="", max_turns_per_session=2, session_factory=factory,
        )
        history = []
        for _ in range(5):
            action = planner.plan("打开豆包发你好", make_frame(), history, dry_run=True)
            self.assertEqual(action["action"], "wait")
            history.append({"action": action, "result": "waited 0.20s"})

        # Turns 1-2 use session 1, turns 3-4 session 2, turn 5 session 3.
        self.assertEqual(len(sessions), 3)
        self.assertTrue(sessions[0].closed)
        self.assertTrue(sessions[1].closed)
        self.assertFalse(sessions[2].closed)
        first_msg = sessions[1].named("create_item")[0]["content"][0]["text"]
        self.assertIn("打开豆包发你好", first_msg)
        self.assertIn("Recent executed steps", first_msg)
        self.assertIn("waited 0.20s", first_msg)
        # A recycled session starts with a normal user message, not function_call_output.
        self.assertEqual(sessions[1].named("create_item")[0]["type"], "message")
        planner.close()
        self.assertTrue(sessions[2].closed)

    def test_stop_event_cancels_an_inflight_realtime_response(self):
        session = BlockingCancelSession()
        planner = QwenRealtimePlanner(api_key="key", workspace="", session_factory=lambda: session)
        stop = threading.Event()
        planner.bind_stop_event(stop)
        outcome = {}

        def worker():
            try:
                outcome["action"] = planner.plan("打开豆包发你好", make_frame(), [], dry_run=True)
            except Exception as exc:
                outcome["error"] = str(exc)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        deadline = time.monotonic() + 2.0
        while not session.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(session.started, "the fake session never received response.create")
        stop.set()
        thread.join(3.0)
        self.assertFalse(thread.is_alive(), "planner.plan stayed blocked after stop_event")
        self.assertTrue(session.cancel_called)
        self.assertIn("已取消", outcome.get("error", ""))
        planner.close()

    def test_requires_key_but_workspace_is_optional(self):
        with self.assertRaises(PlannerError):
            QwenRealtimePlanner(api_key="", workspace="ws", session_factory=lambda: FakeSession([]))
        planner = QwenRealtimePlanner(api_key="key", workspace="", session_factory=lambda: FakeSession([]))
        self.assertIsNone(planner.workspace)

    def test_large_frame_is_compressed_under_protocol_limits(self):
        frame = make_frame(noise=True)
        self.assertGreater(len(frame.jpeg), 190 * 1000)
        encoded = _encode_screenshot(frame)
        self.assertLessEqual(len(encoded), _MAX_IMAGE_B64_BYTES)
        raw = base64.b64decode(encoded)
        self.assertLessEqual(len(raw), 190 * 1000)
        image = Image.open(io.BytesIO(raw))
        self.assertLessEqual(image.width, 1280)
        self.assertEqual(image.format, "JPEG")


if __name__ == "__main__":
    unittest.main()
