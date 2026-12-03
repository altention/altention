"""altention/update_go.py (C-57 U2): altention update check / go / card. The check moves nothing and sorts what this
machine has of its own; go takes only a clean machine (or commits that go on top) the whole way, each step on the
card, and hands anything else to Claude; the 🆕 card comes only from the bot's machine."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import fcntl
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from altention import update, update_go
from altention.dc import card as cards
from altention.tests.test_update import Rig, git


class Exec(Exception):
    pass


class GoRig(Rig):
    """test_update's rig (an origin, a place new versions are made, this machine's engine), notify mode, the cards
    recorded instead of posted, this machine the bot's."""

    def setUp(self):
        super().setUp()
        self.inst = os.path.join(self.tmp, "實例 instance")
        os.makedirs(self.inst)
        with open(os.path.join(self.inst, "plugins.json"), "w") as f:
            json.dump({"format": 1, "core": {"update": "notify"}}, f)
        self.cards, self.closed, self.ran, self.execs = [], [], [], []
        self.codes = {"install": (0, "ok core.x\n"), "reconcile": (0, "都齊了\n"), "doctor": (0, "")}
        for p in (mock.patch.dict(os.environ, {"ALT_INSTANCE": self.inst}),
                  mock.patch.object(update_go.cards, "show", self.show),
                  mock.patch.object(update_go.cards, "close", self.close),
                  mock.patch.object(update_go, "bot_machine_here", lambda: self.bot),
                  mock.patch.object(update_go, "bot_elsewhere", lambda: self.elsewhere),
                  mock.patch.object(update_go, "others", lambda: self.machines),
                  mock.patch.object(update_go, "run", self.run_step),
                  mock.patch.object(update_go.os, "execv", self.execv),
                  mock.patch.object(update_go.config, "this_machine", lambda: "lap")):
            p.start()
            self.addCleanup(p.stop)
        self.bot, self.elsewhere, self.machines = True, False, []
        shutil.rmtree(update_go.work_dir(), ignore_errors=True)
        self.addCleanup(shutil.rmtree, update_go.work_dir(), True)

    def show(self, card_id, text, buttons=(), details=None, channel=None):
        cards.build(card_id, text, buttons, details, channel)  # what the real one would refuse, refused here too
        self.cards.append((card_id, text, [b["id"] for b in buttons], buttons, details))
        return True

    def close(self, card_id, text=None, channel=None):
        self.closed.append((card_id, text))
        return True

    def run_step(self, argv, key, env=None):
        self.ran.append(key)
        if key == "update":  # update.py --release, in this process (its subprocesses faked as in test_update)
            out = io.StringIO()
            with mock.patch.dict(os.environ, {k: v for k, v in (env or {}).items() if k == update.ON_A_CARD}), \
                    self.notify, redirect_stdout(out):
                code = update.main(["--release"])
            return code, out.getvalue()
        return self.codes[key]

    def execv(self, path, argv):
        self.execs.append(argv)
        raise Exec()

    def release(self, version, points=("Something new. More about it.",), agents="Agents only."):
        """A commit with a CHANGELOG section for `version` (every one so far kept), tagged and pushed."""
        self.sections = getattr(self, "sections", [])
        self.sections.insert(0, "## v%s — 2026-10-20\n\n### For people\n\n%s\n\n### For agents\n\n- %s\n" % (
            version, "\n".join("- " + p for p in points), agents))
        self.write(self.up, "CHANGELOG.md", "# Changelog\n\n" + "\n".join(self.sections))
        commit = self.publish("tool.py", "X = %r\n" % version)
        git(self.up, "tag", "v" + version)
        git(self.up, "push", "-q", "origin", "v" + version)
        return commit

    def start(self):
        """This machine on v0.1.0, as a fresh install is (with an ops/setup.py: the reconcile step runs)."""
        self.write(self.up, "ops/setup.py", "")
        self.write(self.up, "notes.txt", "the engine's notes\n")  # a file no release here changes
        self.release("0.1.0", ("Start.",))
        git(self.engine, "fetch", "-q", "--tags")
        git(self.engine, "merge", "-q", "--ff-only", "v0.1.0")

    def go(self, *argv):
        """altention update go …, and its second half when it hands over to the new version (exec)."""
        out = io.StringIO()
        with redirect_stdout(out):
            try:
                code = update_go.main(["go"] + list(argv))
            except Exec:
                code = update_go.main(self.execs[-1][2:])
        self.out = out.getvalue()
        return code

    def kind(self):
        with redirect_stdout(io.StringIO()):
            return update_go.check()

    def status(self):
        return git(self.engine, "status", "--porcelain").stdout


class Check(GoRig):
    def test_clean_and_nothing_moved(self):
        self.start()
        self.release("0.2.0")
        head = self.head()
        f = self.kind()
        self.assertEqual((f["kind"], f["tag"], f["now"]), ("clean", "v0.2.0", "v0.1.0"))
        self.assertEqual(self.head(), head, "the check moves nothing")

    def test_nothing_newer(self):
        self.start()
        self.assertEqual(self.kind()["kind"], "none")

    def test_edits_are_asked_every_time_even_when_not_in_the_way(self):
        """Owner 2026-10-19: edits not committed are asked about, whether or not the release touches the file."""
        self.start()
        self.write(self.engine, "mine.txt", "x\n")
        git(self.engine, "add", "mine.txt")
        git(self.engine, "commit", "-qm", "mine")
        self.write(self.engine, "mine.txt", "edited\n")
        self.release("0.2.0")
        f = self.kind()
        self.assertEqual((f["kind"], f["files"]), ("edits", ["mine.txt"]))
        self.assertEqual(self.status(), " M mine.txt\n", "left as it was")

    def test_a_loose_file_with_the_name_of_one_the_release_adds(self):
        self.start()
        self.write(self.engine, "new.txt", "mine\n")
        self.write(self.up, "new.txt", "the engine's\n")
        self.release("0.2.0")
        f = self.kind()
        self.assertEqual((f["kind"], f["files"]), ("untracked", ["new.txt"]))
        with open(os.path.join(self.engine, "new.txt")) as fh:
            self.assertEqual(fh.read(), "mine\n")

    def test_commits_that_go_on_top_and_ones_that_do_not(self):
        self.start()
        self.write(self.engine, "mine.txt", "x\n")
        git(self.engine, "add", "mine.txt")
        git(self.engine, "commit", "-qm", "my own file")
        mine = self.head()
        self.release("0.2.0")
        f = self.kind()
        self.assertEqual(f["kind"], "commits")
        self.assertTrue(any("my own file" in c for c in f["commits"]), f)
        self.assertEqual(self.head(), mine, "tried aside only")
        self.write(self.engine, "tool.py", "X = 'mine'\n")
        git(self.engine, "commit", "-qam", "my tool")
        self.release("0.3.0")
        head = self.head()
        f = self.kind()
        self.assertEqual((f["kind"], f["files"]), ("conflict", ["tool.py"]))
        self.assertEqual((self.head(), self.status()), (head, ""), "a failed trial leaves nothing behind")
        self.assertEqual(len(git(self.engine, "worktree", "list").stdout.splitlines()), 1, "the throwaway worktree gone")

    def test_detached_and_archive(self):
        self.start()
        self.release("0.2.0")
        git(self.engine, "checkout", "-q", "--detach", "v0.1.0")
        self.assertEqual(self.kind()["kind"], "detached")
        bare = os.path.join(self.tmp, "unpacked")
        os.makedirs(bare)
        with mock.patch.object(update, "ENGINE", bare):
            self.assertEqual(self.kind()["kind"], "archive")

    def test_the_lock_update_py_holds_is_handed_to_the_check(self):
        """A real child through bin/altention (as update.py runs `altention update card`): while this process holds the
        engine's git lock, the child is told it holds it (ALT_GIT_LOCK_FD, the fd passed on) and checks at once
        (not told, it waits LOCK_WAIT for a lock that never comes: the round would hang)."""
        import fcntl
        self.start()
        os.makedirs(os.path.join(self.engine, "bin"))
        shutil.copy(os.path.join(os.path.dirname(update.__file__), "..", "bin", "altention"),
                    os.path.join(self.engine, "bin", "altention"))
        self.release("0.2.0")
        with open(os.path.join(self.engine, ".git", update.LOCK_NAME), "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            r = subprocess.run([os.path.join(self.engine, "bin", "altention"), "update", "check", "--json"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=60,
                               env=dict(os.environ, ALT_GIT_LOCK_FD=str(held.fileno())), pass_fds=(held.fileno(),))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(json.loads(r.stdout)["kind"], "clean", r.stdout)

    def test_check_says_it_in_words(self):
        self.start()
        self.release("0.2.0")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(update_go.main(["check"]), 0)
        self.assertIn("這台沒有改過的東西，可以直接更新。", out.getvalue())


class Go(GoRig):
    def test_clean_goes_the_whole_way_on_the_card(self):
        self.start()
        self.release("0.2.0", ("Two.",))
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(self.ran, ["update", "install", "reconcile", "doctor"])
        self.assertIn("--after-move", self.execs[0], "the rest in the new version's own code")
        self.assertTrue(all(c[0] == "update-v0.2.0" for c in self.cards))
        self.assertTrue(self.cards[0][1].startswith("⏳ 先在旁邊試一次"))
        last = self.cards[-1][1]
        self.assertTrue(last.startswith("✅ 引擎已更新到 v0.2.0。"), last)
        self.assertIn("- Two.", last)
        self.assertEqual(self.cards[-1][2], [], "no buttons left")
        self.assertEqual(self.told, [], "no ✅ notice of update.py's own: the card says it")
        with open(os.path.join(self.state, "updated-release")) as f:
            self.assertEqual(json.load(f)["tag"], "v0.2.0", "recorded")
        self.assertFalse(os.path.exists(update_go.progress_path()))
        for c in self.cards:
            for word in ("commit", "rebase", "worktree", "HEAD"):
                self.assertNotIn(word, c[1], "plain words on the card")

    def test_a_newer_release_is_taken_and_what_was_installed_listed(self):
        """Manager 2026-10-20 (3a): v0.2.0 pressed, v0.3.0 out since: v0.3.0 taken, its points and v0.2.0's listed."""
        self.start()
        self.release("0.2.0", ("Two.",))
        self.release("0.3.0", ("Three.",))
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        last = self.cards[-1][1]
        self.assertTrue(last.startswith("✅ 引擎已更新到 v0.3.0（中間的 v0.2.0 也一起裝上了）。"), last)
        self.assertIn("你按的是 v0.2.0；已經有更新的 v0.3.0，直接換到它", last)
        self.assertIn("- Three.", last)
        self.assertIn("- Two.", last)
        self.assertNotIn("Start.", last)

    def test_edits_wait_for_a_person_and_nothing_moves(self):
        self.start()
        self.write(self.engine, "tool.py", "X = 'being edited'\n")
        self.release("0.2.0")
        head = self.head()
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.ran, [], "nothing run")
        self.assertEqual((self.head(), self.status()), (head, " M tool.py\n"))
        card_id, text, ids, buttons, details = self.cards[-1]
        self.assertTrue(text.startswith("📝 還沒更新到 v0.2.0：這台有你自己改過的檔（tool.py）"), text)
        self.assertIn("你的修改都還在", text)
        self.assertEqual(ids, ["ask", "details"])
        self.assertIn("update skill", buttons[0]["arg"])
        self.assertIn("tool.py", buttons[0]["arg"])
        self.assertIn("edits", details)

    def test_update_refused_says_why_in_plain_words(self):
        self.start()
        self.write(self.up, "broken.py", "def x(:\n")
        self.release("0.2.0")
        head = self.head()
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.head(), head)
        self.assertEqual(self.ran, ["update"])
        text, ids = self.cards[-1][1], self.cards[-1][2]
        self.assertTrue(text.startswith("❌ 還沒更新到 v0.2.0：新版本沒通過檢查"), text)
        self.assertNotIn("細節", text)
        self.assertEqual(ids, ["ask", "details"])
        self.assertEqual(self.told, [], "update.py's ⚠️ not pushed: the card says it")
        self.assertIn("update\tcheck\t", self.alerts(), "written down as always")

    def test_a_release_whose_update_go_does_not_load_is_not_taken(self):
        """The rest of go runs in the new version's update_go: one that throws when loaded never arrives."""
        self.start()
        self.write(self.up, "altention/update_go.py", "raise RuntimeError('broken on load')\n")
        self.release("0.2.0")
        head = self.head()
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual((self.head(), self.ran), (head, ["update"]))
        self.assertTrue(self.cards[-1][1].startswith("❌ 還沒更新到 v0.2.0：新版本沒通過檢查"), self.cards[-1][1])

    def test_the_git_lock_held_meanwhile_is_said_plainly(self):
        self.start()
        self.release("0.2.0")
        real = self.run_step

        def locked(argv, key, env=None):
            return (update.LOCKED, "沒有更新：git 鎖被別人拿著\nALT-UPDATE-DONE\n") if key == "update" else real(argv, key, env)
        with mock.patch.object(update_go, "run", locked):
            self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertTrue(self.cards[-1][1].startswith("❌ 這次沒有更新：引擎現在正在做別的事"), self.cards[-1][1])

    def test_a_step_after_the_move_failing_says_the_engine_moved(self):
        self.start()
        self.release("0.2.0")
        self.codes["install"] = (1, "ok core.a\nfail core.cron 寫不了排程\n")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.ran, ["update", "install"])
        text = self.cards[-1][1]
        self.assertTrue(text.startswith("❌ 引擎已經換到 v0.2.0，但「安裝新版需要的東西」這一步沒做完：寫不了排程"), text)
        self.assertEqual(self.cards[-1][2], ["ask", "details"])

    def supervisor(self, subject, during):
        """The supervisor going back on this machine while `during` runs (its trial of the new bot failed): a commit
        with `subject` on top of HEAD, as put_back makes it."""
        code = self.codes[during]

        def back():
            git(self.engine, "commit", "-q", "--allow-empty", "-m", subject)
            return code
        self.codes[during] = back

    def run_step(self, argv, key, env=None):
        got = super().run_step(argv, key, env)
        return got() if callable(got) else got

    def test_a_rollback_after_the_move_is_said_not_a_tick(self):
        """#code-review of a5ae915: the bot's trial of the new version failed, the supervisor rolled back while the
        install ran: no ✅, the steps left, said plainly with Claude's help."""
        self.start()
        self.release("0.2.0", ("Two.",))
        self.supervisor("dcbot: roll back to abcdef0 (trial failed)", "install")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.ran, ["update", "install"], "the rest not run")
        text = self.cards[-1][1]
        self.assertTrue(text.startswith("❌ 新版 v0.2.0 裝上了，但機器人試跑沒過，現在退回舊版在跑"), text)
        self.assertEqual(self.cards[-1][2], ["ask", "details"])
        self.assertFalse(any(c[1].startswith("✅") for c in self.cards))

    def test_a_step_back_found_before_the_tick(self):
        """The supervisor's step back while packages install (C-44), during the last step: looked at before the ✅."""
        self.start()
        self.release("0.2.0")
        self.supervisor("dcbot: step back to abcdef0 while packages install (1234567)", "doctor")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.ran, ["update", "install", "reconcile", "doctor"])
        self.assertTrue(self.cards[-1][1].startswith("❌ 新版 v0.2.0 裝上了，但機器人試跑沒過"), self.cards[-1][1])
        self.assertFalse(any(c[1].startswith("✅") for c in self.cards))

    def test_questions_and_doctor_are_said_not_failed(self):
        self.start()
        self.release("0.2.0")
        self.codes["reconcile"] = (0, "fill: #update\nALT-RECONCILE fill\nask: the secretary?\nALT-RECONCILE ask\n"
                                      "ask: the plan\nALT-RECONCILE ask\n")  # (setup.py reconcile --codes; words any language)
        self.codes["doctor"] = (1, "fail x\n")
        self.codes["install"] = (2, "todo core.y 要你動手\n")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0)
        last = self.cards[-1][1]
        self.assertTrue(last.startswith("✅"), last)
        self.assertIn("有 2 件事要你決定，請到 #setup 回答。", last)
        self.assertIn("系統檢查有沒過的項目", last)
        self.assertIn("安裝還有幾件事要你動手", last)

    def test_reconcile_skipped_when_the_version_has_no_setup(self):
        """A version without ops/setup.py (before S3): the reconcile step is left out, the rest done."""
        self.start()
        os.remove(os.path.join(self.up, "ops", "setup.py"))
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(self.ran, ["update", "install", "doctor"])
        self.assertTrue(self.cards[-1][1].startswith("✅ 引擎已更新到 v0.2.0"))

    def test_without_a_card_only_the_terminal(self):
        self.start()
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0"), 0)
        self.assertEqual(self.cards, [])
        self.assertIn("✅ 引擎已更新到 v0.2.0", self.out)

    def test_a_card_only_from_the_bot_machine(self):
        self.bot = False
        self.start()
        self.release("0.2.0")
        head = self.head()
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 2)
        self.assertIn("只在機器人那台", self.out)
        self.assertEqual((self.cards, self.ran, self.head()), ([], [], head))

    def test_one_go_at_a_time(self):
        self.start()
        self.release("0.2.0")
        os.makedirs(self.state, exist_ok=True)
        import fcntl
        with open(os.path.join(self.state, "update-go.lock"), "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.ran, [])
        self.assertIn("已經有一次更新正在跑", self.cards[-1][1])

    def test_already_there(self):
        self.start()
        self.assertEqual(self.go("v0.1.0", "--card", "update-v0.1.0"), 0)
        self.assertTrue(self.cards[-1][1].startswith("✅ 這台已經是 v0.1.0 了"))
        self.assertEqual(self.ran, [])

    def test_an_interrupted_go_is_taken_up_where_it_stopped(self):
        """Manager 2026-10-20: the update done, then go killed (update-go.json left, done ["update", "install"]): the
        next go does the steps left, from there, on its own card, and does not just say it is there already."""
        self.start()
        self.release("0.2.0", ("Two.",))
        self.codes["reconcile"] = (1, "沒做完：被中斷")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(update_go.read_progress()["done"], ["update", "install", "plugins"])
        self.codes["reconcile"] = (0, "都齊了\n")
        del self.ran[:], self.cards[:]
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0-again"), 0, self.out)
        self.assertEqual(self.ran, ["reconcile", "doctor"], "install not run again")
        self.assertTrue(self.cards[-1][1].startswith("✅ 引擎已更新到 v0.2.0"), self.cards[-1][1])
        self.assertEqual({c[0] for c in self.cards}, {"update-v0.2.0-again"})
        self.assertIn("上次換到 v0.2.0 之後被中斷了", self.cards[0][1])
        self.assertEqual(self.closed, [("update-v0.2.0", "這次更新被中斷了，接著做的進度在新的那張卡上。")],
                         "the interrupted card does not stay at its ⏳")
        self.assertFalse(os.path.exists(update_go.progress_path()))

    def test_killed_right_after_the_move_before_the_record_said_so(self):
        """#code-review of e3e4267: update.py moved HEAD, the go was killed before writing done ["update"]: the next go
        takes the move as done and does the rest, not "already there"."""
        self.start()
        self.release("0.2.0")
        with self.notify, redirect_stdout(io.StringIO()):
            update.main(["--release"])  # the move, as go's first step did it
        update_go.write_progress({"card": "update-v0.2.0", "asked": "v0.2.0", "tag": "v0.2.0", "start": "v0.1.0",
                                  "done": [], "notes": [], "first": "", "newer": ""})  # as go_first wrote it before
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(self.ran, ["install", "reconcile", "doctor"])
        self.assertTrue(self.cards[-1][1].startswith("✅ 引擎已更新到 v0.2.0"), self.cards[-1][1])

    def test_taken_up_on_the_same_card_or_from_a_terminal(self):
        self.start()
        self.release("0.2.0")
        self.codes["install"] = (1, "fail core.x 被中斷\n")
        self.go("v0.2.0", "--card", "update-v0.2.0")
        self.codes["install"] = (0, "ok\n")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(self.closed, [], "the same card: nothing to close")
        self.codes["install"] = (1, "fail core.x 被中斷\n")
        self.release("0.3.0")
        self.go("v0.3.0", "--card", "update-v0.3.0")
        self.codes["install"] = (0, "ok\n")
        self.assertEqual(self.go("v0.3.0"), 0, self.out)
        self.assertEqual(self.closed, [("update-v0.3.0", "這次更新被中斷了，之後在終端機接著做完。")])

    def test_a_record_that_does_not_match_is_said_and_removed(self):
        self.start()
        self.release("0.2.0")
        update_go.write_progress({"card": "update-v0.9.0", "tag": "v0.9.0", "done": ["update"], "start": "v0.1.0"})
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertIn("紀錄是 v0.9.0，這台是 v0.1.0", self.cards[0][1])
        self.assertEqual(self.closed, [("update-v0.9.0", "這次更新沒做完，已經從頭再更新一次，進度在新的那張卡上。")],
                         "the record's card closed too (#code-review of 394f260)")
        self.assertEqual(self.ran, ["update", "install", "reconcile", "doctor"], "from the start")
        self.assertTrue(self.cards[-1][1].startswith("✅ 引擎已更新到 v0.2.0"))

    def test_taken_up_then_on_to_a_newer_release(self):
        self.start()
        self.release("0.2.0")
        self.codes["install"] = (1, "fail core.x 被中斷\n")
        self.go("v0.2.0")
        self.codes["install"] = (0, "ok\n")
        self.release("0.3.0")
        del self.ran[:]
        self.assertEqual(self.go("v0.3.0"), 0, self.out)
        self.assertEqual(self.ran, ["install", "reconcile", "doctor", "update", "install", "reconcile", "doctor"])
        self.assertIn("✅ 引擎已更新到 v0.3.0", self.out)

    def test_long_text_for_claude_goes_in_a_file_in_setups_folder(self):
        arg = update_go.handed("update-v0.2.0", "x" * (update_go.ASK_INLINE + 1))
        path = arg.split("請讀 ", 1)[1].split("，", 1)[0]
        self.assertTrue(path.startswith(update_go.work_dir() + os.sep), path)
        with open(path) as f:
            self.assertEqual(len(f.read()), update_go.ASK_INLINE + 1)
        self.assertEqual(update_go.handed("update-v0.2.0", "short"), "short")


def hide_identity(case):
    """No git identity anywhere for this test: other tests may leave a ~/.gitconfig in the shared test home, and
    GIT_AUTHOR_*/GIT_COMMITTER_* may be set."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    p = mock.patch.dict(os.environ, env, clear=True)
    p.start()
    case.addCleanup(p.stop)


GoRig.no_identity = hide_identity


class SafetyNet(GoRig):
    """C-57 U3: a mark before every move to a release, undo back to it, edits kept by save once asked; nothing lost."""

    def tags(self):
        return git(self.engine, "tag", "-l", "altention/before-*").stdout.split()

    def undo(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = update_go.main(["undo"])
        self.out = out.getvalue()
        return code

    def mode(self, value):
        with open(os.path.join(self.inst, "plugins.json"), "w") as f:
            json.dump({"format": 1, "core": {"update": value}}, f)

    def test_a_mark_before_the_move_and_undo_back_to_it(self):
        self.start()
        old = self.head()
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(self.tags(), ["altention/before-v0.2.0"])
        self.assertEqual(git(self.engine, "rev-parse", "altention/before-v0.2.0").stdout.strip(), old)
        self.assertIn("引擎回到更新前", self.cards[-1][1], "the ✅ says how to go back")
        self.write(self.engine, "LICENSE-mine", "x\n")  # not tracked: never touched
        self.write(self.engine, "tool.py", git(self.engine, "show", "HEAD:tool.py").stdout)  # rewritten as it was:
        os.utime(os.path.join(self.engine, "tool.py"), (2000000000, 2000000000))  # its stat differs, its text not
        del self.ran[:]
        self.assertEqual(self.undo(), 0, self.out)
        self.assertEqual(self.head(), old)
        self.assertIn("已經回到更新前的版本（v0.1.0）", self.out)
        self.assertTrue(os.path.exists(os.path.join(self.engine, "LICENSE-mine")))
        self.assertEqual(self.tags(), [], "the mark used")
        self.assertEqual(self.ran, ["install"])
        self.assertEqual(self.undo(), 1, "nothing further back")
        self.assertIn("沒有更新前的記號", self.out)

    def test_undo_writes_the_bots_old_settings_back_first_or_does_not_go(self):
        """C-110 (manager 2026-11-03, A): the version gone back to reads the bot's old settings file alone (no
        altention/botmove.py in this rig's commits): written back from the store before, or no undo at all."""
        home = tempfile.mkdtemp(prefix="家 undo ")
        self.addCleanup(shutil.rmtree, home, True)
        env = mock.patch.dict(os.environ, {"HOME": home})
        env.start()
        self.addCleanup(env.stop)
        store = os.path.join(home, ".config", "altention", "secrets", "core")
        os.makedirs(store, mode=0o700)
        for name, value in (("discord-token", "rig-NOT-A-TOKEN.x.y"), ("owner-id", "42"), ("guild-id", "7")):
            with open(os.path.join(store, name), "w") as f:
                f.write(value)
        old_file = os.path.join(home, ".config", "dcbot", "env")
        reads = mock.patch.object(update_go.botmove, "reads_new", side_effect=lambda rev, engine=None: False)
        reads.start()  # this rig's engine is made from the real tree: every commit of it has botmove.py
        self.addCleanup(reads.stop)
        self.start()
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        head = self.head()
        with mock.patch.object(update_go.botmove, "restore_old", return_value=(False, "機器人的設定寫不回 x（OSError）")):
            self.assertEqual(self.undo(), 1)
        self.assertIn("這次先不回去，你的東西都沒動：機器人的設定寫不回 x（OSError）", self.out)
        self.assertEqual(self.head(), head, "not gone back")
        self.assertEqual(self.tags(), ["altention/before-v0.2.0"], "the mark kept")
        self.assertEqual(self.undo(), 0, self.out)
        self.assertIn(update_go.botmove.t("botmove.restored"), self.out)
        self.assertNotIn("rig-NOT-A-TOKEN", self.out)
        with open(old_file) as f:
            self.assertEqual(f.read(), "DISCORD_TOKEN=rig-NOT-A-TOKEN.x.y\nOWNER_ID=42\nGUILD_ID=7\n")
        self.assertTrue(os.path.exists(os.path.join(store, "discord-token")), "the store stays")

    def test_undo_keeps_edits_and_refuses_what_would_lose_them(self):
        self.start()
        self.write(self.up, "two.txt", "two\n")
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        new = self.head()
        self.write(self.engine, "notes.txt", "mine, after the update\n")
        self.assertEqual(self.undo(), 0, self.out)  # notes.txt the same in both: the edit comes along
        with open(os.path.join(self.engine, "notes.txt")) as f:
            self.assertEqual(f.read(), "mine, after the update\n")
        self.release("0.3.0")
        git(self.engine, "checkout", "-q", "--", "notes.txt")
        self.assertEqual(self.go("v0.3.0"), 0, self.out)
        self.write(self.engine, "two.txt", "mine\n")  # a file the version before does not have
        head = self.head()
        self.assertEqual(self.undo(), 1)
        self.assertIn("你的修改都還在", self.out)
        self.assertEqual(self.head(), head)
        with open(os.path.join(self.engine, "two.txt")) as f:
            self.assertEqual(f.read(), "mine\n")
        self.assertNotEqual(new, head)

    def test_undo_refused_after_more_changes_or_in_release_mode(self):
        self.start()
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        self.write(self.engine, "mine.txt", "x\n")
        git(self.engine, "add", "mine.txt")
        git(self.engine, "commit", "-qm", "mine after the update")
        head = self.head()
        self.assertEqual(self.undo(), 1)
        self.assertIn("直接回去會丟掉那些變動", self.out)
        self.assertEqual(self.head(), head, "the commit made since kept")
        git(self.engine, "reset", "-q", "--hard", "HEAD~1")
        self.mode("release")
        head = self.head()
        self.assertEqual(self.undo(), 1)
        self.assertIn("引擎改成只通知", self.out)
        self.assertEqual(self.head(), head)

    def test_only_the_newest_marks_kept(self):
        self.start()
        for v in ("0.2.0", "0.3.0", "0.4.0", "0.5.0"):
            self.release(v)
            self.assertEqual(self.go("v" + v), 0, self.out)
        self.assertEqual(sorted(self.tags()), ["altention/before-v0.3.0", "altention/before-v0.4.0", "altention/before-v0.5.0"])
        self.assertEqual(sorted(update.befores()), sorted(self.tags()))
        self.assertEqual(git(self.engine, "ls-remote", "--tags", "origin").stdout.count("altention/"), 0, "never pushed")

    def test_a_move_that_did_not_happen_leaves_no_mark(self):
        self.start()
        self.write(self.engine, "new.txt", "mine\n")
        self.write(self.up, "new.txt", "the engine's\n")
        self.release("0.2.0")
        with self.notify, redirect_stdout(io.StringIO()):
            update.main(["--release"])  # straight, past go's check: the fast-forward refuses
        self.assertEqual(self.tags(), [])
        self.assertEqual(update.befores(), {})

    def test_edits_kept_once_asked_then_the_update_and_back(self):
        """Decision 4: save (Claude asked first), then go takes the kept edits on top; undo goes back with them."""
        self.start()
        self.write(self.engine, "notes.txt", "mine\n")
        self.write(self.up, "other.py", "Y = 2\n")
        self.release("0.2.0")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(update_go.main(["save", "v0.2.0"]), 0)
        self.assertIn("已經把你改過的檔（notes.txt）保留下來了", out.getvalue())
        self.assertEqual(git(self.engine, "log", "-1", "--format=%s").stdout.strip(), "local edits before v0.2.0")
        self.assertEqual(self.status(), "")
        kept = self.head()
        self.assertEqual(self.kind()["kind"], "commits")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        with open(os.path.join(self.engine, "notes.txt")) as f:
            self.assertEqual(f.read(), "mine\n", "the edit there after the update")
        self.assertTrue(os.path.exists(os.path.join(self.engine, "other.py")))
        self.assertEqual(self.undo(), 0, self.out)
        self.assertEqual(self.head(), kept)
        with redirect_stdout(out):
            self.assertEqual(update_go.main(["save", "v0.2.0"]), 0)
        self.assertEqual(self.head(), kept, "nothing to keep: nothing made")

    def test_no_git_identity_asked_kept_then_updated(self):
        """#code-review-2 of 5fb6b99: a machine without a git identity (install.sh only lists it as a todo): save,
        check and go the whole way, the edit on top of the release."""
        self.start()
        for key in ("user.name", "user.email"):
            git(self.engine, "config", "--unset", key)
        git(self.engine, "config", "user.useConfigOnly", "true")
        self.no_identity()  # no guessing from the host's name either
        self.assertNotEqual(subprocess.run(["git", "-C", self.engine, "var", "GIT_AUTHOR_IDENT"], stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE).returncode, 0, "the rig has no identity")
        self.write(self.engine, "notes.txt", "mine\n")
        self.write(self.up, "other.py", "Y = 2\n")
        self.release("0.2.0")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.main(["save", "v0.2.0"]), 0)
        self.assertEqual(self.kind()["kind"], "commits")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        self.assertEqual(git(self.engine, "log", "-1", "--format=%s").stdout.strip(), "local edits before v0.2.0")
        self.assertEqual(git(self.engine, "merge-base", "--is-ancestor", "v0.2.0", "HEAD", check=False).returncode, 0)
        with open(os.path.join(self.engine, "notes.txt")) as f:
            self.assertEqual(f.read(), "mine\n")

    def test_each_kind_said_plainly_with_what_can_be_done(self):
        def card(prepare):
            self.tearDown()
            self.setUp()
            self.start()
            prepare()
            self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1, self.out)
            text = self.cards[-1][1]
            self.assertTrue(text.startswith("📝 還沒更新到 v0.2.0："), text)
            for word in ("commit", "rebase", "HEAD", "worktree", "stash", "存"):
                self.assertNotIn(word, text)
            return text, self.cards[-1][3][0]["arg"]

        def edits():
            self.write(self.engine, "tool.py", "X = 'mine'\n")
            self.release("0.2.0")

        def untracked():
            self.write(self.engine, "new.txt", "mine\n")
            self.write(self.up, "new.txt", "the engine's\n")
            self.release("0.2.0")

        def conflict():
            self.write(self.engine, "tool.py", "X = 'mine'\n")
            git(self.engine, "commit", "-qam", "my tool")
            self.release("0.2.0")

        def mixed():
            git(self.engine, "commit", "-q", "--allow-empty", "-m", "dcbot: roll back to abcdef0 (trial failed)")
            self.release("0.2.0")

        def detached():
            self.release("0.2.0")
            git(self.engine, "checkout", "-q", "--detach", "HEAD")
        for prepare, words, hint in ((edits, "這台有你自己改過的檔（tool.py）", "altention update save v0.2.0"),
                                     (untracked, "新版本要加的檔案（new.txt），這台已經有同名的檔", "altention update aside v0.2.0"),
                                     (conflict, "你自己改過的地方（tool.py），新版本也改了同一段", "問過再合"),
                                     (mixed, "這台有機器人自己退回的版本", "哪些要留"),
                                     (detached, "這台的引擎停在一個固定的版本上", "回到平常的分支")):
            with self.subTest(prepare.__name__):
                head = self.head() if os.path.isdir(self.engine) else None
                text, arg = card(prepare)
                self.assertIn(words, text)
                self.assertIn("請 Claude 幫忙", text)
                self.assertIn(hint, arg, "what Claude may do, by kind")
                self.assertEqual(self.ran, [], "nothing moved")
                del head


class Apply(GoRig):
    """C-57 U4: where this machine's commits meet the release, go makes a copy under #setup's folder stopped there;
    Claude merges in it, and apply takes it once all of it is merged, checked like any update."""

    def mine(self, rel, text, msg):
        self.write(self.engine, rel, text)
        git(self.engine, "add", rel)
        git(self.engine, "commit", "-qm", msg)

    def apply(self, version="v0.2.0"):
        out = io.StringIO()
        with redirect_stdout(out):
            code = update_go.main(["apply", version])
        self.out = out.getvalue()
        return code

    def conflicted(self):
        self.start()
        self.mine("tool.py", "X = 'mine'\n", "my tool")
        self.release("0.2.0", ("Two.",))
        head = self.head()
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1, self.out)
        copy = update_go.copy_path("v0.2.0")
        return head, copy

    def test_a_copy_to_merge_then_apply_takes_it_the_whole_way(self):
        head, copy = self.conflicted()
        self.assertTrue(copy.startswith(update_go.work_dir() + os.sep), "in #setup's folder (M0)")
        with open(os.path.join(copy, "tool.py")) as f:
            self.assertIn("<<<<<<<", f.read())
        self.assertIn(copy, self.cards[-1][3][0]["arg"], "Claude is told where")
        self.assertIn("altention update apply v0.2.0", self.cards[-1][3][0]["arg"])
        self.assertEqual((self.head(), self.status()), (head, ""), "the engine itself untouched")
        self.assertEqual(self.apply(), 1, "markers left: nothing taken")
        self.assertIn("tool.py", self.out)
        self.assertEqual(self.head(), head)
        self.write(copy, "tool.py", "X = 'merged'\n")
        del self.ran[:]
        self.assertEqual(self.apply(), 0, self.out)
        with open(os.path.join(self.engine, "tool.py")) as f:
            self.assertEqual(f.read(), "X = 'merged'\n")
        self.assertEqual(git(self.engine, "merge-base", "--is-ancestor", "v0.2.0", "HEAD", check=False).returncode, 0)
        self.assertEqual(git(self.engine, "log", "-1", "--format=%s").stdout.strip(), "my tool", "the commit kept on top")
        self.assertEqual(git(self.engine, "rev-parse", "altention/before-v0.2.0").stdout.strip(), head, "marked")
        self.assertFalse(os.path.exists(copy), "the copy gone")
        self.assertEqual(len(git(self.engine, "worktree", "list").stdout.splitlines()), 1)
        self.assertEqual(self.ran, ["install", "reconcile", "doctor"])
        self.assertTrue(self.cards[-1][1].startswith("✅ 引擎已更新到 v0.2.0"), self.cards[-1][1])
        self.assertEqual(self.cards[-1][0], "update-v0.2.0")
        self.assertIn("你的修改和新版合好了", self.cards[-2][1])

    def test_two_commits_meeting_it_are_merged_one_after_the_other(self):
        self.start()
        self.mine("tool.py", "X = 'mine 1'\n", "mine 1")
        self.mine("tool.py", "X = 'mine 2'\n", "mine 2")
        self.release("0.2.0")
        self.go("v0.2.0")
        copy = update_go.copy_path("v0.2.0")
        self.write(copy, "tool.py", "X = 'merged 1'\n")
        self.assertEqual(self.apply(), 1)
        self.assertIn("下一段還有要合的檔：tool.py", self.out)
        self.write(copy, "tool.py", "X = 'merged 2'\n")
        self.assertEqual(self.apply(), 0, self.out)
        with open(os.path.join(self.engine, "tool.py")) as f:
            self.assertEqual(f.read(), "X = 'merged 2'\n")

    def test_merged_to_what_the_release_has_leaves_nothing_of_it(self):
        self.start()
        self.mine("tool.py", "X = 'mine'\n", "mine")
        self.release("0.2.0")
        self.go("v0.2.0")
        copy = update_go.copy_path("v0.2.0")
        self.write(copy, "tool.py", "X = '0.2.0'\n")  # the release's own
        self.assertEqual(self.apply(), 0, self.out)
        self.assertEqual(self.head(), git(self.engine, "rev-parse", "v0.2.0^{commit}").stdout.strip())

    def test_no_git_identity_the_copy_and_apply_still_go(self):
        self.start()
        self.mine("tool.py", "X = 'mine'\n", "my tool")
        for key in ("user.name", "user.email"):
            git(self.engine, "config", "--unset", key)
        git(self.engine, "config", "user.useConfigOnly", "true")
        self.no_identity()
        self.release("0.2.0")
        self.go("v0.2.0")
        copy = update_go.copy_path("v0.2.0")
        with open(os.path.join(copy, "tool.py")) as f:
            self.assertIn("<<<<<<<", f.read(), "the copy stopped where they meet, not on the missing identity")
        self.write(copy, "tool.py", "X = 'merged'\n")
        self.assertEqual(self.apply(), 0, self.out)
        with open(os.path.join(self.engine, "tool.py")) as f:
            self.assertEqual(f.read(), "X = 'merged'\n")

    def test_a_fix_on_a_copy_that_is_the_release_itself_goes_on_top(self):
        """#code-review of 1cb4b97: all of this machine's commits merged down to the release (skipped), then a file
        changed in the copy: the release's own commit is not amended; the change goes on top and is taken."""
        self.start()
        self.mine("tool.py", "X = 'mine'\n", "mine")
        self.release("0.2.0")
        self.go("v0.2.0")
        copy = update_go.copy_path("v0.2.0")
        self.write(copy, "tool.py", "X = '0.2.0'\n")  # merged down to the release's own: skipped, HEAD the release
        self.write(self.engine, "tool.py", "X = 'being edited'\n")  # an edit in the engine: taking it is refused
        self.assertEqual(self.apply(), 1, self.out)
        self.assertIn("換不上", self.out)
        git(self.engine, "checkout", "-q", "--", "tool.py")
        self.write(copy, "notes.txt", "added after\n")  # changed in the copy meanwhile
        self.assertEqual(self.apply(), 0, self.out)
        release = git(self.engine, "rev-parse", "v0.2.0^{commit}").stdout.strip()
        self.assertEqual(git(self.engine, "rev-parse", "HEAD~1").stdout.strip(), release, "on top of the release, itself untouched")
        self.assertEqual(git(self.engine, "log", "-1", "--format=%s").stdout.strip(), "local edits merged into v0.2.0")
        with open(os.path.join(self.engine, "notes.txt")) as f:
            self.assertEqual(f.read(), "added after\n")

    def test_refused_without_a_copy_or_when_the_engine_moved_since(self):
        self.start()
        self.release("0.2.0")
        self.assertEqual(self.apply(), 1)
        self.assertIn("沒有 v0.2.0 的合併副本", self.out)
        head, copy = self.tearDown() or self.setUp() or self.conflicted()
        self.mine("other.txt", "x\n", "another of mine, since")
        moved = self.head()
        self.write(copy, "tool.py", "X = 'merged'\n")
        self.assertEqual(self.apply(), 1)
        self.assertIn("這份副本不能用了", self.out)
        self.assertEqual(self.head(), moved)
        self.assertFalse(os.path.exists(copy))

    def test_a_record_naming_another_folder_deletes_nothing(self):
        """#code-review of ea426b3: update-copy.json edited to name another folder: nothing taken from it, nothing
        deleted, said."""
        head, copy = self.conflicted()
        elsewhere = os.path.join(self.tmp, "someone's folder")
        os.makedirs(elsewhere)
        self.write(elsewhere, "keep.txt", "mine\n")
        with open(update_go.copy_record_path()) as f:
            rec = json.load(f)
        rec["path"] = elsewhere
        with open(update_go.copy_record_path(), "w") as f:
            json.dump(rec, f)
        self.mine("other.txt", "x\n", "since")  # HEAD moved too: the path that removes the copy
        self.assertEqual(self.apply(), 1)
        self.assertIn("合併副本的紀錄指到別的資料夾", self.out)
        self.assertTrue(os.path.exists(os.path.join(elsewhere, "keep.txt")))
        with redirect_stdout(io.StringIO()):
            self.assertFalse(update_go.remove_copy(update_go.sync.Repo(self.engine), elsewhere, "v0.2.0"))
        self.assertTrue(os.path.exists(os.path.join(elsewhere, "keep.txt")), "remove_copy itself refuses it too")

    def test_a_merge_that_does_not_load_is_not_taken(self):
        head, copy = self.conflicted()
        self.write(copy, "tool.py", "def broken(:\n")
        self.assertEqual(self.apply(), 1)
        self.assertIn("沒通過檢查", self.out)
        self.assertEqual(self.head(), head)
        self.assertTrue(os.path.isdir(copy), "kept, to fix")
        self.assertEqual(git(self.engine, "tag", "-l", "altention/before-*").stdout, "")
        self.write(copy, "tool.py", "X = 'fixed'\n")  # fixed in the copy's files only, as Claude does (no git)
        self.assertEqual(self.apply(), 0, "#code-review-2 of ea426b3: the fix counts: " + self.out)
        with open(os.path.join(self.engine, "tool.py")) as f:
            self.assertEqual(f.read(), "X = 'fixed'\n")
        self.assertEqual(git(self.engine, "log", "-1", "--format=%s").stdout.strip(), "my tool", "taken into it")
        self.assertEqual(git(self.engine, "rev-list", "--count", "v0.2.0..HEAD").stdout.strip(), "1")


class Aside(GoRig):
    """C-66: the files not tracked here with the name of one the release adds, renamed <name>.mine (asked first),
    never over anything; only those."""

    def aside(self, version="v0.2.0"):
        out = io.StringIO()
        with redirect_stdout(out):
            code = update_go.main(["aside", version])
        self.out = out.getvalue()
        return code

    def read(self, rel):
        with open(os.path.join(self.engine, rel)) as f:
            return f.read()

    def test_renamed_then_the_update_goes(self):
        self.start()
        self.write(self.engine, "new.txt", "mine\n")
        self.write(self.engine, "sub/two.txt", "mine too\n")
        self.write(self.engine, "other.txt", "not in the way\n")
        self.write(self.up, "new.txt", "the engine's\n")
        self.write(self.up, "sub/two.txt", "the engine's\n")
        self.release("0.2.0")
        self.assertEqual(self.kind()["kind"], "untracked")
        self.assertEqual(self.aside(), 0, self.out)
        self.assertIn("new.txt → new.txt.mine", self.out)
        self.assertEqual((self.read("new.txt.mine"), self.read("sub/two.txt.mine")), ("mine\n", "mine too\n"))
        self.assertFalse(os.path.exists(os.path.join(self.engine, "new.txt")))
        self.assertEqual(self.read("other.txt"), "not in the way\n", "only the ones in the way")
        self.assertEqual(self.kind()["kind"], "clean")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        self.assertEqual((self.read("new.txt"), self.read("new.txt.mine")), ("the engine's\n", "mine\n"))

    def test_never_over_anything_nor_a_name_the_release_adds(self):
        self.start()
        self.write(self.engine, "new.txt", "mine\n")
        self.write(self.engine, "new.txt.mine", "an older one of mine\n")
        self.write(self.up, "new.txt", "the engine's\n")
        self.write(self.up, "new.txt.mine.2", "the engine's, oddly\n")
        self.release("0.2.0")
        self.assertEqual(self.aside(), 0, self.out)
        self.assertEqual(self.read("new.txt.mine"), "an older one of mine\n")
        self.assertEqual(self.read("new.txt.mine.3"), "mine\n")
        self.assertFalse(os.path.exists(os.path.join(self.engine, "new.txt.mine.2")))

    def test_an_ignored_file_of_the_same_name_is_in_the_way_too(self):
        """#code-review-2 of 0196526 (manager): a file the person ignores (.git/info/exclude) with the name of one the
        release adds was overwritten by the update without a word; now check stops and aside keeps it."""
        self.start()
        with open(os.path.join(self.engine, ".git", "info", "exclude"), "a") as f:
            f.write("mine-ignored.txt\n")
        self.write(self.engine, "mine-ignored.txt", "mine\n")
        self.write(self.up, "mine-ignored.txt", "the engine's\n")
        self.release("0.2.0")
        f = self.kind()
        self.assertEqual((f["kind"], f["files"]), ("untracked", ["mine-ignored.txt"]))
        self.assertEqual(self.go("v0.2.0"), 1, "not taken over it")
        self.assertEqual(self.read("mine-ignored.txt"), "mine\n")
        self.assertEqual(self.aside(), 0, self.out)
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        self.assertEqual((self.read("mine-ignored.txt"), self.read("mine-ignored.txt.mine")), ("the engine's\n", "mine\n"))

    def test_nothing_in_the_way_nothing_done(self):
        self.start()
        self.write(self.engine, "other.txt", "x\n")
        self.release("0.2.0")
        self.assertEqual(self.aside(), 0)
        self.assertIn("不用做", self.out)
        self.assertEqual(self.read("other.txt"), "x\n")
        self.assertEqual(self.aside("v9.9.9"), 1, "a version git does not know: nothing")

    def test_claude_is_told_to_ask_then_aside(self):
        self.start()
        self.write(self.engine, "new.txt", "mine\n")
        self.write(self.up, "new.txt", "the engine's\n")
        self.release("0.2.0")
        self.go("v0.2.0", "--card", "update-v0.2.0")
        self.assertIn("altention update aside v0.2.0", self.cards[-1][3][0]["arg"])


class StepTimeout(unittest.TestCase):
    def test_a_step_taking_too_long_is_killed_with_what_it_started(self):
        """#code-review of a5ae915: install.sh's git clone or pip went on after its timeout; the whole group goes."""
        import tempfile
        import time
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        pidfile = os.path.join(tmp, "child")
        with mock.patch.object(update, "ENGINE", tmp), mock.patch.dict(update_go.TIMEOUTS, {"install": 1}):
            t = time.time()
            code, out = update_go.run(["sh", "-c", "sleep 60 & echo $! > %s; wait" % pidfile], "install")
        self.assertEqual(code, 124)
        self.assertLess(time.time() - t, 20)
        with open(pidfile) as f:
            child = int(f.read())
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(child, 9)
            self.fail("the step's own child outlived it")

    def gone(self, pid):
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.1)
        os.kill(pid, 9)
        return False

    def test_a_group_of_its_own_in_its_session_goes_too(self):
        """C-61 E2: install's external-plugin setup items run in a process group of their own (manager 2026-10-20);
        the card killing install stops them too (the session, as the supervisor kills one)."""
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        pidfile = os.path.join(tmp, "child")
        code = ("import os, subprocess, sys, time\n"
                "p = subprocess.Popen(['sleep', '60'], preexec_fn=os.setpgrp)\n"
                "open(sys.argv[1], 'w').write(str(p.pid))\n"
                "time.sleep(60)\n")
        with mock.patch.object(update, "ENGINE", tmp), mock.patch.dict(update_go.TIMEOUTS, {"install": 1}):
            rc, _ = update_go.run([sys.executable, "-c", code, pidfile], "install")
        self.assertEqual(rc, 124)
        with open(pidfile) as f:
            self.assertTrue(self.gone(int(f.read())), "the setup item's group outlived install")

    def test_one_that_left_the_session_holding_the_pipe_is_not_waited_for(self):
        """support-3: a setsid grandchild keeping stdout open must not hang go."""
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        pidfile = os.path.join(tmp, "child")
        code = ("import os, subprocess, sys, time\n"
                "p = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
                "open(sys.argv[1], 'w').write(str(p.pid))\n"
                "time.sleep(60)\n")
        t = time.time()
        with mock.patch.object(update, "ENGINE", tmp), mock.patch.dict(update_go.TIMEOUTS, {"install": 1}):
            rc, _ = update_go.run([sys.executable, "-c", code, pidfile], "install")
        self.assertEqual(rc, 124)
        self.assertLess(time.time() - t, 20)
        with open(pidfile) as f:
            os.kill(int(f.read()), 9)  # out of the session on purpose: ours to clean up here


class Others(GoRig):
    """U5: on the bot's machine, once it is updated, go takes every other machine on the list the same way (ssh),
    one after another, each a line under the card's ✅; one stopping does not stop the rest."""

    def setUp(self):
        super().setUp()
        self.machines = [("mac", {"ssh": ["mac"]}), ("nv", {"ssh": ["nv"]}), ("pi", {"ssh": ["pi"]})]
        self.said = {"mac": (0, "⏳ 先在旁邊試一次…\n✅ 引擎已更新到 v0.2.0。這版的重點：\n- x\n", "mac"),
                     "nv": (1, "⏳ 先在旁邊試一次…\n📝 還沒更新到 v0.2.0：這台有你自己改過的檔（a.py）。為了…\n", "nv"),
                     "pi": (255, "ssh: connect to host pi: No route to host", None)}
        self.asked = []

        def on_machine(m, cmd):
            self.asked.append((m["ssh"][0], cmd))
            return self.said[m["ssh"][0]]
        p = mock.patch.object(update_go, "on_machine", on_machine)
        p.start()
        self.addCleanup(p.stop)

    def test_the_others_after_this_one_each_a_line(self):
        self.start()
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual([a for a, _ in self.asked], ["mac", "nv", "pi"])
        self.assertTrue(all(c.endswith("/bin/altention update go v0.2.0") and "--card" not in c for _, c in self.asked),
                        "no card from there: only the bot's machine writes cards")
        last = self.cards[-1][1]
        self.assertTrue(last.startswith("✅ 引擎已更新到 v0.2.0"), last)
        self.assertIn("其他台：\n✅ mac：引擎已更新到 v0.2.0。\n", last)
        self.assertNotIn("這版的重點：\n📝", last)
        self.assertIn("📝 nv：還沒更新到 v0.2.0：這台有你自己改過的檔（a.py）。（到 #setup 跟 Claude 說", last)
        self.assertIn("引擎更新卡住了", last)
        self.assertIn("⚠️ pi：連不上", last)
        self.assertTrue(any("⏳ mac：更新中…" in c[1] for c in self.cards), "each going said on the card")

    def test_another_machines_card_in_english_is_cut_at_its_first_sentence(self):
        """C-117 2b: a machine whose installation speaks en says its card in en: its result is its first sentence
        there too, not all of it with the notes after."""
        self.assertEqual(update_go.verdict(0, "✅ The engine is at v0.2.0. What is new:\n- x\n"),
                         ("ok", "The engine is at v0.2.0."))
        self.assertEqual(update_go.verdict(0, "✅ 引擎已更新到 v0.2.0。這版的重點：\n- x\n"), ("ok", "引擎已更新到 v0.2.0。"))
        self.assertEqual(update_go.verdict(0, "✅ at v0.2.0")[1], "at v0.2.0", "no end: all of it")

    def test_this_one_stopping_takes_no_other(self):
        self.start()
        self.write(self.engine, "tool.py", "X = 'mine'\n")
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        self.assertEqual(self.asked, [])

    def test_not_the_bot_machine_leads_none(self):
        """go run on another machine (as the bot's machine runs it there, or a person in a terminal) takes no other."""
        self.bot = False
        self.start()
        self.release("0.2.0")
        self.assertEqual(self.go("v0.2.0"), 0, self.out)
        self.assertEqual(self.asked, [])

    def test_an_engine_too_old_for_update_go_updates_the_old_way(self):
        self.machines = [("mac", {"ssh": ["mac"]})]
        self.said["mac"] = (2, "altention (short: alt): one entry point for the whole system. …", "mac")
        calls = []

        def on_machine(m, cmd):
            calls.append(cmd)
            return (2, self.said["mac"][1], "mac") if "update go" in cmd else (0, "ok", "mac")
        with mock.patch.object(update_go, "on_machine", on_machine):
            self.start()
            self.release("0.2.0")
            self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertIn("python3 altention/update.py --release && ./install.sh", calls[-1])
        self.assertIn("✅ mac：已更新（那台的引擎較舊", self.cards[-1][1])


class WhoIsTheBots(unittest.TestCase):
    """U5 (manager 2026-10-20): the bot's machine is the list's dcbot entry, this one only by name; "local" says how
    it is reached, not who it is. A list that does not know this machine's name: no cards, no leading."""

    def ask(self, me, listed, known):
        with mock.patch.object(update_go.config, "bot_machine", lambda: listed), \
                mock.patch.object(update_go.config, "known_here", lambda: known), \
                mock.patch.object(update_go.config, "inventory", lambda: {"machines": {"a": {}, "b": {}}}):
            return update_go.bot_machine_here(), update_go.bot_elsewhere()

    def test_by_name_and_unknown_names(self):
        self.assertEqual(self.ask("a", ("a", {}, True), True), (True, False))
        self.assertEqual(self.ask("b", ("a", {}, False), True), (False, True))
        self.assertEqual(self.ask("x", ("a", {}, True), False), (False, False), "not known: neither, the notice in words")


class NewCard(GoRig):
    """update.py's 🆕 in notify mode: a card from the bot's machine (altention update card), words elsewhere."""

    def setUp(self):
        super().setUp()
        chosen = mock.patch.object(update, "chosen", lambda: True)  # (C-224's lines while none is chosen: their own test)
        chosen.start()
        self.addCleanup(chosen.stop)
        self.told_cards = []

    def fake_run(self, argv, *a, **k):
        if argv and str(argv[0]).endswith("altention") and argv[1:3] == ["update", "settle"]:
            with redirect_stdout(io.StringIO()):
                code = update_go.main(argv[1:][1:])
            self.settled = getattr(self, "settled", []) + [argv[-1]]
            return subprocess.CompletedProcess(argv, code, "")
        if argv and str(argv[0]).endswith("altention") and argv[1:3] == ["update", "card"]:
            with mock.patch.dict(os.environ, {"ALT_GIT_LOCK_FD": (k.get("env") or {}).get("ALT_GIT_LOCK_FD", "")}), \
                    redirect_stdout(io.StringIO()):
                code = update_go.main(argv[1:][1:])
            self.told_cards.append(argv[-1])
            return subprocess.CompletedProcess(argv, code, "")
        return super().fake_run(argv, *a, **k)

    def available(self):
        with open(os.path.join(self.state, "update-available")) as f:
            return json.load(f)

    def test_the_bot_machine_posts_a_card_with_the_buttons(self):
        self.start()
        self.round()
        self.release("0.2.0", ("Two.",), "Run install.sh.")
        self.round()
        self.assertEqual(self.told, [], "no 🆕 in words")
        card_id, text, ids, buttons, details = self.cards[-1]
        self.assertEqual(card_id, "update-v0.2.0")
        self.assertTrue(text.startswith("🆕 有新版本 v0.2.0 可以更新（這台現在是 v0.1.0）。"), text)
        self.assertIn("- Two.", text)
        self.assertIn("這台沒有改過的東西，可以直接更新。", text)
        self.assertEqual(ids, ["go", "later", "details"])
        self.assertEqual(buttons[0]["arg"], "v0.2.0")
        self.assertIn("Run install.sh.", details)
        self.assertEqual(self.available()["told"], "v0.2.0")
        self.round()
        self.assertEqual(len(self.cards), 1, "once per release")
        self.release("0.3.0", ("Three.",))
        self.round()
        self.assertEqual(self.cards[-1][0], "update-v0.3.0")
        self.assertEqual([c[0] for c in self.closed], ["update-v0.2.0"], "the older card closed")
        self.assertIn("v0.3.0", self.closed[0][1])

    def test_a_terminal_update_closes_the_card_it_made_out_of_date_c230(self):
        """v0.8.0 C5 real test: update.py --release in a terminal left the 🆕 card saying the old version, with its
        更新 button. Now the card of the release this machine runs (or an older one) is closed, its record dropped;
        a card for a newer release stays."""
        self.start()
        self.round()
        self.release("0.2.0", ("Two.",))
        self.round()
        self.assertEqual(self.cards[-1][0], "update-v0.2.0")
        self.assertEqual(update_go.last_card(), "update-v0.2.0")
        with self.notify, redirect_stdout(io.StringIO()):
            update.main(["--release"])
        self.assertEqual(self.settled, ["v0.2.0"])
        self.assertEqual([c[0] for c in self.closed], ["update-v0.2.0"])
        self.assertIn("v0.2.0", self.closed[0][1])
        self.assertIsNone(update_go.last_card(), "the record of the card dropped with it")
        self.assertEqual(len([t for t in self.told if "已更新到 v0.2.0" in t]), 1, "the notice that it was updated still goes out")

    def test_settle_leaves_a_newer_card_and_no_card_alone_c230(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle("v0.2.0"), 0)
        self.assertEqual(self.closed, [])
        update_go.write_card_state({"id": "update-v0.3.0"})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle("v0.2.0"), 0)
        self.assertEqual(self.closed, [])
        self.assertEqual(update_go.last_card(), "update-v0.3.0")
        update_go.write_card_state({"id": "update-v0.1.0-ab12cd34", "base": "update-v0.1.0"})  # a plugins' card of an older one
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle("v0.2.0"), 0)
        self.assertEqual([c[0] for c in self.closed], ["update-v0.1.0-ab12cd34"])
        self.assertIsNone(update_go.last_card())

    def test_a_terminal_update_by_a_version_without_c230_is_settled_at_the_next_round_c257(self):
        """v0.8.1 C5 real test: update.py --release of v0.8.0 (no settle of its own) wrote v0.8.1 down and closed
        nothing; v0.8.1's rounds saw no change, so the card stayed with its 更新 button. Now every round settles a
        card for the release this machine runs or an older one, and the 更新 left on it does nothing meanwhile."""
        self.start()
        self.round()
        self.release("0.2.0", ("Two.",))
        self.round()
        self.assertEqual(update_go.last_card(), "update-v0.2.0")
        with mock.patch.object(update, "settle_card", lambda now: None), mock.patch.object(update, "settle_stale", lambda rnd: None), \
                self.notify, redirect_stdout(io.StringIO()):
            update.main(["--release"])  # (as the old version's update.py did it)
        self.assertEqual(git(self.engine, "describe", "--tags", "--exact-match", "HEAD").stdout.strip(), "v0.2.0")
        self.assertEqual(self.closed, [])
        self.round()
        self.assertEqual([c[0] for c in self.closed], ["update-v0.2.0"], "closed at the next round, mode notify")
        self.assertIn("不是從這張卡更新的", self.closed[0][1])
        self.assertIsNone(update_go.last_card())
        self.round()
        self.assertEqual(len(self.closed), 1, "once")
        head = git(self.engine, "rev-parse", "HEAD").stdout
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)  # its 更新, pressed before it closed
        self.assertEqual(self.cards[-1][1], "✅ 這台已經是 v0.2.0 了，不用再更新。")
        self.assertEqual(self.cards[-1][2], [], "no button left")
        self.assertEqual(git(self.engine, "rev-parse", "HEAD").stdout, head, "it did nothing")
        self.assertNotIn("update", self.ran)

    def test_the_old_card_pressed_before_any_round_does_nothing_and_is_not_closed_again_c257(self):
        self.start()
        self.round()
        self.release("0.2.0", ("Two.",))
        self.round()
        with mock.patch.object(update, "settle_card", lambda now: None), mock.patch.object(update, "settle_stale", lambda rnd: None), \
                self.notify, redirect_stdout(io.StringIO()):
            update.main(["--release"])
        head = git(self.engine, "rev-parse", "HEAD").stdout
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(self.cards[-1][1], "✅ 這台已經是 v0.2.0 了，不用再更新。")
        self.assertEqual(git(self.engine, "rev-parse", "HEAD").stdout, head, "it did nothing")
        self.assertNotIn("update", self.ran)
        self.assertTrue(update_go.card_state().get("pressed"), "the press said it on the card: marked")
        self.round()
        self.assertEqual(self.closed, [], "its ✅ is not written over")

    def test_which_cards_are_out_of_date_c257(self):
        """A card for the plugins alone posted on this release stays at every round; a card posted by a version
        before C-257 (no engine written) for the release this machine runs is the engine's, out of date."""
        ood = update.out_of_date
        self.assertTrue(ood({"id": "update-v0.1.0"}, "v0.2.0"))
        self.assertTrue(ood({"id": "update-v0.2.0"}, "v0.2.0"), "no engine: posted by an older version, the engine's card")
        self.assertTrue(ood({"id": "update-v0.2.0-ab12cd34", "engine": "v0.1.0"}, "v0.2.0"))
        self.assertFalse(ood({"id": "update-v0.2.0-ab12cd34", "engine": "v0.2.0"}, "v0.2.0"), "the plugins alone, posted here")
        self.assertFalse(ood({"id": "update-v0.3.0", "engine": "v0.2.0"}, "v0.2.0"), "a newer release")
        self.assertFalse(ood({"id": "update-v0.2.0", "stuck": 1}, "v0.2.0"))
        self.assertFalse(ood({"id": "update-v0.2.0", "pressed": 1}, "v0.2.0"))
        self.assertFalse(ood({"id": "update-v0.2.0"}, None))
        self.assertFalse(ood({"id": "files-x"}, "v0.2.0"))
        self.assertFalse(ood({}, "v0.2.0"))
        update_go.write_card_state({"id": "update-v0.2.0-ab12cd34", "engine": "v0.2.0"})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle("v0.2.0"), 0)
        self.assertEqual(self.closed, [])
        self.assertEqual(update_go.last_card(), "update-v0.2.0-ab12cd34")

    def test_a_pressed_card_is_not_settled_after_its_go_c257(self):
        """The card 更新 was pressed on says what its go did: no round (nor the bot's start) closes it afterwards as
        "not updated from this card"; neither while a go is running."""
        self.start()
        self.round()
        self.release("0.2.0", ("Two.",))
        self.round()
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
        self.assertEqual(git(self.engine, "describe", "--tags", "--exact-match", "HEAD").stdout.strip(), "v0.2.0")
        self.assertTrue(update_go.card_state().get("pressed"), "the pressed card marked by its go")
        self.round()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle(), 0)
        self.assertEqual(self.closed, [])
        update_go.write_card_state({"id": "update-v0.2.0"})  # (not pressed) a go of another press still at work
        update_go.write_progress({"version": "v0.2.0", "card": "update-v0.2.1"})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle(), 0)
        self.assertEqual(self.closed, [], "a go at work owns its card")
        os.remove(update_go.progress_path())
        with open(os.path.join(update_go.state_dir(), "update-go.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(update_go.settle(), 0)
        self.assertEqual(self.closed, [], "nor while its lock is held")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle(), 0)  # no release given: the one HEAD has (the bot at its start)
        self.assertEqual([c[0] for c in self.closed], ["update-v0.2.0"])

    def new_card(self, tag):
        git(self.engine, "fetch", "-q", "--tags")  # (as update.py's round has just done)
        with redirect_stdout(io.StringIO()) as out:
            code = update_go.new_card(tag, if_new=True)
        self.out = out.getvalue()
        return code

    def test_a_press_that_did_not_update_gets_a_new_card_once_the_cause_is_gone(self):
        """11-02 real test (v0.5.1 low, #release's words): the pressed card keeps only the help buttons, and the same
        card id was never posted again; its words said 再按一次更新 with no 更新 left."""
        self.start()
        self.round()
        self.write(self.engine, "new.txt", "mine\n")
        self.write(self.up, "new.txt", "the engine's\n")
        self.release("0.2.0")
        self.round()
        self.assertEqual(self.cards[-1][0], "update-v0.2.0")
        self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 1)
        card_id, text, ids = self.cards[-1][:3]
        self.assertEqual((card_id, ids), ("update-v0.2.0", ["ask", "details"]))
        self.assertIn("把那個檔改名或移走，下一輪檢查沒問題了，會貼一張可以按「更新」的新卡", text)
        posted = len(self.cards)
        self.assertEqual(self.new_card("v0.2.0"), 0)
        self.assertEqual(len(self.cards), posted, "the file still there: not posted")
        self.assertIn("原因還在（untracked）", self.out)
        os.remove(os.path.join(self.engine, "new.txt"))
        self.assertEqual(self.new_card("v0.2.0"), 0)
        card_id, text, ids = self.cards[-1][:3]
        self.assertTrue(card_id.startswith("update-v0.2.0-r"), card_id)
        self.assertEqual(ids, ["go", "later", "details"])
        self.assertIn("這台沒有改過的東西，可以直接更新。", text)
        self.assertEqual(self.closed, [("update-v0.2.0", "上次沒更新成的原因已經排除了，請看下面那張新卡。")])
        self.assertEqual(self.new_card("v0.2.0"), 0)
        self.assertEqual(len(self.cards), posted + 1, "once: the new card stands for the same one")
        self.assertEqual(self.go("v0.2.0", "--card", card_id), 0, self.out)
        self.release("0.3.0")
        self.round()
        self.assertEqual(self.cards[-1][0], "update-v0.3.0")
        self.assertEqual(self.closed[-1][0], card_id, "the posted-again card closed like any other")

    def test_a_press_on_an_older_card_marks_nothing(self):
        self.start()
        self.round()
        self.write(self.engine, "tool.py", "X = 'being edited'\n")
        self.release("0.2.0")
        self.round()
        update_go.mark_stuck("update-v0.1.9")
        self.assertFalse(update_go.stuck_card(), "not the card posted last")
        update_go.mark_stuck("update-v0.2.0")
        self.assertTrue(update_go.stuck_card())

    def test_edits_said_plainly_on_the_card(self):
        self.start()
        self.round()
        self.write(self.engine, "tool.py", "X = 'being edited'\n")
        self.release("0.2.0")
        self.round()
        text = self.cards[-1][1]
        self.assertIn("這台有你自己改過的檔，按「更新」會請 Claude 帶你處理，不會直接換。", text)
        self.assertNotIn("tool.py", text, "the file named under 看要做什麼")
        self.assertIn("tool.py", self.cards[-1][4])

    def test_only_the_bot_machine_tells_a_new_release(self):
        """U5: the list names another machine as the bot's: this one tells nothing (that machine's card does)."""
        self.start()
        self.round()
        self.bot, self.elsewhere = False, True
        self.release("0.2.0")
        self.round()
        self.assertEqual((self.cards, self.told), ([], []))
        self.assertEqual(self.available()["told"], "v0.2.0", "not tried again every round")

    def main_round(self, told):
        """update.py's whole round (main), plugins_round standing in: it told `told` (what its card had on it)."""
        with self.notify, mock.patch.object(update, "plugins_round_here", lambda: True), \
                mock.patch.object(update, "plugins_round", lambda started, tell=None: self.tells.append(tell) or told), \
                redirect_stdout(io.StringIO()):
            return update.main([])

    def test_the_release_told_on_the_plugins_rounds_card_else_as_before(self):
        """Manager 2026-10-20: one card a round. notify leaves the release for plugins_round's card (with the plugins
        on it); that round not telling it (timed out, failed, a go running), the engine's card as before."""
        self.tells = []
        self.start()
        self.round()
        self.release("0.2.0")
        self.main_round(set())
        self.assertEqual(self.tells, ["v0.2.0"])
        self.assertEqual([c[0] for c in self.cards], ["update-v0.2.0"], "not told there: the engine's card")
        self.assertEqual(self.available()["told"], "v0.2.0")
        self.main_round(set())
        self.assertEqual(self.tells[-1], None, "told: not left for the next round")
        self.release("0.3.0")
        self.main_round({"v0.3.0"})
        self.assertEqual(len(self.cards), 1, "on plugins_round's card: no second one")
        self.assertEqual(self.available()["told"], "v0.3.0")

    def test_no_bot_known_or_a_card_that_fails_the_notice_in_words(self):
        self.start()
        self.round()
        self.bot = False
        self.release("0.2.0")
        self.round()
        self.assertEqual(self.cards, [])
        self.assertEqual(len(self.told), 1)
        self.assertTrue(self.told[0].startswith("🆕 有新版本 v0.2.0"))
        self.bot = True

        def fails(*a, **k):
            raise cards.CardError("送不出去")
        self.release("0.3.0")
        with mock.patch.object(update_go.cards, "show", fails):
            self.round()
        self.assertEqual(len(self.told), 2, "the card not out: the notice in words")
        self.assertTrue(self.told[1].startswith("🆕 有新版本 v0.3.0"))


if __name__ == "__main__":
    unittest.main()


PLUGIN = {"format": 1, "name": "demo", "title": "L", "description": "d", "machines": "all",
          "setup": [{"name": "tools", "run": "test ! -f broken.flag && echo tools >> \"$HOME/plugin-ran.txt\""}]}


class Plugins(GoRig):
    """C-61 E3: plugins on the same 🆕 card as the engine; 更新 moves those that can go, after the engine, and writes
    the instance; the rest wait for a person (altention update plugin); undo takes them back."""

    def setUp(self):
        super().setUp()
        chosen = mock.patch.object(update, "chosen", lambda: True)  # (C-224's lines while none is chosen: their own test)
        chosen.start()
        self.addCleanup(chosen.stop)
        self.root = os.path.join(self.tmp, "root")
        self.work = os.path.join(self.tmp, "demo-work")
        self.src = os.path.join(self.tmp, "demo.git")
        for p in (mock.patch.dict(os.environ, {"ALT_ROOT": self.root}),
                  mock.patch.object(update, "send", lambda text, channel=None: self.sent.append(text) or True)):
            p.start()
            self.addCleanup(p.stop)
        self.sent = []
        host = os.path.join(os.path.expanduser("~"), ".config", "altention", "host")
        os.makedirs(os.path.dirname(host), exist_ok=True)
        with open(host, "w") as f:
            f.write("lap\n")
        self.addCleanup(os.remove, host)
        with open(os.path.join(self.inst, "machines.json"), "w") as f:
            json.dump({"format": 1, "machines": {"lap": {"ssh": ["local"], "roles": ["dcbot"]}}}, f)
        os.makedirs(self.work)
        git(self.work, "init", "-q")
        self.plugin_release("v0.1.0", PLUGIN)
        git(self.tmp, "clone", "-q", "--bare", self.work, self.src)
        self.declare("v0.1.0")
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "start"]):
            git(self.inst, *args)
        self.assertEqual(update_go.plugin_update.ensure("demo", self.entry())[0], "made")

    def plugin_release(self, tag, d, point="More here.", files=()):
        self.write(self.work, "plugin.json", json.dumps(d))
        for name, text in files:
            self.write(self.work, name, text)
        self.write(self.work, "CHANGELOG.md", "# Changelog\n\n## %s — 2026-10-20\n\n### For people\n\n- **%s** More.\n"
                   % (tag, point))
        git(self.work, "add", "-A")
        git(self.work, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", tag)
        git(self.work, "tag", tag)
        if os.path.isdir(self.src):
            git(self.work, "push", "-q", self.src, "HEAD:refs/heads/main", tag)

    def entry(self, version=None, **more):
        return dict({"source": self.src, "version": version or self.version()}, **more)

    def declare(self, version, **more):
        with open(os.path.join(self.inst, "plugins.json"), "w") as f:
            json.dump({"format": 1, "core": {"update": "notify"},
                       "plugins": {"demo": dict({"source": self.src, "version": version}, **more)}}, f)

    def version(self):
        with open(os.path.join(self.inst, "plugins.json")) as f:
            return json.load(f)["plugins"]["demo"]["version"]

    def at(self):
        return git(update_go.plugin_update.folder_of("demo"), "describe", "--tags").stdout.strip()

    def committed(self):
        return git(self.inst, "status", "--porcelain").stdout == "" and \
            "plugins: demo" in git(self.inst, "log", "-1", "--format=%s").stdout

    def card(self, tag, if_new=False):
        git(self.engine, "fetch", "-q", "--tags")  # as update.py's round has just done
        update_go.offers(fetch=True)  # the mirror as plugins_round's fetch leaves it
        with redirect_stdout(io.StringIO()) as out:
            code = update_go.new_card(tag, if_new)
        self.out = out.getvalue()
        return code

    def cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = update_go.main(list(argv))
        self.out = out.getvalue()
        return code

    def test_one_card_for_the_engine_and_a_plugin_and_go_moves_both(self):
        self.start()
        self.release("0.2.0", ("Two.",))
        self.plugin_release("v0.2.0", PLUGIN, "Point two.")
        self.assertEqual(self.card("v0.2.0"), 0, self.out)
        card_id, text, ids, buttons, details = self.cards[-1]
        self.assertRegex(card_id, r"^update-v0\.2\.0-[0-9a-f]{8}$")
        self.assertTrue(text.startswith("🆕 有新版本 v0.2.0 可以更新"), text)
        self.assertIn("這台沒有改過的東西，可以直接更新。\n\n插件 demo：v0.1.0 → v0.2.0\n・**Point two.**", text)
        self.assertEqual(ids, ["go", "later", "details"], "nothing waits for a person")
        self.assertIn("插件 demo：v0.1.0 → v0.2.0；檢查：clean", details)
        self.assertEqual(self.card("v0.2.0", if_new=True), 0)
        self.assertEqual(len(self.cards), 1, "the same set: not posted again")
        self.assertEqual(self.go("v0.2.0", "--card", card_id), 0, self.out)
        self.assertEqual(self.ran, ["update", "install", "reconcile", "doctor"])
        last = self.cards[-1][1]
        self.assertTrue(last.startswith("✅ 引擎已更新到 v0.2.0。"), last)
        self.assertIn("插件：\n✅ 插件 demo：v0.1.0 → v0.2.0", last)
        self.assertEqual((self.at(), self.version(), self.committed()), ("v0.2.0", "v0.2.0", True))
        self.assertEqual(update_go.plugin_moves()[-1]["mark"], "altention/before-v0.2.0")
        self.assertEqual(self.cli("undo"), 0, self.out)
        self.assertIn("插件退回了：demo v0.1.0。", self.out)
        self.assertEqual((self.at(), self.version()), ("v0.1.0", "v0.1.0"), "undo takes the plugin back with the engine")
        self.assertEqual(update_go.plugin_moves(), [])

    def test_plugins_alone_a_card_and_go_from_the_plugins_step(self):
        self.start()
        self.plugin_release("v0.2.0", PLUGIN)
        self.assertEqual(self.card("v0.1.0"), 0, self.out)
        card_id, text, ids, buttons, _ = self.cards[-1]
        self.assertTrue(text.startswith("🆕 有插件的新版本可以更新（引擎已經是最新的 v0.1.0）。"), text)
        self.assertEqual((ids[0], buttons[0]["arg"]), ("go", "v0.1.0"), "the bot's update_go takes a version: this one")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update_go.settle(), 0)  # (as every round and the bot's start do, C-257)
        self.assertEqual(self.closed, [], "a card for the plugins alone on this release is not out of date")
        self.assertEqual(self.go("v0.1.0", "--card", card_id), 0, self.out)
        self.assertEqual(self.ran, ["reconcile", "doctor"], "no engine step")
        self.assertNotIn("換到新版", "\n".join(c[1] for c in self.cards if c[1].startswith("⏳ 正在更新插件")))
        self.assertTrue(self.cards[-1][1].startswith("✅ 插件更新好了（引擎已經是最新的 v0.1.0）：\n✅ 插件 demo"), self.cards[-1][1])
        self.assertEqual(self.version(), "v0.2.0")
        self.assertEqual(self.cli("undo"), 0, self.out)
        self.assertIn("插件退回了：demo v0.1.0", self.out)
        self.assertEqual((self.at(), self.version()), ("v0.1.0", "v0.1.0"))

    def test_plugins_alone_not_moved_the_card_comes_again(self):
        """Only plugins on the card, 更新 pressed, none moved: the card is marked, and posted again (a card of its
        own) once a plugin can go; not while the cause is there (manager 11-20: else the person is never told)."""
        self.start()
        self.plugin_release("v0.2.0", PLUGIN)
        self.assertEqual(self.card("v0.1.0"), 0, self.out)
        card_id = self.cards[-1][0]
        with mock.patch.object(update_go, "plugins_step", lambda v, d: (1, ["❌ 插件 demo：這次拿不到這一版"])):
            self.assertEqual(self.go("v0.1.0", "--card", card_id), 0, self.out)
        self.assertTrue(self.cards[-1][1].startswith("📝 插件這次沒有換"), self.cards[-1][1])
        self.assertTrue(update_go.stuck_card())
        n = len(self.cards)
        def unreachable(got, now):
            for o in got:
                o["check"] = {"kind": "unreachable", "why": "拿不到"}
            return got
        with mock.patch.object(update_go, "checked", unreachable):
            self.assertEqual(self.card("v0.1.0", if_new=True), 0, self.out)
        self.assertEqual((len(self.cards), update_go.stuck_card()), (n, True), "the cause still there: not again")
        self.assertEqual(self.card("v0.1.0", if_new=True), 0, self.out)
        self.assertEqual(self.cards[n][0][:len(card_id) + 2], card_id + "-r", "posted again, a card of its own")
        self.assertFalse(update_go.stuck_card())

    def test_plugins_alone_moved_no_mark(self):
        self.start()
        self.plugin_release("v0.2.0", PLUGIN)
        self.assertEqual(self.card("v0.1.0"), 0, self.out)
        self.assertEqual(self.go("v0.1.0", "--card", self.cards[-1][0]), 0, self.out)
        self.assertFalse(update_go.stuck_card())

    def test_a_pinned_engine_moves_the_plugins_that_fit_it(self):
        """E3 (manager 11-02): the engine pinned (detached), a new engine out: the card checks plugins against the
        engine it stays on; one whose uses fit goes with 更新 (the plugins alone, the engine not moved), one without
        uses waits, said as the pin with where to ask."""
        self.start()
        self.release("0.2.0")
        git(self.engine, "checkout", "-q", "--detach", "v0.1.0")
        self.plugin_release("v0.2.0", dict(PLUGIN, engine=">=0.2.0", uses={"dc.post": 1}), "Fits.")
        self.assertEqual(self.card("v0.2.0"), 0, self.out)
        card_id, text, ids, _, details = self.cards[-1]
        self.assertIn("按「更新」只換下面可以換的插件", text)
        self.assertIn("插件 demo：v0.1.0 → v0.2.0", text)
        self.assertEqual(ids, ["go", "later", "details"])
        self.assertEqual(self.go("v0.2.0", "--card", card_id), 0, self.out)
        self.assertEqual(self.ran, ["reconcile", "doctor"], "no engine step")
        self.assertTrue(self.cards[-1][1].startswith("✅ 插件更新好了（引擎停在固定的版本 v0.1.0）"), self.cards[-1][1])
        self.assertEqual((self.at(), self.version()), ("v0.2.0", "v0.2.0"))
        self.assertEqual(git(self.engine, "describe", "--tags").stdout.strip(), "v0.1.0", "the engine stays")

    def test_a_pinned_engine_posts_a_stuck_card_again_when_a_plugin_can_go(self):
        """#code-review of ded99f26: a card pressed and not updated, on a pinned engine with a newer engine out, is
        posted again once a plugin can go (更新 takes the plugins alone): its "detached" is not what stops it."""
        self.start()
        self.release("0.2.0")
        git(self.engine, "checkout", "-q", "--detach", "v0.1.0")
        self.plugin_release("v0.2.0", dict(PLUGIN, engine=">=0.2.0", uses={"dc.post": 1}), "Fits.")
        self.assertEqual(self.card("v0.2.0"), 0, self.out)
        first = self.cards[-1][0]
        update_go.mark_stuck(first)
        self.assertEqual(self.card("v0.2.0", if_new=True), 0, self.out)
        self.assertEqual(len(self.cards), 2, self.out)
        self.assertTrue(self.cards[-1][0].startswith(first + "-r"), self.cards[-1][0])

    def test_a_pinned_engine_and_a_plugin_without_uses(self):
        self.start()
        git(self.engine, "checkout", "-q", "--detach", "v0.1.0")
        self.plugin_release("v0.2.0", dict(PLUGIN, engine=">=0.2.0"), "No uses.")
        self.assertEqual(self.card("v0.1.0"), 0, self.out)
        card_id, text, ids, _, _ = self.cards[-1]
        self.assertTrue(text.startswith("🆕 有插件的新版本可以更新（引擎停在固定的版本 v0.1.0，不會自己更新）。"), text)
        self.assertIn("要新版引擎，引擎現在停在固定版本", text)
        self.assertIn("引擎停在固定版本了，幫我接回去", text)
        self.assertEqual(ids, ["later", "details", "ask"], "nothing goes: no 更新")
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 1, self.out)
        self.assertIn("要新版引擎，引擎現在停在固定版本", self.out)
        self.assertEqual(self.version(), "v0.1.0")

    def test_nothing_new_no_card(self):
        self.start()
        self.assertEqual(self.card("v0.1.0"), 0)
        self.assertEqual(self.cards, [])

    def test_one_that_does_more_waits_then_update_plugin_takes_it(self):
        self.start()
        self.plugin_release("v0.2.0", dict(PLUGIN, schedules=[{"name": "practice", "when": {"at": "13:00"},
                                                               "do": {"message": "練習"}}]))
        self.assertEqual(self.card("v0.1.0"), 0, self.out)
        _, text, ids, buttons, _ = self.cards[-1]
        self.assertIn("插件 demo：v0.1.0 → v0.2.0（不會跟著「更新」一起換：新版會在這台多做一些事", text)
        self.assertEqual(ids, ["later", "details", "ask"], "no 更新: nothing would go by itself")
        self.assertIn("新的排程 practice：每天 13:00", buttons[-1]["arg"])
        self.assertIn("altention update plugin demo v0.2.0", buttons[-1]["arg"])
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 0, self.out)
        self.assertIn("插件 demo 已經換到 v0.2.0", self.out)
        self.assertEqual((self.at(), self.version(), self.committed()), ("v0.2.0", "v0.2.0", True))
        self.assertEqual(self.ran, ["install"], "6b: only a schedule more: no second question, install at once")
        self.assertIn("這台已經跑完一次安裝，新版多的（新的排程 practice：每天 13:00）裝好了。", self.out)
        self.assertNotIn("要跑一次安裝", self.out, "no other machine on the list")
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 0)
        self.assertIn("已經是 v0.2.0 了", self.out)

    def test_a_new_hook_asked_then_install_here_and_the_others_named(self):
        """6b (manager 11-02): a release that adds a hook moves only with --hooks-ok; then install here, said as it
        went, and each other machine it runs on named with its apply line (core.auto_apply never writes)."""
        with open(os.path.join(self.inst, "machines.json"), "w") as f:
            json.dump({"format": 1, "machines": {"lap": {"ssh": ["local"], "roles": ["dcbot"]},
                                                 "far": {"ssh": ["far"], "roles": []}}}, f)
        self.start()
        self.plugin_release("v0.2.0", dict(PLUGIN, hooks=[{"event": "Stop", "command": "{python} {plugin}/h.py"}]))
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0", "--anyway"), 1, self.out)
        self.assertIn("多了會看到你對話內容的東西（hook Stop）", self.out, "--anyway is not a yes to a hook")
        self.assertEqual(self.at(), "v0.1.0")
        self.codes["install"] = (1, "ok core.a\nfail core.cron 寫不了排程\n")
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0", "--hooks-ok"), 1, self.out)
        self.assertEqual((self.at(), self.version()), ("v0.2.0", "v0.2.0"), "moved; the install is what failed")
        self.assertIn("這台的安裝沒跑完（結束碼 1），新版多的可能還沒裝上：\nok core.a\nfail core.cron 寫不了排程", self.out)
        self.assertIn("- far 要跑一次安裝：python3 ~/altention/engine/ops/apply.py far", self.out)
        self.assertNotIn("- lap 要跑", self.out)
        self.declare("v0.1.0")
        self.plugin_release("v0.3.0", dict(PLUGIN, hooks=[{"event": "Stop", "command": "{python} {plugin}/h.py"}]), "Three.")
        self.codes["install"] = (2, "ok core.a\ntodo core.git-user 設定 git 使用者\n")
        self.assertEqual(self.cli("plugin", "demo", "v0.3.0", "--hooks-ok"), 0, self.out)  # 2: done, a person's to-do
        self.assertIn("裝好了；另外有要你處理的事：\nok core.a\ntodo core.git-user 設定 git 使用者", self.out)
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0", "--hooks-ok", "--hooks-ok"), 2, "a flag twice: usage")

    def test_a_new_rewrite_or_skill_waits_and_the_rewrite_is_asked_on_its_own(self):
        """manager 2026-10-21: a release that adds a rewrite of replies or a skill is not taken by the card's 更新;
        #setup's Claude is told both, and that the rewrite is asked about again; a release keeping them is clean."""
        self.start()
        more = dict(PLUGIN, rewrite={"command": "{python} {plugin}/rw.py", "when": "."},
                    skills=[{"name": "rigskill", "path": "skill"}])
        self.plugin_release("v0.2.0", more)
        self.assertEqual(self.card("v0.1.0"), 0, self.out)
        _, text, ids, buttons, _ = self.cards[-1]
        self.assertIn("（不會跟著「更新」一起換：新版會在這台多做一些事", text)
        self.assertEqual(ids, ["later", "details", "ask"])
        ask = buttons[-1]["arg"]
        self.assertIn("多了：新的改寫回覆（", ask)  # (its command not shown: ja review B37)
        self.assertIn("多了：所有 Claude 都會讀到它的 skill：rigskill", ask)
        self.assertIn("有 hook 或改寫回覆的要另外再問一次", ask)
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 1, self.out)  # 6b: asked on its own first
        self.assertIn("多了會看到你對話內容的東西（改寫回覆），要先問過你才換；這次沒換，留在 v0.1.0", self.out)
        self.assertIn("altention update plugin demo v0.2.0 --hooks-ok", self.out)
        self.assertEqual((self.at(), self.version(), self.ran), ("v0.1.0", "v0.1.0", []))
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0", "--hooks-ok"), 0, self.out)
        self.assertEqual(self.ran, ["install"], "it does more here: install at once")
        self.plugin_release("v0.3.0", more, "Same again.")
        self.assertEqual(self.card("v0.2.0"), 0, self.out)
        self.assertIn("go", self.cards[-1][2], "keeping them: nothing more, the card takes it")

    def test_a_failing_test_takes_anyway(self):
        """Manager 2026-10-20: a release whose own test fails is not taken unless --anyway, the failing lines shown."""
        self.start()
        self.plugin_release("v0.2.0", dict(PLUGIN, test="echo broken-line; exit 3"))
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 1, self.out)
        self.assertIn("自己的測試沒過，這次不換", self.out)
        self.assertIn("結束碼 3", self.out)
        self.assertIn("altention update plugin demo v0.2.0 --anyway", self.out)
        self.assertEqual(self.at(), "v0.1.0")
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0", "--anyway"), 0, self.out)
        self.assertEqual(self.at(), "v0.2.0")

    def test_update_plugin_refuses_what_it_cannot_take_and_elsewhere(self):
        self.start()
        self.plugin_release("v0.2.0", dict(PLUGIN, engine=">=9.0.0"))
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 1)
        self.assertIn("新版要更新的引擎", self.out)
        self.assertEqual(self.cli("plugin", "nope", "v0.2.0"), 1)
        self.assertIn("實例沒有用 source 寫的插件 nope", self.out)
        self.bot = False
        self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 2)
        self.assertEqual(self.at(), "v0.1.0")

    def test_the_instance_not_written_puts_the_plugin_back(self):
        self.start()
        self.plugin_release("v0.2.0", PLUGIN)
        with mock.patch.object(update_go.plugin_update, "set_versions", lambda v, message=None: (False, "唯讀")):
            self.assertEqual(self.go("v0.1.0", "--card", "update-x"), 0, self.out)
        self.assertIn("❌ 插件 demo：放回 v0.1.0 了，實例記不下新版本（唯讀）。", self.cards[-1][1])
        self.assertEqual((self.at(), self.version()), ("v0.1.0", "v0.1.0"))
        self.assertEqual(update_go.plugin_moves(), [])

    def test_a_plugin_failing_keeps_the_engine_and_says_so(self):
        self.start()
        self.release("0.2.0")
        self.plugin_release("v0.2.0", PLUGIN, files=[("broken.flag", "x\n")])  # the same setup, failing there
        self.assertEqual(self.go("v0.2.0", "--card", "update-y"), 0, self.out)
        last = self.cards[-1][1]
        self.assertTrue(last.startswith("✅ 引擎已更新到 v0.2.0。"), last)
        self.assertIn("❌ 插件 demo：沒換成，還是 v0.1.0", last)
        self.assertEqual((self.at(), self.version()), ("v0.1.0", "v0.1.0"))

    def test_the_round_moves_those_that_update_by_themselves_and_cards_the_rest_once(self):
        self.start()
        self.declare("v0.1.0", update="release")
        self.plugin_release("v0.2.0", PLUGIN, "Auto.")
        with redirect_stdout(io.StringIO()):
            said = update_go.plugins_round(time.time() + 300)
        self.assertEqual((self.at(), self.version()), ("v0.2.0", "v0.2.0"), said)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0].startswith("✅ 插件已更新：demo v0.1.0 → v0.2.0。"), self.sent)
        self.assertEqual(self.cards, [], "moved by itself: no card")
        self.declare("v0.2.0")  # notify now
        git(self.inst, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qam", "notify")
        self.plugin_release("v0.3.0", PLUGIN)
        for _ in range(2):
            with redirect_stdout(io.StringIO()):
                update_go.plugins_round(time.time() + 300)
        self.assertEqual(len(self.cards), 1, "posted once")
        self.assertIn("插件 demo：v0.2.0 → v0.3.0", self.cards[0][1])
        self.assertEqual(self.at(), "v0.2.0", "notify: waits for 更新")

    def test_the_round_looks_again_at_a_stuck_card_with_nothing_else_new(self):
        """No new release to tell and no plugin news: a card pressed without an update still gets new_card()."""
        self.start()
        asked = []
        with mock.patch.object(update_go, "new_card", lambda tag, if_new=False: asked.append((tag, if_new)) or 0), \
                redirect_stdout(io.StringIO()):
            update_go.plugins_round(time.time() + 300)
            self.assertEqual(asked, [])
            update_go.write_card_state({"id": "update-v0.1.0", "stuck": 1})
            update_go.plugins_round(time.time() + 300)
        self.assertEqual(asked, [("v0.1.0", True)])

    def test_follow_takes_this_machine_to_the_instance(self):
        self.plugin_release("v0.2.0", PLUGIN)
        self.declare("v0.2.0")
        self.assertEqual(self.cli("follow"), 0, self.out)
        self.assertIn("✅ 插件 demo", self.out)
        self.assertEqual(self.at(), "v0.2.0")
        self.assertEqual(self.cli("follow"), 0)
        self.assertIn("插件都已經是實例寫的版本。", self.out)

    def test_not_while_a_go_runs(self):
        lock = open(os.path.join(update_go.state_dir(), "update-go.lock"), "a")
        self.addCleanup(lock.close)
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX)
        self.assertEqual(update_go.plugins_round(time.time() + 300), ["插件：有一次更新正在跑，這一輪不動"])

    def test_the_other_machines_follow_after_their_engine(self):
        self.machines = [("mac", {"ssh": ["mac"]}), ("old", {"ssh": ["old"]}), ("nv", {"ssh": ["nv"]})]
        asked = []

        def on_machine(m, cmd):
            n = m["ssh"][0]
            asked.append((n, cmd.split("altention ")[-1]))
            if "update go" in cmd:
                return (1, "📝 還沒更新到 v0.2.0：這台有你自己改過的檔。\n", n) if n == "nv" else \
                    (0, "✅ 引擎已更新到 v0.2.0。\n", n)
            return {"mac": (1, "✅ 插件 a：換好了\n❌ 插件 demo：沒換成（結束碼 4）\n", n),
                    "old": (2, "altention update: …\n  altention update undo …\n", n)}[n]
        with mock.patch.object(update_go, "on_machine", on_machine):
            self.start()
            self.release("0.2.0")
            self.assertEqual(self.go("v0.2.0", "--card", "update-z"), 0, self.out)
        self.assertEqual(asked, [("mac", "update go v0.2.0"), ("mac", "update follow"), ("old", "update go v0.2.0"),
                                 ("old", "update follow"), ("nv", "update go v0.2.0")], "not after an engine that stopped")
        last = self.cards[-1][1]
        self.assertIn("✅ mac：引擎已更新到 v0.2.0；插件：插件 demo：沒換成（結束碼 4）", last)
        self.assertIn("✅ old：引擎已更新到 v0.2.0；插件：那台的引擎還不會換插件，下一輪它自己跟上", last)

    def test_held_update_go_lock_moves_nothing(self):
        """#code-review of c0b20b7: update plugin, follow and undo take update-go.lock first; held elsewhere (a round's
        follow, a go), they say so and touch nothing. A parent's hold (GO_LOCK_HELD, its install.sh) counts."""
        self.start()
        self.plugin_release("v0.2.0", PLUGIN)
        import fcntl
        lock = open(os.path.join(update_go.state_dir(), "update-go.lock"), "a")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            self.assertEqual(self.cli("plugin", "demo", "v0.2.0"), 1)
            self.assertIn("有一次更新正在跑，等它做完再試；什麼都沒動。", self.out)
            self.declare("v0.2.0")
            self.assertEqual(self.cli("follow"), 1)
            self.assertIn("❌ 有一次更新正在跑", self.out)
            self.assertEqual(self.cli("undo"), 1)
            self.assertIn("有一次更新正在跑", self.out)
            self.assertEqual(self.at(), "v0.1.0", "nothing moved")
            with mock.patch.dict(os.environ, {update_go.GO_LOCK_HELD: "1"}):
                with update_go.go_lock() as held:
                    self.assertTrue(held, "held by the parent")
        finally:
            lock.close()
        self.assertEqual(self.cli("follow"), 0, self.out)
        self.assertEqual(self.at(), "v0.2.0")

    def test_install_run_by_go_and_undo_is_told_the_lock_is_held(self):
        envs = []
        real = self.run_step

        def run_step(argv, key, env=None):
            if key == "install":
                envs.append((env or {}).get(update_go.GO_LOCK_HELD))
            return real(argv, key, env)
        with mock.patch.object(update_go, "run", run_step):
            self.start()
            self.release("0.2.0")
            self.assertEqual(self.go("v0.2.0", "--card", "update-v0.2.0"), 0, self.out)
            self.assertEqual(self.cli("undo"), 0, self.out)
        self.assertEqual(envs, ["1", "1"])

    def test_with_other_machines_the_ask_button_stays_on_the_card(self):
        """#code-review-2 of c0b20b7: lead_others' lines kept the ✅ card's 請 Claude 幫忙 (a card updated without
        buttons loses them)."""
        self.machines = [("mac", {"ssh": ["mac"]}), ("nv", {"ssh": ["nv"]})]

        def on_machine(m, cmd):
            return (0, "✅ 引擎已更新到 v0.2.0。\n" if "update go" in cmd else "插件都已經是實例寫的版本。\n", m["ssh"][0])
        self.plugin_release("v0.2.0", dict(PLUGIN, schedules=[{"name": "practice", "when": {"at": "13:00"},
                                                               "do": {"message": "練習"}}]))
        with mock.patch.object(update_go, "on_machine", on_machine):
            self.start()
            self.release("0.2.0")
            self.assertEqual(self.go("v0.2.0", "--card", "update-w"), 0, self.out)
        last = self.cards[-1]
        self.assertIn("其他台：\n✅ mac：引擎已更新到 v0.2.0；插件：都跟上了\n✅ nv：", last[1])
        self.assertEqual(last[2], ["ask"], "still there after the other machines' lines")
        self.assertIn("altention update plugin demo v0.2.0", last[3][0]["arg"])
        self.assertTrue(all(c[2] == ["ask"] for c in self.cards if "其他台" in c[1]))

    def test_the_round_tells_the_engine_release_on_the_plugins_card(self):
        self.start()
        self.release("0.2.0")
        git(self.engine, "fetch", "-q", "--tags")
        self.plugin_release("v0.2.0", PLUGIN)
        with redirect_stdout(io.StringIO()):
            said = update_go.plugins_round(time.time() + 300, "v0.2.0")
        self.assertIn(update.TOLD + "v0.2.0", said)
        self.assertEqual(len(self.cards), 1, "one card")
        self.assertTrue(self.cards[0][1].startswith("🆕 有新版本 v0.2.0 可以更新"), self.cards[0][1])
        self.assertIn("插件 demo：v0.1.0 → v0.2.0", self.cards[0][1])
        self.bot, self.elsewhere = False, True
        with redirect_stdout(io.StringIO()):
            said = update_go.plugins_round(time.time() + 300, "v0.2.0")
        self.assertIn(update.TOLD + "v0.2.0", said, "the bot's machine tells it")

    def test_the_rounds_back_off_a_silent_source_what_a_person_runs_does_not(self):
        """support-2's backoff (dc6a4ba): plugins_round asks newer and follow with backoff=True; update plugin and
        follow run by a person try anyway."""
        calls = []
        real_newer, real_follow = update_go.plugin_update.newer, update_go.plugin_update.follow

        def newer(p, fetch=True, root=None, deadline=None, backoff=False):
            if fetch:  # the card's own offers() reads what the last fetch left: no source asked
                calls.append(("newer", backoff))
            return real_newer(p, fetch, root, deadline, backoff)

        def follow(settings=None, log=None, root=None, deadline=None, names=None, backoff=False):
            calls.append(("follow", backoff))
            return real_follow(settings, log, root, deadline, names, backoff)
        self.start()
        self.plugin_release("v0.2.0", PLUGIN)
        with mock.patch.object(update_go.plugin_update, "newer", newer), \
                mock.patch.object(update_go.plugin_update, "follow", follow), redirect_stdout(io.StringIO()):
            update_go.plugins_round(time.time() + 300)
            self.assertEqual(sorted(set(calls)), [("follow", True), ("newer", True)])
            del calls[:]
            update_go.main(["follow"])
            update_go.main(["plugin", "demo", "v0.2.0"])
        self.assertEqual(sorted(set(calls)), [("follow", False), ("newer", False)])
