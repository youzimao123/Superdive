"""Planner interfaces: a local mock planner and an OpenAI-compatible vision planner."""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from .capture import Frame


class PlannerError(RuntimeError):
    """The model endpoint could not produce a usable plan."""


class PlannerFormatError(PlannerError):
    """The model answered, but not with a JSON action object."""


SYSTEM_PROMPT = """You are Superdive, a Windows desktop computer-use agent. You control the mouse and keyboard one action at a time.

You receive the user's task, one screenshot of the primary desktop, the pointer position, and a short action history. The screenshot is resized; coordinates you output MUST be in screenshot pixels (0..image_width-1, 0..image_height-1). They are scaled to the real screen for you.

Reply with ONE JSON object only. No markdown fences, no commentary.
Common fields:
  "thought": short reason for the next action (under 25 words)
  "action": one of click, double_click, move, type, key, launch, scroll, drag, wait, done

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
  {"thought":"The task is complete.","action":"done","summary":"Opened Notepad and typed hello."}

Rules:
1. Look at the screenshot before every action. One action per reply.
2. To open an installed application, call launch with its name from the Start menu (for example {"action":"launch","app":"WPS Office"}) instead of hunting for taskbar or desktop icons. Do not invent controls for other tasks: if the target is not visible, open the Start menu or search first.
2b. Superdive's own dark floating status bar at the top of the screen (and any other Superdive window or dialog) is NOT part of the user's task. Never click or type into it, and never treat it as a blocker: ignore Superdive's own UI and continue with the rest of the desktop. If your own UI is covering something, use wait to get the next screenshot.
3. After opening a window or page, wait briefly or use the next screenshot to verify before typing.
4. Never enter passwords, 2FA codes, API keys, or payment details. Never send messages, delete data, pay, publish, or change permissions without the user's explicit confirmation. In those cases stop with "done" and explain what confirmation is needed.
5. Never use Win+R, terminals, or system shortcuts to run commands unless the user explicitly asked for that exact action. Prefer normal visible UI.
6. When the task is complete, impossible, or blocked, return done with a concise summary.
7. Keep thought short. Output valid JSON with no trailing commas.
8. If an action did not produce the expected result, do not repeat the same click/shortcut more than once. Re-read the screenshot and try a different method.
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


class OpenAICompatiblePlanner:
    """Calls an OpenAI-compatible Chat Completions endpoint that accepts image_url content."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = 60.0,
        history_limit: int = 6,
        max_tokens: int = 400,
        temperature: float = 0.2,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = float(timeout)
        self.history_limit = int(history_limit)
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self.name = f"openai-compatible:{model}"
        self.last_text: str | None = None
        self.last_usage: dict[str, Any] | None = None

    def _prompt_text(self, task: str, frame: Frame, history: list[dict[str, Any]], dry_run: bool) -> str:
        lines: list[str] = []
        start = max(0, len(history) - self.history_limit)
        for i, item in enumerate(history[start:], start=start + 1):
            action = json.dumps(item.get("action", {}), ensure_ascii=False)
            result = str(item.get("result", ""))[:300]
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

    def plan(self, task: str, frame: Frame, history: list[dict[str, Any]], *, dry_run: bool = False) -> dict[str, Any]:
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
            "stream": False,
        }
        host = (urlsplit(self.base_url).hostname or "").lower()
        trust_env = host not in ("localhost", "127.0.0.1", "::1")
        headers = {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "Superdive/0.1.0",
        }
        try:
            with httpx.Client(timeout=httpx.Timeout(self.timeout, connect=15.0), trust_env=trust_env) as client:
                response = client.post(self.base_url + "/chat/completions", headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise PlannerError("模型请求超时（%.0fs）。检查网络或换更快的模型。" % self.timeout) from exc
        except httpx.HTTPError as exc:
            raise PlannerError("请求模型端点失败：%s: %s" % (type(exc).__name__, str(exc)[:200])) from exc
        if response.status_code >= 400:
            detail = response.text[:400].replace("\n", " ")
            raise PlannerError("模型端点返回 HTTP %d：%s" % (response.status_code, detail))
        try:
            data = response.json()
        except ValueError as exc:
            raise PlannerError("模型端点返回的不是 JSON（HTTP %d）" % response.status_code) from exc
        self.last_usage = data.get("usage") if isinstance(data, dict) else None
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise PlannerError("模型响应缺少 choices[0].message：%s" % str(data)[:240]) from exc
        text = extract_text(message.get("content"))
        self.last_text = text
        return parse_plan(text)
