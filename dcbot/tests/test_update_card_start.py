"""C-257: at its start the bot has `altention update settle` close a 🆕 card the version now running made out of date
(an update from a terminal by v0.8.0, whose update.py did not settle it), in the background, the log only."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import inspect
import io
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from bot import config, main
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)


class Proc:
    def __init__(self, out=b"", code=0, hang=False):
        self.out, self.returncode, self.hang, self.killed = out, code, hang, False

    async def communicate(self):
        if self.hang:
            await asyncio.sleep(3600)
        return self.out, None

    def kill(self):
        self.killed = True


class SettleAtStart(unittest.TestCase):
    def run_settle(self, proc=None, raises=None):
        calls = []

        async def exec_(*argv, **k):
            calls.append(argv)
            if raises:
                raise raises
            return proc

        out = io.StringIO()
        with mock.patch.object(main.asyncio, "create_subprocess_exec", exec_), redirect_stdout(out):
            asyncio.run(main.Bot.settle_update_card(object()))
        return calls, out.getvalue()

    def test_runs_update_settle_with_no_release(self):
        calls, out = self.run_settle(Proc(b"", 0))
        self.assertEqual(calls, [(os.path.join(os.path.dirname(config.ROOT), "bin", "altention"), "update", "settle")])
        self.assertIn("[update-card] settle exit 0", out)

    def test_slow_or_failing_never_raises(self):
        proc = Proc(hang=True)
        with mock.patch.object(main, "SETTLE_SECS", 0.05):
            calls, out = self.run_settle(proc)
        self.assertTrue(proc.killed)
        self.assertIn("not done in", out)
        calls, out = self.run_settle(raises=OSError("gone"))
        self.assertIn("[update-card] settle: OSError", out)

    def test_on_ready_starts_it_once(self):
        src = inspect.getsource(main.Bot.on_ready)
        start = src.index("if not self.pumping:")
        self.assertIn("self.loop.create_task(self.settle_update_card())", src[start:])


if __name__ == "__main__":
    unittest.main()
