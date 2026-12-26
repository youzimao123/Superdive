from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from superdive.capture import Frame
from superdive.planner import OpenAICompatiblePlanner, PlannerError, PlannerFormatError, extract_text, parse_plan


def make_frame() -> Frame:
    return Frame(
        index=7, captured_at=0.0, width=1280, height=800,
        screen_width=2560, screen_height=1600, cursor=(500, 600),
        digest="x", jpeg=b"\xff\xd8fakejpeg",
    )


class ParseTests(unittest.TestCase):
    def test_parse_fenced_json(self):
        self.assertEqual(parse_plan('```json\n{"action":"done","summary":"ok"}\n```')["action"], "done")

    def test_parse_json_with_chatter(self):
        value = parse_plan('I will click.\n{"thought":"x","action":"click","x":1,"y":2}\nDone.')
        self.assertEqual(value["action"], "click")
        self.assertEqual(value["x"], 1)

    def test_parse_invalid_raises(self):
        with self.assertRaises(PlannerFormatError):
            parse_plan("not json at all")

    def test_extract_text(self):
        self.assertEqual(extract_text("abc"), "abc")
        self.assertEqual(extract_text([{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {"url": "x"}}]), "a")


class HttpPlannerTests(unittest.TestCase):
    def setUp(self):
        received = {}
        self.received = received

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                received["path"] = self.path
                received["auth"] = self.headers.get("Authorization")
                received["body"] = body
                content = '{"thought":"test ok","action":"done","summary":"完成"}'
                payload = {"choices": [{"message": {"role": "assistant", "content": "```json\n" + content + "\n```"}}],
                           "usage": {"total_tokens": 42}}
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_openai_compatible_request_and_parse(self):
        port = self.server.server_address[1]
        planner = OpenAICompatiblePlanner(
            base_url="http://127.0.0.1:%d/v1" % port, model="mock-vision", api_key="test-key", timeout=5.0,
            stream=False,
        )
        result = planner.plan("do the thing", make_frame(), [], dry_run=True)
        self.assertEqual(result["action"], "done")
        self.assertEqual(result["summary"], "完成")
        self.assertEqual(planner.last_usage["total_tokens"], 42)
        self.assertEqual(self.received["path"], "/v1/chat/completions")
        self.assertEqual(self.received["auth"], "Bearer test-key")
        body = self.received["body"]
        self.assertEqual(body["model"], "mock-vision")
        user_content = body["messages"][1]["content"]
        self.assertEqual(user_content[1]["type"], "image_url")
        self.assertTrue(user_content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("DRY RUN", user_content[0]["text"])
        self.assertIn("POINTER IN SCREENSHOT: 250,300", user_content[0]["text"])
        self.assertFalse(body["stream"])


class StreamingPlannerTests(unittest.TestCase):
    def setUp(self):
        received = {}
        self.received = received
        content = '```json\n{"thought":"stream ok","action":"done","summary":"流式完成"}\n```'
        pieces = [content[i:i + 14] for i in range(0, len(content), 14)]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                received["body"] = body
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    for piece in pieces:
                        chunk = {"choices": [{"index": 0, "delta": {"content": piece}}]}
                        self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(0.02)
                    self.wfile.write(("data: " + json.dumps(
                        {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 9, "total_tokens": 109}},
                        ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    # The client stops as soon as the JSON action is complete; that is the point.
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_sse_stream_returns_action_and_timing(self):
        port = self.server.server_address[1]
        planner = OpenAICompatiblePlanner(
            base_url="http://127.0.0.1:%d/v1" % port, model="mock-vision", api_key="test-key",
            timeout=5.0, stream=True,
        )
        try:
            result = planner.plan("do the thing", make_frame(), [], dry_run=False)
        finally:
            planner.close()
        self.assertEqual(result["action"], "done")
        self.assertEqual(result["summary"], "流式完成")
        self.assertTrue(planner.last_stream)
        self.assertEqual(self.received["body"]["stream"], True)
        timing = planner.last_timing
        self.assertEqual(timing["mode"], "stream")
        self.assertIn("first_token_seconds", timing)
        self.assertIn("complete_seconds", timing)
        self.assertIn("total_seconds", timing)
        self.assertGreaterEqual(timing["complete_seconds"], timing["first_token_seconds"])


class ThinkingToggleTests(unittest.TestCase):
    def test_deepseek_official_disables_thinking(self):
        with patch.dict(os.environ, {"SUPERDIVE_THINKING": "auto"}):
            planner = OpenAICompatiblePlanner(
                base_url="https://api.deepseek.com/v1", model="deepseek-flash", api_key="test",
            )
            self.assertTrue(planner.send_thinking_disabled)
            body = planner._body("task", make_frame(), [], True, stream=False)
            self.assertEqual(body["thinking"], {"type": "disabled"})

    def test_other_endpoint_does_not_get_deepseek_thinking_field(self):
        with patch.dict(os.environ, {"SUPERDIVE_THINKING": "auto"}):
            planner = OpenAICompatiblePlanner(
                base_url="https://cooper-api.com/v1", model="gpt-6.1-terra", api_key="test",
            )
            self.assertFalse(planner.send_thinking_disabled)
            body = planner._body("task", make_frame(), [], True, stream=False)
            self.assertNotIn("thinking", body)

    def test_ark_official_disables_thinking_too(self):
        with patch.dict(os.environ, {"SUPERDIVE_THINKING": "auto"}):
            planner = OpenAICompatiblePlanner(
                base_url="https://ark.cn-beijing.volces.com/api/v3",
                model="doubao-seed-2-2-turbo-261215", api_key="test",
            )
            self.assertTrue(planner.send_thinking_disabled)
            body = planner._body("task", make_frame(), [], True, stream=False)
            self.assertEqual(body["thinking"], {"type": "disabled"})

    def test_env_can_restore_provider_thinking_default(self):
        with patch.dict(os.environ, {"SUPERDIVE_THINKING": "default"}):
            planner = OpenAICompatiblePlanner(
                base_url="https://api.deepseek.com/v1", model="deepseek-flash", api_key="test",
            )
            self.assertFalse(planner.send_thinking_disabled)
            self.assertNotIn("thinking", planner._body("task", make_frame(), [], True, stream=False))

    def test_console_url_is_rejected_with_helpful_message(self):
        planner = OpenAICompatiblePlanner(
            base_url="https://console.volcengine.com/v1", model="Doubao-Seed-Realtime-1.0", api_key="test",
            stream=False,
        )
        with self.assertRaises(PlannerError) as ctx:
            planner.plan("打开豆包", make_frame(), [])
        self.assertIn("网页控制台", str(ctx.exception))
        self.assertIn("ark.cn-beijing.volces.com", str(ctx.exception))

    def test_realtime_model_is_rejected_with_helpful_message(self):
        planner = OpenAICompatiblePlanner(
            base_url="https://ark.cn-beijing.volces.com/api/v3", model="Doubao-Seed-Realtime-1.0",
            api_key="test", stream=False,
        )
        with self.assertRaises(PlannerError) as ctx:
            planner.plan("打开豆包", make_frame(), [])
        self.assertIn("Realtime", str(ctx.exception))
        self.assertIn("Chat Completions", str(ctx.exception))


class OutputBudgetTests(unittest.TestCase):
    def test_default_output_budget_and_env_override(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPERDIVE_MAX_TOKENS", None)
            planner = OpenAICompatiblePlanner(
                base_url="https://example.invalid/v1", model="mock-vision", api_key="test", stream=False,
            )
            self.assertEqual(planner.max_tokens, 16384)
            self.assertEqual(
                planner._body("task", make_frame(), [], True, stream=False)["max_tokens"], 16384,
            )
        with patch.dict(os.environ, {"SUPERDIVE_MAX_TOKENS": "4096"}):
            planner = OpenAICompatiblePlanner(
                base_url="https://example.invalid/v1", model="mock-vision", api_key="test", stream=False,
            )
            self.assertEqual(planner.max_tokens, 4096)
        with patch.dict(os.environ, {"SUPERDIVE_MAX_TOKENS": "not-a-number"}):
            planner = OpenAICompatiblePlanner(
                base_url="https://example.invalid/v1", model="mock-vision", api_key="test", stream=False,
            )
            self.assertEqual(planner.max_tokens, 16384)
        planner = OpenAICompatiblePlanner(
            base_url="https://example.invalid/v1", model="mock-vision", api_key="test",
            stream=False, max_tokens=777,
        )
        self.assertEqual(planner.max_tokens, 777)

    def test_truncated_stream_explains_length_limit(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                chunks = [
                    {"choices": [{"index": 0, "delta": {
                        "content": '{"thought":"write long text","action":"type","text":"股票分析报告\\n\\n一、公司概况'}}]},
                    {"choices": [{"index": 0, "delta": {"content": "仍在继续"}, "finish_reason": "length"}]},
                ]
                for chunk in chunks:
                    self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        planner = None
        try:
            planner = OpenAICompatiblePlanner(
                base_url="http://127.0.0.1:%d/v1" % server.server_address[1],
                model="mock-vision", api_key="test", stream=True, timeout=5.0, max_tokens=260,
            )
            with self.assertRaises(PlannerError) as ctx:
                planner.plan("写长文", make_frame(), [], dry_run=False)
            message = str(ctx.exception)
            self.assertIn("输出预算", message)
            self.assertIn("SUPERDIVE_MAX_TOKENS", message)
            self.assertIn("260", message)
        finally:
            if planner is not None:
                planner.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class TeachingPromptTests(unittest.TestCase):
    def test_system_prompt_teaches_drawing_and_history_omits_svg_bulk(self):
        from superdive.planner import SYSTEM_PROMPT

        self.assertIn("TEACHING / ANNOTATION", SYSTEM_PROMPT)
        self.assertIn('"action":"draw"', SYSTEM_PROMPT)
        self.assertIn("SCREENSHOT_WIDTH", SYSTEM_PROMPT)
        self.assertIn("Never ping-pong", SYSTEM_PROMPT)
        self.assertIn("same language as the user's latest task", SYSTEM_PROMPT)
        planner = OpenAICompatiblePlanner(
            base_url="https://api.example.com/v1", model="m", api_key="k", timeout=1.0,
        )
        self.assertEqual(planner.history_limit, 24)
        svg = "<svg>" + ("x" * 5000) + "</svg>"
        prompt = planner._prompt_text("讲一下这个公式", make_frame(), [{
            "action": {"action": "draw", "note": "两边同乘 c²，等式仍然成立。", "svg": svg},
            "result": "added a drawing layer; shown an explanation card",
        }], dry_run=False)
        self.assertNotIn("x" * 200, prompt)
        self.assertIn("svg_chars", prompt)
        self.assertIn("两边同乘 c²", prompt)
        self.assertIn("讲一下这个公式", prompt)


if __name__ == "__main__":
    unittest.main()
