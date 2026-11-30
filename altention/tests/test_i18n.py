"""v0.8.0 C-117 stage 1a: no file of the engine has more words written into the code than
altention/locale/hardcoded.json holds (tools/i18n). Words for people go into the table of words; this fails with
the new lines and how to fix them."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import importlib.machinery
import importlib.util
import json
import os
import string
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from altention import config, plugin, text

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
loader = importlib.machinery.SourceFileLoader("i18n_tool", os.path.join(ENGINE, "tools", "i18n"))
spec = importlib.util.spec_from_loader("i18n_tool", loader)
i18n = importlib.util.module_from_spec(spec)
loader.exec_module(i18n)


class Ratchet(unittest.TestCase):
    def test_no_new_words_written_into_the_code(self):
        bad = i18n.over(ENGINE)
        if bad:
            self.fail("\n" + i18n.check_words(bad, ENGINE))


def fields(words):
    return sorted(f for _, f, _, _ in string.Formatter().parse(words) if f)


class Tables(unittest.TestCase):
    """Stage 1b: the words are altention/locale/<language>/<area>.json."""

    def test_zh_tw_says_word_for_word_what_was_said_before(self):
        """Every sentence of text.py and messages.py before the move (i18n_zh_tw_before.json, made from main by
        the script that moved them): each key says the very same, in zh-TW and when no language is set."""
        with open(os.path.join(ENGINE, "altention", "tests", "i18n_zh_tw_before.json"), encoding="utf-8") as f:
            before = json.load(f)
        self.assertGreater(len(before), 780, "the whole table (782 when 1b was written)")
        usage = text.for_plugin("usage", os.path.join(ENGINE, "usage"))  # (1c: spend.* moved into the plugin's own table)
        for key, words in before.items():
            if key.startswith("spend."):
                self.assertEqual(usage.lookup(key, "zh-TW"), words, key)
                self.assertIsNone(text.lookup(key, "zh-TW"), key)
                continue
            if text.lookup(key, "zh-TW") is None:  # a count said with tn() since (i18n tail): its words in .other
                key += ".other"
            self.assertEqual(text.lookup(key, "zh-TW"), words, key)
            self.assertEqual(text.lookup(key, "ko"), words, key)

    def test_every_key_is_in_its_areas_file(self):
        root = text.locale_dir()
        for lang in os.listdir(root):
            if not os.path.isdir(os.path.join(root, lang)):
                continue
            for name in os.listdir(os.path.join(root, lang)):
                with open(os.path.join(root, lang, name), encoding="utf-8") as f:
                    table = json.load(f)
                self.assertTrue(name.endswith(".json"), name)
                for key, words in table.items():
                    self.assertEqual(key.split(".", 1)[0], name[:-5], (lang, key))
                    self.assertIsInstance(words, str, (lang, key))

    def test_en_and_ja_have_no_key_zh_tw_lacks_and_the_same_fields(self):
        for lang in ("en", "ja"):
            folder = os.path.join(text.locale_dir(), lang)
            for name in os.listdir(folder):
                area = name[:-5]
                zh = text.table("zh-TW", area)
                for key, words in text.table(lang, area).items():
                    self.assertIn(key, zh, (lang, key))
                    self.assertEqual(fields(words), fields(zh[key]), (lang, key))


class Sentences(unittest.TestCase):
    """C-117 2b E: a sentence cut or ended in any language (words another machine or an older version said)."""

    def test_first_sentence_and_without_end(self):
        full_stop, full_q = chr(0x3002), chr(0xFF1F)
        self.assertEqual(text.first_sentence("a b. c d."), "a b.")
        self.assertEqual(text.first_sentence("v0.2.0 is out"), "v0.2.0 is out", "a dot inside a word ends nothing")
        self.assertEqual(text.first_sentence("x%sy%s" % (full_stop, full_stop)), "x" + full_stop)
        self.assertEqual(text.first_sentence("x%s y" % full_q), "x" + full_q)
        self.assertEqual(text.without_end("done%s" % full_stop), "done")
        self.assertEqual(text.without_end("done. "), "done")
        self.assertEqual(text.without_end("v0.2"), "v0.2")
        with mock.patch.object(text, "lang", return_value="en"):
            self.assertEqual(text.t("text.clause_sep"), "; ")


class Layers(unittest.TestCase):
    """The language's words, else en's, else zh-TW's, else the key (manager 11-20: the zh-TW layer stays)."""

    def setUp(self):
        self.tables = {("zh-TW", "z"): {"z.all": "中 {n}", "z.zh": "只有中", "z.list.other": "{n} 個"},
                       ("en", "z"): {"z.all": "en {n}", "z.en": "only en", "z.list.one": "one", "z.list.other": "{n} items"},
                       ("ja", "z"): {"z.all": "ja {n}"}}
        patch = mock.patch.dict(text._tables, self.tables)
        patch.start()
        self.addCleanup(patch.stop)

    def said(self, language, key, **f):
        with mock.patch.object(text, "lang", lambda: language):
            return text.t(key, **f)

    def test_each_layer(self):
        self.assertEqual(self.said("ja", "z.all", n=1), "ja 1", "the language's own")
        self.assertEqual(self.said("ja", "z.en"), "only en", "else en")
        self.assertEqual(self.said("ja", "z.zh"), "只有中", "else zh-TW")
        self.assertEqual(self.said("ja", "z.none"), "z.none", "else the key")
        self.assertEqual(self.said("zh-TW", "z.en"), "only en", "zh-TW too goes through en for a key it lacks")
        self.assertEqual(self.said("zh-TW", "z.all", n=2), "中 2")

    def test_a_language_it_does_not_know_is_zh_tw_and_nothing_raises(self):
        for said in ("ko", "", 3, None, ["en"], "EN"):
            with mock.patch.object(config, "setting", lambda key, default=None, said=said: said):
                self.assertEqual(text.lang(), "zh-TW", said)
        with mock.patch.object(config, "setting", side_effect=config.ConfigError("broken")):
            self.assertEqual(text.lang(), "zh-TW")
        self.assertEqual(text.lookup("z.all", "ko"), "中 {n}")

    def test_the_fake_language_wraps_every_zh_tw_sentence(self):
        with mock.patch.dict(os.environ, {text.FAKE_ON: "1"}):
            self.assertEqual(self.said("xx", "z.all", n=4), "⟦中 4⟧", "zh-TW's words, the fields kept")
            self.assertEqual(self.said("xx", "z.none"), "z.none", "a key with no words: not wrapped")
            self.assertEqual(text.lookup("steps.head", "xx"), "⟦%s⟧" % text.lookup("steps.head", "zh-TW"))
            with mock.patch.object(config, "setting", lambda key, default=None: "xx"):
                self.assertEqual(text.lang(), "xx")

    def test_the_fake_language_is_zh_tw_outside_the_tests(self):
        """#code-review of a81fde96: an installation that writes core.language xx sees no brackets."""
        with mock.patch.dict(os.environ, {text.FAKE_ON: ""}):
            self.assertEqual(text.lookup("z.all", "xx"), "中 {n}")
            with mock.patch.object(config, "setting", lambda key, default=None: "xx"):
                self.assertEqual(text.lang(), "zh-TW")

    def test_counts(self):
        with mock.patch.object(text, "lang", lambda: "en"):
            self.assertEqual((text.tn("z.list", 1), text.tn("z.list", 3)), ("one", "3 items"))
        with mock.patch.object(text, "lang", lambda: "zh-TW"):
            self.assertEqual((text.tn("z.list", 1), text.tn("z.list", 3)), ("1 個", "3 個"), ".other only: used for 1 too")
            self.assertEqual(text.tn("z.nothing", 2), "z.nothing")
        with mock.patch.object(text, "lang", lambda: "ja"):
            self.assertEqual(text.tn("z.list", 1), "one", "ja has none: en's, .one and .other both")
        with mock.patch.object(text, "lang", lambda: "xx"), mock.patch.dict(os.environ, {text.FAKE_ON: "1"}):
            self.assertEqual(text.tn("z.list", 2), "⟦2 個⟧")

    def test_lists(self):
        self.assertEqual(text.items(["a", "b", 3], "zh-TW"), "a、b、3")
        self.assertEqual(text.items(["a", "b"], "en"), "a, b")
        self.assertEqual(text.items(["a", "b"], "ja"), "a、b")
        self.assertEqual(text.items([], "en"), "")

    def test_a_table_that_cannot_be_read_is_none_said_once(self):
        root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        os.makedirs(os.path.join(root, "ja"))
        os.makedirs(os.path.join(root, "zh-TW"))
        with open(os.path.join(root, "ja", "q.json"), "w") as f:
            f.write("{broken")
        with open(os.path.join(root, "zh-TW", "q.json"), "w") as f:
            json.dump({"q.a": "甲"}, f)
        with mock.patch.object(text, "locale_dir", lambda: root), mock.patch.dict(text._tables, {}, clear=True), \
                mock.patch("sys.stderr") as err:
            self.assertEqual(text.lookup("q.a", "ja"), "甲")
            self.assertEqual(text.lookup("q.a", "ja"), "甲")
        self.assertEqual(sum("cannot be read" in str(c) for c in err.write.call_args_list), 1)

    def test_preload_reads_the_tables_a_language_needs(self):
        with mock.patch.dict(text._tables, {}, clear=True):
            text.preload("ja", ["dcbot"])
            self.assertEqual(sorted(k for k in text._tables), [("en", "dcbot"), ("ja", "dcbot"), ("zh-TW", "dcbot")])
            with mock.patch("builtins.open", side_effect=AssertionError("read again")):
                self.assertTrue(text.lookup("dcbot.not_sent.claude_code.dialog", "ja"))


PLUGIN = {"name": "notes", "title": "Notes", "description": "Keeps notes", "language": "en",
          "guide": [{"id": "token", "title": "Make a token", "check": None, "ask": "Made?", "do": ["open", "copy"]}],
          "secrets": [{"name": "api-key", "label": "API key"}], "activity": {"pages": [{"id": "board", "title": "Board"}]},
          "offer": {"cost": "nothing"}, "asks": [{"key": "notes.where", "question": "Where?"}],
          "needs": [{"name": "jq", "check": "jq --version", "hint": "install jq"}]}


class PluginJson(unittest.TestCase):
    """1c: plugin.json "language" and "i18n" (text v1)."""

    def test_fields_found_by_their_own_names(self):
        for field, said in (("title", "Notes"), ("guide.token.title", "Make a token"), ("guide.token.do", ["open", "copy"]),
                            ("secrets.api-key.label", "API key"), ("activity.pages.board.title", "Board"),
                            ("offer.cost", "nothing"), ("asks.notes.where.question", "Where?"), ("needs.jq.hint", "install jq")):
            self.assertEqual(plugin.word_at(PLUGIN, field), said, field)
        for field in ("guide.other.title", "guide.token.check", "name", "secrets.api-key", "x", "activity.pages.board.id"):
            self.assertIsNone(plugin.word_at(PLUGIN, field), field)

    def test_written_right(self):
        d = dict(PLUGIN, i18n={"zh-TW": {"title": "筆記", "guide.token.do": ["打開", "複製"], "asks.notes.where.question": "哪裡？"},
                               "ja": {"secrets.api-key.label": "API キー"}})
        plugin.check(dict(d))
        plugin.check(dict(PLUGIN, language="zh-TW"))

    def test_written_wrong(self):
        for bad, said in (({"language": ""}, "language"), ({"language": 3}, "language"), ({"i18n": []}, "i18n"),
                          ({"i18n": {"ko": []}}, "i18n"), ({"i18n": {"ja": {"guide.nope.title": "x"}}}, "guide.nope.title"),
                          ({"i18n": {"ja": {"title": ""}}}, "i18n.ja.title"), ({"i18n": {"ja": {"title": ["x"]}}}, "i18n.ja.title"),
                          ({"i18n": {"ja": {"guide.token.do": "x"}}}, "guide.token.do"), ({"i18n": {"ja": []}}, "i18n")):
            with self.assertRaises(plugin.PluginError, msg=bad) as e:
                plugin.check(dict(PLUGIN, **bad))
            self.assertIn(said, str(e.exception), bad)

    def test_words_for_an_installation(self):
        d = dict(PLUGIN, i18n={"zh-TW": {"title": "筆記", "guide.token.do": ["打開"]}, "ja": {"title": ""}})
        self.assertEqual(plugin.words(d, "title", "zh-TW"), "筆記")
        self.assertEqual(plugin.words(d, "guide.token.do", "zh-TW"), ["打開"])
        self.assertEqual(plugin.words(d, "guide.token.title", "zh-TW"), "Make a token", "not given: the field")
        self.assertEqual(plugin.words(d, "title", "en"), "Notes", "its own language")
        self.assertEqual(plugin.words(d, "title", "ja"), "Notes", "empty words: the field")
        old = dict(PLUGIN, i18n={"en": {"title": "Notes in English"}})
        old.pop("language")
        self.assertEqual(plugin.words(old, "title", "en"), "Notes in English", "no language: zh-TW, so en's are used")
        self.assertEqual(plugin.words(old, "title", "zh-TW"), "Notes")
        self.assertEqual(plugin.words(dict(PLUGIN, i18n={"zh-TW": 3}), "title", "zh-TW"), "Notes", "unchecked: nothing raises")
        with mock.patch.object(text, "lang", lambda: "zh-TW"):
            self.assertEqual(plugin.words(d, "title"), "筆記", "the installation's language when none is given")

    def test_the_places_that_show_them_use_the_installations_words(self):
        """#bot-dev 11-24 (ACT-58): the steps (#setup, doctor), the offer card and #update's news say a plugin's words
        in the installation's language, not plugin.json's own fields."""
        from altention import catalog, offers, plugin_steps
        zh = {"title": "筆記", "pitch": "記下來", "offer.cost": "免費", "guide.token.title": "做權杖",
              "guide.token.why": "要用", "guide.token.do": ["打開"], "guide.token.ask": "做好了？", "needs.jq.hint": "裝 jq"}
        d = dict(PLUGIN, pitch="Writes it down", i18n={"zh-TW": zh},
                 guide=[dict(PLUGIN["guide"][0], why="needed", gate=["sync"])], needs=[dict(PLUGIN["needs"][0], check="true")])
        home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home)
        with mock.patch.object(text, "lang", lambda: "zh-TW"), mock.patch.dict(os.environ, {"HOME": home}):
            p = plugin_steps.plan("notes", home, d)
            step = p["guide"][0]
            self.assertEqual((step["title"], step["why"], step["do"], step["ask"]), ("做權杖", "要用", ["打開"], "做好了？"))
            self.assertEqual(p["needs"][0]["hint"], "裝 jq")
            q = offers.question("notes", d)["question"]
            self.assertIn("筆記", q)
            self.assertIn("記下來", q)
            self.assertIn("免費", q)
            self.assertIn("筆記", catalog.news_text([("notes", {"plugin": d})]))
            self.assertIn("記下來", catalog.news_text([("notes", {"plugin": d})]))
        with mock.patch.object(text, "lang", lambda: "en"), mock.patch.dict(os.environ, {"HOME": home}):
            self.assertEqual(plugin_steps.plan("notes", home, d)["guide"][0]["title"], "Make a token", "its own language")

    def test_a_tools_size_and_what_it_is_for_in_the_installations_language(self):
        """#display-manager 12-01: the install plan (#setup, doctor), the offer card and #update's card said needs[]'s
        size and for as plugin.json has them, so an English installation saw display's Chinese there."""
        from altention import offers, plugin_steps, plugin_update
        tool = {"name": "jq", "check": "false", "hint": "install jq", "size": "about 1 MB", "optional": True,
                "for": ["reading JSON"], "install": {"linux": "true"}}
        d = dict(PLUGIN, needs=[tool], offer={}, i18n={"zh-TW": {"needs.jq.size": "約 1 MB", "needs.jq.for": ["讀 JSON"]}})
        plugin.check(dict(d))
        home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home)
        with mock.patch.object(text, "lang", lambda: "zh-TW"), mock.patch.dict(os.environ, {"HOME": home}):
            need = plugin_steps.plan("notes", home, d)["needs"][0]
            self.assertEqual((need["size"], need["for"]), ("約 1 MB", ["讀 JSON"]))
            self.assertIn("約 1 MB", offers._cost(d))
            self.assertIn("約 1 MB", "\n".join(plugin_update.asks_more(dict(PLUGIN, needs=[]), d)))
        with mock.patch.object(text, "lang", lambda: "en"), mock.patch.dict(os.environ, {"HOME": home}):
            need = plugin_steps.plan("notes", home, d)["needs"][0]
            self.assertEqual((need["size"], need["for"]), ("about 1 MB", ["reading JSON"]), "its own language")
        with self.assertRaises(plugin.PluginError):
            plugin.check(dict(d, i18n={"ja": {"needs.jq.for": "a string, not a list"}}))

    def test_unsaid_language_is_a_reminder(self):
        self.assertEqual(plugin.language_notes(PLUGIN), [])
        self.assertIn("language", plugin.language_notes({"name": "x"})[0])

    def test_a_language_a_later_engine_adds_is_a_reminder_not_a_refusal(self):
        """#code-review of b3c2a066: a plugin with words in ko must not be refused by an engine that knows no ko."""
        d = dict(PLUGIN, i18n={"ko": {"title": "노트", "guide.nope.title": "x"}, "zh-TW": {"title": "筆記"}})
        plugin.check(dict(d))
        notes = plugin.language_notes(d)
        self.assertEqual(len(notes), 1)
        self.assertIn("ko", notes[0])
        self.assertEqual(plugin.words(d, "title", "zh-TW"), "筆記")
        d = dict(PLUGIN, language="ko", i18n={"zh-TW": {"title": "筆記"}})
        plugin.check(dict(d))
        self.assertIn("ko", plugin.language_notes(d)[0])
        self.assertEqual(plugin.words(d, "title", "en"), "Notes", "taken as zh-TW here: en has no words, the field")
        self.assertEqual(plugin.words(d, "title", "zh-TW"), "Notes", "taken as zh-TW: its own fields")

    def test_an_update_card_names_a_new_step_in_the_installations_language(self):
        from altention import plugin_update
        new = dict(PLUGIN, i18n={"zh-TW": {"guide.token.title": "建立 token", "secrets.api-key.label": "API 金鑰"}})
        with mock.patch.object(text, "lang", lambda: "zh-TW"):
            said = "\n".join(plugin_update.asks_more({"name": "notes"}, new))
        self.assertIn("建立 token", said)
        self.assertIn("API 金鑰", said)


class PluginWords(unittest.TestCase):
    """1c: text.for_plugin(name): <plugin>/locale/<language>.json; the installation's language, en, the plugin's own."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.folder, True)
        self.put("plugin.json", {"name": "notes", "language": "ja"})
        self.put("locale/ja.json", {"n.all": "ja {x}", "n.ja": "ja だけ", "n.c.other": "{n} 件"})
        self.put("locale/en.json", {"n.all": "en {x}", "n.en": "en only", "n.c.one": "one", "n.c.other": "{n} items"})
        self.put("locale/zh-TW.json", {"n.all": "中 {x}"})

    def put(self, rel, d):
        path = os.path.join(self.folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(d if isinstance(d, str) else json.dumps(d, ensure_ascii=False))

    def said(self, language, key, **f):
        with mock.patch.object(text, "lang", lambda: language):
            return text.for_plugin("notes", self.folder).t(key, **f)

    def test_each_layer(self):
        self.assertEqual(self.said("zh-TW", "n.all", x=1), "中 1")
        self.assertEqual(self.said("zh-TW", "n.en"), "en only", "else en")
        self.assertEqual(self.said("zh-TW", "n.ja"), "ja だけ", "else the plugin's own language")
        self.assertEqual(self.said("zh-TW", "n.none"), "n.none", "else the key")
        self.assertEqual(text.for_plugin("notes", self.folder).lookup("n.all", "ko"), "中 {x}", "not a language: zh-TW")

    def test_counts_and_lists(self):
        with mock.patch.object(text, "lang", lambda: "en"):
            w = text.for_plugin("notes", self.folder)
            self.assertEqual((w.tn("n.c", 1), w.tn("n.c", 2)), ("one", "2 items"))
            self.assertEqual(w.items(["a", "b"]), "a, b")
        with mock.patch.object(text, "lang", lambda: "ja"):
            self.assertEqual(text.for_plugin("notes", self.folder).tn("n.c", 1), "1 件", ".one only from the same language")

    def test_the_fake_language(self):
        with mock.patch.dict(os.environ, {text.FAKE_ON: "1"}):
            self.assertEqual(self.said("xx", "n.all", x=3), "⟦中 3⟧")

    def test_found_by_name_and_nothing_raises(self):
        with mock.patch.object(plugin, "candidates", lambda: [os.path.join(self.folder, "plugin.json")]):
            self.assertEqual(text.for_plugin("notes").folder, self.folder)
            self.assertIsNone(text.for_plugin("other").folder)
            with mock.patch.object(text, "lang", lambda: "en"):
                self.assertEqual(text.for_plugin("other").t("n.all", x=1), "n.all", "not found: the key")
        with mock.patch.object(plugin, "candidates", side_effect=OSError("gone")), mock.patch("sys.stderr"):
            self.assertEqual(text.for_plugin("notes").t("k"), "k")
        self.put("locale/en.json", "{broken")
        with mock.patch("sys.stderr") as err:
            self.assertEqual(self.said("en", "n.all", x=1), "ja 1", "a table that cannot be read: the next one")
        self.assertIn("cannot be read", "".join(str(c) for c in err.write.call_args_list))

    def test_the_usage_plugin_uses_it(self):
        sys.path.insert(0, os.path.join(ENGINE, "usage"))
        try:
            import spend
        finally:
            sys.path.remove(os.path.join(ENGINE, "usage"))
        spend.WORDS[:] = []
        with mock.patch.object(text, "lang", lambda: "zh-TW"):
            self.assertEqual(spend.text("spend.minutes", n=5), "5 分鐘")


class Command(unittest.TestCase):
    def test_altention_language(self):
        home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home, True)
        run = lambda *a: subprocess.run([sys.executable, os.path.join(ENGINE, "bin", "altention"), "language"] + list(a),  # noqa: E731
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                                        env=dict(os.environ, HOME=home), timeout=60)
        r = run()
        self.assertEqual((r.returncode, r.stdout), (0, "zh-TW\n"))
        inst = os.path.join(home, "altention", "instance")
        os.makedirs(inst)
        with open(os.path.join(inst, "plugins.json"), "w") as f:
            json.dump({"core": {"language": "ja"}}, f)
        self.assertEqual(run().stdout, "ja\n")
        self.assertEqual(run("x").returncode, 2)


if __name__ == "__main__":
    unittest.main()
