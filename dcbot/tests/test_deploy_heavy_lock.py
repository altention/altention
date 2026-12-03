"""deploy.sh's heavy-tests lock (manager 12-01): the full test run takes /var/tmp/heavy-tests.lock, the one Activity's
tools/check and the dev channels' hand runs take too, so two full runs never pile up on this machine's memory.
Waiting, it says who holds it; past HEAVY_TESTS_WAIT it stops the deploy; a lock file it cannot open is no reason to
stop. The part of deploy.sh between its heavy-tests-lock markers is run as it is, in bash."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "..", "deploy.sh"), encoding="utf-8") as _f:
    PART = re.search(r"# heavy-tests-lock: begin.*?# heavy-tests-lock: end", _f.read(), re.S).group(0)
HOLD = "import fcntl, sys, time\nf = open(sys.argv[1], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\nprint('held', flush=True)\n" \
       "time.sleep(float(sys.argv[2]))\n"


class HeavyLock(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.lock = os.path.join(self.dir, "heavy.lock")
        self.held = []
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(lambda: [(p.kill(), p.wait(), p.stdout.close()) for p in self.held])

    def run_part(self, wait, after="", lock=None):
        script = PART + '\nset +e\nheavy_lock; rc=$?\n' + after + '\necho "rc=$rc"\n'
        env = dict(os.environ, HEAVY_TESTS_LOCK=lock or self.lock, HEAVY_TESTS_WAIT=str(wait))
        p = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
        return p.stdout + p.stderr

    def hold(self, secs):
        p = subprocess.Popen([_sys.executable, "-c", HOLD, self.lock, str(secs)], stdout=subprocess.PIPE, text=True)
        self.held.append(p)
        self.assertEqual(p.stdout.readline().strip(), "held")
        return p

    def test_free_it_takes_the_lock_and_holds_it(self):
        out = self.run_part(5, after='flock -n "$HEAVY_TESTS_LOCK" true 7>&- && echo free || echo taken')
        self.assertIn("rc=0", out)
        self.assertIn("taken", out, "held on fd 7 while the tests run")
        self.assertNotIn("等測試鎖", out)

    def test_held_past_the_wait_says_who_and_stops(self):
        p = self.hold(30)
        start = time.monotonic()
        out = self.run_part(1)
        self.assertLess(time.monotonic() - start, 15)
        self.assertIn("rc=1", out)
        self.assertIn("等測試鎖", out)
        self.assertRegex(out, r"(?m)^\s+%d .*python" % p.pid, "says which process holds it")
        self.assertIn("停止部署", out)

    def test_held_then_let_go_it_runs(self):
        self.hold(1)
        out = self.run_part(30)
        self.assertIn("rc=0", out)
        self.assertIn("輪到了", out)

    def test_a_lock_it_cannot_open_runs_without_it(self):
        out = self.run_part(1, lock=os.path.join(self.dir, "no", "such", "dir", "x.lock"))
        self.assertIn("rc=0", out)
        self.assertIn("不排隊直接跑", out)

    def test_held_by_its_own_parent_it_runs_without_waiting(self):
        """`flock <lock> ./deploy.sh` (the rule says to wrap full runs): waiting would be waiting on itself."""
        script = PART + '\nset +e\nheavy_lock; rc=$?\necho "rc=$rc"\n'
        env = dict(os.environ, HEAVY_TESTS_LOCK=self.lock, HEAVY_TESTS_WAIT="30")
        start = time.monotonic()
        p = subprocess.run(["flock", self.lock, "bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
        out = p.stdout + p.stderr
        self.assertLess(time.monotonic() - start, 15)
        self.assertIn("rc=0", out)
        self.assertIn("上層已經拿著測試鎖", out)
        self.assertNotIn("等測試鎖", out)

    def test_a_long_command_is_cut_whole_characters(self):
        word = "測試" * 120
        p = subprocess.Popen(["bash", "-c", 'exec -a "$0" "$1" -c "$2" "$3" 30', word, _sys.executable, HOLD, self.lock],
                             stdout=subprocess.PIPE, text=True)  # (the command line starts with the long words)
        self.held.append(p)
        self.assertEqual(p.stdout.readline().strip(), "held")
        out = self.run_part(1)
        self.assertIn("測試測試", out)
        self.assertNotIn("\ufffd", out)

    def test_the_lock_file_it_makes_others_can_open(self):
        self.run_part(5)
        self.assertEqual(os.stat(self.lock).st_mode & 0o777, 0o666)


if __name__ == "__main__":
    unittest.main()
