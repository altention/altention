"""C-245: the copies of the installation's language lookup. Files that must not depend on the engine loading (the cron
launchers, engine_id.py, update.py, the supervisor, dcbot/bot/wordscore.py) find the instance and read core.language
with json alone: a copy of what altention/text.py's lang() does through config.py. A copy that drifts says another
language than the rest of the engine (i18n 3c' D d6125b7a: wordscore.py's copy had no test reaching en or ja). Each
copy is held here to text.lang() in the same instance, for every way an installation can say (or not say) its
language.

The copies are listed in tools/i18n (LANGUAGE_COPIES, WORDS_COPIES), whose `check` fails a file that finds the
language or reads the tables itself without being listed: a new copy is tested here with no change to this file. The
copies of the words (text.t()) are held to text.py key by key in English and Japanese, so one that says zh-TW whatever
the installation chose fails (as d6125b7a's would have). And every key of zh-TW's tables has its words in en and ja
(manager 12-03: one test for all the tables, not one for each)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from altention import text

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOCALE = os.path.join(ENGINE, "altention", "locale")


def load(rel):
    loader = importlib.machinery.SourceFileLoader("c245_" + re.sub(r"\W", "_", rel), os.path.join(ENGINE, rel))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


I18N = load("tools/i18n")


def engine_text():
    r = subprocess.run(["git", "-C", ENGINE, "ls-files", "-z"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout:
        names = r.stdout.split("\0")
    else:  # (an engine unpacked from an archive)
        names = [os.path.relpath(os.path.join(root, f), ENGINE) for root, _, files in os.walk(ENGINE) for f in files
                 if ".git" not in root]
    for name in names:
        path = os.path.join(ENGINE, name)
        if "/tests/" in "/" + name or not os.path.isfile(path) or os.path.islink(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                yield name, f.read()
        except (OSError, UnicodeDecodeError):
            continue


def keys_said(rel, name):
    """The keys of the areas copy `rel`'s `name` is asked for: by its own file (name("area.…") or t("area.…"), and for the bot's
    wordscore.t, by every file that says wordscore.t("area.…") or words().t("area.…") (dchook)."""
    calls = [r"(?<!\w)(?:%s|t)\(\s*[\"']([a-z_]+)\." % re.escape(name)]  # (t: its stand-in for altention.text)
    if rel == "dcbot/bot/wordscore.py":
        calls += [r"wordscore\.t\(\s*[\"']([a-z_]+)\.", r"words\(\)\.t\(\s*[\"']([a-z_]+)\."]
    areas = set()
    for path, source in engine_text():
        for pattern in calls if path == rel else calls[1:]:
            areas.update(re.findall(pattern, source))
    keys = []
    for area in sorted(areas):
        with open(os.path.join(LOCALE, text.DEFAULT, area + ".json"), encoding="utf-8") as f:
            keys += [k for k, v in json.load(f).items() if isinstance(v, str) and v]
    return keys


class Copies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found = [(rel, name, default, getattr(load(rel), name)) for rel, name, default in I18N.LANGUAGE_COPIES]

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="c245")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.n = 0
        self.pointer = os.path.expanduser("~/.config/altention/instance")

    def instance(self, core=None, raw=None):
        """A new instance folder (a new path each time: config.py remembers a broken file by its path)."""
        self.n += 1
        inst = os.path.join(self.base, "inst%d" % self.n)
        os.mkdir(inst)
        with open(os.path.join(inst, "plugins.json"), "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps({"core": core} if core is not None else {}))
        return inst

    def same(self, env, why, drop=()):
        with mock.patch.dict(os.environ, env):
            for k in drop:
                os.environ.pop(k, None)
            engine, chosen = text.lang(), text.chosen()
            for rel, name, default, fn in self.found:
                got = fn()
                got = got if got in text.LANGUAGES else default  # (an unknown code is not a language they speak)
                want = engine if chosen is not None else default
                self.assertEqual(got, want, "%s %s() says %r where the engine says %r: %s" % (rel, name, got, engine, why))

    def test_tools_i18n_knows_every_copy(self):
        self.assertEqual(I18N.copies_unlisted(ENGINE), [])
        for rel, name in I18N.WORDS_COPIES:
            self.assertTrue(keys_said(rel, name), "no key found that %s %s() says" % (rel, name))

    def test_update_knows_whether_a_language_was_chosen(self):
        """update.chosen(): the notices say how to choose one while none is; a broken settings file adds nothing
        (True), where text.chosen() says None."""
        update = load("altention/update.py")
        for core, want in (({"language": "ja"}, True), ({"language": "zh-TW"}, True), ({}, False),
                           ({"language": "fr"}, False)):
            with mock.patch.dict(os.environ, {"ALT_INSTANCE": self.instance(core)}):
                self.assertEqual(update.chosen(), want, core)
                self.assertEqual(text.chosen() is not None, want, core)

    def test_each_language_an_installation_can_choose(self):
        for code in text.LANGUAGES:
            self.same({"ALT_INSTANCE": self.instance({"language": code})}, "core.language %s" % code)

    def test_no_language_said(self):
        self.same({"ALT_INSTANCE": self.instance({})}, "core without language")
        self.same({"ALT_INSTANCE": self.instance(None)}, "no core")

    def test_a_language_the_engine_does_not_know(self):
        self.same({"ALT_INSTANCE": self.instance({"language": "fr"})}, "an unknown code")

    def test_a_broken_settings_file(self):
        self.same({"ALT_INSTANCE": self.instance(raw="{not json")}, "plugins.json broken")

    def test_no_instance(self):
        self.same({"ALT_INSTANCE": os.path.join(self.base, "nowhere")}, "the instance folder missing")
        self.same({"ALT_INSTANCE": "-"}, "this machine left its instance")

    def test_found_through_the_pointer_file(self):
        os.makedirs(os.path.dirname(self.pointer), exist_ok=True)
        with open(self.pointer, "w") as f:
            f.write(self.instance({"language": "ja"}) + "\n")
        self.addCleanup(os.remove, self.pointer)
        self.same({}, "found through the pointer file", drop=("ALT_INSTANCE",))

    def test_found_under_alt_root(self):
        root = os.path.join(self.base, "root")
        os.makedirs(os.path.join(root, "instance"))
        with open(os.path.join(root, "instance", "plugins.json"), "w") as f:
            json.dump({"core": {"language": "en"}}, f)
        self.same({"ALT_ROOT": root}, "found under ALT_ROOT", drop=("ALT_INSTANCE",))


class Words(unittest.TestCase):
    """Each copy of text.t() says every key it is asked for as text.py says it, in English and in Japanese."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="c245w")
        self.addCleanup(shutil.rmtree, self.base, True)

    def instance(self, language):
        inst = os.path.join(self.base, language)
        os.makedirs(inst, exist_ok=True)
        with open(os.path.join(inst, "plugins.json"), "w", encoding="utf-8") as f:
            json.dump({"core": {"language": language}}, f)
        return inst

    @staticmethod
    def without_text(real):
        def import_module(name, *a):
            if name == "altention.text":
                raise ImportError(name)
            return real(name, *a)
        return import_module

    def test_each_copy_says_each_key_in_english_and_japanese(self):
        for rel, name in I18N.WORDS_COPIES:
            mod = load(rel)
            said = getattr(mod, name)
            keys = keys_said(rel, name)
            if rel == "dcbot/supervisor.py":  # (its own reading is the one when altention/text.py cannot load)
                mod.importlib = mock.Mock(import_module=self.without_text(mod.importlib.import_module))
            for language in ("en", "ja"):
                with mock.patch.dict(os.environ, {"ALT_INSTANCE": self.instance(language)}):
                    other = 0
                    for key in keys:
                        want = text.lookup(key, language) or key
                        self.assertEqual(said(key), want, "%s %s(%r) in %s" % (rel, name, key, language))
                        other += want != text.lookup(key, text.DEFAULT)
                    self.assertTrue(other, "%s: none of its %d keys differs from zh-TW in %s" % (rel, len(keys), language))


class EveryKey(unittest.TestCase):
    """Every key of zh-TW's tables has its words in en and ja (the one test for all the tables, manager 12-03)."""

    def test_en_and_ja_have_words_for_every_key(self):
        for language in ("en", "ja"):
            gone = I18N.missing(ENGINE, language)
            self.assertEqual(gone, [], "%d keys have no words in %s (tools/i18n missing %s)" % (len(gone), language,
                                                                                               language))


if __name__ == "__main__":
    unittest.main()
