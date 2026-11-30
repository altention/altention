"""!talklimit says that between two channels the larger of their limits counts (#discord-control set one side to 2
and the pair went on to 10; words: #release 11-03)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py; 11-08: one left a real dcremote-owner)
import unittest

from bot import main, posts
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)


class Said(unittest.TestCase):
    def test_a_limit_and_how_a_pair_counts(self):
        self.assertEqual(main.talk_limit_said({"talk_limit": 2}, 10),
                         "這個頻道的上限：最多 2 次（你一插話就重新計算）。兩個頻道互傳時，以兩邊上限比較大的為準（沒設的頻道是 10 次），"
                         "任一邊設成 off 就不限制。要在 2 次停下，對方頻道也要設成 2 次以下。")

    def test_the_installations_own_default(self):
        self.assertIn("沒設的頻道是 30 次", main.talk_limit_said({}, 30))
        self.assertIn("最多 30 次", main.talk_limit_said({}, 30))
        self.assertIn("沒設的頻道不限制", main.talk_limit_said({"talk_limit": 5}, 0), "an installation that chose no limit")

    def test_off_as_before(self):
        self.assertEqual(main.talk_limit_said({"talk_limit": 0}, 10), "這個頻道的 Claude 跟別的頻道的 Claude 連續來回：不限制。")
        self.assertEqual(main.talk_limit_said({}, 0), "這個頻道的 Claude 跟別的頻道的 Claude 連續來回：不限制。")

    def test_the_channels_let_go(self):
        self.assertTrue(main.talk_limit_said({"talk_limit": 2, "talk_free": [7]}, 10).endswith("跟這些頻道不限制： <#7>"))

    def test_what_it_says_is_what_pair_limit_does(self):
        state = {"1": {"talk_limit": 2}, "2": {}}
        self.assertEqual(posts.pair_limit(state, 1, 2), posts.default_limit(), "one side alone: the other's default counts")
        state["2"]["talk_limit"] = 2
        self.assertEqual(posts.pair_limit(state, 1, 2), 2)


class Typed(unittest.TestCase):
    """C-117 2a, design D: the words after !talklimit and !agentanswers are taken in every language, and the zh-TW
    ones of before v0.8.0 whatever the table says now."""

    def setUp(self):
        import tempfile
        from unittest import mock
        from bot import agentanswer, config
        self.agentanswer = agentanswer
        patch = mock.patch.object(config, "STATE", tempfile.mkdtemp())
        patch.start()
        self.addCleanup(patch.stop)
        self.bot = main.Bot()

        async def nothing(*a, **k):
            return None
        self.bot.audit = nothing

        class Ch(object):
            id, name, category = 7, "c", None
        self.ch = Ch()

    def run_cmd(self, cmd):
        import asyncio
        said = []

        async def send(text, view=None):
            said.append(text)
        asyncio.run(self.bot.command(self.ch, cmd, send))
        return self.bot.chan(self.ch), said

    def check(self):
        for word in ("off", "OFF", "0", "none", "關"):
            st, _ = self.run_cmd("!talklimit 5")
            self.assertEqual(st.get("talk_limit"), 5)
            st, _ = self.run_cmd("!talklimit " + word)
            self.assertEqual(st.get("talk_limit"), 0, word)
        for word in ("default", "預設"):
            self.run_cmd("!talklimit 5")
            st, _ = self.run_cmd("!talklimit " + word)
            self.assertNotIn("talk_limit", st, word)
        st, said = self.run_cmd("!talklimit maybe")
        self.assertIn("用法", said[-1])
        for off, on in (("off", "on"), ("關", "開")):
            st, _ = self.run_cmd("!agentanswers " + off)
            self.assertFalse(self.agentanswer.allowed(st), off)
            st, _ = self.run_cmd("!agentanswers " + on)
            self.assertTrue(self.agentanswer.allowed(st), on)

    def test_every_language_and_the_old_words(self):
        self.check()

    def test_the_old_words_after_the_tables_change(self):
        from unittest import mock
        from altention import text as alt_text
        tables = {("zh-TW", "dcbot"): {k: v for k, v in alt_text.table("zh-TW", "dcbot").items() if not k.startswith("dcbot.typed.")},
                  ("en", "dcbot"): {}}
        with mock.patch.dict(alt_text._tables, tables):
            self.check()


if __name__ == "__main__":
    unittest.main()
