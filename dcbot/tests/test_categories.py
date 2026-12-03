"""v0.8.0 C-117 4c: the bot's own categories (the system one, the archive shelves) known by id, their names in the
installation's language, renamed with it only while still some language's default (bot/categories.py)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import contextlib
import io
import json
import os
import types
import unittest
from unittest import mock

from altention import text as alt_text
from bot import categories, config, layout
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)


class Cat(object):
    def __init__(self, guild, cid, name):
        self.guild, self.id, self.name, self.position, self.renames = guild, cid, name, len(guild.categories), []

    async def edit(self, name=None, position=None):
        if name is not None:
            if self.guild.refuse:
                raise RuntimeError("refused")
            self.renames.append(name)
            self.name = name
        if position is not None:
            self.position = position


class Guild(object):
    def __init__(self, *names):
        self.categories, self.refuse, self.next = [], False, 100
        for n in names:
            self.add(n)

    def add(self, name):
        self.next += 1
        cat = Cat(self, self.next, name)
        self.categories.append(cat)
        return cat

    async def create_category(self, name):
        return self.add(name)

    def by(self, name):
        return next(c for c in self.categories if c.name == name)


def in_language(lang):
    return mock.patch.object(alt_text, "lang", lambda: lang)


def ids():
    """What categories.json keeps, without the language it was kept in."""
    return {k: v for k, v in categories.kept().items() if k != "language"}


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class Names(unittest.TestCase):
    def test_from_the_tables_of_every_language(self):
        self.assertEqual(categories.defaults("system"), ["系統", "System", "システム"])
        self.assertEqual(categories.defaults("archive"), ["封存", "Archive", "アーカイブ"])
        with in_language("en"):
            self.assertEqual(categories.defaults("system")[0], "System")
            self.assertEqual((config.SYSTEM_CATEGORY, config.ARCHIVE_CATEGORY), ("System", "Archive"))
        self.assertEqual((config.SYSTEM_CATEGORY, config.ARCHIVE_CATEGORY), ("系統", "封存"), "zh-TW: as before")

    def test_the_settings_name_comes_first(self):
        with mock.patch.dict(config._env, {"ARCHIVE_CATEGORY": "old-archive"}), \
                mock.patch.object(config, "channel_name", lambda key, default: "sys-x" if key == "system" else default):
            self.assertEqual(config.ARCHIVE_CATEGORY, "old-archive")
            self.assertEqual(categories.names("archive")[:2], ["old-archive", "封存"])
            self.assertEqual(categories.names("system")[0], "sys-x")

    def test_numbered(self):
        for name, n in (("封存", 1), ("封存 2", 2), ("封存 12", 12), ("封存 1", None), ("封存2", None), ("proj", None),
                        ("Archive 2", None), ("アーカイブ", None)):  # (another language's name: manager 11-23)
            self.assertEqual(categories.numbered(name), n, name)
        with in_language("ja"):
            self.assertEqual(categories.numbered("アーカイブ 12"), 12)

    def test_not_a_project(self):
        for name in ("Text Channels", "テキストチャンネル", "語音頻道", "機器人", "封存 3", "系統", "━━ 專案 ━━"):
            self.assertTrue(config.not_a_project(name), name)
        for name in ("proj", "System", "Archive", "Archive 3", "システム", "Bots"):
            self.assertFalse(config.not_a_project(name), name)
        with in_language("en"):
            for name in ("System", "Archive 3", "機器人", "Bots"):
                self.assertTrue(config.not_a_project(name), name)
            self.assertFalse(config.not_a_project("系統"))
        g = Guild("我的封存")
        categories.keep("archive", g.by("我的封存").id, 1)
        self.assertTrue(config.not_a_project(g.by("我的封存")), "a shelf the owner renamed, known by its id")
        self.assertFalse(config.not_a_project("我的封存"), "(by the name alone it is not known)")
        self.assertIn("Voice Channels", config.NOT_PROJECTS)


class ById(unittest.TestCase):
    def test_found_by_name_then_kept_and_known_after_a_rename(self):
        g = Guild("proj", "系統")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIs(categories.system(g.categories), g.by("系統"))
        self.assertIn("found the system category by its name '系統': id 102 kept", out.getvalue())
        self.assertEqual(ids(), {"system": 102})
        g.by("系統").name = "底下"
        with quiet():
            self.assertIs(categories.system(g.categories), g.by("底下"))
        self.assertTrue(categories.is_system(g.by("底下")))
        self.assertFalse(categories.is_system(g.add("系統")), "another one by the name, the kept one is the system's")

    def test_another_languages_name_is_the_owners(self):
        """Manager 11-23 (#code-review's must-fix): with no id kept, an "Archive" above 封存 does not take shelf 1;
        an owner's "System" with no 系統 is not the system category, not renamed, and still a project."""
        g = Guild("Archive", "封存", "System", "proj")
        with quiet():
            self.assertEqual([categories.shelf_number(c, g.categories) for c in g.categories], [None, 1, None, None])
            self.assertIsNone(categories.system(g.categories))
        self.assertEqual(ids(), {"archive": {"1": g.by("封存").id}})
        self.assertFalse(categories.is_system(g.by("System")))
        self.assertFalse(config.not_a_project(g.by("System")))
        self.assertFalse(config.not_a_project(g.by("Archive")))
        with quiet():
            self.assertIsNone(asyncio.run(categories.rename(g)))
        self.assertEqual([c.name for c in g.categories], ["Archive", "封存", "System", "proj"])

    def test_the_settings_name_before_the_languages(self):
        g = Guild("封存", "old-archive")
        with mock.patch.dict(config._env, {"ARCHIVE_CATEGORY": "old-archive"}), quiet():
            self.assertEqual([categories.shelf_number(c, g.categories) for c in g.categories], [None, 1])
        self.assertEqual(ids(), {"archive": {"1": g.by("old-archive").id}})

    def test_a_kept_id_that_is_gone_goes_by_the_name_again(self):
        categories.keep("system", 999)
        g = Guild("系統")
        with quiet():
            self.assertIs(categories.system(g.categories), g.by("系統"))
        self.assertEqual(categories.kept()["system"], g.by("系統").id)

    def test_shelves_kept(self):
        g = Guild("封存", "封存 2")
        with quiet():
            self.assertEqual([categories.shelf_number(c, g.categories) for c in g.categories], [1, 2])
        self.assertEqual(ids(), {"archive": {"1": 101, "2": 102}})
        g.by("封存").name = "old stuff"
        self.assertEqual(categories.shelf_number(g.by("old stuff"), g.categories), 1)
        other = g.add("封存")
        self.assertIsNone(categories.shelf_number(other, g.categories), "shelf 1 is the kept one, still there")

    def test_a_broken_file_is_none_and_the_bot_goes_on(self):
        with open(categories.path(), "w") as f:
            f.write("{not json")
        self.assertEqual(ids(), {})
        g = Guild("系統")
        with quiet():
            self.assertIs(categories.system(g.categories), g.by("系統"))
        with open(categories.path()) as f:
            self.assertEqual(json.load(f), {"system": 101, "language": "zh-TW"})
        self.assertEqual([n for n in os.listdir(os.path.dirname(categories.path())) if n.startswith(".categories.")], [])

    def test_a_write_that_fails_is_said_and_not_raised(self):
        with mock.patch.object(categories.tempfile, "mkstemp", side_effect=OSError("disk full")), quiet() as out:
            categories.keep("system", 5)
        self.assertIn("could not keep", out.getvalue())
        self.assertEqual(ids(), {})

    def test_the_tools_rows(self):
        rows = [{"id": "7", "type": 4, "name": "系統"}, {"id": "8", "type": 0, "name": "系統"}]
        with quiet():
            self.assertEqual(categories.system_row(rows), rows[0])
        self.assertIsNone(categories.system_row([{"id": "9", "type": 4, "name": "proj"}]))
        with quiet():
            self.assertTrue(categories.is_shelf_row("12", "封存 2"))
        self.assertFalse(categories.is_shelf_row("14", "Archive 2"))
        self.assertTrue(categories.is_shelf_row(None, "封存"))
        self.assertFalse(categories.is_shelf_row("13", "proj"))


class Rename(unittest.TestCase):
    def run_rename(self, g, lang):
        with in_language(lang), quiet():
            return asyncio.run(categories.rename(g))

    def test_defaults_follow_the_language_the_owners_names_stay(self):
        g = Guild("proj", "封存", "封存 2", "系統")
        mine = g.add("我的封存")
        categories.keep("archive", mine.id, 3)
        with quiet():  # (the bot has run in zh-TW before the switch: the ids are kept)
            categories.system(g.categories)
            [categories.shelf_number(c, g.categories) for c in g.categories]
        said = self.run_rename(g, "en")
        self.assertEqual([c.name for c in g.categories], ["proj", "Archive", "Archive 2", "System", "我的封存"])
        self.assertEqual(said, "The language changed, and these categories with it: 系統 → System, 封存 → Archive, 封存 2 → Archive 2")
        self.assertIsNone(self.run_rename(g, "en"), "once")
        self.run_rename(g, "zh-TW")
        self.assertEqual([c.name for c in g.categories], ["proj", "封存", "封存 2", "系統", "我的封存"])

    def test_a_name_from_the_settings_stays(self):
        g = Guild("old-archive", "系統")
        with quiet():
            categories.system(g.categories)
        with mock.patch.dict(config._env, {"ARCHIVE_CATEGORY": "old-archive"}):
            self.run_rename(g, "en")
        self.assertEqual([c.name for c in g.categories], ["old-archive", "System"])

    def test_after_a_switch_by_ids_only(self):
        """#code-review on e072b923 (manager 11-23): an owner's "Archive 2" project in a zh-TW install, switched to en
        and back, is never taken for shelf 2 nor renamed 封存 2."""
        g = Guild("封存", "系統", "Archive 2")
        with quiet():  # (the bot ran in zh-TW: its ids kept, in zh-TW)
            categories.system(g.categories)
            self.assertEqual([categories.shelf_number(c, g.categories) for c in g.categories], [1, None, None])
        self.assertEqual(categories.kept()["language"], "zh-TW")
        self.assertEqual(self.run_rename(g, "en").count("→"), 2)
        self.assertEqual([c.name for c in g.categories], ["Archive", "System", "Archive 2"])
        with in_language("en"), quiet():  # (the next start, in en)
            self.assertEqual([categories.shelf_number(c, g.categories) for c in g.categories], [1, None, None])
            self.assertFalse(config.not_a_project(g.by("Archive 2")))
            self.assertIs(categories.system(g.categories), g.by("System"))
            self.assertFalse(categories.by_name())
        self.run_rename(g, "zh-TW")
        self.assertEqual([c.name for c in g.categories], ["封存", "系統", "Archive 2"])
        self.assertEqual(ids(), {"system": g.by("系統").id, "archive": {"1": g.by("封存").id}})
        with quiet():
            self.assertTrue(categories.by_name(), "back in the language the ids were kept in")

    def test_ids_4c_kept_with_no_language_were_this_ones(self):
        with open(categories.path(), "w") as f:
            json.dump({"system": 5}, f)
        self.assertTrue(categories.by_name())
        self.assertEqual(categories.kept(), {"system": 5, "language": "zh-TW"})
        with in_language("en"):
            self.assertFalse(categories.by_name())

    def test_a_normal_start_keeps_the_ids_then_a_switch_finds_them(self):
        """#code-review-2 on 0598fb5a: only a start (learn, rename, adopt_all), no category made; then en."""
        from bot import main
        g = Guild("封存", "系統", "proj")
        host = types.SimpleNamespace(audit=lambda text: asyncio.sleep(0))
        with quiet():
            asyncio.run(main.Bot.rename_categories(host, g))
        self.assertEqual(ids(), {"system": g.by("系統").id, "archive": {"1": g.by("封存").id}})
        with in_language("en"), quiet():
            self.assertIs(categories.system(g.categories), g.by("系統"))
            self.assertTrue(config.not_a_project(g.by("系統")))
            asyncio.run(main.Bot.rename_categories(host, g))
        self.assertEqual([c.name for c in g.categories], ["Archive", "System", "proj"])

    def test_learn_after_a_switch_finds_nothing_by_name(self):
        categories.keep("archive", 1, 1)
        g = Guild("System", "Archive 2")
        with in_language("en"), quiet():
            categories.learn(g)
        self.assertEqual(ids(), {"archive": {"1": 1}})

    def test_rename_keeps_no_id(self):
        g = Guild("系統", "封存")
        self.assertIsNone(self.run_rename(g, "zh-TW"))
        self.assertEqual(categories.kept(), {}, "found by name only where the bot uses them, not in rename")

    def test_never_kept_another_languages_name_is_not_renamed(self):
        g = Guild("系統")
        self.assertIsNone(self.run_rename(g, "en"), "no id kept: in English, 系統 is a name like any other")
        self.assertEqual(g.by("系統").renames, [])

    def test_never_to_another_categorys_name(self):
        g = Guild("系統", "System")
        with quiet():
            categories.system(g.categories)
        self.assertEqual(self.run_rename(g, "en"), "系統 was not renamed: there is already a category named System",
                         "the owner's System is there: 系統 stays, said in #audit")
        self.assertEqual([c.name for c in g.categories], ["系統", "System"])

    def test_refused_is_not_raised(self):
        g = Guild("系統")
        with quiet():
            categories.system(g.categories)
        g.refuse = True
        self.assertIsNone(self.run_rename(g, "en"))
        self.assertEqual(g.by("系統").renames, [])


class Made(unittest.TestCase):
    def test_the_system_category_made_is_kept_and_its_name_finds_it(self):
        g = Guild("proj")
        with quiet():
            cat = asyncio.run(layout.system_category(g))
            self.assertEqual((cat.name, ids()), ("系統", {"system": cat.id}))
            self.assertIs(asyncio.run(layout.category(g, "系統")), cat, "--move-to <its name>")
            self.assertEqual(len(g.categories), 2)
            other = asyncio.run(layout.category(g, "System"))
            self.assertIsNot(other, cat, "another language's name: a category of that name, as any other")


class Bot(unittest.TestCase):
    """main: renamed after the menu's language changed (once on_ready ran), said in #audit."""

    def test_menu_language_renames(self):
        from bot import main, slash
        said, renamed = [], []

        async def audit(text):
            said.append(text)

        async def rename(guild):
            renamed.append(guild)
            return "renamed"

        async def sync_menu():
            pass
        for pumping in (True, False):
            host = types.SimpleNamespace(tree=object(), pumping=pumping, audit=audit, sync_menu=sync_menu,
                                         get_guild=lambda gid: "g", tell_language=lambda: 0)
            host.rename_categories = lambda guild, host=host: main.Bot.rename_categories(host, guild)
            host.word_topics = lambda guild, lang: asyncio.sleep(0)  # (C-220: the topics, a task of their own)
            with mock.patch.object(slash, "relabel", return_value=True), mock.patch.object(slash, "add_catalog"), \
                    mock.patch.object(main.catalog, "load", return_value={}), mock.patch.object(categories, "rename", rename):
                asyncio.run(main.Bot.menu_language(host))
        self.assertEqual((renamed, said), (["g"], ["renamed"]))


if __name__ == "__main__":
    unittest.main()
