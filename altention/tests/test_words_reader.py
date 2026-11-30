"""The words reader's copies (manager 11-23): files that must not depend on the engine loading (update.py,
engine_id.py, the cron launchers, …) read the locale tables through a copy of text.py's lookup() and fill(), kept
between two marks. Every copy anywhere in the engine is the same word for word as engine_id.py's, and that copy reads
every table as text.py does (falling back, broken tables, the test language, filling) — so a change to one is a
change to all of them, and none of them drifts away from text.py."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from altention import text

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
START = "# --- words reader v1: the same in every copy, word for word (altention/tests/test_words_reader.py) ---\n"
END = "# --- end words reader ---\n"
STANDARD = "altention/engine_id.py"
KNOWN = {"altention/update.py", "altention/engine_id.py", "altention/cron_update.py", "altention/cron_sync.py", "dcbot/bot/wordscore.py",
         "altention/cron_schedule.py"}
TELL = "the words of other languages are used"  # the reader's own stderr line: a copy left without its marks has it


SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}


def names():
    """The engine's files: those git tracks, or every file under it when it is not a git checkout (an engine
    unpacked from an archive; #code-review on 5a814f4d)."""
    r = subprocess.run(["git", "-C", ENGINE, "ls-files", "-z"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout:
        return r.stdout.split("\0")
    out = []
    for root, dirs, files in os.walk(ENGINE):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        out += [os.path.relpath(os.path.join(root, f), ENGINE) for f in files]
    return out


def tracked():
    """Every file of the engine (names()), as (path, text) for those that read as UTF-8 text."""
    for name in names():
        path = os.path.join(ENGINE, name)
        if not name or not os.path.isfile(path) or os.path.islink(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                yield name, f.read()
        except (UnicodeDecodeError, OSError):
            continue


def block(src):
    return src[src.index(START):src.index(END) + len(END)]


def copies():
    return {name: src for name, src in tracked() if START in src and name != "altention/tests/test_words_reader.py"}


def load(name):
    """A copy's file loaded as a module of its own (each runs nothing at import: a __main__ guard)."""
    path = os.path.join(ENGINE, name)
    loader = importlib.machinery.SourceFileLoader("words_reader_" + name.replace("/", "_").replace(".", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Copies(unittest.TestCase):
    def test_every_copy_is_the_standard_word_for_word(self):
        found = copies()
        self.assertGreaterEqual(set(found), KNOWN, "the copies known to have the reader still have its marks")
        standard = block(found[STANDARD])
        for name, src in sorted(found.items()):
            self.assertEqual((src.count(START), src.count(END)), (1, 1), name)
            self.assertLess(src.index(START), src.index(END), name)
            self.assertEqual(block(src), standard, "%s's words reader is not %s's: change them all together" % (
                name, STANDARD))

    def test_no_copy_without_its_marks(self):
        found = copies()
        for name, src in tracked():
            if TELL in src and not name.startswith(("altention/tests/", "dcbot/tests/", "ops/tests/")) \
                    and name != "altention/text.py" and not name.endswith(".json"):
                self.assertIn(name, found, "%s reads the tables by a copy outside the marks" % name)

    def test_each_copy_names_itself_and_reads_the_engines_tables(self):
        for name in sorted(copies()):
            if not name.endswith(".py"):
                continue
            mod = load(name)
            self.assertTrue(mod._NAME and isinstance(mod._NAME, str), name)
            self.assertEqual(os.path.realpath(mod._locale_dir()), os.path.realpath(text.locale_dir()), name)


class ReadsAsText(unittest.TestCase):
    """The standard copy, run on its own (only json, os and sys, as in the scripts), against text.py."""

    def setUp(self):
        self.root = None
        self.space = {"json": json, "os": os, "sys": sys, "_NAME": "x", "_locale_dir": lambda: self.root or text.locale_dir()}
        exec(compile(block(copies()[STANDARD]), STANDARD, "exec"), self.space)
        patcher = mock.patch.dict(text._tables, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_same_constants_as_text_py(self):
        s = self.space
        self.assertEqual((s["_LANGUAGES"], s["_FALLBACK"], s["_DEFAULT"], s["_FAKE"], s["_FAKE_ON"]),
                         (text.LANGUAGES, text.FALLBACK, text.DEFAULT, text.FAKE, text.FAKE_ON))

    def test_every_real_table_reads_the_same(self):
        areas = sorted({n[:-5] for lang in text.LANGUAGES for n in os.listdir(os.path.join(text.locale_dir(), lang))
                        if n.endswith(".json")})
        self.assertGreater(len(areas), 40)
        lookup, seen = self.space["_lookup"], 0
        for area in areas:
            keys = set()
            for lang in text.LANGUAGES:
                keys |= set(text.table(lang, area))
            for key in sorted(keys) + [area + ".no_such_key"]:
                for lang in text.LANGUAGES + ("fr", ""):
                    self.assertEqual(lookup(key, lang), text.lookup(key, lang), (key, lang))
                    seen += 1
        self.assertGreater(seen, 10000)

    def test_falling_back_broken_tables_and_the_test_language_the_same(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        for lang, body in (("zh-TW", {"a.x": "甲 {n}", "a.y": "乙", "a.e": ""}), ("en", {"a.x": "A {n}", "a.e": "E"}),
                           ("ja", "{not json"), ("fr", json.dumps([1]))):
            os.makedirs(os.path.join(self.root, lang))
            with open(os.path.join(self.root, lang, "a.json"), "w", encoding="utf-8") as f:
                f.write(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False))
        lookup = self.space["_lookup"]
        err = io.StringIO()
        with mock.patch.object(text, "locale_dir", return_value=self.root), mock.patch("sys.stderr", err):
            seen = set()
            for key in ("a.x", "a.y", "a.e", "a.none", "b.x"):
                for lang in ("zh-TW", "en", "ja", "fr", ""):
                    mine = lookup(key, lang)
                    self.assertEqual(mine, text.lookup(key, lang), (key, lang))
                    seen.add(mine)
            self.assertEqual(seen, {"甲 {n}", "A {n}", "乙", "E", None}, "every way of falling back was tried")
            for on in ("1", "0"):
                with mock.patch.dict(os.environ, {"ALTENTION_FAKE_LANGUAGE": on}):
                    for key in ("a.x", "a.y", "a.none"):
                        self.assertEqual(lookup(key, "xx"), text.lookup(key, "xx"), (key, on))
            with mock.patch.dict(os.environ, {"ALTENTION_FAKE_LANGUAGE": "1"}):
                self.assertEqual(lookup("a.y", "xx"), "⟦乙⟧")
        self.assertIn("x: ", err.getvalue(), "a broken table is said with the copy's own name")
        self.assertIn(TELL, err.getvalue())

    def test_filling_the_same(self):
        fill = self.space["_fill"]
        for words, fields in (("x {n}", {}), ("x {n}", {"n": 3}), ("x {n}", {"m": 3}), ("x {", {"n": 1}),
                              ("x {0}", {"n": 1}), ("x {n:d}", {"n": "s"}), ("{a}{b}", {"a": 1, "b": "2"})):
            self.assertEqual(fill(words, fields), text.fill(words, fields), (words, fields))


if __name__ == "__main__":
    unittest.main()
