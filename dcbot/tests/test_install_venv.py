"""dcbot/install.sh, the block that makes the bot's venv: a venv left without pip by a first try (Debian/Ubuntu
without python3-venv) is made again, and a venv that cannot be made says what to install (support-4's dry run on a
clean ubuntu:24.04). Run on its own, with stand-ins for python3 and for the venv's python: nothing is installed."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py; 11-08: one left a real dcremote-owner)
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest

from tests import tmuxguard  # noqa: F401  (no test reaches a real tmux server)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def block():
    with open(os.path.join(HERE, "install.sh"), encoding="utf-8") as f:
        text = f.read()
    return text[text.index("# venv-make: begin"):text.index("# venv-make: end")]


def script(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, 0o755)


class VenvMake(unittest.TestCase):
    def run_block(self, venv_python=None, venv_ok=True, language="zh-TW"):
        """(exit code, output, what python3 was asked) with .venv/bin/python as given (None: no venv at all)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work, bin_ = os.path.join(tmp.name, "w"), os.path.join(tmp.name, "bin")
        os.makedirs(work)
        log = os.path.join(tmp.name, "python3.log")
        script(os.path.join(bin_, "python3"), 'echo "$@" >> "%s"\n%s' % (log, "exit 0" if venv_ok else
                                                                        'echo "ensurepip is not available"; exit 1'))
        if venv_python is not None:
            script(os.path.join(work, ".venv", "bin", "python"), venv_python)
        inst = os.path.join(tmp.name, "instance")
        os.makedirs(inst)
        with open(os.path.join(inst, "plugins.json"), "w") as f:
            json.dump({"format": 1, "core": {"language": language}}, f)
        # the script's say(), with the real python (python3 here is the stand-in) and SAY given (the script finds it from $0)
        say = 'SAY=%s\nsay() { %s "$SAY" "$@" 2>/dev/null || echo "$*"; }\n' % (
            shlex.quote(os.path.join(os.path.dirname(HERE), "altention", "say.py")), shlex.quote(sys.executable))
        r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + say + block()], cwd=work, capture_output=True, text=True,
                           env=dict(os.environ, PATH=bin_ + os.pathsep + os.environ.get("PATH", ""), ALT_INSTANCE=inst), timeout=20)
        asked = open(log).read().split("\n")[:-1] if os.path.exists(log) else []
        return r.returncode, r.stdout + r.stderr, asked

    def test_no_venv_is_made(self):
        self.assertEqual(self.run_block()[::2], (0, ["-m venv --clear .venv"]))

    def test_a_venv_left_without_pip_is_made_again(self):
        code, _, asked = self.run_block(venv_python='[ "$*" = "-m pip --version" ] && exit 1; exit 0')
        self.assertEqual((code, asked), (0, ["-m venv --clear .venv"]))

    def test_a_working_venv_is_left_as_it_is(self):
        self.assertEqual(self.run_block(venv_python="exit 0")[::2], (0, []))

    def test_a_venv_that_cannot_be_made_says_what_to_install(self):
        code, out, _ = self.run_block(venv_ok=False)
        self.assertEqual(code, 1)
        self.assertIn("python3-venv", out)
        self.assertIn("建不了機器人的 Python 環境", out)

    def test_it_says_so_in_the_installation_s_language(self):
        code, out, _ = self.run_block(venv_ok=False, language="en")
        self.assertEqual(code, 1)
        self.assertIn("✗ The bot's Python environment (dcbot/.venv) cannot be made. On Debian/Ubuntu install python3-venv", out)


if __name__ == "__main__":
    unittest.main()
