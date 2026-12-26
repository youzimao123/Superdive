"""Planner interfaces: a local mock planner and an OpenAI-compatible vision planner."""

from __future__ import annotations

import base64
import json
import os
import re
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import __version__
from .capture import Frame


DEFAULT_MAX_TOKENS = 16384


def _configured_max_tokens() -> int:
    """Per-reply output budget; 16k tokens leaves room for ~10k Chinese characters."""

    raw = os.environ.get("SUPERDIVE_MAX_TOKENS", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            return value
    return DEFAULT_MAX_TOKENS


class PlannerError(RuntimeError):
    """The model endpoint could not produce a usable plan."""


class PlannerFormatError(PlannerError):
    """The model answered, but not with a JSON action object."""


SYSTEM_PROMPT = """You are Superdive, a Windows desktop computer-use agent. You control the mouse and keyboard one action at a time.

You receive the user's task, one screenshot of the primary desktop, the pointer position, and a short action history. The screenshot is resized; coordinates you output MUST be in screenshot pixels (0..image_width-1, 0..image_height-1). They are scaled to the real screen for you.

Reply with ONE JSON object only. No markdown fences, no commentary.
Common fields:
  "thought": short reason for the next action (under 12 words; no filler)
  "action": one of click, double_click, move, type, key, launch, scroll, drag, wait, draw, done

Action examples:
  {"thought":"Click the search box.","action":"click","x":612,"y":95}
  {"thought":"Type the query.","action":"type","text":"deep seek"}
  {"thought":"Submit the search.","action":"key","keys":["enter"]}
  {"thought":"Open the Start menu.","action":"key","keys":["win"]}
  {"thought":"Select all text.","action":"key","keys":["ctrl","a"]}
  {"thought":"Open WPS Office from its Start-menu shortcut.","action":"launch","app":"WPS Office"}
  {"thought":"Scroll down the results.","action":"scroll","amount":-3}
  {"thought":"Scroll at a point.","action":"scroll","amount":-3,"x":400,"y":500}
  {"thought":"Drag the slider.","action":"drag","from_x":300,"from_y":400,"to_x":500,"to_y":400}
  {"thought":"Let the UI settle.","action":"wait","seconds":0.6}
  {"thought":"Explain this formula with marks.","action":"draw","title":"它在说什么","note":"这是在描述……","box":[760,160,420],"svg":"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1280 800'><circle cx='420' cy='330' r='86' fill='none' stroke='#C2410C' stroke-width='6'/><path d='M 515 405 Q 560 390 590 360' fill='none' stroke='#0B5CAD' stroke-width='5'/><text x='600' y='430' font-family='Microsoft YaHei' font-size='30' fill='#B45309'>这就是这个公式</text></svg>"}
  {"thought":"Erase the whiteboard.","action":"draw","clear":true}
  {"thought":"The task is complete.","action":"done","summary":"Opened Notepad and typed hello."}

Rules:
1. Look at the screenshot before every action. One action per reply.
2. To open an installed application, call launch with its name from the Start menu (for example {"action":"launch","app":"WPS Office"}) instead of hunting for taskbar or desktop icons. Do not invent controls for other tasks: if the target is not visible, open the Start menu or search first.
2b. Superdive's own dark floating status bar at the top of the screen (and any other Superdive window or dialog) is NOT part of the user's task. Never click or type into it, and never treat it as a blocker: ignore Superdive's own UI and continue with the rest of the desktop. If your own UI is covering something, use wait to get the next screenshot.
3. After opening a window or page, wait briefly or use the next screenshot to verify before typing.
4. Never enter passwords, 2FA codes, API keys, or payment details. Mark any action that sends, deletes, pays, publishes or changes permissions with "requires_confirmation":true and describe the target in "thought". The app must obtain explicit user approval for that action. If you need clarification first, use {"action":"done","status":"needs_confirmation","summary":"..."}.
5. Never use Win+R, terminals, or system shortcuts to run commands unless the user explicitly asked for that exact action. Prefer normal visible UI.
6. When verified complete, return done with a concise summary. If blocked or uncertain, return done with "status":"blocked" or "status":"unverified". Never report success based only on an attempted input.
6b. When resuming after an interruption, follow the latest user correction over any previous goal. Inspect the current screen. Do not replay partial inputs, re-launch an already open app or repeat a submission.
7. Keep thought under 12 words and done summaries under 80 characters. Output valid JSON with no trailing commas.
8. If an action did not produce the expected result, do not repeat the same click/shortcut more than once. Re-read the screenshot and try a different method.
8b. Write "thought" in the same language as the user's latest task (use concise Chinese when the task is Chinese). It must state the concrete purpose of this action in words the user understands, not just coordinates.
8c. Never ping-pong. If you already scrolled back and forth, or alternated between the same windows/clicks twice without entering new text or learning new information, stop repeating. Use the visible content, try one different productive action, or return done with status "blocked"/"unverified" and say what you need.
9. Use the shortest wait that lets the UI react (0.3-0.8s is usually enough); avoid 2s waits unless the app really needs it.
10. After opening the Start menu or another popup, do not press Win or click it again immediately; Superdive automatically waits briefly for the UI to settle. Re-read the latest screenshot before deciding it is not open.
11. TEACHING / ANNOTATION: When the user asks what something on screen means, asks for an explanation, says they do not understand a formula, or asks you to explain/annotate/draw it (e.g. “讲一下这个公式”“这里什么意思”“标一下”“画个图”), use `draw` as a teacher writing on a transparent whiteboard. Do not type into the document and do not click or change the user’s app unless they explicitly ask you to operate it. The user is reading the screen; explain and point at the relevant place.
   - `note` is the main teaching text: 2-5 short, plain-language sentences (at most 700 chars). `title` is optional. It appears in a dark floating card on screen. Keep all long explanations and step-by-step derivations in `note`, not in tiny SVG text. For a follow-up that only adds marks, omit `note` to keep the existing card.
   - `svg` is optional vector ink shown over the screen. Use a COMPLETE `<svg>` element with `viewBox='0 0 SCREENSHOT_WIDTH SCREENSHOT_HEIGHT'` where those are the SCREENSHOT pixels from the prompt above. All SVG coordinates, circle radii and font sizes are in screenshot pixels, not normalized and not real-screen pixels. Use colours that contrast with the page: on light/white documents use deep orange `#C2410C` or blue `#0B5CAD` for text and `#E8590C` for strokes; on dark content use `#FFB020`, `#FFD166` or `#6AD7FF`. Use thick strokes such as `stroke-width='5'`; a thin dark or white under-stroke is optional. Put `<text>` at a free spot with `font-family='Microsoft YaHei'` or `'KaiTi'`, `font-size='28'`–`'36'`, `fill='#FFD166'`. Draw with `path`, `line`, `polyline`, `polygon`, `rect`, `circle`, `ellipse`, `text`, `tspan` and `<g>`. No scripts, images, links, styles, gradients or external resources. Draw arrowheads as explicit path/line segments; no `defs`, markers or external fonts.
   - Keep the page readable: do not write SVG labels on top of the document's printed text or long sentences. Prefer a few marks on the document: one circle/underline around the key expression and 1-4 short arrows or labels (at most 12 characters each) placed only in genuinely blank margins. Use the `note` card for sentences and steps; a small sketch/axes in blank space is welcome. Keep the formula itself readable. Default to ONE `draw` call per answer, then `done`; only call `draw` again if the user asks to continue or a real step-by-step derivation needs a second layer (omit `note` on that layer).
   - To erase the board when the user asks to erase/clear it, call `draw` with `clear:true` and nothing else. Do not click or press keys to erase. If starting a new explanation that should replace old marks, set `clear:true` together with the new note/svg.
   - The whiteboard is visible only to the user and never appears in your screenshots; it does not modify the document. For ordinary non-explanation actions keep using click/type/key/etc. as before.
   - Optional `box` = `[x, y, width]` in screenshot pixels places the explanation card in a blank area; never put it over the formula, printed text, or any of your SVG marks. If omitted, it is placed bottom-right. Choose a width of 300-520 screenshot pixels.
CRITICAL: For a new task to open an app, start with launch using its short app name (e.g. {"action":"launch","app":"WPS Office"}). Prefer launch over searching the Start menu or clicking icons. When continuing, do not repeat a launch just because it appears in the original goal.
"""


def parse_plan(text: str) -> dict[str, Any]:
    """Extract the first JSON object from a model answer (tolerates code fences and chatter)."""

    if not isinstance(text, str):
        raise PlannerFormatError("planner output was not text")
    candidates: list[str] = []
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S | re.I)
    if fenced:
        candidates.append(fenced.group(1).strip())
    candidates.append(text.strip())
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise PlannerFormatError("no JSON object found in planner output: %r" % text[:240])


def extract_text(content: Any) -> str:
    """Normalize OpenAI-style message content to a plain string."""

    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") in ("text", "output_text"):
                value = part.get("text")
                if isinstance(value, str):
                    parts.append(value)
        return "".join(parts)
    return ""


class MockPlanner:
    """A deterministic planner for tests and offline demos; it never calls a model."""

    name = "mock"

    def __init__(self) -> None:
        self._steps: list[dict[str, Any]] = [
            {"thought": "本地 mock：等画面稳定。", "action": "wait", "seconds": 0.05},
            {"thought": "本地 mock：流程验证完成。", "action": "done",
             "summary": "Mock 模型：截图、规划、动作回路都跑通了（未调用真实模型）。"},
        ]

    def plan(self, task: str, frame: Frame, history: list[dict[str, Any]], *, dry_run: bool = False) -> dict[str, Any]:
        index = min(len(history), len(self._steps) - 1)
        return dict(self._steps[index])


class _StreamFallback(Exception):
    """Internal: retry this request as plain JSON because the endpoint did not stream."""


class OpenAICompatiblePlanner:
    """Calls an OpenAI-compatible Chat Completions endpoint that accepts image_url content."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = 60.0,
        history_limit: int = 24,
        max_tokens: int | None = None,
        temperature: float = 0.2,
        stream: bool | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = float(timeout)
        self.history_limit = int(history_limit)
        self.max_tokens = max(1, int(max_tokens)) if max_tokens is not None else _configured_max_tokens()
        self.temperature = float(temperature)
        if stream is None:
            value = os.environ.get("SUPERDIVE_STREAM", "1").strip().lower()
            stream = value not in ("0", "false", "no", "off")
        self.stream = bool(stream)
        # DeepSeek's deepseek-flash defaults to thinking mode, whose reasoning_content is
        # returned separately and still consumes max_tokens. For a one-JSON-action-per-step
        # desktop loop that causes empty/truncated content; disable thinking on DeepSeek's
        # official endpoint by default. SUPERDIVE_THINKING=default restores provider defaults.
        thinking = os.environ.get("SUPERDIVE_THINKING", "auto").strip().lower()
        host = (urlsplit(self.base_url).hostname or "").lower()
        deepseek_host = host == "api.deepseek.com" or host.endswith(".deepseek.com")
        ark_host = host == "ark.cn-beijing.volces.com" or (host.startswith("ark.") and host.endswith(".volces.com"))
        if thinking in ("0", "off", "disabled", "none"):
            self.send_thinking_disabled = True
        elif thinking in ("auto", ""):
            # Ark's Doubao thinking models similarly default to reasoning_content; the
            # JSON-action loop wants thinking off. SUPERDIVE_THINKING=default restores it.
            self.send_thinking_disabled = deepseek_host or ark_host
        else:
            self.send_thinking_disabled = False
        if not self.send_thinking_disabled and (deepseek_host or ark_host):
            # Thinking mode needs room for reasoning_content plus the final JSON action.
            self.max_tokens = max(self.max_tokens, 2048)
        self._stream_fallback = False
        self._client_obj: httpx.Client | None = None
        self.name = f"openai-compatible:{model}"
        self.last_usage: dict[str, Any] | None = None
        self.last_timing: dict[str, Any] = {}
        self.last_stream: bool | None = None
        self._stop_event = None

    def bind_stop_event(self, event) -> None:
        self._stop_event = event

    def _check_cancelled(self) -> None:
        if self._stop_event is not None and self._stop_event.is_set():
            raise PlannerError("已取消当前请求")

    def _prompt_text(self, task: str, frame: Frame, history: list[dict[str, Any]], dry_run: bool) -> str:
        lines: list[str] = []
        start = max(0, len(history) - self.history_limit)
        for i, item in enumerate(history[start:], start=start + 1):
            item_action = item.get("action", {})
            if isinstance(item_action, dict) and item_action.get("action") == "draw":
                slim = {k: v for k, v in item_action.items() if k != "svg"}
                if item_action.get("svg"):
                    slim["svg_chars"] = len(str(item_action["svg"]))
                if len(str(slim.get("note", ""))) > 360:
                    slim["note"] = str(slim["note"])[:360] + "…"
                action = json.dumps(slim, ensure_ascii=False)
            else:
                action = json.dumps(item_action, ensure_ascii=False)
            result = str(item.get("result", ""))[:220]
            lines.append("- step %d: action=%s result=%s" % (i, action, result))
        history_text = "\n".join(lines) if lines else "(no actions yet)"
        pointer = frame.pointer_in_screenshot()
        parts = [
            "TASK: " + task,
            "SCREENSHOT: %dx%d px — your coordinates are in this screenshot's pixel space" % (frame.width, frame.height),
            "REAL PRIMARY SCREEN: %dx%d px" % (frame.screen_width, frame.screen_height),
            "POINTER IN SCREENSHOT: %d,%d" % pointer,
            "RECENT ACTION HISTORY:",
            history_text,
        ]
        if dry_run:
            parts.append("MODE: DRY RUN — the action you return will NOT be executed; it is a preview for the user.")
        parts.append("Choose the single best next action. Reply with one JSON object only.")
        return "\n".join(parts)

    def _http(self) -> httpx.Client:
        """Reuse one HTTP connection across steps (TLS/connection setup is otherwise paid every action)."""

        self._check_cancelled()
        if self._client_obj is None:
            host = (urlsplit(self.base_url).hostname or "").lower()
            trust_env = host not in ("localhost", "127.0.0.1", "::1")
            self._client_obj = httpx.Client(
                timeout=httpx.Timeout(self.timeout, connect=15.0), trust_env=trust_env,
            )
        return self._client_obj

    def close(self) -> None:
        client, self._client_obj = self._client_obj, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "Superdive/" + __version__,
        }

    def _body(self, task: str, frame: Frame, history: list[dict[str, Any]], dry_run: bool,
              stream: bool) -> dict[str, Any]:
        data_url = "data:image/jpeg;base64," + base64.b64encode(frame.jpeg).decode("ascii")
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": self._prompt_text(task, frame, history, dry_run)},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": bool(stream),
        }
        if self.send_thinking_disabled:
            body["thinking"] = {"type": "disabled"}
        return body

    @staticmethod
    def _extract_reply(data: Any) -> str:
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise PlannerError("模型响应缺少 choices[0].message：%s" % str(data)[:240]) from exc
        text = extract_text(message.get("content"))
        if not text:
            raise PlannerError("模型响应没有文本内容：%s" % str(data)[:240])
        return text

    def _sync_request(self, body: dict[str, Any], headers: dict[str, str],
                      started: float) -> tuple[dict[str, Any], dict[str, Any]]:
        timing: dict[str, Any] = {"mode": "sync"}
        try:
            response = self._http().post(self.base_url + "/chat/completions", headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise PlannerError("模型请求超时（%.0fs）。检查网络或换更快的模型。" % self.timeout) from exc
        except httpx.HTTPError as exc:
            raise PlannerError("请求模型端点失败：%s: %s" % (type(exc).__name__, str(exc)[:200])) from exc
        timing["request_seconds"] = round(time.monotonic() - started, 3)
        if 300 <= response.status_code < 400:
            location = response.headers.get("location", "")
            raise PlannerError(
                "模型端点返回 HTTP %d 重定向%s。Base URL 可能不是模型 API 地址"
                "（不要填网页控制台 / 带登录的页面），请填 OpenAI 兼容的 API 基础地址。" % (
                    response.status_code, (" → " + location) if location else "")
            )
        if response.status_code >= 400:
            detail = response.text[:400].replace("\n", " ")
            raise PlannerError("模型端点返回 HTTP %d：%s" % (response.status_code, detail))
        try:
            data = response.json()
        except ValueError as exc:
            raise PlannerError("模型端点返回的不是 JSON（HTTP %d）" % response.status_code) from exc
        self.last_usage = data.get("usage") if isinstance(data, dict) else None
        timing["complete_seconds"] = round(time.monotonic() - started, 3)
        text = self._extract_reply(data)
        try:
            finish_reason = (data.get("choices") or [{}])[0].get("finish_reason")
        except (AttributeError, IndexError, TypeError):
            finish_reason = None
        try:
            return parse_plan(text), timing
        except PlannerFormatError:
            if str(finish_reason or "").lower() in ("length", "max_tokens"):
                raise self._length_error(finish_reason) from None
            raise

    def _length_error(self, finish_reason: Any) -> PlannerError:
        return PlannerError(
            "模型回复太长，在动作 JSON 写完前就用完了单次输出预算"
            "（max_tokens=%d，finish_reason=%s）。可以把内容拆成几段再试，"
            "或在 .env 里调大 SUPERDIVE_MAX_TOKENS。" % (self.max_tokens, finish_reason or "length")
        )

    def _stream_request(self, body: dict[str, Any], headers: dict[str, str],
                        started: float) -> tuple[dict[str, Any] | None, str, dict[str, Any], bool]:
        """Read an SSE stream, returning the action as soon as a complete JSON object exists.

        Returns (plan_or_None, text, timing, used_sse). Non-SSE JSON replies are used as-is with
        used_sse=False so the next step can skip the failed streaming attempt.
        """

        timing: dict[str, Any] = {"mode": "stream"}
        stream_body = dict(body)
        stream_body["stream"] = True
        parts: list[str] = []
        reasoning_parts: list[str] = []
        plain: list[str] = []
        result: dict[str, Any] | None = None
        finish_reason: str | None = None
        saw_sse = False
        try:
            with self._http().stream("POST", self.base_url + "/chat/completions",
                                     headers=headers, json=stream_body) as response:
                timing["ttfb_seconds"] = round(time.monotonic() - started, 3)
                if 300 <= response.status_code < 400:
                    response.read()
                    location = response.headers.get("location", "")
                    raise PlannerError(
                        "模型端点返回 HTTP %d 重定向%s。Base URL 可能不是模型 API 地址"
                        "（不要填网页控制台 / 带登录的页面），请填 OpenAI 兼容的 API 基础地址。" % (
                            response.status_code, (" → " + location) if location else "")
                    )
                if response.status_code >= 400:
                    response.read()
                    detail = response.text[:400].replace("\n", " ")
                    if response.status_code in (400, 404, 415, 422, 501) and "stream" in detail.lower():
                        raise _StreamFallback("HTTP %d: %s" % (response.status_code, detail))
                    raise PlannerError("模型端点返回 HTTP %d：%s" % (response.status_code, detail))
                content_type = response.headers.get("content-type", "").lower()
                if "text/event-stream" not in content_type:
                    raw = response.read().decode(response.encoding or "utf-8", errors="replace")
                    try:
                        data = json.loads(raw)
                    except ValueError as exc:
                        raise _StreamFallback("response was not SSE") from exc
                    if isinstance(data, dict) and data.get("error"):
                        raise PlannerError("模型端点返回错误：%s" % str(data.get("error"))[:300])
                    try:
                        text = self._extract_reply(data)
                    except PlannerError as exc:
                        raise _StreamFallback(str(exc)[:180]) from exc
                    self.last_usage = data.get("usage") if isinstance(data, dict) else None
                    timing["fallback_json"] = True
                    timing["mode"] = "json-fallback"
                    timing["complete_seconds"] = round(time.monotonic() - started, 3)
                    return None, text, timing, False
                for line in response.iter_lines():
                    self._check_cancelled()
                    line = line.rstrip("\r")
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        if not line.startswith(("event:", "id:", "retry:")):
                            plain.append(line)
                        continue
                    saw_sse = True
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        obj = json.loads(payload)
                    except ValueError:
                        continue
                    if isinstance(obj, dict) and obj.get("error"):
                        raise PlannerError("模型端点返回错误：%s" % str(obj.get("error"))[:300])
                    if isinstance(obj, dict) and obj.get("usage"):
                        self.last_usage = obj["usage"]
                    if not isinstance(obj, dict):
                        continue
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0] or {}
                    if choice.get("finish_reason"):
                        finish_reason = str(choice.get("finish_reason"))
                    delta = choice.get("delta") or {}
                    reasoning_piece = extract_text(delta.get("reasoning_content"))
                    if reasoning_piece:
                        reasoning_parts.append(reasoning_piece)
                    piece = delta.get("content")
                    if piece is None:
                        piece = (choice.get("message") or {}).get("content")
                    piece_text = extract_text(piece)
                    if piece_text:
                        if timing.get("first_token_seconds") is None:
                            timing["first_token_seconds"] = round(time.monotonic() - started, 3)
                        parts.append(piece_text)
                        if result is None:
                            probe = "".join(parts)
                            if "{" in probe and "}" in probe:
                                try:
                                    candidate = parse_plan(probe)
                                except PlannerFormatError:
                                    candidate = None
                                if isinstance(candidate, dict) and "action" in candidate:
                                    result = candidate
                                    break
        except _StreamFallback:
            raise
        except httpx.TimeoutException as exc:
            raise PlannerError("模型流式请求超时（%.0fs）。检查网络或换更快的模型。" % self.timeout) from exc
        except httpx.HTTPError as exc:
            raise PlannerError("请求模型端点失败：%s: %s" % (type(exc).__name__, str(exc)[:200])) from exc
        text = "".join(parts)
        if not text:
            raw_plain = "\n".join(plain).strip()
            if raw_plain:
                try:
                    data = json.loads(raw_plain)
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    if data.get("error"):
                        raise PlannerError("模型端点返回错误：%s" % str(data.get("error"))[:300])
                    try:
                        text = self._extract_reply(data)
                    except PlannerError:
                        text = ""
                    if text:
                        self.last_usage = data.get("usage") or self.last_usage
                        timing["fallback_json"] = True
                        timing["mode"] = "json-fallback"
                        saw_sse = False
        if not text:
            if saw_sse:
                if reasoning_parts:
                    raise PlannerError(
                        "模型只返回了思考内容，没有最终 JSON（被 max_tokens 截断）。"
                        "DeepSeek 请设置 SUPERDIVE_THINKING=disabled，或调大 max_tokens。"
                    )
                if finish_reason == "length":
                    raise PlannerError(
                        "流式响应在输出 JSON 前被 max_tokens 截断（finish_reason=length）。"
                        "请调大 max_tokens 或关闭思考模式。"
                    )
                raise PlannerError("流式响应没有返回任何文本")
            raise _StreamFallback("streaming response had no SSE data")
        if "first_token_seconds" not in timing:
            timing["first_token_seconds"] = round(time.monotonic() - started, 3)
        timing["complete_seconds"] = round(time.monotonic() - started, 3)
        if result is None and text and str(finish_reason or "").lower() in ("length", "max_tokens"):
            raise self._length_error(finish_reason)
        return result, text, timing, bool(saw_sse)

    def plan(self, task: str, frame: Frame, history: list[dict[str, Any]], *, dry_run: bool = False) -> dict[str, Any]:
        started = time.monotonic()
        self.last_usage = None
        self.last_timing = {}
        host = (urlsplit(self.base_url).hostname or "").lower()
        if host.startswith("console.") or ".console." in host:
            raise PlannerError(
                "Base URL 看起来是网页控制台（%s），不是模型 API。\n"
                "火山方舟请填 https://ark.cn-beijing.volces.com/api/v3；DeepSeek 官方请填 https://api.deepseek.com。"
                % host
            )
        if "realtime" in self.model.lower():
            raise PlannerError(
                "模型名 %r 是实时音视频/实时对话模型，通常走 WebSocket 实时协议，不是 Chat Completions。"
                "Superdive 当前只支持支持图片输入的 Chat Completions 视觉模型，请换用普通视觉对话模型。" % self.model
            )
        body = self._body(task, frame, history, dry_run, stream=False)
        headers = self._headers()
        fallback_reason: str | None = None
        if self.stream and not self._stream_fallback:
            try:
                plan_obj, text, timing, streamed = self._stream_request(body, headers, started)
            except _StreamFallback as exc:
                self._stream_fallback = True
                fallback_reason = str(exc)[:200]
            else:
                self.last_stream = bool(streamed)
                if not streamed:
                    self._stream_fallback = True
                if plan_obj is None:
                    plan_obj = parse_plan(text)
                timing["total_seconds"] = round(time.monotonic() - started, 3)
                self.last_timing = timing
                return plan_obj
        self._check_cancelled()
        plan_obj, timing = self._sync_request(body, headers, started)
        self.last_stream = False
        timing["total_seconds"] = round(time.monotonic() - started, 3)
        if fallback_reason:
            timing["fallback_reason"] = fallback_reason
        self.last_timing = timing
        return plan_obj
