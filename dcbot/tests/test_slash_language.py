"""v0.8.0 C-117 4b: the "/" menu in the installation's language. Its words are in the table (dcbot.slash.*); when
messages.load() reads another language, relabel() puts them into the same commands and sync() registers them again
(the digest changed). Every word fits Discord's 100 in every language and the fake one."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import os
import types
import unittest
from unittest import mock

import discord

from altention import text as alt_text
from bot import catalog, messages, slash
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

LANGS = list(alt_text.LANGUAGES) + [alt_text.FAKE]


class Menu(unittest.TestCase):
    def setUp(self):
        self.saved = dict(messages.loaded)
        self.addCleanup(messages.loaded.update, self.saved)
        env = mock.patch.dict(os.environ, {alt_text.FAKE_ON: "1"})
        env.start()
        self.addCleanup(env.stop)
        self.set("zh-TW")
        self.bot = discord.Client(intents=discord.Intents.default())
        self.tree = slash.setup(self.bot)

    def set(self, lang):
        messages.loaded.update(lang=lang, own={})
        if lang != alt_text.FAKE:
            alt_text.preload(lang, ("dcbot",))

    def words(self):
        """Every description, option description and choice name, as Discord gets them."""
        out = []
        for c in self.tree.get_commands(guild=self.tree.guild):
            d = c.to_dict(self.tree)
            out.append(d["description"])
            for o in d.get("options", []):
                out.append(o["description"])
                out.extend(ch["name"] for ch in o.get("choices", []) if ch["name"] != ch["value"])  # (/move's
                # session, tmux, machine, folder: the words typed, the same in every language)
        return out

    def test_every_language_fits_and_relabel_switches_back_and_forth(self):
        zh_digest, zh_words = slash.digest(self.tree), self.words()
        self.assertFalse(slash.relabel(self.tree), "the language it was built in")
        seen = {}
        for lang in LANGS:
            self.set(lang)
            self.assertEqual(slash.relabel(self.tree), lang != "zh-TW" or seen != {}, lang)
            self.assertFalse(slash.relabel(self.tree), "once per language")
            words = self.words()
            for w in words:
                self.assertTrue(1 <= len(w) <= 100, (lang, w))
            seen[lang] = (slash.digest(self.tree), words)
        self.assertEqual(seen["zh-TW"], (zh_digest, zh_words), "back in zh-TW: the very same as built")
        self.assertNotEqual(seen["en"][0], zh_digest)
        self.assertIn("The bot's and this channel's status", seen["en"][1])
        self.assertTrue(all(w.startswith("⟦") for w in seen[alt_text.FAKE][1]), "every word of the menu is in the table")
        mode = self.tree.get_command("mode", guild=self.tree.guild).to_dict(self.tree)["options"][0]
        self.assertEqual([c["value"] for c in mode["choices"]], ["tmux", "print", "retry"], "values never change")

    def test_built_in_another_language(self):
        self.set("en")
        bot = discord.Client(intents=discord.Intents.default())
        tree = slash.setup(bot)
        self.assertEqual(tree.lang, "en")
        self.assertEqual(tree.get_command("status", guild=tree.guild).description, "The bot's and this channel's status")
        self.assertFalse(slash.relabel(tree))

    def test_claude_codes_entries_follow(self):
        found = {"slash_commands": ["model", "deep-research", "mine"], "skills": ["anthropic-skills:deep-research", "mine"]}
        entries = catalog.build(found, {"mine": "Writes notes for you. And more."})
        old = {"name": "old", "run": "old", "description": "說明照舊"}  # (a cache written by an older bot)
        cat = {"all": ["model", "deep-research", "mine", "old"], "entries": entries + [old]}
        for lang in LANGS:
            self.set(lang)
            slash.add_catalog(self.tree, cat)
            got = dict((n, self.tree.get_command(n, guild=self.tree.guild).description) for n in self.tree.dynamic)
            for d in got.values():
                self.assertTrue(1 <= len(d) <= 100, (lang, d))
            self.assertEqual(got["old"], "說明照舊")
            self.assertEqual(got["mine"], slash.label("skill", text="Writes notes for you."), lang)
            if lang == "en":
                self.assertEqual(got["model"], "Claude Code: switch model (give the name, e.g. opus, sonnet, haiku)")
                self.assertTrue(got["deep-research"].startswith("Skill: Deep research"))
        self.set("zh-TW")
        self.assertEqual([e["description"] for e in entries], [catalog.describe(e) for e in entries])

    def test_the_engines_own_skills_in_the_language_c228(self):
        """A skill the engine ships is described in the installation's language (dcbot.slash.engine.<name>), when
        the skill Claude Code found is the engine's own (its description's first sentence the same); another skill
        of the same name keeps its own words. Every engine skill has its words in each language."""
        ours = catalog.engine_sentences()
        self.assertEqual(sorted(ours), ["council", "install", "report", "setup", "tour", "update"])
        found = {"slash_commands": sorted(ours), "skills": sorted(ours)}
        descriptions = dict(ours, report="Writes my own report. And more.")
        entries = catalog.build(found, descriptions)
        cat = {"all": sorted(ours), "entries": entries}
        self.assertEqual(sorted(e["name"] for e in entries if e.get("engine")), ["council", "install", "setup", "tour", "update"])
        for lang in LANGS:
            self.set(lang)
            slash.add_catalog(self.tree, cat)
            got = dict((n, self.tree.get_command(n, guild=self.tree.guild).description) for n in self.tree.dynamic)
            self.assertEqual(got["report"], slash.label("skill", text="Writes my own report."), lang)
            self.assertNotIn("setup", self.tree.dynamic, "(the bot's own /setup comes first)")
            for name in ("council", "install", "tour", "update"):
                self.assertTrue(1 <= len(got[name]) <= 100, (lang, got[name]))
                if lang != alt_text.FAKE:
                    self.assertEqual(got[name], slash.label("skill", text=messages.words("slash", "engine." + name, {})), lang)
                    self.assertNotIn(ours[name][:20], got[name], (lang, "not the SKILL.md's English"))
        for lang in ("zh-TW", "en", "ja"):
            table = alt_text.table(lang, "dcbot")
            for name in ours:
                self.assertIn("dcbot.slash.engine." + name, table, lang)
        self.set("zh-TW")

    def test_the_words_said_while_running(self):
        self.set("en")
        self.assertEqual(slash.label("attach_project", name="p", n=2), "📁 The whole project p (2 conversations)")
        self.assertEqual(slash.label("error", error="x"), "Something went wrong: x")
        self.assertEqual(slash.label("audit_command", channel="c", command="/usage"), "#c command: /usage")


class Version(unittest.TestCase):
    """relabel() writes into discord.py's own fields (#code-review on b26b4ab5): a discord.py other than 2.7 is looked
    at before it is used, and every command of the menu has them."""

    def test_the_fields_relabel_writes(self):
        self.assertTrue(discord.__version__.startswith("2.7."), "relabel() was written for discord.py 2.7.1: check "
                        "Command.description and Command._params still carry what to_dict() sends, then this line")
        tree = slash.setup(discord.Client(intents=discord.Intents.default()))
        for cmd in tree.get_commands(guild=tree.guild):
            self.assertIsInstance(cmd._params, dict, cmd.name)
            for param in cmd._params.values():
                self.assertTrue(hasattr(param, "description") and hasattr(param, "choices"), cmd.name)


class MenuLanguage(unittest.TestCase):
    """main's menu_language(): relabelled, Claude Code's entries again, registered only once on_ready has run."""

    def run_it(self, changed, pumping):
        from bot import main
        calls = []
        host = types.SimpleNamespace(tree=object(), pumping=pumping, get_guild=lambda gid: None,  # (4c: no guild, no rename)
                                     tell_language=lambda: 0)  # (4d: tests/test_language_told.py)

        async def sync_menu():
            calls.append("sync")
        host.sync_menu = sync_menu
        with mock.patch.object(slash, "relabel", return_value=changed), \
                mock.patch.object(slash, "add_catalog", side_effect=lambda t, c: calls.append("catalog")), \
                mock.patch.object(catalog, "load", return_value={"entries": []}):
            got = asyncio.run(main.Bot.menu_language(host))
        return got, calls

    def test_cases(self):
        self.assertEqual(self.run_it(False, True), (False, []))
        self.assertEqual(self.run_it(True, True), (True, ["catalog", "sync"]))
        self.assertEqual(self.run_it(True, False), (True, ["catalog"]))

    def test_the_engine_s_topics_follow_with_a_guild(self):
        """v0.8.0 ja review A9: with the bot on (pumping) and a guild, the topics too, said in #audit when any."""
        from bot import main, layout, messages
        for n, said in ((2, 1), (0, 0)):
            audits, renamed = [], []

            async def audit(text, audits=audits):
                audits.append(text)

            async def rename_categories(guild, renamed=renamed):
                renamed.append(guild)

            async def sync_menu():
                pass
            host = types.SimpleNamespace(tree=object(), pumping=True, get_guild=lambda gid: "guild", tell_language=lambda: 0,
                                         audit=audit, rename_categories=rename_categories, sync_menu=sync_menu)
            host.word_topics = lambda guild, lang, host=host: main.Bot.word_topics(host, guild, lang)

            async def go(host=host):
                await main.Bot.menu_language(host)
                await host.topics_task  # (C-220: a task of its own)
            got = []

            async def topics_in(guild, language, got=got, n=n):
                got.append((guild, language))
                return n
            with mock.patch.object(slash, "relabel", return_value=True), mock.patch.object(slash, "add_catalog"), \
                    mock.patch.object(catalog, "load", return_value={"entries": []}), \
                    mock.patch.object(layout, "topics_in", topics_in), mock.patch.dict(messages.loaded, {"lang": "ja"}):
                asyncio.run(go())
            self.assertEqual(got, [("guild", "ja")])
            self.assertEqual(len(audits), said)

    def test_the_reading_of_the_words_calls_it(self):
        from bot import tmux_bridge
        from tests.test_turn_end import Ch, Host
        host = Host(Ch())
        called = []

        async def menu_language():
            called.append(1)
        host.menu_language = menu_language
        bridge = tmux_bridge.TmuxBridge(host)

        async def go():
            with mock.patch.object(messages, "load", lambda: True):
                await bridge.read_words()
        asyncio.run(go())
        self.assertEqual(called, [1])


if __name__ == "__main__":
    unittest.main()
