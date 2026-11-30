"""i18n 3e': the cron launchers (altention/cron_update.py, cron_sync.py) say their words from locale/<language>/cron.json
through a copy of update.py's reader (they import nothing of the engine): the copies read the same tables as
text.py, follow the installation's language, never stop a round, and read a round's tables before it moves anything."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import ast
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock


ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NAMES = ("cron_update.py", "cron_sync.py")
COPIED = ("_language", "_locale_dir", "_table", "_lookup", "_fill", "_t", "_read_words")


def load(name):
    spec = importlib.util.spec_from_file_location("words_" + name[:-3], os.path.join(ENGINE, "altention", name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def functions(name):
    """The source of each top-level function of altention/<name>, its own name put out of its stderr line."""
    with open(os.path.join(ENGINE, "altention", name), encoding="utf-8") as f:
        src = f.read()
    return {n.name: ast.get_source_segment(src, n).replace(name[:-3] + ":", "NAME:")
            for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}


class TextCopy(unittest.TestCase):
    """The words reader between the marks is checked against every other copy and text.py in test_words_reader; the
    two launchers also share what is outside the marks (how they find the language, read a round's tables)."""

    def test_the_two_launchers_hold_the_same_copy(self):
        a, b = (functions(n) for n in NAMES)
        for name in COPIED:
            self.assertEqual(a[name], b[name], name)


class Language(unittest.TestCase):
    """The installation's core.language, found as config.py finds the instance; zh-TW when it cannot be read."""

    def setUp(self):
        self.inst = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.inst)
        patcher = mock.patch.dict(os.environ, {"ALT_INSTANCE": self.inst})
        patcher.start()
        self.addCleanup(patcher.stop)

    def said(self, plugins):
        if plugins is not None:
            with open(os.path.join(self.inst, "plugins.json"), "w", encoding="utf-8") as f:
                f.write(plugins if isinstance(plugins, str) else json.dumps(plugins))
        return [load(n)._t("cron.ff.locked") for n in NAMES]

    def test_the_words_follow_the_language(self):
        self.assertEqual(self.said({"core": {"language": "en"}}), ["not done (the lock is held)"] * 2)
        self.assertEqual(self.said({"core": {"language": "ja"}}), ["しませんでした（ロックが取られています）"] * 2)
        self.assertEqual(self.said({"core": {"language": "zh-TW"}}), ["沒做（鎖被拿著）"] * 2)

    def test_no_language_or_a_broken_file_is_zh_tw_and_never_stops_the_round(self):
        for plugins in (None, "{broken", {"core": []}, {"core": {"language": 3}}, {"core": {"language": " "}}):
            self.assertEqual(self.said(plugins), ["沒做（鎖被拿著）"] * 2, plugins)

    def test_an_english_launcher_says_it_is_not_ours_in_english(self):
        with open(os.path.join(self.inst, "plugins.json"), "w") as f:
            json.dump({"core": {"language": "en"}}, f)
        for name in NAMES:
            mod = load(name)
            out = io.StringIO()
            with mock.patch.object(mod, "elsewhere", return_value="x"), redirect_stdout(out):
                self.assertEqual(mod.main([]), 0)
            self.assertIn("ALT-CRON not-ours not this machine's engine: x; nothing done", out.getvalue())


class WordsOfTheRound(unittest.TestCase):
    """The fallback's fast-forward puts the next version's locale files under the running code: the round's tables
    are read before it moves anything, so a key gone or renamed in the next version is still said in words."""

    def test_read_before_the_round_then_kept(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        for name in NAMES:
            for lang in ("zh-TW", "en", "ja"):
                os.makedirs(os.path.join(root, lang), exist_ok=True)
                with open(os.path.join(root, lang, "cron.json"), "w", encoding="utf-8") as f:
                    json.dump({"cron.ff.done": "%s ff" % lang}, f)
            mod = load(name)
            calls = []

            def round_moves(mod=mod, calls=calls):
                for lang in ("zh-TW", "en", "ja"):  # the fast-forward: the next version's tables, the key gone
                    with open(os.path.join(root, lang, "cron.json"), "w", encoding="utf-8") as f:
                        json.dump({}, f)
                calls.append(mod._t("cron.ff.done"))
                return 0

            with mock.patch.object(mod, "_locale_dir", return_value=root), \
                    mock.patch.object(mod, "_language", return_value="en"), \
                    mock.patch.object(mod, "elsewhere", return_value=""), mock.patch.object(mod, "trim_log"), \
                    mock.patch.object(mod, "round_or_fallback", round_moves):
                mod._tables[("en", "cron")] = {"cron.ff.done": "an earlier round's"}
                self.assertEqual(mod.main([]), 0)
            self.assertEqual(calls, ["en ff"], name)


class WordsNeverStopTheRound(unittest.TestCase):
    """The launchers are the fallback: words that cannot be read beforehand never keep the round (or its plain
    fast-forward) from running (manager 11-23, #code-review on 6500b2e0)."""

    def test_a_reader_that_throws_still_runs_the_round(self):
        for name in NAMES:
            mod = load(name)
            ran = []

            def broken():
                raise RuntimeError("words")

            with mock.patch.object(mod, "_read_words", broken), mock.patch.object(mod, "elsewhere", return_value=""), \
                    mock.patch.object(mod, "trim_log"), \
                    mock.patch.object(mod, "round_or_fallback", lambda ran=ran: ran.append(1) or 0), \
                    mock.patch.object(mod, "plain_ff", lambda: self.fail("the round ran: no fallback")):
                self.assertEqual(mod.main([]), 0, name)
            self.assertEqual(ran, [1], name)


if __name__ == "__main__":
    unittest.main()
