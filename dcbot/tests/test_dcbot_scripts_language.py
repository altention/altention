"""i18n stage 3c' (dclease, dcbot/install.sh and uninstall.sh, dcctl post): their words change with the instance's
core.language alone (no mock of the language: the instance's plugins.json, as on a real machine; D's lesson, the
tests must take the real path), and zh-TW says what it always said."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # dcbot/


class World(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="dcscripts-")
        self.addCleanup(shutil.rmtree, self.home, True)
        env = {k: v for k, v in os.environ.items() if k not in ("ALT_INSTANCE", "ALT_ROOT")}
        env["HOME"] = self.home
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def language(self, language):
        inst = os.path.join(self.home, "instance-" + language)
        os.makedirs(inst, exist_ok=True)
        with open(os.path.join(inst, "plugins.json"), "w") as f:
            json.dump({"format": 1, "core": {"language": language}}, f)
        with open(os.path.join(inst, "machines.json"), "w") as f:  # this host the bot's (dcctl runs only there)
            json.dump({"format": 1, "machines": {"lap": {"ssh": ["local"], "home": self.home, "hostname": socket.gethostname(),
                                                          "roles": ["dcbot"]}}}, f)
        os.environ["ALT_INSTANCE"] = inst

    def run_(self, argv, stdin=""):
        return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=60, env=dict(os.environ))


class Dclease(World):
    def tool(self):
        loader = importlib.machinery.SourceFileLoader("dclease_words", os.path.join(HERE, "tools", "dclease"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("dclease_words", loader))
        loader.exec_module(mod)
        return mod

    def http(self, code):
        return urllib.error.HTTPError("https://discord.com/api", code, "x", {}, None)

    def test_plain_reasons_in_english(self):
        self.language("en")
        tool = self.tool()
        self.assertEqual(tool.plain(self.http(401)), "the bot's token is wrong")
        self.assertEqual(tool.plain(self.http(429)), "Discord rate limit")
        self.assertEqual(tool.plain(self.http(503)), "trouble on Discord's side")
        self.assertEqual(tool.plain(self.http(418)), "Discord returned an error (418)")
        self.assertEqual(tool.plain(tool.Budget()), "took too long")
        self.assertEqual(tool.plain(KeyError("x")), "a program error (KeyError)")

    def test_zh_tw_as_before(self):
        self.language("zh-TW")
        tool = self.tool()
        self.assertEqual(tool.plain(self.http(418)), "Discord 回了錯誤（418）")
        self.assertEqual(tool.plain(urllib.error.URLError("down")), "網路連不上")

    def test_ssh_veto_in_japanese(self):
        self.language("ja")
        tool = self.tool()
        with mock.patch.object(tool, "ssh", return_value=(0, "10 03:00")), \
                mock.patch.object(tool.remote, "engine_of", return_value="~/altention/engine"):
            self.assertEqual(tool.ssh_veto("lap"), (True, "sshは通ります。ハートビートは10秒前"))
        with mock.patch.object(tool, "ssh", return_value=(255, "")), \
                mock.patch.object(tool.remote, "engine_of", return_value="~/altention/engine"):
            self.assertEqual(tool.ssh_veto("lap"), (False, "sshが通りません"))

    def test_unknown_command_run_as_a_program(self):
        self.language("en")
        r = self.run_([sys.executable, os.path.join(HERE, "tools", "dclease"), "bogus"])
        self.assertEqual((r.returncode, r.stdout), (2, "dclease: bogus is not known (-h for help)\n"), r.stderr)


class InstallScripts(World):
    """The lines said before anything is done (an argument it does not take), by the scripts themselves: their say()
    finds altention/say.py from where they are."""

    def test_install_and_uninstall_in_english(self):
        self.language("en")
        for script in ("install.sh", "uninstall.sh"):
            r = self.run_(["bash", os.path.join(HERE, script), "--x"])
            self.assertEqual((r.returncode, r.stdout), (2, "✗ --x is not known (this script takes no arguments); nothing was done\n"),
                             script)

    def test_zh_tw_as_before(self):
        self.language("zh-TW")
        r = self.run_(["bash", os.path.join(HERE, "uninstall.sh"), "--x"])
        self.assertEqual(r.stdout, "✗ 不認得 --x（這支不收參數），什麼都沒做\n")

    def test_the_words_of_the_tables(self):
        say = os.path.join(os.path.dirname(HERE), "altention", "say.py")
        self.language("en")
        r = self.run_([sys.executable, say, "dcinstall.no_token", "path=/t", "install=/e/install.sh"])
        self.assertEqual(r.stdout, "⚠ There is no bot token yet (/t), so the bot will not start: in your own terminal run "
                                   "/e/install.sh discord\n")
        self.language("ja")
        self.assertEqual(self.run_([sys.executable, say, "dcinstall.started"]).stdout, "✓ supervisorを起動しました\n")


class DcctlPost(World):
    """#code-review (Low, 11-30): `dcctl post` with nothing on stdin said a traceback; now why, nothing sent."""

    def post(self, stdin, *args):
        return self.run_([sys.executable, os.path.join(HERE, "tools", "dcctl"), "post"] + list(args), stdin)

    def test_nothing_on_stdin(self):
        self.language("en")
        r = self.post("", "--wait", "abc")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("dcctl post reads one JSON object from stdin", r.stderr)
        self.assertIn("nothing was sent", r.stderr)

    def test_not_an_object(self):
        self.language("zh-TW")
        r = self.post("[1]")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("dcctl post 從 stdin 讀一則 JSON 物件", r.stderr)
        self.assertIn("（list）", r.stderr)


if __name__ == "__main__":
    unittest.main()
