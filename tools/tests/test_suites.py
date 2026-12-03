"""tools/suites (C-247): off a git checkout it stops (or, asked, warns), it reads unittest's summaries, deploy.sh's
outputs become the record a later run compares with, and a skip above the record's is listed with its reason.

The engines here are small made-up ones (a suite or two of a few tests) in temporary folders, so a run takes
seconds; the heavy-tests lock is a temporary file."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(os.path.dirname(HERE))
loader = importlib.machinery.SourceFileLoader("suites_tool", os.path.join(os.path.dirname(HERE), "suites"))
spec = importlib.util.spec_from_loader("suites_tool", loader)
suites = importlib.util.module_from_spec(spec)
loader.exec_module(suites)

# what python -m unittest prints at its end, copied from real runs (3.12; -q and -v end the same way)
OK_SKIPPED = "......s.\n----------------------------------------------------------------------\nRan 8 tests in 0.01s\n\nOK (skipped=1)\n"
FAILED = ("F.s\n======================================================================\nFAIL: test_a (x.A.test_a)\n"
          "----------------------------------------------------------------------\nRan 3 tests in 0.002s\n\n"
          "FAILED (failures=1, skipped=1)\n")
CRASH = "Traceback (most recent call last):\n  File \"x.py\", line 1\nRuntimeError: the home guard stopped it\n"
VERBOSE = ("test_a (ops.tests.test_x.X.test_a) ... ok\n"
           "test_b (ops.tests.test_x.X.test_b) ... skipped 'not in a clone with both commits'\n"
           "test_c (test_y.Y) ... skipped 'no tmux here'\n"
           "\n----------------------------------------------------------------------\nRan 3 tests in 0.001s\n\n"
           "OK (skipped=2)\n")

TEST_FILE = '''import unittest
class T(unittest.TestCase):
    def test_one(self):
        pass
    def test_two(self):
        self.skipTest("SKIP_WHY")
'''


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=60, env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com"))


class Parse(unittest.TestCase):
    def test_ok_with_skips(self):
        r = suites.parse(OK_SKIPPED)
        self.assertEqual((r["ran"], r["skipped"], r["failures"], r["ok"]), (8, 1, 0, True))

    def test_failed(self):
        r = suites.parse(FAILED)
        self.assertEqual((r["ran"], r["skipped"], r["failures"], r["ok"]), (3, 1, 1, False))

    def test_a_crash_has_no_numbers(self):
        r = suites.parse(CRASH)
        self.assertIsNone(r["ran"])
        self.assertFalse(r["ok"])

    def test_a_skip_after_a_docstring(self):
        """-v prints a test's docstring on a line of its own, the skip after it (copied from a real 3.12 run)."""
        text = ("test_a (test_d.D.test_a)\nhas a docstring ... skipped 'why a'\n"
                "test_b (test_d.D.test_b) ... skipped 'why b'\n"
                "test_c (test_d.D.test_c)\ntwo ... skipped 'why c'\n"
                "test_d (test_d.D.test_d) ... ok\n"
                "\n----------------------------------------------------------------------\nRan 4 tests in 0.000s\n\n"
                "OK (skipped=3)\n")
        self.assertEqual(suites.parse(text)["reasons"], [("test_d.D.test_a", "why a"), ("test_d.D.test_b", "why b"),
                                                         ("test_d.D.test_c", "why c")])

    def test_skip_reasons_in_both_shapes(self):
        r = suites.parse(VERBOSE)
        self.assertEqual(r["reasons"], [("ops.tests.test_x.X.test_b", "not in a clone with both commits"),
                                        ("test_y.Y.test_c", "no tmux here")])


class Engine(unittest.TestCase):
    """A made-up engine: ops/tests with one test that passes and one that skips."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "engine")
        os.makedirs(os.path.join(self.root, "ops", "tests"))
        os.makedirs(os.path.join(self.root, "tools", "tests"))
        for s in ("ops", "tools"):
            with open(os.path.join(self.root, s, "tests", "test_t.py"), "w") as f:
                f.write(TEST_FILE.replace("SKIP_WHY", "%s skips this" % s))
        env = mock.patch.dict(os.environ, {"HEAVY_TESTS_LOCK": os.path.join(self.tmp, "heavy.lock")})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def checkout(self):
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")

    def run_tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                rc = suites.main(["--root", self.root] + list(args))
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue()

    def test_a_worktree_uses_the_main_trees_dcbot_venv(self):
        """A linked worktree has no dcbot/.venv: the main tree's, found from git-common-dir. Missed, dcbot ran with the
        system python and 236 of its modules failed to import discord (C-247 e0522c4 moved RECORD a level)."""
        self.checkout()
        venv = os.path.join(self.root, "dcbot", ".venv", "bin")
        os.makedirs(venv)
        open(os.path.join(venv, "python"), "w").close()
        wt = os.path.join(self.tmp, "wt")
        git(self.root, "worktree", "add", "-q", "--detach", wt)
        self.assertEqual(suites.dcbot_python(wt), os.path.join(venv, "python"))
        self.assertEqual(suites.dcbot_python(self.root), os.path.join(venv, "python"))

    def test_not_a_checkout_stops(self):
        rc, out = self.run_tool()
        self.assertEqual(rc, 2)
        self.assertIn("不是 git checkout", out)
        self.assertNotIn("全套測試", out)  # nothing ran

    def test_allow_archive_runs_and_says_not_for_review(self):
        rc, out = self.run_tool("--allow-archive")
        self.assertEqual(rc, 0, out)
        self.assertIn("不能拿去送審", out)
        self.assertIn("ops 2、略過 1", out)

    def test_a_checkout_runs_with_no_record(self):
        self.checkout()
        rc, out = self.run_tool()
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"全套測試（git checkout [0-9a-f]{8}，\d+ 秒）：ops 2、略過 1；tools 2、略過 1")
        self.assertIn("沒有 main 的略過數可以對照", out)

    def test_a_folder_inside_a_checkout_is_not_one(self):
        """The engine's files in a folder of some other repository: git answers there, but not for the engine."""
        git(self.tmp, "init", "-q", "-b", "main")
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "x")
        rc, out = self.run_tool()
        self.assertEqual(rc, 2, out)

    def record(self, counts, commit=None):
        commit = commit or subprocess.run(["git", "-C", self.root, "rev-parse", "HEAD"], stdout=subprocess.PIPE,
                                          universal_newlines=True, timeout=60).stdout.strip()
        suites.save_record(os.path.join(self.root, ".git", "altention-deploy-skipped.json"), commit, counts)

    def test_more_skipped_than_the_record_is_listed_with_why(self):
        self.checkout()
        self.record({"ops": {"ran": 2, "skipped": 0}, "tools": {"ran": 2, "skipped": 1}})
        rc, out = self.run_tool()
        self.assertEqual(rc, 0, out)
        self.assertIn("ops 2、略過 1（main 0）", out)
        self.assertIn("tools 2、略過 1（main 1）", out)
        self.assertIn("⚠ 略過比 main 多", out)
        self.assertIn("ops 多 1", out)
        self.assertIn("test_t.T.test_two：ops skips this", out)
        self.assertNotIn("tools 多", out)
        self.assertNotIn("沒認出原因", out)

    def test_a_skip_with_no_reason_read_is_counted(self):
        self.checkout()
        self.record({"ops": {"ran": 2, "skipped": 0}, "tools": {"ran": 2, "skipped": 1}})
        with mock.patch.object(suites, "SKIP", re.compile(r"(?!)")):  # a shape not known yet
            rc, out = self.run_tool()
        self.assertIn("有 1 個略過沒認出原因", out)

    def test_same_skipped_says_none_more(self):
        self.checkout()
        self.record({"ops": {"ran": 2, "skipped": 1}, "tools": {"ran": 2, "skipped": 1}})
        rc, out = self.run_tool()
        self.assertIn("略過沒有比 main 多", out)
        self.assertNotIn("⚠", out)

    def test_a_record_of_another_commit_is_said(self):
        self.checkout()
        self.record({"ops": {"ran": 2, "skipped": 1}}, commit="0123456789abcdef")
        rc, out = self.run_tool()
        self.assertIn("對照的是上次部署的 01234567 記下的數字，main 現在是", out)

    def test_a_failure_fails_and_shows_it(self):
        with open(os.path.join(self.root, "ops", "tests", "test_bad.py"), "w") as f:
            f.write("import unittest\nclass B(unittest.TestCase):\n    def test_no(self):\n        self.fail('boom')\n")
        self.checkout()
        rc, out = self.run_tool()
        self.assertEqual(rc, 1)
        self.assertIn("ops 3（失敗 1）、略過 1", out)
        self.assertIn("---- ops 沒過", out)
        self.assertIn("boom", out)

    def test_waits_for_the_heavy_lock(self):
        """Someone else's full run holds the lock: wait (here not long enough), run nothing."""
        import fcntl
        self.checkout()
        holder = open(os.environ["HEAVY_TESTS_LOCK"], "a")
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)  # same process, another open file: a lock of its own
        with mock.patch.dict(os.environ, {"HEAVY_TESTS_WAIT": "0"}), mock.patch.object(suites, "held_by_ancestor",
                                                                                     return_value=False):
            rc, out = self.run_tool()
        self.assertIn("等測試鎖", out)
        self.assertEqual(rc, "✗ 等了 0 秒還沒輪到全套測試，什麼都沒跑")

    def test_a_held_lock_up_the_tree_is_ours(self):
        import fcntl
        self.checkout()
        holder = open(os.environ["HEAVY_TESTS_LOCK"], "a")
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        with mock.patch.dict(os.environ, {"HEAVY_TESTS_WAIT": "0"}):
            rc, out = self.run_tool()  # this process holds it: as deploy.sh under a flock wrapper
        self.assertEqual(rc, 0, out)
        self.assertIn("上層已經拿著測試鎖", out)


class Summarize(unittest.TestCase):
    """deploy.sh's side: its outputs (one file per suite) into a line and the record."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, text):
        with open(os.path.join(self.tmp, name), "w") as f:
            f.write(text)

    def test_line_and_record(self):
        self.write("dcbot", OK_SKIPPED)
        self.write("ops", VERBOSE)
        self.write("supervisor", OK_SKIPPED)  # deploy.sh's separate run: not a suite of its own here
        rec = os.path.join(self.tmp, "rec", "skipped.json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            suites.main(["summarize", self.tmp, "--commit", "abc123", "--record", rec])
        self.assertEqual(out.getvalue().strip(), "略過：dcbot 1、ops 2")
        with open(rec) as f:
            data = json.load(f)
        self.assertEqual(data["commit"], "abc123")
        self.assertEqual(data["suites"], {"dcbot": {"ran": 8, "skipped": 1}, "ops": {"ran": 3, "skipped": 2}})

    def test_a_suite_that_never_finished_keeps_no_record(self):
        self.write("dcbot", OK_SKIPPED)
        self.write("ops", CRASH)
        rec = os.path.join(self.tmp, "skipped.json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            suites.main(["summarize", self.tmp, "--commit", "abc", "--record", rec])
        self.assertIn("ops ?（沒跑完）", out.getvalue())
        self.assertFalse(os.path.exists(rec))


class SameAsDeploy(unittest.TestCase):
    def test_the_suites_are_deploy_shs(self):
        """deploy.sh's loop of the engine's suites, plus dcbot, are SUITES: a suite added there is run here too."""
        with open(os.path.join(ENGINE, "dcbot", "deploy.sh"), encoding="utf-8") as f:
            m = re.search(r"^\s*for t in ([a-z ]+); do", f.read(), re.M)
        self.assertEqual(("dcbot",) + tuple(m.group(1).split()), suites.SUITES)

    def test_deploy_sh_says_and_records_the_skipped(self):
        with open(os.path.join(ENGINE, "dcbot", "deploy.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('../tools/suites summarize "$TL"', text)
        self.assertIn("altention-deploy-skipped.json", text)
        # deploy_candidate.forget_candidate() wipes altention-deploy/ at each deploy: the record must live beside it
        self.assertNotIn("altention-deploy/skipped", text)
        self.assertEqual(suites.RECORD, "altention-deploy-skipped.json")
        self.assertLess(text.index("tools/suites summarize"), text.index('rm -rf "$TL"'))


if __name__ == "__main__":
    unittest.main()
