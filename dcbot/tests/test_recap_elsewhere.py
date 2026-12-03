"""C-243: a channel whose conversation runs on another machine is never read here by its pane's number: another
Claude here may sit in a pane of the same number (a channel's pane on another machine read an unrelated
conversation of the bot's machine). `dc read --claude` and `/recap` say where it is instead; a pane of this machine
still reads as before."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()
import importlib.machinery
import importlib.util
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import bot  # noqa: F401  (first: it puts the engine's folder on the path)
from altention.connectors.claude_code import sessions as cc_sessions
from bot import main
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MINE = "a turn of another project here"


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


def line(kind, content, **extra):
    return json.dumps(dict({"type": kind, "message": {"role": kind, "content": content}}, **extra), separators=(",", ":")) + "\n"


class RecapElsewhere(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = os.path.join(tmp.name, "state")
        os.makedirs(self.state)
        p = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": os.path.join(tmp.name, "claude")})
        p.start()
        self.addCleanup(p.stop)
        # another Claude of this machine, alive, in a pane numbered %8 like the channel's pane on lap
        os.makedirs(os.path.join(tmp.name, "claude", "sessions"))
        with open(os.path.join(tmp.name, "claude", "sessions", "1.json"), "w") as f:
            json.dump({"pid": os.getpid(), "sessionId": "here-1", "cwd": "/work/other", "tmux": "other:@8.%8",
                       "startedAt": 1}, f)
        os.makedirs(cc_sessions.project_dir("/work/other"))
        with open(cc_sessions.transcript("/work/other", "here-1"), "w") as f:
            f.write(line("user", MINE, origin={"kind": "human"}) + line("assistant", [{"type": "text", "text": "ok"}]))
        self.far = {"session_id": "far-1", "cwd": "/work/shared",
                    "pane": {"socket": "/tmp/tmux-501/default", "id": "%8", "pid": "78702", "host": "lap"}}
        self.near = {"session_id": "x", "cwd": "/work/other", "pane": {"socket": "/tmp/s", "id": "%8", "pid": "5"}}

    def dcctl(self, st):
        d = load("dcctl_recap", os.path.join(ROOT, "tools", "dcctl"))
        with open(os.path.join(self.state, "channels.json"), "w") as f:
            json.dump({"100": st}, f)
        out, code = io.StringIO(), 0
        with mock.patch.object(d.config, "STATE", self.state), mock.patch("sys.stdout", out):
            try:
                d.main(["recap", "100", "3"])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_dc_read_claude_of_another_machine_says_where_and_reads_nothing_here(self):
        code, out = self.dcctl(self.far)
        self.assertNotIn(MINE, out + str(code))
        self.assertIn("lap", str(code))
        self.assertIn("--history", str(code))

    def test_dc_read_claude_of_this_machine_still_reads_its_pane(self):
        code, out = self.dcctl(self.near)
        self.assertIn(MINE, out)

    def test_a_home_on_another_machine_counts_too(self):
        st = {"session_id": "far-1", "cwd": "/work/shared", "home": {"host": "lap", "id": "%8"}}
        code, out = self.dcctl(st)
        self.assertNotIn(MINE, out + str(code))
        self.assertIn("lap", str(code))

    def test_recap_of_another_machine_says_where_and_reads_nothing_here(self):
        said = main.Bot.recap(None, self.far, "3")
        self.assertNotIn(MINE, said)
        self.assertIn("lap", said)
        self.assertIn(MINE, main.Bot.recap(None, self.near, "3"))


if __name__ == "__main__":
    unittest.main()
