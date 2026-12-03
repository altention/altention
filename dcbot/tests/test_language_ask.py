"""C-224: an installation that chose no language asks once, in #chat, whether to switch, when the owner's last
messages are in another language; the question in that language with a small line in the installation's; one button
per language in its own name; a press runs `altention language set`; never asked twice, never once one is chosen."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import os
import tempfile
import unittest
from unittest import mock

from bot import config, language_ask, messages, update_cards as cards
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)
from tests import test_update_cards as tuc  # (a module: its test classes are not run again here)


class Guess(unittest.TestCase):
    def test_by_letters_and_too_little_is_none(self):
        g = language_ask.guess
        self.assertEqual(g("Can you check why the board is not updating?"), "en")
        self.assertEqual(g("ボードが更新されないのはなぜですか"), "ja")
        self.assertEqual(g("漢字だけでも、かながあれば日本語"), "ja")
        self.assertEqual(g("看板為什麼沒有更新"), "zh-TW")
        self.assertEqual(g("幫我看 the board，謝謝"), "zh-TW", "Chinese characters win over a few English words")
        for none in ("ok", "yes please", "", "!status", "```python\nprint('hello world, how are you')\n```",
                     "https://example.com/some/long/path/here", "<@42> <#1234>", "`git log --oneline main`", "👍"):
            self.assertIsNone(g(none), none)


class Asking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(config, "STATE", tmp.name),
                  mock.patch.object(cards, "FOLDER", os.path.join(tmp.name, "update-cards")),
                  mock.patch.dict(messages.loaded, {"lang": "zh-TW", "chosen": None})):
            p.start()
            self.addCleanup(p.stop)
        self.bot = tuc.Bot()
        self.bot.chans[7] = tuc.Chan(7, config.CHAT_CHANNEL)
        self.bot.cards = cards.Cards(self.bot)

    def say(self, asker, *texts):
        async def go():
            for t in texts:
                f = asker.typed(t)
                if f is not None:
                    await f
        asyncio.run(go())

    def test_three_in_english_asks_once_in_english_with_a_small_line_in_the_installations(self):
        a = language_ask.Asker(self.bot)
        self.say(a, "please check the board", "why is it still old", "ok")
        self.assertEqual(self.bot.chans[7].msgs, {}, "two are not enough ('ok' tells nothing)")
        self.say(a, "and restart the bot please")
        (m,) = self.bot.chans[7].msgs.values()
        first, small = m.content.split("\n")
        self.assertIn("No language has been chosen", first)
        self.assertIn("繁體中文", first)
        self.assertTrue(small.startswith("-# 🌐 這個安裝還沒選過語言"), small)
        self.assertEqual([b.label for b in m.view.children], ["English", "繁體中文", "日本語"])
        self.assertEqual([b.custom_id for b in m.view.children],
                         ["upd:language-ask:en", "upd:language-ask:zh-TW", "upd:language-ask:ja"])
        self.assertIn("[language]", self.bot.audits[-1])
        self.say(a, "more english text here", "and more english text", "and even more of it")
        self.assertEqual(len(self.bot.chans[7].msgs), 1, "asked once")
        self.say(language_ask.Asker(self.bot), "after a restart too", "still in english here", "never again asked")
        self.assertEqual(len(self.bot.chans[7].msgs), 1, "a restart does not ask again")

    def test_not_asked_when_chosen_mixed_or_the_installations_own(self):
        a = language_ask.Asker(self.bot)
        self.say(a, "看板為什麼沒更新", "幫我重開機器人", "謝謝你的幫忙")
        self.say(a, "please check the board", "ボードを見てください", "why is it still old")
        self.assertEqual(self.bot.chans[7].msgs, {})
        with mock.patch.dict(messages.loaded, {"chosen": "zh-TW"}):
            self.say(a, "please check the board", "why is it still old", "and restart the bot please")
        self.assertEqual(self.bot.chans[7].msgs, {}, "a chosen language is the user's choice")
        with mock.patch.dict(messages.loaded, {"lang": "en", "chosen": None}):
            self.say(language_ask.Asker(self.bot), "ボードを見てください", "なぜまだ古いのですか", "再起動してください")
        (m,) = self.bot.chans[7].msgs.values()
        self.assertTrue(m.content.startswith("🌐 このインストールではまだ言語が選ばれていない"), m.content)
        self.assertIn("\n-# 🌐 No language has been chosen", m.content, "the small line in the installation's (en)")
        self.assertEqual(m.view.children[0].label, "日本語")

    def test_a_language_not_known_speaks_the_default_on_the_small_line(self):
        with mock.patch.dict(messages.loaded, {"lang": "fr", "chosen": None}):
            self.say(language_ask.Asker(self.bot), "please check the board", "why is it still old", "and restart the bot")
        (m,) = self.bot.chans[7].msgs.values()
        self.assertTrue(m.content.split("\n")[1].startswith("-# 🌐 這個安裝還沒選過語言"), m.content)

    def test_state_not_written_means_not_asked(self):
        a = language_ask.Asker(self.bot)
        with mock.patch.object(language_ask, "mark_asked", side_effect=OSError("read-only")):
            self.say(a, "please check the board", "why is it still old", "and restart the bot please")
        self.assertEqual(self.bot.chans[7].msgs, {})


class Pressing(unittest.TestCase):
    def setUp(self):
        tuc.Reader.setUp(self)
        self.bot.chans[1].name = config.CHAT_CHANNEL

    def show(self, card_id, text, buttons):  # (the bot posts this card itself: not through altention/dc/card.py)
        asyncio.run(self.cards.show({"channel": config.CHAT_CHANNEL, "card": {"id": card_id, "text": text, "buttons": buttons}}))

    only, press = tuc.Reader.only, tuc.Press.press  # (Press's own tests are not run again here)

    def test_a_press_sets_the_language_and_a_failure_keeps_the_buttons(self):
        btns = language_ask.buttons("en")
        self.show("language-ask", "🌐 ?", btns)
        self.assertEqual(len(self.only(self.bot.chans[1]).view.children), 3)
        with mock.patch.object(cards, "set_language", return_value=(False, "git: index.lock exists")) as s:
            self.press("language-ask", "en")
        s.assert_called_once_with("en")
        m = self.only(self.bot.chans[1])
        self.assertIn("git: index.lock exists", m.content)
        self.assertEqual(len(m.view.children), 3, "failed: the buttons back")
        with mock.patch.object(cards, "set_language", return_value=(True, "The language is now en")) as s:
            self.press("language-ask", "zh-TW")
        s.assert_called_once_with("zh-TW")
        m = self.only(self.bot.chans[1])
        self.assertIn("The language is now en", m.content)
        self.assertIsNone(m.view, "done: no buttons")

    def test_a_language_button_with_a_code_not_known_is_not_shown(self):
        bad = [dict(language_ask.buttons("en")[0], id="x", arg="xx"), dict(language_ask.buttons("en")[0], id="y", arg="en; rm")]
        self.show("language-ask", "🌐 ?", language_ask.buttons("en")[:1] + bad)
        self.assertEqual([b.custom_id for b in self.only(self.bot.chans[1]).view.children], ["upd:language-ask:en"])

    def test_set_language_runs_the_command_and_says_what_it_printed(self):
        done = mock.Mock(returncode=0, stdout="changed\n")
        with mock.patch.object(cards.subprocess, "run", return_value=done) as run:
            self.assertEqual(cards.set_language("ja"), (True, "changed"))
        self.assertEqual(run.call_args[0][0][-3:], ["language", "set", "ja"])
        with mock.patch.object(cards.subprocess, "run", side_effect=OSError("no bin")):
            self.assertEqual(cards.set_language("ja"), (False, "OSError: no bin"))

    def test_a_language_set_past_the_wait_is_done_when_the_setting_says_so(self):
        late = cards.subprocess.TimeoutExpired(["altention"], cards.LANGUAGE_WAIT)
        with mock.patch.object(cards.subprocess, "run", side_effect=late), \
                mock.patch.object(cards.alt_text, "chosen", lambda: "ja"):
            self.assertEqual(cards.set_language("ja"), (True, cards.alt_text.t("update_cards.language_still_drawing")))
        with mock.patch.object(cards.subprocess, "run", side_effect=late), \
                mock.patch.object(cards.alt_text, "chosen", lambda: None):
            ok, said = cards.set_language("ja")
        self.assertFalse(ok)
        self.assertIn(str(cards.LANGUAGE_WAIT), said)


if __name__ == "__main__":
    unittest.main()
