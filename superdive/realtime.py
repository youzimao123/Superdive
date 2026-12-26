"""Qwen-Omni-Realtime planner (text in, desktop images in, tool calls out).

This is an alternative to the per-step Chat Completions planner.  It keeps one
WebSocket session open for the whole task.  The model receives the user's text
task, JPEG frames of the desktop and tool results, and responds by calling the
``computer_action`` function (or, failing that, returns text which we reject
with a clear error).

This planner does not consume microphone audio.  Qwen's WebSocket protocol
requires an ``input_audio_buffer.append`` before every image, so a 100 ms block
of digital silence is sent before each frame as protocol scaffolding.  Optional
voice dictation happens before planning in ``voice.py`` and arrives as task text.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import re
import threading
import time
from typing import Any, Callable, Iterator

from .board import BoardError, draw_marks_to_svg
from .capture import Frame
from .config import DEFAULT_REALTIME_MODEL, DEFAULT_REALTIME_REGION
from .planner import SYSTEM_PROMPT, PlannerError, parse_plan


TOOL_NAME = "computer_action"
_MAX_IMAGE_B64_BYTES = 256 * 1024
_MAX_IMAGE_RAW_BYTES = 190 * 1000
# 100 ms of 16 kHz mono 16-bit PCM zeroes.  No microphone input is captured.
_SILENT_AUDIO_B64 = base64.b64encode(b"\x00\x00" * 1600).decode("ascii")


REALTIME_INSTRUCTIONS = SYSTEM_PROMPT.replace(
    "Reply with ONE JSON object only. No markdown fences, no commentary.",
    "In this realtime session you must respond ONLY by calling the computer_action "
    "tool exactly once per turn. Put the fields of the ONE JSON action object into "
    "the tool arguments. Do not answer with prose or a bare JSON text reply.",
) + """

Realtime tool mode:
- You are connected to a live desktop session. Each turn gives you the latest screenshot as an image.
- Call `computer_action` exactly once with one action; never return multiple tool calls in a turn.
- Never answer with plain text or markdown. If the task is finished, call the tool with action "done".
- COORDINATE CONVENTION FOR THIS REALTIME SESSION (overrides the pixel examples above):
  x and y are NOT screenshot pixels. Output normalized numbers in the range 0..1000:
  x=0 is the left edge, x=1000 the right edge; y=0 the top edge, y=1000 the bottom edge.
  Values above 1000 are invalid even if the screenshot is 1280x800; NEVER output image pixel coordinates.
  This applies to x, y, from_x, from_y, to_x and to_y. Superdive converts them to screen coordinates.
- After typing into an app or clicking a send/submit button, the effect may not appear in the
  screenshot on the same turn. If you have not yet seen the message/conversation change, call
  wait (0.5-1s) and verify on the next screenshot instead of immediately claiming done.
- Coordinates must be written as proper JSON with BOTH keys, e.g. {"x": 305, "y": 194}.
  Never write {"x": 305, 194} or omit the y key; quote every key and separate every pair with a comma.
- TEACHING / WHITEBOARD IN REALTIME (overrides the SVG instructions above for draw):
  When the user asks to explain, annotate or draw on the screen, call computer_action with action "draw".
  In realtime use "marks" (NOT "svg"): all numbers in marks are normalized 0..1000, same axes as click coordinates.
  Each mark is an object with "type" plus fields:
    circle: x, y, r  (r is in y-axis 0..1000 units; r=60 means 6% of screen height)
    ellipse: x, y, rx, ry  (rx uses x-axis units, ry uses y-axis units)
    line / arrow / underline: from_x, from_y, to_x, to_y
    box: x, y, w, h  (top-left; w uses x-axis units, h uses y-axis units)
    text: x, y, text, size  (x,y = top-left of the text label; size is y-axis 0..1000 units, usually 28-42; text at most 12 chars)
    pen: points = [[x,y], ...]  (2..80 points for a freehand stroke)
  A mark may also have "color": orange (default), blue, red, green or white.
  Keep the board sparse: one circle/underline around the key expression, plus 1-4 short text labels or arrows in blank margins.
  Do not write SVG labels over printed document text; put long explanations and steps in "note".
  "note" is the dark explanation card (2-5 short sentences, <=700 chars), "title" is optional.
  Optional "box": [x, y, width] in normalized 0..1000 places the explanation card in a blank area.
  Default to ONE draw call per answer, then call done; omit note on later mark-only draws. To erase, call draw with clear:true and nothing else.
"""


def _property(type_: str, description: str, **extra: Any) -> dict[str, Any]:
    value: dict[str, Any] = {"type": type_, "description": description}
    value.update(extra)
    return value


_ACTION_PROPERTIES = {
    "thought": _property("string", "Short reason for this action, under 12 words."),
    "action": _property(
        "string",
        "The next desktop action.",
        enum=["click", "double_click", "move", "type", "key", "launch", "scroll", "drag", "wait", "draw", "done"],
    ),
    "x": _property("number", "Normalized x in 0..1000 for click/double_click/move/scroll (0=left edge, 1000=right edge)."),
    "y": _property("number", "Normalized y in 0..1000 for click/double_click/move/scroll (0=top edge, 1000=bottom edge)."),
    "text": _property("string", "Text to type, for action type."),
    "keys": _property("array", "Key names for action key, e.g. ['enter'] or ['ctrl','a'].",
                      items={"type": "string"}),
    "app": _property("string", "Short installed application name, for action launch."),
    "amount": _property("number", "Wheel notches for scroll (negative scrolls down)."),
    "from_x": _property("number", "Drag start x, normalized 0..1000."),
    "from_y": _property("number", "Drag start y, normalized 0..1000."),
    "to_x": _property("number", "Drag end x, normalized 0..1000."),
    "to_y": _property("number", "Drag end y, normalized 0..1000."),
    "seconds": _property("number", "Wait duration in seconds (0..10)."),
    "summary": _property("string", "Short summary, for action done."),
    "status": _property("string", "For done: distinguish completion from waiting for the user.",
                        enum=["done", "needs_confirmation", "blocked", "unverified"]),
    "requires_confirmation": _property("boolean", "True for sends, deletions or other sensitive actions."),
    "clear": _property("boolean", "For action draw: true wipes the whiteboard first; use alone to erase."),
    "note": _property("string", "For action draw: short explanation card text, plain language, <=700 chars."),
    "title": _property("string", "For action draw: optional short card title."),
    "box": _property("array", "For action draw: optional [x, y, width] normalized 0..1000 for the explanation card.",
                     items={"type": "number"}),
    "marks": _property(
        "array",
        "For action draw in this realtime session: normalized 0..1000 marks instead of svg. "
        "Types: circle(x,y,r) / ellipse(x,y,rx,ry) / line|arrow|underline(from_x,from_y,to_x,to_y) / "
        "box(x,y,w,h) / text(x,y,text,size) / pen(points=[[x,y],...]). Optional color: orange(default),blue,red,green,white. "
        "Keep marks sparse: 1 circle/underline plus a few short labels in blank space.",
        items={"type": "object"},
    ),
}


TOOL_DEF = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Execute exactly one next desktop action: click, type, key, launch, scroll, drag, "
            "wait, move, draw or done. Read the latest screenshot and supply normalized 0..1000 coordinates. "
            "Use draw with normalized marks and a note when the user asks you to explain or annotate the screen."
        ),
        "parameters": {
            "type": "object",
            "properties": copy.deepcopy(_ACTION_PROPERTIES),
            "required": ["action"],
        },
    },
}


def _prepare_realtime_image(frame: Frame) -> tuple[str, int, int]:
    """Re-encode a frame as a small JPEG and return (base64, sent_width, sent_height).

    Qwen-Omni-Realtime accepts JPEG, recommends 480p/720p, caps at 1080p and
    limits one base64 image to 256 KB.  The 1920-wide frames used by the Chat
    planner can exceed that, so the realtime path shrinks them independently.
    Coordinates returned by the model refer to this smaller image, so callers
    must scale them back to the original frame before executing.
    """

    try:
        from PIL import Image

        image = Image.open(io.BytesIO(frame.jpeg)).convert("RGB")
    except Exception as exc:
        raise PlannerError("实时模型截图无法解码：%s" % exc) from exc
    for max_width in (1280, 1024, 800, 640, 480):
        candidate = image
        if image.width > max_width:
            height = max(1, round(image.height * max_width / float(image.width)))
            candidate = image.resize((max_width, height), Image.Resampling.LANCZOS)
        for quality in (66, 58, 50, 42, 34):
            buffer = io.BytesIO()
            candidate.save(buffer, format="JPEG", quality=quality, optimize=True)
            raw = buffer.getvalue()
            encoded = base64.b64encode(raw)
            if len(raw) <= _MAX_IMAGE_RAW_BYTES and len(encoded) <= _MAX_IMAGE_B64_BYTES:
                return encoded.decode("ascii"), candidate.width, candidate.height
    raise PlannerError("实时模型截图压缩后仍超过 256KB 限制，请降低分辨率或增加压缩")


def _encode_screenshot(frame: Frame) -> str:
    """Return only the base64 image (helper for tests/diagnostics)."""

    return _prepare_realtime_image(frame)[0]


def _normalized_coords_to_frame(payload: dict[str, Any], frame: Frame) -> dict[str, Any]:
    """Convert Qwen3.8's 0..1000 normalized tool coordinates to original frame pixels.

    Live probes (2026-12-24) showed the model returns 0..1000 normalized
    coordinates even when the prompt asks for screenshot pixels.  For example,
    547,778 on a 1920x1200 frame maps to 1050,934 (the Doubao input box).
    """

    out = dict(payload)
    for key, axis in (
        ("x", frame.width), ("y", frame.height), ("from_x", frame.width), ("from_y", frame.height),
        ("to_x", frame.width), ("to_y", frame.height),
    ):
        value = out.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = float(value)
            if value < 0 or value > 1000:
                raise PlannerError("实时模型坐标 %s=%s 超出 0–1000 归一化范围" % (key, value))
            out[key] = round(value / 1000.0 * axis, 2)
    if str(out.get("action") or "").strip().lower() == "draw":
        box = out.get("box")
        if box is not None:
            if (not isinstance(box, (list, tuple)) or len(box) != 3
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box)):
                raise PlannerError("实时 draw 的 box 必须是 [x, y, 宽度] 三个 0–1000 数值")
            values = [float(v) for v in box]
            if any(v < 0 or v > 1000 for v in values) or values[2] <= 0:
                raise PlannerError("实时 draw 的 box 必须使用 0–1000 归一化范围且宽度为正")
            out["box"] = [round(values[0] / 1000.0 * frame.width, 2),
                          round(values[1] / 1000.0 * frame.height, 2),
                          round(values[2] / 1000.0 * frame.width, 2)]
        marks = out.get("marks")
        if marks is not None:
            try:
                out["svg"] = draw_marks_to_svg(marks, frame.width, frame.height)
            except BoardError as exc:
                raise PlannerError("实时 draw 的 marks 无效：%s" % exc) from exc
            out.pop("marks", None)
    return out


def _brief_action(action: Any) -> str:
    if not isinstance(action, dict):
        return str(action)[:160]
    parts: list[str] = []
    for key in ("action", "app", "x", "y", "text", "keys", "amount", "seconds",
                "from_x", "from_y", "to_x", "to_y", "title", "note", "clear"):
        if key in action and action[key] not in (None, "", []):
            parts.append("%s=%s" % (key, json.dumps(action[key], ensure_ascii=False)))
    return " ".join(parts)[:320]


def _history_summary(history: list[dict[str, Any]], limit: int = 6) -> str:
    recent = history[-limit:]
    offset = len(history) - len(recent)
    lines = []
    for index, item in enumerate(recent, start=offset + 1):
        result = str(item.get("result") or item.get("error") or "")[:240]
        lines.append("%d. %s -> %s" % (index, _brief_action(item.get("action")), result))
    return "\n".join(lines)


_COORD_SHORTHAND = re.compile(
    r'"(x|from_x|to_x)"\s*:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*(?=[,}])'
)
_Y_FOR_X = {"x": "y", "from_x": "from_y", "to_x": "to_y"}


def _repair_tool_arguments(arguments: str | None) -> dict[str, Any] | None:
    """Repair only the known Qwen realtime JSON-format slips; return None otherwise.

    Live run `gui-20261224-165506-122` gave::

        {"thought": "点击新建按钮", "action": "click", "x": 305, 194}

    i.e. the y key was omitted but its value was present.  We fill in ``"y"``
    (or from_y/to_y) rather than guessing coordinates.  Missing commas and
    trailing commas are also handled.  Anything else is rejected.
    """

    if not arguments or not isinstance(arguments, str):
        return None
    repaired = _COORD_SHORTHAND.sub(
        lambda m: '"%s": %s, "%s": %s' % (m.group(1), m.group(2), _Y_FOR_X[m.group(1)], m.group(3)),
        arguments,
    )
    repaired = re.sub(r'(?<=[0-9"}])\s+(?="[A-Za-z_][A-Za-z0-9_]*"\s*:)', ", ", repaired)
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    try:
        value = json.loads(repaired)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class QwenRealtimePlanner:
    """One persistent Qwen-Omni-Realtime WebSocket session per task."""

    def __init__(
        self,
        *,
        api_key: str,
        workspace: str = "",
        model: str = DEFAULT_REALTIME_MODEL,
        region: str = DEFAULT_REALTIME_REGION,
        ws_url: str | None = None,
        timeout: float = 60.0,
        max_turns_per_session: int = 8,
        session_factory: Callable[[], Any] | None = None,
    ) -> None:
        if not api_key:
            raise PlannerError("Qwen 实时模型需要百炼 API Key")
        if not model.strip():
            raise PlannerError("Qwen 实时模型名不能为空")
        self.api_key = api_key.strip()
        # Workspace is recommended but optional: without it the DashScope SDK
        # falls back to the legacy shared gateway (dashscope.aliyuncs.com).
        self.workspace = workspace.strip() or None
        self.model = model.strip()
        self.region = region.strip() or DEFAULT_REALTIME_REGION
        self.ws_url = ws_url
        self.timeout = timeout
        # Verified live (2026-12-24): the ninth response.create on one session
        # fails with "Turn queue overflow: capacity=8". Rotate before that.
        self.max_turns_per_session = max(1, int(max_turns_per_session))
        self.name = "qwen-realtime:%s" % self.model
        self.last_timing: dict[str, Any] = {}
        self.last_text = ""
        self.last_error: str | None = None
        self._session_factory = session_factory or self._create_sdk_session
        self._session: Any = None
        self._events: Iterator[dict[str, Any]] | None = None
        self._pending_call_id: str | None = None
        self._pending_text_reply = False
        self._first_turn = True
        self._turns_in_session = 0
        self._closed = False
        self._stop_event: Any = None
        self._cancel_watcher: threading.Thread | None = None
        self._response_active = False
        self._response_created = False
        self._cancel_requested = False
        self._cancel_sent = False

    # ------------------------------------------------------------------ setup
    def _create_sdk_session(self) -> Any:
        try:
            import dashscope
        except Exception as exc:
            raise PlannerError(
                "缺少 dashscope 依赖；请在项目虚拟环境运行 pip install dashscope（>=2.1.7）"
            ) from exc
        try:
            client_kwargs: dict[str, Any] = {
                "api_key": self.api_key,
                "region": self.region,
                "timeout": self.timeout,
            }
            if self.workspace:
                client_kwargs["workspace"] = self.workspace
            client = dashscope.Client(**client_kwargs)
            return client.audio.realtime.connect(model=self.model, ws_url=self.ws_url, timeout=self.timeout)
        except Exception as exc:
            raise PlannerError("无法创建 Qwen 实时会话：%s" % exc) from exc

    def _ensure_started(self) -> None:
        if self._session is not None:
            return
        session: Any = None
        try:
            session = self._session_factory()
            if hasattr(session, "connect"):
                session.connect()
            if self._closed or (self._stop_event is not None and self._stop_event.is_set()):
                raise PlannerError("已取消连接")
            self._session = session
            self._events = iter(session.events()) if hasattr(session, "events") else None
            self._turns_in_session = 0
            session.update_session(
                output_modalities=["text"],
                enable_turn_detection=False,
                enable_input_audio_transcription=False,
                instructions=REALTIME_INSTRUCTIONS,
                tools=[copy.deepcopy(TOOL_DEF)],
                enable_search=False,
            )
            self._wait_session_updated()
        except Exception:
            self._session = None
            self._events = None
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass
            raise

    def _close_session(self) -> None:
        """Drop the current session; the next plan() opens a fresh one with context."""

        session, self._session = self._session, None
        self._events = None
        self._pending_call_id = None
        self._pending_text_reply = False
        self._first_turn = True
        self._turns_in_session = 0
        self._response_active = False
        self._response_created = False
        self._cancel_requested = False
        self._cancel_sent = False
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    # ------------------------------------------------------------ interruption
    def bind_stop_event(self, stop_event: Any) -> None:
        """Watch the loop's stop_event and cancel an in-flight realtime response."""

        self._stop_event = stop_event
        if self._cancel_watcher is None or not self._cancel_watcher.is_alive():
            self._cancel_watcher = threading.Thread(
                target=self._watch_cancel, daemon=True, name="superdive-realtime-cancel",
            )
            self._cancel_watcher.start()

    def _watch_cancel(self) -> None:
        while not self._closed:
            event = self._stop_event
            if event is not None and event.is_set():
                if self._response_active:
                    self.cancel()
                    return
                time.sleep(0.05)
                continue
            time.sleep(0.05)

    def cancel(self) -> None:
        """Send response.cancel for an in-flight response (thread-safe enough for the SDK)."""

        session = self._session
        if session is None or self._closed or self._cancel_sent:
            return
        if not self._response_created:
            # The service rejects response.cancel until response.created arrives;
            # remember the request and send it from _read_response at that point.
            self._cancel_requested = True
            return
        try:
            session.cancel_response()
            self._cancel_sent = True
        except Exception:
            pass

    # ------------------------------------------------------------------ events
    def _next_event(self) -> dict[str, Any]:
        if self._events is None:
            raise PlannerError("Qwen 实时会话没有事件流（会话未连接或已关闭）")
        try:
            event = next(self._events)
        except StopIteration as exc:
            raise PlannerError("Qwen 实时会话已结束，但没有返回可用动作") from exc
        except Exception as exc:
            raise PlannerError("读取 Qwen 实时会话失败：%s: %s" % (type(exc).__name__, exc)) from exc
        if not isinstance(event, dict):
            raise PlannerError("Qwen 实时会话返回了非法事件：%r" % (event,))
        return event

    def _wait_session_updated(self) -> None:
        deadline = time.monotonic() + min(15.0, self.timeout)
        while True:
            event = self._next_event()
            kind = event.get("type")
            if kind == "error":
                self._raise_event_error(event)
            if kind == "session.updated":
                return
            if kind in ("session.finished", "session.closed"):
                raise PlannerError("Qwen 实时会话在初始化时被关闭")
            if time.monotonic() > deadline:
                raise PlannerError("Qwen 实时会话初始化超时（等待 session.updated）")

    @staticmethod
    def _raise_event_error(event: dict[str, Any]) -> None:
        err = event.get("error")
        if isinstance(err, dict):
            code = err.get("code") or err.get("type") or ""
            message = err.get("message") or err.get("msg") or json.dumps(err, ensure_ascii=False)
        else:
            code = ""
            message = str(err or event.get("message") or event)
        prefix = ("Qwen 实时错误 %s：" % code) if code else "Qwen 实时错误："
        raise PlannerError(prefix + str(message)[:600])

    def _read_response(self, started: float) -> tuple[list[tuple[str | None, str | None, dict[str, Any]]], list[str], float | None]:
        """Read server events until response.done for the current response.create."""

        ttfb: float | None = None
        calls: list[tuple[str | None, str | None, dict[str, Any]]] = []
        text_parts: list[str] = []
        try:
            while True:
                event = self._next_event()
                kind = str(event.get("type") or "")
                now = time.monotonic()
                if ttfb is None and kind not in ("session.created", "session.updated"):
                    ttfb = now - started
                if kind == "error":
                    self._raise_event_error(event)
                if kind in ("response.canceled", "response.cancelled"):
                    raise PlannerError("已取消当前模型响应")
                if kind.startswith("response.") and kind not in ("response.canceled", "response.cancelled", "response.done"):
                    self._response_created = True
                    if self._cancel_requested and not self._cancel_sent:
                        self.cancel()
                if kind in ("response.text.delta", "response.text.text"):
                    delta = event.get("delta") or event.get("text") or ""
                    if isinstance(delta, str):
                        text_parts.append(delta)
                elif kind == "response.text.done":
                    text = event.get("text")
                    if isinstance(text, str) and not text_parts:
                        text_parts.append(text)
                elif kind == "response.function_call_arguments.done":
                    if event.get("name") == TOOL_NAME:
                        calls.append((event.get("call_id"), event.get("arguments"), event))
                elif kind == "response.done":
                    response = event.get("response") or {}
                    if isinstance(response, dict):
                        status = str(response.get("status") or "").lower()
                        if status in ("cancelled", "canceled"):
                            raise PlannerError("已取消当前模型响应")
                        self._collect_response_parts(response, calls, text_parts)
                    return calls, text_parts, ttfb
                elif kind in ("session.finished", "session.closed"):
                    raise PlannerError("Qwen 实时会话在等待回复时结束")
        finally:
            self._response_active = False
            self._response_created = False

    # ------------------------------------------------------------------ planning
    def plan(
        self,
        task: str,
        frame: Frame,
        history: list[dict[str, Any]],
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        started = time.monotonic()
        self.last_text = ""
        self.last_error = None
        self.last_timing = {"mode": "realtime"}
        try:
            if self._session is not None and self._turns_in_session >= self.max_turns_per_session:
                # The service has a hard limit of 8 turns per WebSocket session.
                # Start a fresh session and carry a compact action history in the
                # new user message, rather than letting the ninth turn overflow.
                self._close_session()
            self._ensure_started()
            session = self._session
            if session is None:
                raise PlannerError("Qwen 实时会话未连接")

            # Send the previous step's actual result back to the same session as
            # the function_call_output item.  The loop has already executed it.
            if self._pending_call_id is not None:
                last = history[-1] if history else {}
                output = str(last.get("result") or last.get("error") or "ok")
                session.create_item({
                    "type": "function_call_output",
                    "call_id": self._pending_call_id,
                    "output": output[:4000],
                })
                self._pending_call_id = None
            elif self._pending_text_reply:
                # The previous turn answered with a bare JSON action instead of a
                # function call, so there is no call_id to answer. Carry its
                # result as a short user message in the same session instead.
                last = history[-1] if history else {}
                output = str(last.get("result") or last.get("error") or "ok")
                session.create_item({
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": (
                        "Result of your previous action: %s\n"
                        "Continue with the next step from the latest screenshot." % output[:2000]
                    )}],
                })
                self._pending_text_reply = False

            if self._first_turn:
                task_text = task
                if history:
                    task_text += (
                        "\n\n[This is a fresh realtime connection after rotating from the previous one. "
                        "Recent executed steps from the same task:]\n"
                        + _history_summary(history)
                        + "\nContinue the original task from the latest screenshot. Do not repeat steps that already succeeded."
                    )
                session.create_item({
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": task_text}],
                })
                self._first_turn = False

            # Protocol requirement (verified against the live service on
            # 2026-12-24): every image append needs an audio append before it,
            # not just the first image of the session.  This is digital
            # silence, not microphone capture.
            image_b64, sent_width, sent_height = _prepare_realtime_image(frame)
            if self._closed or (self._stop_event is not None and self._stop_event.is_set()):
                raise PlannerError("已取消当前请求")
            session.append_audio(_SILENT_AUDIO_B64)
            session.append_video(image_b64)
            session.commit()
            self._response_active = True
            self._response_created = False
            self._cancel_requested = False
            self._cancel_sent = False
            session.create_response()
            self._turns_in_session += 1

            ttfb: float | None = None
            retries = 0
            while True:
                calls, text_parts, attempt_ttfb = self._read_response(started)
                if ttfb is None:
                    ttfb = attempt_ttfb
                self.last_text = "".join(text_parts)
                payload: dict[str, Any] | None = None
                failure_text = ""
                failure_retryable = False
                pending_call_id: str | None = None
                from_text = False

                if not calls:
                    # Qwen occasionally answers with a bare JSON action instead
                    # of a function call. Accept only a parseable action object.
                    parsed: Any = None
                    if self.last_text.strip():
                        try:
                            parsed = parse_plan(self.last_text)
                        except PlannerError:
                            parsed = None
                        if parsed is None:
                            parsed = _repair_tool_arguments(self.last_text)
                        if isinstance(parsed, dict) and parsed.get("action"):
                            payload = parsed
                            from_text = True
                    if payload is None:
                        failure_retryable = True
                        if self.last_text:
                            failure_text = "实时模型没有调用 %s 工具，而是返回了文本：%r" % (TOOL_NAME, self.last_text[:260])
                        else:
                            failure_text = "实时模型回复结束，但既没有工具调用也没有文本"
                elif len(calls) > 1:
                    failure_text = "实时模型一次返回了 %d 个动作；一次只能执行一个动作" % len(calls)
                else:
                    call_id, arguments, _source = calls[0]
                    if not call_id:
                        failure_retryable = True
                        failure_text = "实时模型工具调用缺少 call_id"
                    else:
                        parsed = None
                        try:
                            parsed = json.loads(arguments or "{}")
                        except (TypeError, ValueError):
                            parsed = _repair_tool_arguments(arguments)
                            if parsed is None:
                                failure_retryable = True
                                failure_text = "实时模型工具参数不是合法 JSON：%s" % str(arguments)[:260]
                            else:
                                self.last_timing["arguments_repaired"] = True
                        if not failure_text:
                            if not isinstance(parsed, dict):
                                failure_retryable = True
                                failure_text = "实时模型工具参数必须是 JSON object"
                            else:
                                payload = parsed
                                pending_call_id = str(call_id)

                if payload is not None:
                    try:
                        payload = _normalized_coords_to_frame(payload, frame)
                    except PlannerError as exc:
                        failure_text = "%s；原始参数：%s" % (
                            exc, json.dumps(payload, ensure_ascii=False)[:300],
                        )
                        failure_retryable = True
                        payload = None

                if payload is not None:
                    payload.setdefault("thought", "")
                    if from_text:
                        self._pending_text_reply = True
                        self._pending_call_id = None
                    else:
                        self._pending_call_id = pending_call_id
                        self._pending_text_reply = False
                    self.last_timing.update({
                        "mode": "realtime",
                        "ttfb_seconds": round(ttfb, 3) if ttfb is not None else None,
                        "total_seconds": round(time.monotonic() - started, 3),
                        "image_width": sent_width,
                        "image_height": sent_height,
                    })
                    if retries:
                        self.last_timing["retries"] = retries
                    return payload

                # No usable action. Give the model ONE format-correction retry in
                # the same session; nothing was executed for these arguments.
                if failure_retryable and retries == 0 and self._turns_in_session < self.max_turns_per_session:
                    retries += 1
                    if "归一化" in failure_text or "0–1000" in failure_text:
                        correction = (
                            "ERROR: your coordinates used the wrong scale. x and y MUST be NORMALIZED to 0..1000, "
                            "NOT image pixels: x=0 left edge, x=1000 right edge; y=0 top, y=1000 bottom. "
                            "Values above 1000 are invalid (even on a 1280x800 screenshot). "
                            "No action was executed. Call computer_action again for the SAME step with normalized "
                            "coordinates and strictly valid JSON."
                        )
                    else:
                        correction = (
                            "ERROR: your computer_action arguments were not usable. No action was executed. "
                            "Call computer_action again with STRICTLY valid JSON, including both the x and y keys, "
                            "e.g. {\"action\":\"click\",\"x\":305,\"y\":194}."
                        )
                    if self._closed or (self._stop_event is not None and self._stop_event.is_set()):
                        raise PlannerError("已取消当前请求")
                    detail = " Details: %s" % failure_text[:500]
                    if calls and calls[0][0]:
                        session.create_item({
                            "type": "function_call_output",
                            "call_id": str(calls[0][0]),
                            "output": correction + detail,
                        })
                    else:
                        session.create_item({
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": (
                                "Your previous reply was not usable. Do not answer with prose. "
                                + correction + detail
                            )}],
                        })
                    self._response_active = True
                    self._response_created = False
                    self._cancel_requested = False
                    self._cancel_sent = False
                    session.create_response()
                    self._turns_in_session += 1
                    continue
                raise PlannerError(failure_text)
        except Exception as exc:
            self.last_error = str(exc)
            raise

    @staticmethod
    def _collect_response_parts(
        response: dict[str, Any],
        calls: list[tuple[str | None, str | None, dict[str, Any]]],
        text_parts: list[str],
    ) -> None:
        """Fallback for providers that only put the tool call in response.output."""

        output = response.get("output")
        if not isinstance(output, list):
            return
        existing = {call[0] for call in calls if call[0]}
        for item in output:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind in ("function_call", "tool_call") and item.get("name") == TOOL_NAME:
                call_id = item.get("call_id") or item.get("id")
                if call_id and str(call_id) not in existing:
                    calls.append((str(call_id), item.get("arguments"), item))
                    existing.add(str(call_id))
            elif kind == "message":
                if text_parts:
                    continue
                content = item.get("content")
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") in ("output_text", "text"):
                            text = part.get("text")
                            if isinstance(text, str):
                                text_parts.append(text)
        text = response.get("output_text")
        if isinstance(text, str) and text and not text_parts:
            text_parts.append(text)

    def close(self) -> None:
        self._closed = True
        self._close_session()
