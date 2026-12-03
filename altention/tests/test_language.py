"""altention/language.py (v0.8.0 C-117 stage 4a): altention language set writes core.language under the instance's
lock and commits it; not pushed is said, never a failure (manager 11-23); not written or not committed is a failure
and the file is put back; the boards here are run once, from the crontab lines apply writes."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from altention import config, language, plugin, standby, text

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ENGINE, "ops"))
import plancore  # noqa: E402
import applycore  # noqa: E402

BEFORE = '{\n  "core": {\n    "timezone": "Asia/Taipei"\n  },\n  "plugins": {}\n}\n'


def git(*args, cwd):
    return subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, timeout=60)


class SetLanguage(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="lang-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.inst = os.path.join(self.home, "instance")
        os.makedirs(self.inst)
        git("init", "-q", cwd=self.inst)
        git("config", "user.email", "t@example.com", cwd=self.inst)
        git("config", "user.name", "t", cwd=self.inst)
        with open(os.path.join(self.inst, "plugins.json"), "w") as f:
            f.write(BEFORE)
        git("add", "plugins.json", cwd=self.inst)
        git("commit", "-qm", "first", cwd=self.inst)
        env = mock.patch.dict(os.environ, {"HOME": self.home, "ALT_INSTANCE": self.inst, "ALT_ROOT": ""})
        env.start()
        self.addCleanup(env.stop)
        self.said = []

    def run_set(self, code):
        return language.set_language(code, say=self.said.append, boards=False)

    def file(self):
        with open(os.path.join(self.inst, "plugins.json"), encoding="utf-8") as f:
            return f.read()

    def commits(self):
        return git("rev-list", "--count", "HEAD", cwd=self.inst).stdout.strip()

    def test_set_writes_commits_and_says_no_remote(self):
        self.assertEqual(self.run_set("en"), 0)
        d = json.loads(self.file())
        self.assertEqual(d["core"], {"timezone": "Asia/Taipei", "language": "en"})
        self.assertEqual(self.commits(), "2")
        self.assertEqual(git("status", "--porcelain", cwd=self.inst).stdout, "")
        self.assertEqual(text.lang(), "en")
        self.assertIn(text.t("language.no_remote"), self.said)  # (said in the new language: en now)
        self.assertEqual(self.said[0], text.t("language.done", code="en"))
        self.assertFalse(os.path.exists(os.path.join(self.inst, "plugins.json.tmp")))

    def test_the_rest_of_the_file_keeps_its_hand_written_shape(self):
        hand = '{\n  "core": {\n    "update": "branch",\n    "project_names": {"a": "b"}\n  },\n' \
               '  "plugins": {"learn": {"schedules": {"practice": {"enabled": false}}}}\n}\n'
        with open(os.path.join(self.inst, "plugins.json"), "w") as f:
            f.write(hand)
        self.assertEqual(self.run_set("en"), 0)
        self.assertEqual(self.file(), hand.replace('"core": {\n', '"core": {\n    "language": "en",\n'))
        self.assertEqual(self.run_set("ja"), 0)
        self.assertEqual(self.file(), hand.replace('"core": {\n', '"core": {\n    "language": "ja",\n'))
        diff = git("show", "--numstat", "--format=", "HEAD", cwd=self.inst).stdout.split()
        self.assertEqual(diff[:2], ["1", "1"])

    def test_text_edits_that_do_not_read_back_are_not_used(self):
        for before in ('{"core": {"language": "zh-TW", "language": "zh-TW"}}',  # (two: written whole)
                       '{"core": {}, "plugins": {"x": {"core": {}}}}',
                       '{"note": "\\"language\\": \\"zh-TW\\"", "core": {"language": "zh-TW"}}',
                       '{"core": {"x": 1}}', '{}', ''):
            d = json.loads(before) if before else {}
            d.setdefault("core", {})["language"] = "en"
            self.assertEqual(json.loads(language.edited(before, d, "en")), d, before)

    def test_from_en_to_ja_it_says_so_in_japanese(self):
        """ACT-58 (#activity-manager, 11-24): ja had no language table, so what set printed after the switch fell back
        to en and read as the language before it."""
        self.run_set("en")
        self.said.clear()
        self.assertEqual(self.run_set("ja"), 0)
        self.assertEqual(self.said[0], "言語を ja に変えました（インスタンスに書き込んでコミット済み）")
        self.assertEqual(self.said[-1], text.table("ja", "language")["language.next"])

    def test_the_same_language_again_changes_nothing(self):
        self.assertEqual(self.run_set("ja"), 0)
        self.said.clear()
        self.assertEqual(self.run_set("ja"), 0)
        self.assertEqual(self.commits(), "2")
        self.assertEqual(self.said, [text.t("language.same", code="ja")])

    def test_back_to_zh_tw(self):
        self.run_set("en")
        self.assertEqual(self.run_set("zh-TW"), 0)
        self.assertEqual(json.loads(self.file())["core"]["language"], "zh-TW")
        self.assertEqual(text.lang(), "zh-TW")

    def test_unknown_or_fake_is_refused_and_nothing_written(self):
        with mock.patch.dict(os.environ, {text.FAKE_ON: "1"}):
            for code in ("fr", "", "EN", text.FAKE, "zh-tw"):
                self.assertEqual(self.run_set(code), 1, code)
        self.assertEqual(self.file(), BEFORE)
        self.assertEqual(self.commits(), "1")

    def test_commit_failure_puts_the_file_back(self):
        hook = os.path.join(self.inst, ".git", "hooks", "pre-commit")
        with open(hook, "w") as f:
            f.write("#!/bin/sh\necho refused by hook >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        self.assertEqual(self.run_set("en"), 2)
        self.assertEqual(self.file(), BEFORE)
        self.assertEqual(self.commits(), "1")
        self.assertEqual(git("status", "--porcelain", cwd=self.inst).stdout, "")
        self.assertIn("refused by hook", self.said[-1])

    def test_the_global_notes_are_made_again_here(self):
        """v0.8.0 C-117 4d: this machine's ~/.claude/CLAUDE.md says the new language at once; not made is said, and
        the language is still set (the next sync makes them)."""
        from altention import sync
        made = []
        with mock.patch.object(sync, "compose_global", lambda inst, say: made.append(inst)):
            self.assertEqual(self.run_set("en"), 0)
        self.assertEqual(made, [self.inst])
        with mock.patch.object(sync, "compose_global", side_effect=OSError("disk full")):
            self.assertEqual(self.run_set("ja"), 0)
        self.assertIn(text.t("language.global_failed", why="disk full"), self.said)

    def test_no_user_email_still_commits(self):
        git("config", "--unset", "user.email", cwd=self.inst)
        git("config", "--unset", "user.name", cwd=self.inst)
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}):
            for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
                os.environ.pop(var, None)  # (another test file may have set them: test_sync before this one)
            self.assertEqual(self.run_set("en"), 0)
            self.assertEqual(git("log", "-1", "--format=%ae", cwd=self.inst).stdout.strip(), "altention@localhost")

    def test_unreadable_settings_is_a_failure_and_untouched(self):
        for bad in ('{"core": ', '[]\n', '{"core": 5}\n'):
            with open(os.path.join(self.inst, "plugins.json"), "w") as f:
                f.write(bad)
            self.assertEqual(self.run_set("en"), 2, bad)
            self.assertEqual(self.file(), bad)
        self.assertEqual(self.commits(), "1")

    def test_lock_not_had_is_a_failure(self):
        with mock.patch.object(standby, "instance_lock", side_effect=standby.Failed("實例正在同步")):
            self.assertEqual(self.run_set("en"), 2)
        self.assertEqual(self.said[-1], text.t("language.failed", why=text.t("language.locked")))
        self.assertEqual(self.file(), BEFORE)

    def test_the_lock_is_the_syncs_and_held_while_writing(self):
        seen = []
        real = subprocess.run

        def spy(cmd, *a, **k):
            if "commit" in cmd:
                lock = os.path.join(self.inst, ".git", "altention-git.lock")
                probe = real(["flock", "-n", lock, "true"])
                seen.append(probe.returncode)
            return real(cmd, *a, **k)
        with mock.patch.object(language.subprocess, "run", spy):
            self.assertEqual(self.run_set("en"), 0)
        self.assertEqual(seen, [1])  # (busy while committing)
        self.assertEqual(real(["flock", "-n", os.path.join(self.inst, ".git", "altention-git.lock"), "true"]).returncode, 0)

    def test_push_failure_is_said_not_failed(self):
        git("remote", "add", "origin", os.path.join(self.home, "nowhere.git"), cwd=self.inst)
        self.assertEqual(self.run_set("en"), 0)
        self.assertEqual(self.commits(), "2")
        note = [s for s in self.said if s.startswith(text.t("language.not_pushed", why="X").split("(")[0])]
        self.assertEqual(len(note), 1, self.said)
        self.assertIn("fatal:", note[0])
        self.assertNotIn("\n", note[0])
        self.assertEqual(language.git_said("hint: a\n\nerror: b\nfatal: c\n"), "error: b")
        self.assertEqual(language.git_said("one\ntwo\n"), "two")
        self.assertEqual(language.git_said(""), "")

    def test_pushed_says_nothing_about_it(self):
        bare = os.path.join(self.home, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        git("remote", "add", "origin", bare, cwd=self.inst)
        git("push", "-q", "-u", "origin", "HEAD", cwd=self.inst)
        self.assertEqual(self.run_set("en"), 0)
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.inst).stdout, git("rev-parse", "HEAD", cwd=bare).stdout)
        self.assertEqual(self.said, [text.t("language.done", code="en"), text.t("language.next")])

    def test_not_a_repo_and_lock_busy_in_our_words(self):
        shutil.rmtree(os.path.join(self.inst, ".git"))
        self.assertEqual(self.run_set("en"), 2)
        self.assertEqual(self.said[-1], text.t("language.failed", why=text.t("language.not_repo", path=self.inst)))
        self.assertEqual(self.file(), BEFORE)

    def test_no_instance(self):
        with mock.patch.object(config, "instance_dir", return_value=None):
            self.assertEqual(self.run_set("en"), 2)
        self.assertEqual(self.said, [text.t("language.no_instance")])

    def test_the_command_line(self):
        bin_dir = os.path.join(self.home, "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "crontab"), "w") as f:
            f.write("#!/bin/sh\nexit 0\n")  # (no real crontab is read: no board of this user runs)
        os.chmod(os.path.join(bin_dir, "crontab"), 0o755)
        env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"])
        cli = [sys.executable, os.path.join(ENGINE, "bin", "altention"), "language"]
        r = subprocess.run(cli + ["set", "en"], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("The language is now en", r.stdout)
        self.assertIn(text.t("language.boards_none"), r.stdout)
        r = subprocess.run(cli, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.stdout.strip(), "en")
        r = subprocess.run(cli + ["set", "fr"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 1)
        for bad in (["set"], ["get"], ["set", "en", "ja"]):
            r = subprocess.run(cli + bad, capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn("altention language", r.stderr)
        r = subprocess.run(cli + ["--help"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("zh-TW, en, ja", r.stdout)


class Boards(unittest.TestCase):
    """The board schedules are found in the crontab lines apply writes (samples made by the real writer)."""

    def line(self, name, engine):
        folder = os.path.join(engine, name)
        with open(os.path.join(ENGINE, name, "plugin.json"), encoding="utf-8") as f:
            d = json.load(f)
        s = d["schedules"][0]
        time, command = plancore.render_schedule(name, folder, d, s, {}, "lap")
        w = {"plugin": name, "name": s["name"]}
        return "%s %s  %s%s" % (time, command, applycore.MARK, plancore.marker(w)), command

    def marked(self, name, folder):
        with open(os.path.join(ENGINE, name, "plugin.json"), encoding="utf-8") as f:
            d = json.load(f)
        return folder, [x["name"] for x in d["schedules"] if x.get("redraws_board") is True]

    def test_marked_schedules_of_those_plugins_in_their_own_folder_only(self):
        mine, cmd = self.line("status", ENGINE)
        other, _ = self.line("status", "/elsewhere/engine")
        usage, _ = self.line("usage", ENGINE)  # (not marked: collect asks Claude and writes a sample, manager 11-23)
        chatlog, _ = self.line("chatlog", ENGINE)
        tab = "\n".join(["MAILTO=x", "# " + mine, other, mine, usage, chatlog, "@reboot sleep 1  # altention:status"])
        plugins = {"status": self.marked("status", os.path.join(ENGINE, "status")),
                   "usage": self.marked("usage", os.path.join(ENGINE, "usage"))}
        self.assertEqual(plugins["status"][1], ["boards"])
        self.assertEqual(plugins["usage"][1], [])
        run, later = language.board_lines(plugins, tab)
        self.assertEqual(run, [("status/boards", cmd)])
        self.assertEqual(later, [("usage", text.t("language.hourly_at", minute="07"))])  # (usage/plugin.json: 7 * * * *)
        ext = "/home/u/altention/plugins/weather"  # an external plugin: its own folder, not the engine's
        line = '*/5 * * * * /usr/bin/python3 "%s/board.py" --at "\\%%H"  # altention:weather/board' % ext
        self.assertEqual(language.board_lines({"weather": (ext, ["board"])}, line),
                         ([("weather/board", '/usr/bin/python3 "%s/board.py" --at "%%H"' % ext)], []))
        self.assertEqual(language.board_lines({"weather": (ext, [])}, line),
                         ([], [("weather", text.t("language.every_minutes", n=5))]))
        self.assertEqual(language.board_lines({"weather": ("/elsewhere", ["board"])}, line), ([], []))
        both = line + '\n7 * * * * /usr/bin/python3 "%s/collect.py"  # altention:weather/collect' % ext
        self.assertEqual(language.board_lines({"weather": (ext, ["board"])}, both),
                         ([("weather/board", '/usr/bin/python3 "%s/board.py" --at "%%H"' % ext)], []),
                         "one of its schedules ran: no \"next time\" for the plugin (#code-review on dd7d24b1)")
        self.assertEqual(language.board_lines({"status": (ENGINE + "/status", ["boards"])},
                                              "@hourly echo hi %s/status/x  # altention:status/boards" % ENGINE),
                         ([("status/boards", "echo hi %s/status/x" % ENGINE)], []))
        self.assertEqual(language.board_lines({"status": (ENGINE + "/status", ["boards"])},  # (marker without a name)
                                              "1 2 * * * echo %s/status/x  # altention:status" % ENGINE),
                         ([], [("status", "1 2 * * *")]))

    def test_cron_percent_rules(self):
        self.assertEqual(language.cron_command(r'date +\%Y-\%m'), "date +%Y-%m")
        self.assertEqual(language.cron_command("cat %one%two"), "cat ")
        self.assertEqual(language.cron_command(r'a\%b%c\%d'), "a%b")
        self.assertEqual(language.cron_command("plain"), "plain")
        d = {"name": "weather", "channels": [{"name": "w", "kind": "board"}]}
        s = {"name": "board", "when": {"every": "5m"}, "do": {"run": 'date +%H > "{plugin}/x"'}}
        time, command = plancore.render_schedule("weather", "/p/weather", d, s, {}, "lap")  # (the writer: apply)
        self.assertIn("\\%", command)
        line = "%s %s  %sweather/board" % (time, command, applycore.MARK)
        self.assertEqual(language.board_lines({"weather": ("/p/weather", ["board"])}, line),
                         ([("weather/board", 'date +%H > "/p/weather/x" >/dev/null 2>&1')], []))

    def test_when_words(self):
        self.assertEqual(language.when_words("7 * * * *"), text.t("language.hourly_at", minute="07"))
        self.assertEqual(language.when_words("*/2 * * * *"), text.t("language.every_minutes", n=2))
        for odd in ("7 3 * * *", "@hourly", "*/x * * * *", "1,2 * * * *"):
            self.assertEqual(language.when_words(odd), odd)

    def test_the_mark_is_checked(self):
        base = {"format": 1, "name": "p", "title": "t", "description": "d", "language": "en",
                "channels": [{"name": "b", "kind": "board", "setting": "p.channel"}],
                "schedules": [{"name": "s", "when": {"every": "5m"}, "do": {"run": "true"}}]}
        def check(sched, channels=None):
            d = json.loads(json.dumps(base))
            d["schedules"][0].update(sched)
            if channels is not None:
                d["channels"] = channels
            plugin.check(d)
        check({"redraws_board": True})
        check({"redraws_board": False}, [])
        for bad, ch in (({"redraws_board": "yes"}, None), ({"redraws_board": 1}, None), ({"redraws_board": True}, []),
                        ({"redraws_board": True, "do": {"message": "hi", "channel": "b"}}, None)):
            with self.assertRaises(plugin.PluginError, msg=bad):
                check(bad, ch)

    def test_a_board_run_past_its_time_is_killed_with_its_children(self):
        pidfile = os.path.join(tempfile.mkdtemp(), "pid")
        self.addCleanup(shutil.rmtree, os.path.dirname(pidfile), True)
        self.assertFalse(language.run_once("sleep 30 & echo $! > %s; wait" % pidfile, 1))
        with open(pidfile) as f:
            pid = int(f.read())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            try:
                with open("/proc/%d/stat" % pid) as f:
                    if f.read().split(") ", 1)[1].startswith("Z"):
                        break
            except (FileNotFoundError, ProcessLookupError):  # (a zombie reaped between the two looks: gone; ESRCH too, L3 11-23)
                break
            import time
            time.sleep(0.1)
        else:
            self.fail("the child lived on")
        self.assertTrue(language.run_once("true", 5))
        self.assertFalse(language.run_once("exit 3", 5))

    def test_the_board_plugins_are_found_by_kind_not_by_name(self):
        rows = [("status", "/f", {"channels": [{"kind": "board"}]}, "on", ""),
                ("off1", "/f", {"channels": [{"kind": "board"}]}, "off", ""),
                ("chat", "/f", {"channels": [{"kind": "log"}]}, "on", ""),
                ("broken", "/f", None, "unknown", "x"),
                ("odd", "/f", {"channels": ["x", {"kind": "board"}]}, "on", "")]
        with mock.patch.object(plugin, "on_this_machine", return_value=(rows, [])):
            self.assertEqual(language.board_plugins(), {"odd": ("/f", []), "status": ("/f", [])})
        rows = [("w", "/w", {"channels": [{"kind": "board"}], "schedules": [
            {"name": "a", "redraws_board": True}, {"name": "b", "redraws_board": "true"}, {"name": "c"}, "x"]}, "on", "")]
        with mock.patch.object(plugin, "on_this_machine", return_value=(rows, [])):
            self.assertEqual(language.board_plugins(), {"w": ("/w", ["a"])})

    def test_each_board_is_run_and_said(self):
        said = []
        lines = ([("a/one", "true"), ("b/two", "exit 3"), ("c/slow", "sleep 5")], [("d", "every hour at :07")])
        with mock.patch.object(language, "board_plugins", return_value={"a": ("/f", ["one"])}), \
                mock.patch.object(language, "crontab_text", return_value=""), \
                mock.patch.object(language, "board_lines", return_value=lines), \
                mock.patch.object(language, "BOARD_RUN_SECS", 1):
            language.refresh_boards(said.append)
        self.assertEqual(said, [text.t("language.board_ran", name="a/one"), text.t("language.board_failed", name="b/two"),
                                text.t("language.board_failed", name="c/slow"),
                                text.t("language.board_later", name="d", when="every hour at :07")])

    def test_cannot_tell_which_boards_is_said_not_raised(self):
        said = []
        with mock.patch.object(language, "board_plugins", side_effect=config.ConfigError("x")), \
                mock.patch.object(language, "crontab_text", return_value=""):
            language.refresh_boards(said.append)
        self.assertEqual(len(said), 1)
        self.assertIn("ConfigError", said[0])


    def test_the_system_check_s_line_is_this_engine_s_core_watch(self):
        """v0.8.0 ja review A7: the boards' problems are the check's records, worded when it ran."""
        cmd = '/usr/bin/python3 "%s/ops/doctor.py" --watch >> "$HOME/x.log" 2>&1' % ENGINE
        line = "8,23,38,53 * * * * %s  # altention:core/watch" % cmd
        self.assertEqual(language.records_line(line), cmd)
        self.assertEqual(language.records_line("# " + line), None, "commented out")
        self.assertEqual(language.records_line(line.replace(ENGINE, "/other/engine")), None, "another engine's")
        self.assertEqual(language.records_line(line.replace("core/watch", "core/sync")), None)
        self.assertEqual(language.records_line(line.replace("--watch >>", "--watch 50\\% >>")),
                         cmd.replace("--watch >>", "--watch 50% >>"), "cron's \\% is a %")
        self.assertEqual(language.records_line(""), None)

    def test_the_system_check_runs_before_the_boards(self):
        said, ran = [], []
        tab = '* * * * * sh "%s/ops/doctor.py" --watch  # altention:core/watch' % ENGINE
        for ok in (True, False):
            said.clear()
            ran.clear()
            with mock.patch.object(language, "crontab_text", return_value=tab), \
                    mock.patch.object(language, "board_plugins", return_value={}), \
                    mock.patch.object(language, "board_lines", side_effect=lambda p, t: (ran.append(("boards", t)), ([("a/b", "x")], []))[1]), \
                    mock.patch.object(language, "run_once", side_effect=lambda c, secs, ok=ok: ran.append((c, secs)) or ok):
                language.refresh_boards(said.append)
            self.assertEqual(ran, [('sh "%s/ops/doctor.py" --watch' % ENGINE, language.RECORDS_RUN_SECS), ("boards", tab),
                                   ("x", language.BOARD_RUN_SECS)])
            self.assertEqual(said[0], text.t("language.records_ran" if ok else "language.records_failed"))
        said.clear()
        with mock.patch.object(language, "crontab_text", return_value=""), \
                mock.patch.object(language, "board_lines", return_value=([], [])), \
                mock.patch.object(language, "board_plugins", return_value={}):
            language.refresh_boards(said.append)
        self.assertEqual(said, [text.t("language.boards_none")], "no check here (a machine that is not the bot's): not said")


class Unchosen(unittest.TestCase):
    """C-224: an installation that chose no language (core.language not set) is told apart from one that chose
    zh-TW; while none is chosen the release notice starts with one sentence in each language."""

    def test_chosen_only_when_set_to_a_language_known(self):
        for said, want in ((None, None), ("zh-TW", "zh-TW"), ("en", "en"), ("xx", None), ("fr", None), (3, None)):
            with mock.patch.object(config, "setting", lambda p, d=None, said=said: said if p == "core.language" else d):
                self.assertEqual(text.chosen(), want, said)
        with mock.patch.object(config, "setting", side_effect=config.ConfigError("broken")):
            self.assertIsNone(text.chosen())

    def test_the_release_notice_says_it_in_every_language_while_none_is_chosen(self):
        from altention import update
        with mock.patch.object(update, "chosen", lambda: False):
            lines = update.unchosen_lines("v0.8.1").split("\n")
        self.assertEqual(len([x for x in lines if x.startswith("-# 🌐")]), 3)
        self.assertIn("New version v0.8.1 is out", lines[list(text.LANGUAGES).index("en")])
        self.assertIn("v0.8.1が出ました", lines[list(text.LANGUAGES).index("ja")])
        self.assertIn("新版本 v0.8.1 出了", lines[list(text.LANGUAGES).index("zh-TW")])
        self.assertEqual(lines[-2:], ["", ""], "a blank line before the notice itself")
        with mock.patch.object(update, "chosen", lambda: True):
            self.assertEqual(update.unchosen_lines("v0.8.1"), "")
        with mock.patch.object(update, "chosen", lambda: False), mock.patch.object(update, "card_of", lambda r, t: False), \
                mock.patch.object(update, "release_in", lambda r: (None, {})), \
                mock.patch.object(update, "releases_between", lambda *a: []), \
                mock.patch.object(update, "notes_of", lambda *a: ""), mock.patch.object(update, "send", lambda t: t):
            said = update.tell_release(None, "v0.8.1")
        self.assertTrue(said.startswith("-# 🌐"), said[:40])
        self.assertIn(text.t("update.new_version", tag="v0.8.1"), said)

        for core, want in (({"language": "ja"}, True), ({}, False), ({"language": "fr"}, False), (None, True)):
            with mock.patch.object(update, "instance_core", lambda core=core: (core, "", "")):
                self.assertEqual(update.chosen(), want, core)


if __name__ == "__main__":
    unittest.main()
