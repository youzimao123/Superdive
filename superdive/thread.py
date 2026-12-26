"""Long-running task context for continued instructions.

The thread keeps the original goal, compact round summaries older than the
recent window, and a bounded tail of raw planner steps.  Only text is carried
between rounds; every model call still receives just the current screenshot.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any


RECENT_ROUNDS = 12
RECENT_STEPS = 24
CONTEXT_TOKEN_BUDGET = 16_000

_ACTION_KEYS = (
    "action", "x", "y", "app", "keys", "amount", "seconds",
    "from_x", "from_y", "to_x", "to_y", "clear", "title", "summary",
)


def estimate_tokens(text: str) -> int:
    """Conservative text-only estimate (CJK counted near one token each)."""

    text = str(text or "")
    cjk = sum(1 for char in text if ord(char) >= 0x2E80)
    other = len(text) - cjk
    return int(cjk * 1.15 + other / 3.0 + 1)


def _clip(text: Any, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)].rstrip() + "…"


def compact_action(action: Any) -> dict[str, Any]:
    """Drop bulky SVG/typed text while preserving what the next round needs."""

    if not isinstance(action, dict):
        return {}
    out: dict[str, Any] = {}
    for key in _ACTION_KEYS:
        if key in action:
            out[key] = action[key]
    if "thought" in action:
        out["thought"] = _clip(action.get("thought"), 240)
    if "text" in action:
        text = " ".join(str(action.get("text") or "").split())
        out["text"] = text if len(text) <= 600 else text[:399] + "…" + text[-200:]
    if str(action.get("action") or "") == "draw":
        if action.get("note"):
            out["note"] = _clip(action.get("note"), 900)
        out.pop("summary", None)
    return out


def compact_history(history: list[dict[str, Any]], limit: int = RECENT_STEPS) -> list[dict[str, Any]]:
    compacted: list[dict[str, Any]] = []
    for item in list(history)[-max(1, limit):]:
        if not isinstance(item, dict):
            continue
        compacted.append({
            "action": compact_action(item.get("action", {})),
            "result": _clip(item.get("result"), 700),
        })
    return compacted


@dataclass
class TaskThread:
    """One continuous task across completed instruction rounds."""

    goal: str
    thread_id: str = field(
        default_factory=lambda: "thread-" + time.strftime("%Y%m%d-%H%M%S")
        + "-%03d" % (int(time.time() * 1000) % 1000)
    )
    rounds: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)

    @property
    def continuing(self) -> bool:
        return bool(self.rounds)

    def add_round(self, user: str, assistant: str, *, status: str = "done",
                  step_count: int = 0) -> None:
        self.rounds.append({
            "user": _clip(user, 2000),
            "assistant": _clip(assistant, 2400),
            "status": str(status),
            "steps": int(step_count),
        })
        if len(self.rounds) > 100:
            self.rounds = self.rounds[-100:]

    def set_steps(self, history: list[dict[str, Any]]) -> None:
        self.steps = compact_history(history, limit=RECENT_STEPS)

    def planner_history(self) -> list[dict[str, Any]]:
        # A fresh list/dicts, so the planner or loop cannot mutate the thread.
        return json.loads(json.dumps(self.steps, ensure_ascii=False))

    def history_tokens(self) -> int:
        return estimate_tokens(json.dumps(self.steps, ensure_ascii=False))

    def build_context(self, instruction: str, *, budget_tokens: int = CONTEXT_TOKEN_BUDGET) -> str:
        """Prompt text for a follow-up: goal + compressed dossier + recent rounds."""

        if not self.rounds:
            return str(instruction)
        budget = max(1200, int(budget_tokens))
        header = (
            "这是同一项任务的后续指令，不是新任务。请结合当前屏幕和下面的上下文继续；"
            "已经完成的步骤不要重复，当前屏幕是最新的真实状态和最终依据；"
            "如果用户提出新要求或纠正，以最新要求和当前屏幕为准。"
        )
        goal = _clip(self.goal, 1200)
        latest = _clip(instruction, 8000)
        latest_block = "【用户最新指令】\n" + latest

        parts = [header, "【最初目标】\n" + goal]
        if self.rounds[-1].get("status") in ("paused", "stopped"):
            # Realtime starts a new socket with no raw step history. Keep a small,
            # factual checkpoint for it and for Chat when the step budget is tight.
            recent = []
            for item in self.steps[-4:]:
                action = item.get("action", {})
                description = action.get("action", "?")
                if description == "type":
                    description += " 已输入片段末尾 " + str(action.get("text", ""))[-90:]
                recent.append(f"- {description} · {_clip(item.get('result'), 140)}")
            checkpoint = "【中断处】只继续未完成部分，先核对当前窗口和已有内容。以最新指令为准，放弃被纠正的动作。"
            parts.append(checkpoint + ("\n" + "\n".join(recent) if recent else ""))
        base_tokens = estimate_tokens("\n\n".join(parts + [latest_block])) + 80
        dossier_budget = max(0, min(3000, (budget - base_tokens) // 4))
        split = max(1, len(self.rounds) - RECENT_ROUNDS)
        older = list(enumerate(self.rounds[:split], start=1))
        dossier_all = [
            "- 第%d轮：用户：%s → 结果：%s" % (
                index, _clip(round_info.get("user"), 160), _clip(round_info.get("assistant"), 240),
            )
            for index, round_info in older
        ]
        dossier_rev: list[str] = []
        used = 0
        for line in reversed(dossier_all):
            cost = estimate_tokens(line) + 2
            if used + cost > dossier_budget:
                break
            dossier_rev.append(line)
            used += cost
        dossier_lines = list(reversed(dossier_rev))
        if older and not dossier_lines:
            dossier_lines = ["（更早的 %d 轮记录已省略）" % len(older)]
        if dossier_lines:
            parts.append("【较早轮次的任务档案（已压缩）】\n" + "\n".join(dossier_lines))
        recent_start = len(self.rounds) - min(len(self.rounds), RECENT_ROUNDS)
        fixed_tokens = estimate_tokens("\n\n".join(parts + [latest_block])) + 80
        remaining = max(120, budget - fixed_tokens)

        recent_blocks: list[str] = []
        for local_index in range(len(self.rounds) - 1, recent_start - 1, -1):
            round_info = self.rounds[local_index]
            number = local_index + 1
            block = (
                "第%d轮用户：%s\n第%d轮结果：%s" % (
                    number, _clip(round_info.get("user"), 700), number,
                    _clip(round_info.get("assistant"), 1000),
                )
            )
            cost = estimate_tokens(block) + 4
            if cost > remaining:
                if recent_blocks:
                    break
                # The newest round must survive even on a very small budget.
                chars = max(120, int(remaining * 1.7))
                block = block[:chars].rstrip() + "…"
                cost = estimate_tokens(block) + 4
            recent_blocks.insert(0, block)
            remaining -= cost
            if remaining <= 0:
                break
        if recent_blocks:
            parts.append("【最近几轮】\n\n" + "\n\n".join(recent_blocks))
        parts.append(latest_block)
        return "\n\n".join(parts)

    def prepare(self, instruction: str, *, include_steps: bool = True,
                budget_tokens: int = CONTEXT_TOKEN_BUDGET) -> tuple[str, list[dict[str, Any]]]:
        if not self.rounds:
            return str(instruction), []
        steps = self.planner_history() if include_steps else []
        budget = max(1200, int(budget_tokens))

        def history_cost(items: list[dict[str, Any]]) -> int:
            return estimate_tokens(json.dumps(items, ensure_ascii=False)) if items else 0

        cost = history_cost(steps)
        # Raw steps get at most ~45% of the budget; with typical short actions
        # all 24 fit, while very verbose steps automatically leave room for the
        # original goal and recent conversation.
        step_cap = max(800, int(budget * 0.45))
        while len(steps) > 1 and cost > step_cap:
            steps.pop(0)
            cost = history_cost(steps)
        context_budget = max(600, budget - cost - 80)
        text = self.build_context(instruction, budget_tokens=context_budget)
        for _ in range(8):
            total = estimate_tokens(text) + cost
            if total <= budget or (not steps and context_budget <= 600):
                break
            if steps and cost > step_cap // 2:
                steps.pop(0)
                cost = history_cost(steps)
                context_budget = max(600, budget - cost - 80)
            else:
                context_budget = max(600, context_budget - max(200, total - budget))
            text = self.build_context(instruction, budget_tokens=context_budget)
        return text, steps
