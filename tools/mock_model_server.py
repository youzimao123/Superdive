"""A tiny OpenAI-compatible Chat Completions mock server for offline Superdive demos.

It accepts one POST to /v1/chat/completions containing an image/jpeg data URL,
then alternates: first call -> a harmless "wait" action, later calls -> "done".
No real model or network access is involved.
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_handler():
    state = {"calls": 0, "has_image": False}

    class Handler(BaseHTTPRequestHandler):
        server_version = "SuperdiveMock/0.1"

        def log_message(self, fmt, *args):
            return

        def _send_json(self, status: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path.rstrip("/") == "/v1/models":
                self._send_json(200, {"object": "list", "data": [{"id": "mock-vision", "object": "model"}]})
            else:
                self._send_json(404, {"error": {"message": "GET not found; try /v1/models"}})

        def do_POST(self):
            if self.path.rstrip("/") != "/v1/chat/completions":
                self._send_json(404, {"error": {"message": "POST not found; use /v1/chat/completions"}})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"error": {"message": "invalid JSON body"}})
                return
            messages = body.get("messages", [])
            has_image = False
            prompt_text = ""
            for message in messages:
                content = message.get("content")
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict):
                            if part.get("type") == "image_url":
                                url = (part.get("image_url") or {}).get("url", "")
                                if isinstance(url, str) and url.startswith("data:image/jpeg;base64,"):
                                    has_image = True
                            if part.get("type") == "text" and isinstance(part.get("text"), str):
                                prompt_text = part["text"]
                elif isinstance(content, str):
                    prompt_text = content
            if not has_image:
                self._send_json(400, {"error": {"message": "mock server expects an image_url data:image/jpeg;base64,... part"}})
                return
            state["has_image"] = True
            state["calls"] += 1
            n = state["calls"]
            if n == 1:
                content = json.dumps(
                    {"thought": "本地 mock：先等一小会，让画面稳定。", "action": "wait", "seconds": 0.05},
                    ensure_ascii=False,
                )
            else:
                content = json.dumps(
                    {"thought": "本地 mock：流程验证完成。", "action": "done",
                     "summary": "Mock 模型：截图、规划、动作回路都跑通了（未调用真实模型）。"},
                    ensure_ascii=False,
                )
            print("mock request #%d: image=%s dry_run=%s chars=%d" % (
                n, has_image, "DRY RUN" in prompt_text, len(prompt_text)), flush=True)
            self._send_json(200, {
                "id": "chatcmpl-mock-%d" % n,
                "object": "chat.completion",
                "model": body.get("model", "mock-vision"),
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": "```json\n" + content + "\n```"},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 123, "completion_tokens": 45, "total_tokens": 168},
            })

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Superdive offline mock vision model")
    parser.add_argument("--port", type=int, default=8799)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler())
    print("Superdive mock model listening on http://127.0.0.1:%d/v1" % args.port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
