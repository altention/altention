#!/usr/bin/env python3
"""usage/remote.py runs ccusage without taking the machine over (C-335): one load of the logs, one JSONL file at a
time, niced, no huge pages, its whole process group ended on a timeout or when the script is stopped. ccusage here is a
stand-in script in a scratch HOME; no network."""
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REMOTE = os.path.join(ENGINE, "usage", "remote.py")

# STAND: what it does. It writes one line per call (argv, niceness, parent, THP) to $HOME/calls
FAKE = '''#!%s
import json, os, subprocess, sys, time
home, args, stand = os.environ["HOME"], sys.argv[1:], os.environ.get("STAND", "")
status = open("/proc/self/status").read() if os.path.exists("/proc/self/status") else ""
parent = "/proc/%%d/cmdline" %% os.getppid()
with open(os.path.join(home, "calls"), "a") as f:
    f.write(json.dumps({"args": args, "nice": os.nice(0),
                        "parent": open(parent).read().split("\\0")[0] if os.path.exists(parent) else "",
                        "thp_off": "THP_enabled:\\t0" in status, "thp_known": "THP_enabled" in status}) + "\\n")
for flag in ("--single-thread", "--sections"):
    if flag in args and flag[2:] in stand:
        kind = "session " if args[0] == "session" else ""  # as ccusage 20.0.26 words it
        sys.stderr.write("Unknown %%soption '%%s'\\nRun 'ccusage --help' for usage.\\n" %% (kind, flag))
        sys.exit(2)
if "broken" in stand:
    sys.stderr.write("boom\\n")
    sys.exit(1)
if "hang" in stand:  # as the node wrapper: the work is in a child
    child = subprocess.Popen(["sleep", "60"])
    with open(os.path.join(home, "child.tmp"), "w") as f:
        f.write(str(child.pid))
    os.replace(os.path.join(home, "child.tmp"), os.path.join(home, "child"))
    child.wait()
daily = [{"period": "2026-01-02", "agent": "claude", "totalCost": 1}, {"period": "2026-03-04", "agent": "claude"}]
if "--since" in args:
    daily = daily[1:]
out = {}
if "--sections" in args or args[0] == "daily":
    out["daily"] = daily
if args[0] == "session":
    out["session"] = [{"period": "s1", "totalCost": 2}]
print(json.dumps(out))
''' % sys.executable


def alive(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        node = os.path.join(self.home, ".local", "opt", "node-x", "bin")
        os.makedirs(node)
        self.fake = os.path.join(node, "ccusage")
        with open(self.fake, "w") as f:
            f.write(FAKE)
        os.chmod(self.fake, 0o700)
        patch = mock.patch.dict(os.environ, {"HOME": self.home, "STAND": ""})
        patch.start()
        self.addCleanup(patch.stop)
        spec = importlib.util.spec_from_file_location("usage_remote_c335", REMOTE)
        self.remote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.remote)

    def calls(self):
        with open(os.path.join(self.home, "calls")) as f:
            return [json.loads(line) for line in f]

    def child(self):
        path, end = os.path.join(self.home, "child"), time.monotonic() + 20
        while not os.path.exists(path):
            self.assertLess(time.monotonic(), end, "the stand-in never started")
            time.sleep(0.05)
        with open(path) as f:
            pid = int(f.read())
        self.addCleanup(lambda: alive(pid) and os.kill(pid, signal.SIGKILL))
        return pid

    def gone(self, pid):
        end = time.monotonic() + 10
        while alive(pid) and time.monotonic() < end:
            time.sleep(0.05)
        return not alive(pid)


class Reports(Base):
    def test_one_load(self):
        daily, rows, first = self.remote.reports("2026-02-01", "UTC")
        self.assertEqual(([r["period"] for r in daily], len(rows), first), (["2026-03-04"], 1, "2026-01-02"))
        self.assertEqual([c["args"] for c in self.calls()], [["session", "--sections", "daily,session", "--by-agent",
                                                             "--json", "-z", "UTC", "--single-thread"]])

    def test_without_sections(self):
        os.environ["STAND"] = "sections"
        daily, rows, first = self.remote.reports("2026-02-01", None)
        self.assertEqual(([r["period"] for r in daily], len(rows), first), (["2026-03-04"], 1, "2026-01-02"))
        self.assertEqual([c["args"][:-2] for c in self.calls()[1:]],
                         [["daily", "--since", "20260201", "--by-agent"], ["session"], ["daily"]])

    def test_without_single_thread(self):
        os.environ["STAND"] = "single-thread"
        self.assertEqual(self.remote.ccusage("session")["session"][0]["period"], "s1")
        self.assertEqual([c["args"] for c in self.calls()], [["session", "--json", "--single-thread"],
                                                            ["session", "--json"]])

    def test_failed_is_never_no_usage(self):
        os.environ["STAND"] = "broken"
        with self.assertRaises(subprocess.CalledProcessError):
            self.remote.reports("2026-02-01", None)

    def test_did_not_start(self):
        with open(self.fake, "w") as f:
            f.write("#!/no/such/interpreter\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.remote.ccusage("session")


@unittest.skipUnless(sys.platform == "linux", "/proc, prctl and GNU timeout")
class Gently(Base):
    def test_niced_wrapped_no_huge_pages(self):
        self.remote.ccusage("session")
        call = self.calls()[0]
        self.assertEqual(call["nice"], min(os.nice(0) + 19, 19))
        self.assertEqual(os.path.basename(call["parent"]), "timeout", "ends the group if the script is killed outright")
        if call["thp_known"]:
            self.assertTrue(call["thp_off"])

    def test_timeout_ends_the_group(self):
        os.environ["STAND"] = "hang"
        self.remote.LIMIT = 3
        with self.assertRaises(subprocess.TimeoutExpired):
            self.remote.ccusage("session")
        self.assertTrue(self.gone(self.child()))

    def test_timeout_ends_the_group_without_timeout_and_nice(self):  # macOS has no GNU timeout
        os.environ["STAND"] = "hang"
        self.remote.LIMIT = 3
        began = time.monotonic()
        with mock.patch.object(self.remote.shutil, "which", lambda name: None), \
                self.assertRaises(subprocess.TimeoutExpired):
            self.remote.ccusage("session")
        self.assertLess(time.monotonic() - began, 30, "at the limit, not when the work ends by itself")
        self.assertTrue(self.gone(self.child()))

    def test_one_limit_for_all_calls(self):
        seen = []
        with mock.patch.object(self.remote, "run", lambda argv, env, left: seen.append(left) or ("{}", "", 0)), \
                mock.patch.object(self.remote.time, "monotonic", iter((100.0, 100.0, 400.0)).__next__):
            self.remote.ccusage("session")
            self.remote.ccusage("session")
        self.assertEqual(seen, [840.0, 540.0])
        self.assertLess(self.remote.LIMIT + 30, 900, "collect.py's own timeout for remote.py")

    def test_stopped_script_ends_the_group(self):
        env = dict(os.environ, STAND="hang")
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            p = subprocess.Popen([sys.executable, REMOTE, "2"], cwd="/", env=env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            self.addCleanup(p.kill)
            pid = self.child()
            p.send_signal(sig)
            p.wait(timeout=20)
            self.assertTrue(self.gone(pid), sig)
            os.remove(os.path.join(self.home, "child"))


if __name__ == "__main__":
    unittest.main()
