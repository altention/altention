"""v0.8.0 C-117 4d: what each channel's Claude is told is in English, with the language it replies in; the 💬 marker
follows the language and is known in every language; a new language is told to every Claude that is listened to."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import os
import re
import tempfile
import types
import unittest
from unittest import mock

from bot import calls, main, messages, sessions
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

CJK = re.compile(r"[　-鿿＀-￯]")


class Notes(unittest.TestCase):
    def setUp(self):
        self.saved = dict(messages.loaded)
        self.addCleanup(messages.loaded.update, self.saved)

    def note(self, lang, mode="tmux"):
        messages.loaded.update(lang=lang, own={})
        host = types.SimpleNamespace(mode=lambda st: mode)
        return main.Bot.note(host, types.SimpleNamespace(name="work"), {"cwd": "/w", "tmux": "s1"})

    def test_english_with_the_language_and_its_marker(self):
        self.assertIsNone(CJK.search(main.SYSTEM_NOTE + main.TMUX_NOTE), "no word of any user's language")
        zh = self.note("zh-TW")
        self.assertIn("write in Traditional Chinese (Taiwan), concisely", zh)
        self.assertIn('start the reply\'s first line with "💬 要跟你討論："', zh)
        self.assertIn("#work, working directory /w", zh)
        self.assertIn("tmux -L", zh)
        en = self.note("en")
        self.assertIn("write in English, concisely", en)
        self.assertIn('"💬 Let\'s discuss:"', en)
        self.assertNotIn("tmux -L", self.note("en", mode="print"))

    def test_line_for_line_as_before(self):
        """Manager 11-23: each line of the zh-TW notes has its line here, none added or dropped."""
        self.assertEqual(main.SYSTEM_NOTE.count("\n- "), 6)
        self.assertEqual(main.TMUX_NOTE.count("\n- "), 4)
        for kept in ("{root}/tools/dcctl --help", "dcctl history <thread ID>", "AskUserQuestion",
                     "ExitPlanMode", "run_in_background", "{alt} dc post <channel>", "--file", "STATUS.md"):
            self.assertIn(kept, main.SYSTEM_NOTE + main.TMUX_NOTE)

    def test_the_marker_in_any_language(self):
        messages.loaded.update(lang="zh-TW", own={})
        self.assertEqual(calls.discussed("💬 Let's discuss: merge now?\n\nmore"), "merge now?", "told before a switch")
        self.assertEqual(calls.discussed("💬 相談したいこと：どちら"), "どちら")
        self.assertEqual(calls.discussed("💬 要跟你討論:半形冒號"), "半形冒號")
        self.assertEqual(calls.discussed("💬 Let's discuss\uff1afull-width"), "full-width", "#code-review-2 11-23")
        messages.loaded.update(lang="en", own={})
        self.assertEqual(calls.discussed("💬 要跟你討論：還是中文"), "還是中文")
        self.assertIsNone(calls.discussed("done.\n💬 Let's discuss: in the middle\n\nend"))
        self.assertEqual(messages.discuss_marks()[0], "💬 Let's discuss:")


class Standby(unittest.TestCase):
    def test_taken_over(self):
        from bot import standby
        self.assertIn(main.LANGUAGE_TOLD, standby.SYNCED)


class Told(unittest.TestCase):
    def setUp(self):
        self.saved = dict(messages.loaded)
        self.addCleanup(messages.loaded.update, self.saved)
        self.state = tempfile.mkdtemp()
        patch = mock.patch.object(main, "STATE", self.state)
        patch.start()
        self.addCleanup(patch.stop)
        self.saves = []
        self.host = types.SimpleNamespace(save=lambda: self.saves.append(1), channels_state={
            "1": {"tmux": "s1", "note_next": "（機器人通知：改名了）"},  # listened to, with a note already
            "2": {"pane": {"id": "%3"}},  # an attached pane
            "3": {"plain": True},  # a plain channel: no Claude
            "4": {"tmux": "s4", "archived": {"at": 1}}})

    def tell(self, lang):
        messages.loaded.update(lang=lang, own={})
        return main.Bot.tell_language(self.host)

    def test_first_start_keeps_it_quietly_then_a_change_is_told(self):
        self.assertEqual(self.tell("zh-TW"), 0)
        with open(os.path.join(self.state, main.LANGUAGE_TOLD)) as f:
            self.assertEqual(f.read(), "zh-TW\n")
        self.assertEqual(self.tell("zh-TW"), 0)
        self.assertEqual(self.saves, [])
        self.assertEqual(self.tell("en"), 2)
        st = self.host.channels_state
        self.assertTrue(st["1"]["note_next"].startswith("（機器人通知：改名了）(Bot notice"), "added to the one there")
        self.assertIn("The installation's language is now English: reply in English from now on.", st["2"]["note_next"])
        self.assertNotIn("note_next", st["3"])
        self.assertNotIn("note_next", st["4"])
        self.assertEqual(self.saves, [1])
        self.assertEqual(self.tell("en"), 0, "once")
        self.assertEqual([k for k, _ in sessions.unframed(st["2"]["note_next"] + "hello")], ["note", "owner"],
                         "a recap knows it is the bot's note (sessions.unframed)")


if __name__ == "__main__":
    unittest.main()
