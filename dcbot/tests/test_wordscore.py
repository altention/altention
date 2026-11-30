"""i18n stage 3c' D (#code-review on d6125b7a): bot/wordscore.py finds the installation's language the way
altention/config.py and altention/text.py do (each way of finding the instance, compared with text.lang(), so a
change over there catches this copy), and every module whose words it says really says them in English or Japanese:
dcremote (run as a program, as on another machine), events, tmuxio, filecore, tmuxref, attachcore and dchook."""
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
import sys
import tempfile
import unittest
from unittest import mock

from altention import text as alt_text
from bot import attachcore, events, filecore, tmuxio, tmuxref, wordscore
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CJK = re.compile(r"[぀-ヿ㐀-鿿！-｠]")


class World(unittest.TestCase):
    """A scratch home and root; the environment holds only what each test sets (ALT_INSTANCE, ALT_ROOT unset)."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wordscore-")
        self.addCleanup(shutil.rmtree, self.home, True)
        env = {k: v for k, v in os.environ.items() if k not in ("ALT_INSTANCE", "ALT_ROOT")}
        env["HOME"] = self.home
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def instance(self, where, language=None, raw=None):
        os.makedirs(where, exist_ok=True)
        with open(os.path.join(where, "plugins.json"), "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps({"format": 1, "core": {"language": language}}))
        return where

    def pointer(self, says):
        os.makedirs(os.path.join(self.home, ".config", "altention"), exist_ok=True)
        with open(os.path.join(self.home, ".config", "altention", "instance"), "w") as f:
            f.write(says + "\n")

    def said_language(self):
        """The language wordscore says its words in (an unknown one is the default, as _lookup() takes it)."""
        got = wordscore._language()
        return got if got in wordscore._LANGUAGES else wordscore._DEFAULT


class FindsTheLanguageAsTextDoes(World):
    def same(self, expected):
        self.assertEqual(alt_text.lang(), expected, "altention.text itself")
        self.assertEqual(self.said_language(), expected, "wordscore's copy")

    def test_alt_instance(self):
        os.environ["ALT_INSTANCE"] = self.instance(os.path.join(self.home, "elsewhere"), "en")
        self.instance(os.path.join(self.home, "altention", "instance"), "ja")  # (the root's: not the one named)
        self.same("en")

    def test_the_pointer_file(self):
        self.pointer(self.instance(os.path.join(self.home, "named"), "ja"))
        self.instance(os.path.join(self.home, "altention", "instance"), "en")
        self.same("ja")

    def test_a_pointer_of_a_machine_that_left_its_instance(self):
        self.pointer("-")
        self.instance(os.path.join(self.home, "altention", "instance"), "en")  # (there, but left: not read)
        self.same("zh-TW")

    def test_the_roots_instance_by_alt_root(self):
        os.environ["ALT_ROOT"] = os.path.join(self.home, "root")
        self.instance(os.path.join(self.home, "root", "instance"), "ja")
        self.instance(os.path.join(self.home, "altention", "instance"), "en")
        self.same("ja")

    def test_the_default_root(self):
        self.instance(os.path.join(self.home, "altention", "instance"), "en")
        self.same("en")

    def test_a_broken_plugins_json(self):
        os.environ["ALT_INSTANCE"] = self.instance(os.path.join(self.home, "broken"), raw='{"core": {"language": "en"')
        self.same("zh-TW")

    def test_a_language_not_known(self):
        os.environ["ALT_INSTANCE"] = self.instance(os.path.join(self.home, "fr"), "fr")
        self.same("zh-TW")

    def test_no_instance(self):
        self.same("zh-TW")

    def test_an_instance_named_that_is_not_there(self):
        os.environ["ALT_INSTANCE"] = os.path.join(self.home, "gone")
        self.same("zh-TW")


class SaysItInTheLanguage(World):
    """One sentence of each module, the instance in English (and Japanese): the words change, by the instance alone."""

    def language(self, language):
        os.environ["ALT_INSTANCE"] = self.instance(os.path.join(self.home, "instance-" + language), language)

    def test_dcremote_run_as_a_program(self):
        for language, words in (("en", "tmux-read needs an identifier"), ("zh-TW", None)):
            self.language(language)
            r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "dcremote"), "tmux-read"], capture_output=True,
                               text=True, timeout=60, env=dict(os.environ))
            self.assertEqual(r.returncode, 2, r.stderr)
            said = json.loads(r.stdout)["error"]
            if words:
                self.assertEqual(said, words)
            else:
                self.assertRegex(said, CJK, "zh-TW: the words it always said")

    def test_events_failures(self):
        self.language("en")
        self.assertEqual(events.FAILURES["rate_limit"], "Usage limit reached")
        self.assertEqual(events.FAILURES.get("rate_limit"), "Usage limit reached")
        self.assertEqual(events.FAILURES.get("no_such_code", "x"), "x")
        self.language("ja")
        self.assertNotEqual(events.FAILURES["rate_limit"], "Usage limit reached")
        self.assertRegex(events.FAILURES["rate_limit"], CJK)

    def test_tmuxio_labels_the_four_sentences(self):
        self.language("en")
        self.assertEqual(tmuxio.label({"id": "%3"}), "the bot's tmux (pane %3)")
        self.assertEqual(tmuxio.label({"host": "lap", "id": "%3"}), "the bot's tmux on lap (pane %3)")
        self.assertEqual(tmuxio.label({"socket": "work", "id": "%3"}), "tmux -L work (pane %3)")
        self.assertEqual(tmuxio.label({"socket": "/s/work", "host": "lap", "id": "?"}), "tmux -S /s/work on lap (pane not found yet)")

    def test_filecore(self):
        self.language("en")
        self.assertEqual(filecore.op({"op": "bogus"})["error"], "Unknown operation: bogus")

    def test_tmuxref_bad_id(self):
        self.language("en")
        with self.assertRaises(tmuxref.BadId) as e:
            tmuxref.parse("http://lap")
        self.assertEqual(str(e.exception), "Not an identifier starting with tmux://: http://lap")

    def test_attachcore_repr_field(self):
        self.language("en")
        with self.assertRaises(ValueError) as e:
            attachcore.folder(self.home, "abc")
        self.assertEqual(str(e.exception), "Not a Discord id: 'abc'")

    def test_dchook_clipped(self):
        self.language("en")
        loader = importlib.machinery.SourceFileLoader("dchook_wordscore", os.path.join(ROOT, "tools", "dchook"))
        hook = importlib.util.module_from_spec(importlib.util.spec_from_loader("dchook_wordscore", loader))
        loader.exec_module(hook)
        with mock.patch.object(hook, "MAX_TEXT", 5):
            said = hook.clip("abcdefgh")
        self.assertEqual(said, "abcde\n… (cut short: the original has 8 characters, only the first 5 were passed on; "
                               "the whole text is in the conversation record)")


if __name__ == "__main__":
    unittest.main()
