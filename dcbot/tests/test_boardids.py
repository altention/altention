"""i18n 2b-d (manager 11-21): a board kept by its title moves to its id only when no bot that could run next lacks
ids: this machine's last_good, every other lease machine's engine (doctor's records) and the push since. Every file
read here is made by the program that writes it (reader-tests-from-the-writer)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()

import asyncio
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests import tmuxguard  # noqa: F401,E402
from bot import boardids, config, main, standby

REPO = os.path.dirname(config.ROOT)
MACHINES = {"host-a": {"roles": ["dcbot"]}, "host-b": {"roles": ["dcbot-standby"]}}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))  # (they import their neighbours by name)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(os.path.dirname(path))
    return module


def rev(r):
    got = subprocess.run(["git", "-C", REPO, "rev-parse", "--verify", "--quiet", r + "^{commit}"], capture_output=True, text=True)
    return got.stdout.strip() if got.returncode == 0 else None


OLD, NEW = rev("c1d142a8"), rev("f31a8470")  # main before board ids; a commit whose posts.py has adopt()


@unittest.skipUnless(OLD and NEW, "not in a clone with both commits")
class WhyNot(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        os.makedirs(os.path.join(self.root, "state"))
        self.alt = os.path.expanduser("~/.local/state/altention")  # (the scratch HOME's, as doctor and apply write it)
        os.makedirs(self.alt, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.alt, True)
        boardids._git_seen.clear()
        boardids._said.clear()
        self.now = 1795200000.0
        self.doctor = load("doctor_for_boardids", os.path.join(REPO, "ops", "doctor.py"))
        self.applycore = load("applycore_for_boardids", os.path.join(REPO, "ops", "applycore.py"))
        self.supervisor = load("supervisor_for_boardids", os.path.join(config.ROOT, "supervisor.py"))

    def why(self, **kw):
        return boardids.why_not(**dict(dict(root=self.root, repo=REPO, machines=MACHINES, me="host-a", now=self.now), **kw))

    def good(self, commit, at=None):
        with mock.patch.object(self.supervisor, "STATE", os.path.join(self.root, "state")):
            self.supervisor.write("last_good", commit)  # (as the supervisor marks a version good)
        at = self.now - 3600 if at is None else at
        os.utime(os.path.join(self.root, "state", "last_good"), (at, at))

    def records(self, heads, at=None, twice=()):
        recs = [self.doctor.record("core.engine", m, "ok", "", "", h) for m, h in heads.items()]
        recs += [self.doctor.record("core.engine", m, "ok", "", "", h) for m, h in twice]
        recs.append(self.doctor.record("core.reachable", "host-b", "ok", ""))
        self.doctor.keep_records(self.alt, recs, now=self.now - 60 if at is None else at)

    def pushed(self, at=None, ok=True):
        async def dcremote(host, cmd, input=None, timeout=None, err=None):
            return (0 if ok else 1), ""
        b = types.SimpleNamespace(channels_state={}, lease=types.SimpleNamespace(epoch=3))
        when = self.now - 600 if at is None else at
        with mock.patch.object(main, "STATE", os.path.join(self.root, "state")), \
                mock.patch.object(main.remote, "inventory", lambda: {"machines": MACHINES}), \
                mock.patch.object(main.remote, "this_machine", lambda: "host-a"), \
                mock.patch.object(main.remote, "dcremote", dcremote), \
                mock.patch.object(standby, "meta", lambda root, me: {"machine": me}), \
                mock.patch.object(standby, "bot_panes_socket", lambda s: None), \
                mock.patch.object(main.ask_mod, "bundled", lambda: []), \
                mock.patch.object(main.time, "time", lambda: when):
            asyncio.run(main.Bot.push_state(b))  # (writes state/standby-sync.json as it does)

    def all_true(self):
        self.good(NEW)
        self.records({"host-a": NEW[:8], "host-b": NEW[:8]})
        self.pushed()

    def test_all_three_hold(self):
        self.all_true()
        self.assertIsNone(self.why())

    def test_this_machines_last_good(self):
        self.assertEqual(self.why(), ("no-last-good", ""))
        self.good("not a commit")
        self.assertEqual(self.why(), ("no-last-good", ""))
        self.good(OLD)
        self.assertEqual(self.why(), ("last-good-without-ids", ""), "a failed trial would go back to a bot without ids")
        self.good("0" * 40)
        self.assertEqual(self.why(), ("git-unknown", ""), "a commit not here")

    def test_without_a_standby_this_machines_last_good_alone(self):
        self.good(NEW)
        self.assertIsNone(self.why(machines={"host-a": {"roles": ["dcbot"]}}))

    def test_doctors_records(self):
        self.good(NEW)
        self.pushed()
        self.assertEqual(self.why(), ("no-records", ""))
        with open(os.path.join(self.alt, "doctor-records.json"), "w") as f:
            f.write("{")
        self.assertEqual(self.why(), ("no-records", ""), "broken")
        self.records({"host-a": NEW[:8]})
        self.assertEqual(self.why(), ("no-engine", "host-b"))
        self.records({"host-a": NEW[:8], "host-b": NEW[:8]}, twice=[("host-b", OLD[:8])])
        self.assertEqual(self.why(), ("no-engine", "host-b"), "two engines for one machine: which runs is not known")
        self.records({"host-a": NEW[:8], "host-b": "壓縮檔"})
        self.assertEqual(self.why(), ("engine-unknown", "host-b"), "an engine from an archive has no commit")
        self.records({"host-a": NEW[:8], "host-b": "deadbeef"})
        self.assertEqual(self.why(), ("engine-unknown", "host-b"), "a commit not here")
        self.records({"host-a": NEW[:8], "host-b": OLD[:8]})
        self.assertEqual(self.why(), ("engine-behind", "host-b"), "its HEAD does not hold this machine's last_good")
        self.records({"host-b": NEW[:8], "host-a": NEW[:8]}, at=self.now - 2 * 3600 - 1)
        self.assertEqual(self.why(), ("records-old", ""), "two hours without intervals.json")

    def test_how_old_the_records_may_be_follows_the_watch_interval(self):
        self.all_true()
        engine = os.path.join(os.path.expanduser("~"), "eng")
        line = ('*/30 * * * * /usr/bin/python3 "%s/ops/doctor.py" --watch >> "$HOME/x.log" 2>&1  # altention:core/watch'
                % engine)
        self.applycore.note_intervals([line.encode()])  # (as apply writes intervals.json from the crontab)
        self.assertEqual(boardids.fresh_secs(self.alt), 3 * 1800)
        self.records({"host-a": NEW[:8], "host-b": NEW[:8]}, at=self.now - 3 * 1800 + 5)
        self.assertIsNone(self.why())
        self.records({"host-a": NEW[:8], "host-b": NEW[:8]}, at=self.now - 3 * 1800 - 5)
        self.assertEqual(self.why(), ("records-old", ""))
        self.applycore.note_intervals([line.replace("*/30 * * * *", "0 */6 * * *").encode()])  # watch made slower
        self.assertEqual(boardids.fresh_secs(self.alt), 3 * 6 * 3600)
        self.assertIsNone(self.why(), "a slower watch: never stuck")

    def test_the_push_since_last_good(self):
        self.good(NEW)
        self.records({"host-a": NEW[:8], "host-b": NEW[:8]})
        self.assertEqual(self.why(), ("not-pushed", "host-b"))
        self.pushed(ok=False)
        self.assertEqual(self.why(), ("not-pushed", "host-b"))
        self.pushed(at=self.now - 3600 + 60)  # (the bundle may have been made before last_good was written)
        self.assertEqual(self.why(), ("not-pushed", "host-b"))
        self.pushed(at=self.now - 3600 + boardids.PUSH_SLACK + 5)
        self.assertIsNone(self.why())

    def test_while_a_standby_is_the_bot_the_primary_is_the_other(self):
        self.all_true()
        self.assertEqual(self.why(me="host-b"), ("not-pushed", "host-a"))

    def test_git_not_answering_is_not_kept(self):
        self.all_true()
        real = subprocess.run

        def slow(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 20)
        with mock.patch.object(boardids.subprocess, "run", slow):
            self.assertEqual(self.why(), ("git-unknown", ""))
        self.assertEqual(boardids._git_seen, {}, "not kept: asked again next time")
        with mock.patch.object(boardids.subprocess, "run", real):
            self.assertIsNone(self.why())

    def test_a_commit_not_here_yet_is_asked_again(self):
        """A last_good git does not know yet (not fetched here): not kept, so it counts once it is here."""
        self.all_true()
        real = subprocess.run

        def not_yet(argv, **kw):  # (as git answers for a commit it does not have)
            return subprocess.CompletedProcess(argv, 128, "", "fatal: bad object")
        with mock.patch.object(boardids.subprocess, "run", not_yet):
            self.assertEqual(self.why(), ("git-unknown", ""))
        with mock.patch.object(boardids.subprocess, "run", real):
            self.assertIsNone(self.why())

    def test_merge_base_not_answering_is_not_known_and_not_kept(self):
        """#code-review on 212a3bbe: git merge-base timing out, or answering neither 0 nor 1 (a broken repository):
        not known (kept by the title), not taken as holding, and asked again next time."""
        self.all_true()
        real = subprocess.run

        def broken(code=None):
            def run(argv, **kw):
                if "merge-base" in argv:
                    if code is None:
                        raise subprocess.TimeoutExpired(argv, 20)
                    return subprocess.CompletedProcess(argv, code, "", "fatal: broken")
                return real(argv, **kw)
            return run
        for code in (None, 128):
            with mock.patch.object(boardids.subprocess, "run", broken(code)):
                self.assertEqual(self.why(), ("git-unknown", "host-b"), code)
            self.assertFalse([k for k in boardids._git_seen if k[0] == "holds"], "not kept")
        self.assertIsNone(self.why(), "asked again: git answers now")

    def test_values_the_writers_do_not_write_are_not_trusted(self):
        """#code-review on 212a3bbe: a push time that is not a number, an engine that is a branch name: kept by the
        title, not raised (the samples are the writers' own files, changed the way a hand edit would)."""
        import json
        self.all_true()
        path = os.path.join(self.root, "state", "standby-sync.json")
        with open(path) as f:
            pushed = json.load(f)
        for at in (None, "1795200000", True):
            with open(path, "w") as f:
                json.dump(dict(pushed, **{"host-b": dict(pushed["host-b"], at=at)}), f)
            self.assertEqual(self.why(), ("not-pushed", "host-b"), at)
        with open(path, "w") as f:
            json.dump(pushed, f)
        for name in ("main", "HEAD", "f31a8470~0"):
            self.records({"host-a": NEW[:8], "host-b": name})
            self.assertEqual(self.why(), ("engine-unknown", "host-b"), "%s: not a commit id" % name)

    def test_a_reason_is_said_once_until_another(self):
        said = []
        say = lambda *a, **kw: said.append(a[0])  # noqa: E731
        kw = dict(root=self.root, repo=REPO, machines=MACHINES, me="host-a", now=self.now)
        self.assertFalse(boardids.safe(say=say, **kw))
        self.assertFalse(boardids.safe(say=say, **kw))
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith("[board] ALT-BOARD-IDS-WAIT no-last-good -: "), said)
        self.good(NEW)
        self.assertFalse(boardids.safe(say=say, **kw))
        self.assertTrue(said[1].startswith("[board] ALT-BOARD-IDS-WAIT no-records -: "), said)
        self.records({"host-a": NEW[:8], "host-b": OLD[:8]})
        self.assertFalse(boardids.safe(say=say, **kw))
        self.assertIn("ALT-BOARD-IDS-WAIT engine-behind host-b: ", said[2])
        self.assertIn("host-b", said[2].split(": ", 1)[1], "its words name the machine")
        self.records({"host-a": NEW[:8], "host-b": NEW[:8]})
        self.pushed()
        self.assertTrue(boardids.safe(say=say, **kw))
        self.assertEqual(len(said), 3, "nothing said when it may")


if __name__ == "__main__":
    unittest.main()
