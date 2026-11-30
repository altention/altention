"""v0.8.0 C-117 3a: main.py and the channel setup card (bot/setup.py) say their words in the installation's language
(altention/locale/*/{main,dcsetup}.json); zh-TW as before."""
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
from bot import main, remote, setup
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

CJK = re.compile(r"[　-鿿＀-￯]")


def said(lang):
    with mock.patch.object(alt_text, "lang", lambda: lang), mock.patch.object(remote, "this_machine", lambda: "lap"):
        return [main.talk_limit_said({}, 6), main.talk_limit_said({"talk_limit": 0, "talk_free": [5]}, 6),
                main.talk_limit_said({"talk_limit": 3}, 0), alt_text.t("main.help"),
                setup.card_text("x", "/tmp/w"), setup.where_text("x", "/tmp/w", False),
                setup.where_text("x", "/tmp/w", True, hosts=("far",), folder="/tmp/w"),
                setup.where_text("x", "/tmp/w", "files", host="far", hosts=("far",)),
                setup.where_text("x", "/tmp/w", False, host="far")]


class Words(unittest.TestCase):
    def test_english_has_no_chinese_left(self):
        for one in said("en"):
            self.assertIsNone(CJK.search(one), one)
        for area in ("main", "dcsetup"):
            for key, words in alt_text.table("en", area).items():
                self.assertIsNone(CJK.search(words), key)

    def test_zh_tw_as_before(self):
        got = said("zh-TW")
        self.assertIn("這個頻道的上限：最多 6 次（你一插話就重新計算）。兩個頻道互傳時，以兩邊上限比較大的為準（沒設的頻道是 6 次）", got[0])
        self.assertEqual(got[1], "這個頻道的 Claude 跟別的頻道的 Claude 連續來回：不限制。跟這些頻道不限制： <#5>")
        self.assertIn("（沒設的頻道不限制）", got[2])
        self.assertTrue(got[3].startswith("**內建指令**（不經過 Claude，Claude 壞掉時也能用）\n`!status` 機器人狀態　"))
        self.assertTrue(got[4].startswith("🛠️ **#x 要拿來做什麼？**\n- 🤖 **Claude 對話**：跟 Claude Code 對話\n"))
        self.assertIn("🤖 **#x 要開在哪裡？**\n- 🆕 **開新的 tmux**", got[5])
        self.assertIn("💻 **#x 要開在哪裡？**　機器：**lap**（下拉選單可以換）", got[6])
        self.assertIn("\n-# 📁 已選工作目錄 `/tmp/w`，下面的選項都會用它。", got[6])
        self.assertTrue(got[7].startswith("📂 **#x 要看哪個資料夾？**　機器：**far**（下拉選單可以換）\n"))
        self.assertIn("別台機器沒有「交給機器人管」。", got[8])

    def test_every_builtin_command_fits_a_message_in_every_language(self):
        """#code-review on 378a03d9: the English !help was 2153 characters, sent whole: Discord refuses over 2000."""
        import asyncio
        import tempfile
        from bot import config
        old = config.STATE
        config.STATE = tempfile.mkdtemp()
        try:
            bot_ = main.Bot()

            async def nothing(*a, **k):
                return None
            bot_.audit = nothing
            bot_.setup.offer = nothing
            bot_.tmux.screen = nothing
            bot_.tmux.live_target = nothing
            bot_.tmux.key = nothing

            class Ch(object):
                id, name, category = 7, "c", None
            for lang in ("zh-TW", "en", "ja"):
                for cmd in ("!help", "!status", "!setup", "!talklimit", "!recap", "!commands", "!screen", "!key x",
                            "!stop", "!detach", "!mode", "!agentanswers", "!nonsense"):  # (as test_basic)
                    said = []

                    async def send(text, view=None, said=said):
                        said.append(text)
                    with mock.patch.object(alt_text, "lang", lambda lang=lang: lang), \
                            mock.patch.object(remote, "this_machine", lambda: "lap"):
                        asyncio.run(bot_.command(Ch(), cmd, send))
                    self.assertTrue(said, (lang, cmd))
                    for one in said:
                        self.assertLessEqual(len(one or ""), 2000, (lang, cmd, len(one or "")))
                    if cmd == "!help":  # every line of it still sent, in order
                        with mock.patch.object(alt_text, "lang", lambda lang=lang: lang):
                            whole = alt_text.t("main.help")
                        self.assertEqual("\n".join(said).split(), whole.split(), lang)
                        self.assertEqual(len(said), 2 if lang == "en" else 1, lang)
        finally:
            config.STATE = old


if __name__ == "__main__":
    unittest.main()
