from __future__ import annotations

import json
import unittest

from superdive.thread import (
    RECENT_ROUNDS, RECENT_STEPS, TaskThread, compact_action, compact_history, estimate_tokens,
)


def make_history(count: int = 30) -> list[dict]:
    history = []
    for index in range(count):
        action = {"action": "click", "x": index, "y": index, "thought": "点击 " + "想" * 500}
        if index % 3 == 1:
            action = {"action": "type", "text": "很长的输入" * 500}
        if index % 5 == 2:
            action = {
                "action": "draw", "title": "标题", "note": "说明" * 500,
                "svg": "<svg>" + "x" * 5000 + "</svg>", "box": [1, 2, 3],
            }
        history.append({"action": action, "result": "result " + "字" * 900})
    return history


class ThreadTests(unittest.TestCase):
    def test_compaction_keeps_24_steps_and_drops_bulky_svg_typed_text(self):
        compacted = compact_history(make_history(30))
        self.assertEqual(len(compacted), RECENT_STEPS)
        self.assertEqual(compacted[-1]["action"]["x"], 29)
        json_text = json.dumps(compacted, ensure_ascii=False)
        self.assertNotIn("xxxxx", json_text)
        typed_action = next(item["action"] for item in compacted if item["action"].get("action") == "type")
        typed = typed_action["text"]
        self.assertLessEqual(len(typed), 601)
        draw = next(item["action"] for item in compacted if item["action"].get("action") == "draw")
        self.assertNotIn("svg", draw)
        self.assertNotIn("box", draw)
        self.assertIn("note", draw)
        self.assertLessEqual(len(draw["note"]), 901)
        thought_action = next(item["action"] for item in compacted if item["action"].get("thought"))
        self.assertLessEqual(len(thought_action["thought"]), 241)
        self.assertLessEqual(len(compacted[-1]["result"]), 701)

    def test_context_has_original_goal_dossier_recent_12_and_latest(self):
        thread = TaskThread(goal="写一份完整的项目方案")
        for index in range(1, 21):
            thread.add_round("第%d个要求：补充内容" % index, "第%d次结果：已经补充完成" % index)
        text = thread.build_context("现在再给最终版加一段风险说明")
        self.assertIn("写一份完整的项目方案", text)
        self.assertIn("现在再给最终版加一段风险说明", text)
        self.assertIn("较早轮次的任务档案", text)
        self.assertIn("第1轮", text)
        self.assertIn("第10轮用户", text)
        self.assertIn("第20轮用户", text)
        recent = text.split("【最近几轮】", 1)[1]
        self.assertIn("第%d轮用户" % (20 - RECENT_ROUNDS + 1), recent)
        self.assertIn("第20轮用户", recent)
        # Rounds 1-8 are compressed into the dossier, not left in the recent block.
        self.assertNotIn("第8轮用户", recent)

    def test_budget_trimming_keeps_goal_and_latest_and_stays_under_budget(self):
        thread = TaskThread(goal="最初目标：整理文档并保留原格式")
        for index in range(1, 31):
            thread.add_round(
                "第%d轮用户" % index + "要求" * 400,
                "第%d轮结果" % index + "完成" * 500,
            )
        thread.set_steps(make_history(40))
        text, steps = thread.prepare("最新要求：只改标题，不改正文", budget_tokens=6000)
        self.assertGreaterEqual(len(steps), 1)
        self.assertLessEqual(len(steps), RECENT_STEPS)
        self.assertIn("最初目标：整理文档并保留原格式", text)
        self.assertIn("最新要求：只改标题，不改正文", text)
        self.assertIn("第30轮用户", text)
        self.assertLessEqual(
            estimate_tokens(text) + estimate_tokens(json.dumps(steps, ensure_ascii=False)), 6000,
        )
        # Long sessions must not silently retain every old round verbatim.
        self.assertLess(text.count("第30轮结果"), 3)

    def test_realtime_prepare_does_not_return_seed_history(self):
        thread = TaskThread(goal="讲一下公式")
        thread.add_round("讲一下公式", "这个公式描述质量与能量。")
        thread.set_steps(make_history(40))
        text, steps = thread.prepare("那 m 是什么？", include_steps=False)
        self.assertEqual(steps, [])
        self.assertIn("这个公式描述质量与能量。", text)
        self.assertIn("那 m 是什么？", text)

    def test_compact_action_does_not_mutate_original(self):
        original = {"action": "draw", "note": "说明", "svg": "<svg/>", "extra": "x"}
        compact = compact_action(original)
        self.assertEqual(set(compact), {"action", "note"})
        self.assertEqual(original["svg"], "<svg/>")
        self.assertEqual(original["extra"], "x")


if __name__ == "__main__":
    unittest.main()
