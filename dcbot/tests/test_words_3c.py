"""v0.8.0 C-117 3c' (#bot-dev's half): agentanswer, history, sessions and senders say their words in the
installation's language (altention/locale/*/{agentanswer,history,sessions,senders}.json); zh-TW as before."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import re
import unittest
from unittest import mock

import bot  # noqa: F401
from altention import text as alt_text
from bot import agentanswer, history, senders, sessions
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

CJK = re.compile(r"[　-鿿＀-￯]")
ITEM = {"id": "aaaa1111-x", "mtime": 0, "prompts": 3, "title": "", "first": "hello", "last": "bye"}
QUESTION = {"questions": [{"question": "Which?", "multiSelect": True,
                           "options": [{"label": "A", "description": "first"}, {"label": "B"}]}], "answers": {}}
MENU = {"title": "", "shown": ["Go on?", [(1, "Yes"), (2, "No")]], "deadline": 5}


def said(lang):
    with mock.patch.object(alt_text, "lang", lambda: lang):
        return [sessions.listing([ITEM], current="aaaa1111-x"), sessions.listing([]), sessions.recap_text([]),
                sessions.recap_text([("q", "")]), sessions.worded("task", None), sessions.worded("midway", "x"),
                sessions.label(dict(ITEM, title="t"), "aaaa1111-x"), "".join(sessions.messages_of([("task", "", "", "")])),
                history.failed(255, []), history.failed(1, ["boom"]), history.failed(2, []),
                senders.label("claude:lap:proj"), senders.label("program:lap:proj"), senders.who("channel:5"),
                agentanswer.question_text(QUESTION), agentanswer.plan_text({"plan": "\n".join("r%d" % i for i in range(70))}),
                agentanswer.menu_text(MENU), agentanswer.say("by", who="#a's Claude"), agentanswer.say("unknown", name="lab")]


class Language(unittest.TestCase):
    def test_english_has_no_chinese_left(self):
        for got in said("en"):
            self.assertIsNone(CJK.search(got), got)
        self.assertIn("Background task done: (no summary)", said("en")[4])

    def test_zh_tw_as_before(self):
        got = said("zh-TW")
        self.assertEqual(got[1], "這個工作目錄還沒有可以接回的對話。")
        self.assertEqual(got[4], "⚙️ 背景工作完成：（沒有說明）")
        self.assertEqual(got[5], "（處理中途補充）x")
        self.assertEqual(got[8], "現在連不上")
        self.assertEqual(got[9], "那台的 dcremote 跑不起來（結束碼 1：boom）")
        self.assertEqual(got[11], "lap 上的 Claude（proj）")
        self.assertEqual(got[12], "lap 上的程式（proj）")
        self.assertEqual(got[13], "<#5> 的 Claude")
        self.assertEqual(got[14], "  題目：Which?（可以選多個）\n    - A：first\n    - B")
        self.assertTrue(got[15].endswith("\n    …（還有 10 行）"), got[15])
        self.assertEqual(got[16].split("\n")[-1], "  ⏳ Claude Code 危險操作前的最後一道確認：只有使用者能按")
        self.assertEqual(got[18], "沒有這個編號：先用 `altention dc post lab --waiting` 看現在的編號")

    def test_a_task_turn_shows_its_summary_in_either_language(self):
        """messages_of() no longer finds the summary by cutting the words off the front (it read "⚙️ 背景工作完成")."""
        for lang in ("zh-TW", "en"):
            with mock.patch.object(alt_text, "lang", lambda lang=lang: lang):
                got = sessions.messages_of([("task", "Run B1 finished", "done", "2026-11-24T00:00:00Z")])
            self.assertEqual(got[0].split("** ", 1)[1], "Run B1 finished", lang)  # (whole: a cut one place off fails)


if __name__ == "__main__":
    unittest.main()
