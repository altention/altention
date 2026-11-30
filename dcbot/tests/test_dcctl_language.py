"""i18n stage 3 (dcctl): dcctl says its words in the installation's language: the map a Claude reads, the paused list,
the errors and the words kept as keys (GAVE_UP, MOVING, QUEUED_SAID) and the guide's default skill list."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import importlib.machinery
import importlib.util
import os
import re
import unittest
from unittest import mock

from altention import text as alt_text
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CJK = re.compile(r"[぀-ヿ㐀-鿿！-｠]")
KANA = re.compile(r"[぀-ヿ]")


def dcctl():
    loader = importlib.machinery.SourceFileLoader("dcctl_language", os.path.join(ROOT, "tools", "dcctl"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("dcctl_language", loader))
    loader.exec_module(mod)
    return mod


def chan(i, name, kind=0, parent=None, topic=None):
    return {"id": str(i), "name": name, "type": kind, "parent_id": parent, "position": i, "topic": topic}


SERVER = [chan(1, "work", 4), chan(2, "notes", 0, "1", "a topic"), chan(3, "notes", 0), chan(4, "loose")]
STATE = {"2": {"kind": "conversation", "session_id": "s", "cwd": "/x/proj"}, "3": {"kind": "terminal"}}
PAUSED = {"2": {"paused": {"until": 2000.0, "by": "lap", "why": "usage", "held": [1, 2]}}}


class Language(unittest.TestCase):
    def setUp(self):
        self.mod = dcctl()

    def lang(self, language):
        patcher = mock.patch.object(alt_text, "lang", lambda: language)
        patcher.start()
        self.addCleanup(patcher.stop)

    def said(self):
        return {"map": self.mod.structure([dict(c) for c in SERVER], STATE, "2"),
                "paused": self.mod.paused_said(PAUSED, {"2": "notes"}, now=1000.0),
                "several": self.mod.resolve("notes", SERVER)[1],
                "none": self.mod.resolve("note", SERVER)[1],
                "keys": " ".join(alt_text.t(k, what="GET /x") for k in (self.mod.GAVE_UP, self.mod.MOVING, self.mod.QUEUED_SAID))}

    def test_english_has_no_chinese_or_japanese(self):
        self.lang("en")
        said = self.said()
        for what, words in said.items():
            self.assertIsNone(CJK.search(words), "%s: %s" % (what, words))
        self.assertIn("You are in #notes (category \"work\").", said["map"])
        self.assertIn("- #notes 🤖 Claude conversation, working folder /x/proj — a topic  ← you are here", said["map"])
        self.assertIn(" · 2 held", said["paused"])
        self.assertIn("work/notes (ID 2), (no category)/notes (ID 3)", said["several"])
        self.assertIn("Discord is rate limiting (GET /x)", said["keys"])

    def test_japanese_is_japanese(self):
        self.lang("ja")
        said = self.said()
        for what, words in said.items():
            self.assertIsNotNone(KANA.search(words), "%s: %s" % (what, words))
        self.assertIn("今いるチャンネル：#notes（カテゴリ「work」）。", said["map"])

    def test_the_traditional_chinese_words_are_the_old_ones(self):
        self.lang("zh-TW")
        said = self.said()
        self.assertIn("你在 #notes（分類「work」）。", said["map"])
        self.assertIn("- #notes 🤖 Claude 對話，工作目錄 /x/proj　— a topic　← 你在這裡", said["map"])
        self.assertIn("有 2 個頻道叫 #notes：work/notes（ID 2）、（沒有分類）/notes（ID 3）。", said["several"])
        self.assertTrue(said["keys"].startswith("Discord 限速中（GET /x），試了 5 次都沒過，等一下再試 機器人正在換主機"))

    def test_the_guides_skill_list_follows_the_language(self):
        for language, sep in (("zh-TW", "、"), ("en", ", "), ("ja", "、")):
            self.lang(language)
            joined = alt_text.items("`%s`" % n for n in self.mod.GUIDE_SKILLS)
            self.assertTrue(joined.startswith("`/deep-research`%s`/code-review`" % sep), joined)


if __name__ == "__main__":
    unittest.main()
