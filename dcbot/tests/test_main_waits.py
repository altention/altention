"""C-220 and C-222: what the bot's start and a change of language no longer wait for."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import types
import unittest
from unittest import mock

from bot import catalog, layout, main, messages, slash
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)


def host_for():
    async def nothing(*a, **k):
        return None
    host = types.SimpleNamespace(tree=object(), pumping=True, get_guild=lambda gid: "guild", tell_language=lambda: 0,
                                 audit=nothing, rename_categories=nothing, sync_menu=nothing)
    host.word_topics = lambda guild, lang: main.Bot.word_topics(host, guild, lang)
    return host


class Topics(unittest.TestCase):
    """C-220: the topics (Discord: twice in 10 minutes per channel) in a task of their own, not in read_words()."""

    def run_menu(self, body):
        started, release, got = [], None, []

        async def topics_in(guild, lang):
            started.append(lang)
            await release.wait()
            got.append(lang)
            return 1

        async def go():
            nonlocal release
            release = asyncio.Event()
            host = host_for()
            with mock.patch.object(slash, "relabel", return_value=True), mock.patch.object(slash, "add_catalog"), \
                    mock.patch.object(catalog, "load", return_value={"entries": []}), \
                    mock.patch.object(layout, "topics_in", topics_in):
                await body(host, release)
        asyncio.run(go())
        return started, got

    def test_the_menu_does_not_wait_for_the_topics(self):
        async def body(host, release):
            with mock.patch.dict(messages.loaded, {"lang": "ja"}):
                self.assertTrue(await asyncio.wait_for(main.Bot.menu_language(host), 1), "done before the topics")
            await asyncio.sleep(0)
            self.assertFalse(host.topics_task.done())
            release.set()
            await host.topics_task
        started, got = self.run_menu(body)
        self.assertEqual((started, got), (["ja"], ["ja"]))

    def test_a_second_change_drops_the_first_one_s_topics(self):
        async def body(host, release):
            with mock.patch.dict(messages.loaded, {"lang": "ja"}):
                await main.Bot.menu_language(host)
            first = host.topics_task
            await asyncio.sleep(0)
            with mock.patch.dict(messages.loaded, {"lang": "en"}):
                await main.Bot.menu_language(host)
            release.set()
            await host.topics_task
            await asyncio.sleep(0)
            self.assertTrue(first.cancelled(), "the older language's topics never written after the newer's")
        started, got = self.run_menu(body)
        self.assertEqual(got, ["en"])

    def test_a_failure_in_the_topics_is_only_printed(self):
        async def boom(guild, lang):
            raise RuntimeError("discord")
        audits = []

        async def audit(text):
            audits.append(text)
        host = types.SimpleNamespace(audit=audit)
        with mock.patch.object(layout, "topics_in", boom), mock.patch("traceback.print_exc"):
            asyncio.run(main.Bot.word_topics(host, "guild", "ja"))
        self.assertEqual(audits, [])


class StartWords(unittest.TestCase):
    """C-222: on_ready waits WORDS_WAIT at most for read_words(); shielded, the reading goes on."""

    def test_the_wait_has_a_limit_and_the_reading_goes_on(self):
        import inspect
        source = inspect.getsource(main.Bot.on_ready)
        self.assertIn("asyncio.wait_for(asyncio.shield(self.tmux.read_words()), WORDS_WAIT)", source)
        self.assertNotIn("await self.tmux.read_words()", source)
        self.assertEqual(main.WORDS_WAIT, 30)

        async def go():
            done = []

            async def slow():
                await asyncio.sleep(0.2)
                done.append(1)
            task = asyncio.ensure_future(slow())
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), 0.05)
            await task
            return done
        self.assertEqual(asyncio.run(go()), [1], "shield: a wait given up does not stop the reading")


if __name__ == "__main__":
    unittest.main()
