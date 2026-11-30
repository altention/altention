"""C-201 n1: a Claude taken up in the owner's terminal is started the owner's way (bot/moving.py owners_way()):
core.claude_command, then the wrapper that started the old one, then a bare `claude` when it had login variables its
parent lacked (names said, never a value), else as before. The wrapper and the names are read on the machine of the
processes (bot/transcripts.py probe(), dcremote move-probe), with real processes here."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import os  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from tests import fakepane  # noqa: E402,F401 (the tmux guard: tests/test_tmuxguard.py)
from tests.test_moving import BOT, USER, Base  # noqa: E402
from tests.test_moving_far import FAR, Far, record  # noqa: E402

from altention.connectors.claude_code import launch  # noqa: E402
from bot import moving, transcripts  # noqa: E402


def settings(value):
    """moving's view of the instance settings with core.claude_command = value (None: not written)."""
    alt = types.SimpleNamespace(setting=lambda path, default=None: value if path == launch.OWNER_COMMAND else default)
    return mock.patch.object(moving.remote, "alt", lambda: alt)


class OwnerCommand(unittest.TestCase):
    def test_a_string_or_one_per_machine(self):
        self.assertEqual(launch.owner_command("lap", " cc --model x "), "cc --model x")
        self.assertEqual(launch.owner_command("lap", {"LAP": "cc", "*": "claude"}), "cc", "machine names: any case")
        self.assertEqual(launch.owner_command("box", {"lap": "cc", "*": "/opt/c"}), "/opt/c")
        self.assertIsNone(launch.owner_command("box", {"lap": "cc"}), "not for it: the next way")
        self.assertIsNone(launch.owner_command("lap", None))

    def test_miswritten_is_not_used_and_said(self):
        for value, code in ((3, ("type", None)), ([], ("type", None)), ({}, ("type", None)), ("  ", ("empty", None)),
                            ({"lap": "cc", "box": ""}, ("entry", "box")), ({"*": 1}, ("entry", "*"))):
            self.assertEqual(launch.owner_command_problem(value), code, value)
            self.assertIsNone(launch.owner_command("lap", value), value)
        self.assertIsNone(launch.owner_command_problem(None))
        self.assertIsNone(launch.owner_command_problem({"lap": "cc"}))


class Wrapper(unittest.TestCase):
    """transcripts.wrapper() on a process table: {pid: (parent, words)}."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.script = os.path.join(tmp.name, "cc")
        open(self.script, "w").close()

    def table(self, parent_words, parent=20):
        return {10: (1, ["-bash"]), parent: (10, parent_words), 30: (parent if parent != 10 else 10, ["claude", "--model", "x"])}

    def test_a_script_run_by_a_shell_or_an_interpreter(self):
        for words in (["bash", self.script, "--model", "x"], ["/usr/bin/python3", "-u", self.script, "--model", "x"],
                      ["-zsh", self.script, "--model", "x"]):
            self.assertEqual(transcripts.wrapper(self.table(words), 30, 10), [self.script, "--model", "x"], words)

    def test_a_shell_running_a_command_line_or_the_panes_own_process(self):
        """#code-review lows 1, 2: `bash -c /home/u/bin/cc` is no file run (-c); a pane whose own process is
        `bash <script>` is the pane, not a wrapper under it."""
        self.assertIsNone(transcripts.wrapper(self.table(["bash", "-c", self.script]), 30, 10))
        procs = {10: (1, ["bash", self.script]), 30: (10, ["claude"])}
        self.assertIsNone(transcripts.wrapper(procs, 30, 10))

    def test_not_a_wrapper(self):
        self.assertIsNone(transcripts.wrapper(self.table(["bash", "-c", "claude --model x; true"]), 30, 10), "-c: no file")
        self.assertIsNone(transcripts.wrapper(self.table(["bash", "-ec", "claude"]), 30, 10))
        self.assertIsNone(transcripts.wrapper(self.table(["bash"]), 30, 10), "an interactive subshell")
        self.assertIsNone(transcripts.wrapper(self.table(["bash", "cc"]), 30, 10), "not a full path to a file")
        self.assertIsNone(transcripts.wrapper(self.table(["bash", self.script + ".gone"]), 30, 10))
        self.assertIsNone(transcripts.wrapper(self.table(["tmux", self.script]), 30, 10), "not a shell or interpreter")
        self.assertIsNone(transcripts.wrapper({10: (1, ["-bash"]), 30: (10, ["claude"])}, 30, 10), "the pane's own shell")


class EnvAdded(unittest.TestCase):
    def test_names_only_of_the_login_variables_added_or_changed(self):
        envs = {1: {b"HOME": b"/h", b"PATH": b"/a", b"CLAUDE_CONFIG_DIR": b"/c1", b"ANTHROPIC_MODEL": b"x"},
                2: {b"HOME": b"/h", b"PATH": b"/b", b"CLAUDE_CONFIG_DIR": b"/c2", b"ANTHROPIC_MODEL": b"x",
                    b"ANTHROPIC_API_KEY": b"sk-secret", b"FOO": b"1", b"SHLVL": b"3"}}
        with mock.patch.object(transcripts, "environ", lambda pid: envs.get(pid)):
            got = transcripts.env_added(2, 1)
            self.assertEqual(got, ["ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR"], "PATH, FOO, SHLVL: not of the login")
            self.assertNotIn("sk-secret", repr(got))
            self.assertIsNone(transcripts.env_added(2, 9), "the parent's cannot be read: not known")


class Probe(unittest.TestCase):
    """probe() on real processes: a fake `claude` (a copy of sleep) under a shell, run by a wrapper or not."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.claude = os.path.join(self.dir, "claude")
        shutil.copy(shutil.which("sleep"), self.claude)

    def run_under(self, line, env=None):
        p = subprocess.Popen(["bash", "-c", line + "; true"], env=dict(os.environ, **(env or {})), start_new_session=True)

        def end():
            try:
                os.killpg(p.pid, signal.SIGKILL)  # (its group only: the shell, the wrapper and the fake claude)
            except ProcessLookupError:
                pass
            p.wait()
        self.addCleanup(end)
        for _ in range(100):
            got = transcripts.probe(p.pid)
            if got["argv"]:
                return got
            time.sleep(0.05)
        self.fail("no claude seen under %s" % line)

    def wrapper(self, body):
        path = os.path.join(self.dir, "cc")
        with open(path, "w") as f:
            f.write("#!/bin/bash\nexport CLAUDE_CONFIG_DIR=%s/conf\n%s\n" % (self.dir, body))
        return path

    def test_a_wrapper_without_exec(self):
        path = self.wrapper('"%s" 30' % self.claude)
        got = self.run_under("bash %s --model x" % path)
        self.assertEqual(got["argv"], [self.claude, "30"])
        self.assertEqual(got["wrapper"], [path, "--model", "x"])
        self.assertEqual(got["env"], ["CLAUDE_CONFIG_DIR"])
        self.assertNotIn(self.dir + "/conf", repr(got), "names only, never a value")

    def test_a_wrapper_with_exec_or_a_variable_given(self):
        got = self.run_under("bash %s" % self.wrapper('exec "%s" 30' % self.claude))
        self.assertIsNone(got["wrapper"], "exec: the wrapper is gone, only its variables tell")
        self.assertEqual(got["env"], ["CLAUDE_CONFIG_DIR"])
        got = self.run_under("ANTHROPIC_BASE_URL=http://x %s 30" % self.claude)
        self.assertEqual((got["wrapper"], got["env"]), (None, ["ANTHROPIC_BASE_URL"]))

    def test_plain(self):
        got = self.run_under("%s 30" % self.claude)
        self.assertEqual((got["wrapper"], got["env"]), (None, []))

    def test_an_older_dcremotes_answer_is_the_plain_way(self):
        start = moving.start_of({"shell": True, "argv": ["claude"], "daemon": False})
        self.assertEqual((start, start.wrapper, start.env), (["claude"], None, None))
        start = moving.start_of({"argv": ["claude"], "wrapper": "bad", "env": [1]})
        self.assertEqual((start.wrapper, start.env), (None, None), "what is not words is not used")
        self.assertIsNone(moving.start_of({"argv": None}))


class Order(unittest.TestCase):
    """owners_way() and user_line(): claude_command → wrapper → variables → as before (manager 11-21)."""

    def setUp(self):
        self.wrapped = moving.Start(["claude", "--model", "x"], wrapper=["/home/u/bin/cc", "--permission-mode", "plan"],
                                    env=["CLAUDE_CONFIG_DIR"])
        self.bare = moving.Start(["claude", "--permission-mode", "plan", "--model", "x"], wrapper=["/home/u/bin/cc"],
                                 env=["CLAUDE_CONFIG_DIR"])

    def test_claude_command_first(self):
        with settings({"lap": "cc --fast", "*": "claude"}):
            self.assertEqual(moving.user_line(self.wrapped, "s1", machine="lap")[0],
                             "cc --fast --permission-mode plan --resume s1", "the owner's words as written")
            self.assertEqual(moving.owners_way("box", self.wrapped), ("command", "claude"))

    def test_then_the_wrapper_in_full_on_its_machine_by_name_elsewhere(self):
        with settings(None):
            self.assertEqual(moving.user_line(self.wrapped, "s1", machine="lap")[0],
                             "/home/u/bin/cc --permission-mode plan --resume s1")
            kept = moving.start_kept(self.wrapped, "lap")
            self.assertEqual(moving.user_line(None, "s1", ["--model", "x"], machine="lap", kept=kept)[0],
                             "/home/u/bin/cc --permission-mode plan --resume s1", "kept for a later window there")
            self.assertEqual(moving.user_line(None, "s1", None, machine="far", kept=kept)[0],
                             "cc --permission-mode plan --resume s1", "another machine: by its name")

    def test_no_mode_added_after_a_wrappers_own(self):
        """The drill: cc ran `claude --permission-mode plan "$@"`; an added default came last and replaced plan."""
        with settings(None):
            self.assertEqual(moving.user_line(self.bare, "s1", machine="lap")[0], "/home/u/bin/cc --resume s1")
        with settings("cc"):
            self.assertEqual(moving.user_line(self.bare, "s1", machine="lap")[0], "cc --resume s1")
        skipping = moving.Start(["claude"], wrapper=["/home/u/bin/cc", "--dangerously-skip-permissions"])
        with settings(None):
            self.assertEqual(moving.user_line(skipping, "s1", machine="lap")[0], "/home/u/bin/cc --resume s1",
                             "never one that skips the questions")

    def test_the_channels_own_mode_wins_default_is_left_out(self):
        """manager 11-21: the channel's mode set in the bot is said (and wins over the wrapper's); default is not."""
        with settings("cc"):
            self.assertEqual(moving.user_line(None, "s1", ["--permission-mode", "default"], machine="lap")[0], "cc --resume s1")
            self.assertEqual(moving.user_line(None, "s1", ["--permission-mode", "default"], machine="lap", channel="plan")[0],
                             "cc --permission-mode plan --resume s1")
            self.assertEqual(moving.user_line(self.wrapped, "s1", machine="lap", channel="acceptEdits")[0],
                             "cc --permission-mode acceptEdits --resume s1", "the channel's, not the wrapper's plan")
            self.assertEqual(moving.user_line(self.wrapped, "s1", machine="lap", channel="bypassPermissions")[0],
                             "cc --permission-mode plan --resume s1", "never one skipping the questions")
            self.assertEqual(moving.user_line(self.wrapped, "s1", machine="lap", channel="default")[0],
                             "cc --permission-mode plan --resume s1")
        with settings(None):
            self.assertEqual(moving.user_line(self.bare, "s1", machine="lap", channel="plan")[0],
                             "/home/u/bin/cc --permission-mode plan --resume s1")
            self.assertEqual(moving.user_line(moving.Start(["claude"]), "s1", machine="lap", channel="plan")[0],
                             "claude --permission-mode default --resume s1", "as before: the bot's mode never typed there")

    def test_the_wrappers_words_as_given(self):
        """manager 11-21 (#code-review B): an option Claude does not know and a word only the wrapper had are carried;
        a word the Claude has as its prompt is left out; a resume or continue goes; nothing added after them."""
        plan = ["claude", "--permission-mode", "plan"]
        with settings(None):
            for wrap, want, whole in (
                    (["/w/cc", "--profile", "work"], "/w/cc --profile work --resume s1", True),
                    (["/w/cc", "work"], "/w/cc work --resume s1", True),
                    (["/w/cc", "-r", "abc", "--continue", "--model", "x"], "/w/cc --model x --resume s1", True),
                    (["/w/cc", "--resume=abc", "-c", "--add-dir", "/a", "/b", "work"],
                     "/w/cc --add-dir /a /b work --resume s1", True),
                    (["/w/cc", "--permission-mode", "default"], "/w/cc --permission-mode default --resume s1", True),
                    (["/w/cc", "--dangerously-skip-permissions", "work"], "/w/cc work --resume s1", False),
                    (["/w/cc", "--permission-mode", "bypassPermissions"], "/w/cc --resume s1", False)):
                got = moving.user_line(moving.Start(plan, wrapper=wrap), "s1", machine="lap")
                self.assertEqual(got, (want, whole), wrap)

    def test_the_lows_of_6765804e(self):
        """#code-review: the mode as one word is the channel's to replace too; #code-review-2: -rID joined is a
        resume (gone); a word after -c may be the wrapper's own -c's value: carried, not said to be the same way."""
        plan = ["claude", "--permission-mode", "plan"]
        with settings(None):
            got = moving.user_line(moving.Start(plan, wrapper=["/w/cc", "--permission-mode=acceptEdits"]), "s1",
                                   machine="lap", channel="plan")
            self.assertEqual(got, ("/w/cc --permission-mode plan --resume s1", True))
            got = moving.user_line(moving.Start(plan, wrapper=["/w/cc", "--permission-mode=acceptEdits"]), "s1", machine="lap")
            self.assertEqual(got, ("/w/cc --permission-mode=acceptEdits --resume s1", True))
            got = moving.user_line(moving.Start(plan, wrapper=["/w/cc", "-rabc", "--model", "x"]), "s1", machine="lap")
            self.assertEqual(got, ("/w/cc --model x --resume s1", True))
            got = moving.user_line(moving.Start(plan, wrapper=["/w/cc", "-c", "work"]), "s1", machine="lap")
            self.assertEqual(got, ("/w/cc work --resume s1", False))
            got = moving.user_line(moving.Start(plan, wrapper=["/w/cc", "-c", "--model", "x"]), "s1", machine="lap")
            self.assertEqual(got, ("/w/cc --model x --resume s1", True), "a -c alone: Claude's, gone as before")

    def test_a_word_that_is_also_the_prompt_is_left_out(self):
        with settings(None):
            got = moving.user_line(moving.Start(["claude", "fix it"], wrapper=["/w/cc", "work", "fix it"]), "s1", machine="lap")
        self.assertEqual(got, ("/w/cc work --resume s1", False), "left out: not the way it was started, said so")

    def test_the_claudes_words_not_known_the_words_left_out_and_said(self):
        start = moving.Start(["claude", "--unknown-flag"], wrapper=["/w/cc", "--model", "x", "--profile", "work", "acct"])
        with settings(None):
            self.assertEqual(moving.user_line(start, "s1", machine="lap"), ("/w/cc --model x --resume s1", False),
                             "Claude's own options kept with their values; the rest cannot be told apart")
            note = moving.env_said("lap", start)
            self.assertIn("--profile work acct", note)
            self.assertIn("core.claude_command", note)
            kept = moving.start_kept(start, "lap")
            self.assertEqual(kept["unsure"], ["--profile", "work", "acct"])
            self.assertEqual(moving.user_line(None, "s1", None, machine="lap", kept=kept), ("/w/cc --model x --resume s1", False),
                             "a later window from what was kept: the same")
            self.assertIn("acct", moving.env_said("lap", None, kept))
        with settings("cc"):
            self.assertFalse(moving.user_line(start, "s1", machine="lap")[1])
            self.assertIn("acct", moving.env_said("lap", start))

    def test_claude_command_with_an_exec_wrapper_repeats_the_claudes_options_on_purpose(self):
        """#code-review on (3): no wrapper seen (exec), so the Claude's own options go to the command again; an exec
        wrapper's own options may then come twice, which Claude takes (the last one counts). On purpose: they are
        all the owner's way, and none can be told to be the wrapper's."""
        with settings("cc"):
            self.assertEqual(moving.user_line(moving.Start(["claude", "--permission-mode", "plan", "--model", "x"]), "s1",
                                              machine="lap")[0], "cc --permission-mode plan --model x --resume s1")

    def test_then_a_bare_claude_for_the_variables(self):
        start = moving.Start(["/opt/x/claude", "--model", "x"], env=["CLAUDE_CONFIG_DIR"])
        with settings(None):
            self.assertEqual(moving.user_line(start, "s1", machine="lap")[0],
                             "claude --model x --permission-mode default --resume s1")
            self.assertIn("CLAUDE_CONFIG_DIR", moving.env_said("lap", start))
            self.assertEqual(moving.env_said("lap", moving.Start(["claude"], env=[])), "")

    def test_else_as_before(self):
        with settings({"box": "cc"}):
            self.assertEqual(moving.user_line(moving.Start(["/opt/x/claude"], env=[]), "s1", machine="lap")[0],
                             "/opt/x/claude --permission-mode default --resume s1")
            self.assertEqual(moving.user_line(["/opt/x/claude"], "s1", machine="lap")[0],
                             "/opt/x/claude --permission-mode default --resume s1", "a plain list: not known")
            self.assertIsNone(moving.owners_way("lap", None, None))

    def test_a_miswritten_command_is_not_used(self):
        with settings({"lap": ""}):
            self.assertEqual(moving.owners_way("lap", self.wrapped)[0], "wrapper")


class IntoTheOwnersTmux(Base):
    """take_up_users(): a way found is run by the owner's login shell (its PATH), the variables' names said."""

    def move(self, value, kept):
        self.world.add(BOT, "dc-a-7", claude="s1")
        self.world.add(USER, "main", shell=True)
        b, ch = self.bot({"tmux": "dc-a-7", "session_id": "s1", "cwd": "/w", "user_start": kept})
        cards = []

        async def edit(content=None, view=None):
            cards.append(content)
        with settings(value), mock.patch.object(moving.remote, "this_machine", lambda: "lap"):
            self.go(b.mover.go(ch, {"cid": "7", "target": "user", "session": "main",
                                    "card": types.SimpleNamespace(edit=edit)}))
        return b, cards

    def test_claude_command(self):
        b, cards = self.move("cc", None)
        shell = moving.login_shell()
        self.assertEqual(self.world.windows, [[shell, "-lc", "cc --resume s1; exec %s -l" % shell]],
                         "no default added: the owner's way decides (manager 11-21)")
        self.assertTrue(cards[-1].startswith("✅"), cards)
        self.assertNotIn("CLAUDE_CONFIG_DIR", cards[-1] + "".join(b.audits))

    def test_how_it_was_started_kept_when_it_leaves_the_owners_pane(self):
        """#code-review low 3: the tmux move keeps st["user_start"] too."""
        k = self.world.add(USER, "main", claude="s1", shell=True)
        pane = {"socket": USER, "id": k, "pid": self.world.panes[k]["pid"]}
        b, ch = self.bot({"pane": pane, "pane_session": "main", "session_id": "s1", "cwd": "/w"})
        b.mover.claude_line = lambda p: moving.Start(["claude", "x"], wrapper=["/home/u/bin/cc", "work"], env=["HOME"])

        async def shell_under(p):
            return True
        b.mover.shell_under = shell_under
        with mock.patch.object(moving.remote, "this_machine", lambda: "lap"):
            self.go(b.mover.go(ch, {"cid": "7", "target": "bot"}))
        self.assertEqual(b.channels_state["7"]["user_start"], {"wrapper": ["/home/u/bin/cc", "work"], "left": [],
                                                               "unsure": [], "env": ["HOME"], "machine": "lap"})

    def test_variables_said_on_the_card_and_in_audit(self):
        b, cards = self.move(None, {"wrapper": None, "env": ["CLAUDE_CONFIG_DIR"], "machine": "lap"})
        shell = moving.login_shell()
        self.assertEqual(self.world.windows, [[shell, "-lc", "claude --permission-mode default --resume s1; exec %s -l" % shell]])
        self.assertIn("CLAUDE_CONFIG_DIR", cards[-1])
        self.assertIn("CLAUDE_CONFIG_DIR", b.audits[-1])

    def test_nothing_known_as_before(self):
        b, cards = self.move(None, None)
        shell = moving.login_shell()
        self.assertEqual(self.world.windows, [[shell, "-c", "claude --permission-mode default --resume s1; exec %s -l" % shell]])


class OtherMachine(Far):
    def test_how_it_was_started_kept_when_it_leaves_the_owners_pane(self):
        k, pane = self.far_pane()
        self.far["probe"] = {"shell": True, "argv": ["claude", "hi"], "daemon": False,
                             "wrapper": ["/far/h/bin/cc", "--model", "x"], "env": ["CLAUDE_CONFIG_DIR"]}
        record(self.far_home, self.far_folder, "s1")
        b, ch = self.bot({"pane": pane, "pane_session": "work", "session_id": "s1", "cwd": self.far_folder})
        msg, cards = self.card()
        self.go(b.mover.go(ch, {"cid": "7", "kind": "machine", "target": "lap", "card": msg}))
        st = b.channels_state["7"]
        self.assertTrue(cards[-1].startswith("✅"), cards)
        self.assertEqual(st["user_start"], {"wrapper": ["/far/h/bin/cc", "--model", "x"], "left": [], "unsure": [],
                                            "env": ["CLAUDE_CONFIG_DIR"],
                                            "machine": "far"})

    def test_to_another_machine_its_shell_runs_the_owners_command(self):
        self.world.add(BOT, "dc-a-7", claude="s1")
        record(self.home, self.folder, "s1")
        b, ch = self.bot({"tmux": "dc-a-7", "session_id": "s1", "cwd": self.folder})
        msg, cards = self.card()
        with settings({"far": "cc", "*": "claude"}):
            self.go(b.mover.go(ch, {"cid": "7", "kind": "machine", "target": "far", "card": msg}))
        self.assertTrue(cards[-1].startswith("✅"), cards)
        self.assertEqual(self.world.windows[-1], ["/bin/sh", "-c", '"${SHELL:-/bin/sh}" -lc \'cc '
                                                  '--resume s1\'; exec "${SHELL:-/bin/sh}" -l'])
        self.assertEqual(self.world.panes[b.channels_state["7"]["pane"]["id"]]["claude"], "s1")
        self.assertEqual(b.channels_state["7"]["pane"]["socket"], FAR)


if __name__ == "__main__":
    unittest.main()
