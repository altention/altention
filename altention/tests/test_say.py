"""altention/say.py: a sentence of the tables for a shell script, in the installation's language (i18n stage 3, the
install scripts); and install.sh's two lines from before a Python is known, in the locale's language."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAY = os.path.join(ENGINE, "altention", "say.py")


class Say(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def say(self, language, *args):
        inst = os.path.join(self.tmp.name, "inst-" + language)
        os.makedirs(inst, exist_ok=True)
        with open(os.path.join(inst, "plugins.json"), "w") as f:
            json.dump({"format": 1, "core": {"language": language}}, f)
        env = dict(os.environ, ALT_INSTANCE=inst)
        p = subprocess.run([sys.executable, SAY] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, env=env, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def test_the_engine_s_words_filled_in(self):
        self.assertEqual(self.say("en", "steps.unknown_arg", "arg=--x"),
                         (0, "✗ --x is not known (this script takes no arguments); nothing was done\n", ""))
        self.assertEqual(self.say("zh-TW", "steps.unknown_arg", "arg=--x")[1], "✗ 不認得 --x（這支不收參數），什麼都沒做\n")
        self.assertEqual(self.say("ja", "steps.not_this_engine", "why=a=b")[1], "✗ a=b。何もしていません\n", "split at the first =")

    def test_a_plugin_s_own_words(self):
        folder = os.path.join(ENGINE, "usage")
        self.assertEqual(self.say("en", "--plugin", folder, "usage.node_arch", "arch=sparc")[1], "Unsupported architecture sparc\n")
        self.assertEqual(self.say("ja", "--plugin", folder, "usage.node_arch", "arch=sparc")[1],
                         "サポートしていないアーキテクチャ sparc\n")

    def test_a_key_no_table_has_and_no_key(self):
        self.assertEqual(self.say("en", "nothing.here")[:2], (0, "nothing.here\n"))
        rc, out, err = self.say("en")
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("say.py KEY", err)


class InstallShBeforePython(unittest.TestCase):
    """No python3 on PATH: install.sh says so in the locale's language (no table can be read yet)."""

    def run_without_python(self, lang):
        empty = tempfile.mkdtemp()  # (dirname alone, as every system has it: no python3)
        self.addCleanup(shutil.rmtree, empty)
        os.symlink(shutil.which("dirname"), os.path.join(empty, "dirname"))
        p = subprocess.run(["/bin/bash", os.path.join(ENGINE, "install.sh")], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, universal_newlines=True, timeout=60,
                           env={"PATH": empty, "LANG": lang, "HOME": empty})
        return p.returncode, p.stdout

    def test_each_language(self):
        rc, out = self.run_without_python("C")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "fail core.python Python 3.8 or later was not found (python3: none): install Python 3.8 "
                              "or later, then run it again\n")
        self.assertTrue(self.run_without_python("ja_JP.UTF-8")[1].startswith("fail core.python Python 3.8 以上が見つかりません"))
        self.assertTrue(self.run_without_python("zh_TW.UTF-8")[1].startswith("fail core.python 找不到 Python 3.8 以上"))


if __name__ == "__main__":
    unittest.main()
