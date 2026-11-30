"""bot/childwait.py (restart hang 2026-11-20): a child killed is never waited on for ever, even when another process holds
its pipes (ssh's ControlMaster did: Python 3.12's wait() waits for the pipes too). Real processes: a shell whose
grandchild keeps its stderr open a few seconds after the shell itself is gone."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()

import asyncio  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from io import StringIO  # noqa: E402
from unittest import mock  # noqa: E402

from bot import childwait as reap_mod, remote  # noqa: E402
from tests import tmuxguard  # noqa: E402,F401

HELD = 3  # seconds the grandchild keeps the pipes after the shell is killed (the test's own bound)
SHELL = ["sh", "-c", "(sleep %d) & exec sleep 60" % HELD]  # (sleep inherits stdout and stderr: the pipes stay open)


async def started():
    proc = await asyncio.create_subprocess_exec(*SHELL, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    await asyncio.sleep(0.3)  # (the grandchild started before the shell is killed)
    return proc


class Reap(unittest.TestCase):
    def test_a_plain_wait_after_kill_waits_on_the_pipes(self):
        """What happened: kill(), then wait() does not return while the grandchild holds the pipes."""
        async def go():
            proc = await started()
            proc.kill()
            waiting = asyncio.ensure_future(proc.wait())
            done, _ = await asyncio.wait([waiting], timeout=1)
            self.assertFalse(done, "the shell is gone, its pipes are not")
            await asyncio.wait_for(waiting, HELD + 5)  # (it does once the grandchild is gone)
        asyncio.run(go())

    def test_reap_returns_within_its_seconds_with_the_pipes_held(self):
        async def go():
            proc = await started()
            t0 = time.monotonic()
            with redirect_stdout(StringIO()) as out:
                code = await reap_mod.reap(proc, secs=0.5)
            return time.monotonic() - t0, code, out.getvalue()
        took, code, said = asyncio.run(go())
        self.assertLess(took, 2, "not the grandchild's %d s" % HELD)
        self.assertEqual(code, -9)
        self.assertIn("closed them", said)
        time.sleep(HELD)  # (the grandchild gone before the next test)

    def test_another_task_waiting_on_it_is_woken_too(self):
        """#code-review-2 on e02739ac: closing the pipes wakes every wait() on the process, not only reap's (the
        task asyncio.run's end waits on is another one)."""
        async def go():
            proc = await started()
            other = asyncio.ensure_future(proc.wait())
            await asyncio.sleep(0)
            with redirect_stdout(StringIO()):
                await reap_mod.reap(proc, secs=0.5)
            t0 = time.monotonic()
            done, _ = await asyncio.wait([other], timeout=1)
            self.assertTrue(done, "the other wait() woke")
            return time.monotonic() - t0, other.result()
        took, code = asyncio.run(go())
        self.assertLess(took, 1)
        self.assertEqual(code, -9)
        time.sleep(HELD)

    def test_without_kill_it_waits_then_kills(self):
        async def go():
            ended = await asyncio.create_subprocess_exec("sh", "-c", "exit 3", stdout=asyncio.subprocess.PIPE)
            self.assertEqual(await reap_mod.reap(ended, secs=5, kill=False), 3, "ended by itself: its own code")
            proc = await started()
            t0 = time.monotonic()
            with redirect_stdout(StringIO()):
                code = await reap_mod.reap(proc, secs=0.4, kill=False)
            return time.monotonic() - t0, code
        took, code = asyncio.run(go())
        self.assertLess(took, 2)
        self.assertEqual(code, -9)
        time.sleep(HELD)


class RemoteCancel(unittest.TestCase):
    def test_an_ssh_cancelled_ends_its_task_though_its_pipes_are_held(self):
        """tell_hosts() cancels a bot-host to a machine down: the task ends within reap's seconds, so asyncio.run's
        end (and the restart) is never kept waiting on it."""
        async def go():
            task = asyncio.ensure_future(remote._once("host-a", "a", "true", None, 30))
            await asyncio.sleep(0.3)
            t0 = time.monotonic()
            task.cancel()
            with redirect_stdout(StringIO()):
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 5)
            return time.monotonic() - t0
        with mock.patch.object(remote, "argv", lambda host, command, alias=None: SHELL), \
                mock.patch.object(reap_mod, "SECS", 0.5):
            took = asyncio.run(go())
        self.assertLess(took, 2)
        time.sleep(HELD)

    def test_an_ssh_timed_out_is_124_within_its_time_and_reaps(self):
        async def go():
            t0 = time.monotonic()
            with redirect_stdout(StringIO()):
                got = await remote._once("host-a", "a", "true", None, 0.3)
            return time.monotonic() - t0, got[0]
        with mock.patch.object(remote, "argv", lambda host, command, alias=None: SHELL), \
                mock.patch.object(reap_mod, "SECS", 0.5):
            took, code = asyncio.run(go())
        self.assertLess(took, 2)
        self.assertEqual(code, 124)
        time.sleep(HELD)


if __name__ == "__main__":
    unittest.main()
