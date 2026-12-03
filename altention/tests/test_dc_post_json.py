"""C-172a P1d: altention dc post --json on the command line (altention/dc/post.py build()): one message's payload from
a file or stdin ("-"), and the flags that go with it; what is refused before anything is queued."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import contextlib
import io
import os
import shutil
import tempfile
import unittest
import time
import threading
from unittest import mock

from altention.dc import post


class Build(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        with open(os.path.join(self.dir, "p.json"), "w") as f:
            f.write('{"content": "hi"}')

    def build(self, *argv, stdin=""):
        read = []

        def stdin_text():
            read.append(1)
            return stdin
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = post.build(list(argv), stdin_text, {}, "host-a", self.dir, machine="lap", claude={"DCBOT_CHANNEL": "5"})
        return got, read

    def refused(self, *argv, stdin=""):
        with self.assertRaises(SystemExit) as e:
            self.build(*argv, stdin=stdin)
        return str(e.exception.code)

    def test_a_file_or_stdin(self):
        got, read = self.build("lab", "--json", "p.json")
        self.assertEqual((got["json"], got["wait"], got["text"], read), ({"content": "hi"}, post.JSON_WAIT, "", []))
        got, read = self.build("lab", "--json", "-", "--wait", "5", stdin='{"flags": 32768, "components": []}')
        self.assertEqual((got["json"]["flags"], got["wait"], read), (32768, 5, [1]))

    def test_what_goes_with_it(self):
        got, _ = self.build("lab", "--json", "p.json", "--mention", "owner", "--mention", "user:7", "--silent",
                            "--no-embeds", "--reply-to", "555", "--thread-new", "題目")
        self.assertEqual({k: got[k] for k in ("ping", "silent", "no_embeds", "reply_to", "thread_new")},
                         {"ping": ["owner", "user:7"], "silent": True, "no_embeds": True, "reply_to": "555",
                          "thread_new": "題目"})
        got, _ = self.build("lab", "--json", "p.json", "--edit", "900")
        self.assertEqual(got["edit_message"], "900")

    def test_refused_before_anything_is_queued(self):
        for argv, words in ((("lab", "--json", "p.json", "more words"), "不能再帶文字"),
                            (("lab", "--json", "p.json", "--board", "b", "--mention", "owner"), "不 @ 人"),
                            (("lab", "--json", "p.json", "--history"), "--history"),
                            (("lab", "--json", "nope.json"), "讀不到"),
                            (("lab", "--json", "p.json", "--edit", "x"), "--edit 要給訊息 ID"),
                            (("lab", "--json", "p.json", "--edit", "9", "--reply-to", "8"), "只改內容"),
                            (("lab", "--thread-new", "t", "x"), "只跟 --json 一起用"),
                            (("lab", "--mention", "owner", "x"), "只跟 --json 一起用"),
                            (("lab", "--reply-to", "abc", "x"), "--reply-to 要給訊息 ID"),
                            (("lab", "--reply-to", "5", "--board", "b", "x"), "只用在貼訊息"),
                            (("lab", "--json"), "--json 要給值")):
            self.assertIn(words, self.refused(*argv), argv)
        self.assertIn("不是 JSON", self.refused("lab", "--json", "-", stdin="{oops"))
        self.assertIn("JSON 物件", self.refused("lab", "--json", "-", stdin="[1]"))
        self.assertIn("JSON 物件", self.refused("lab", "--json", "-", stdin="{}"))
        self.assertIn("1 到 10", self.refused("lab", "--board", "b", "--json", "-", stdin="[]"))
        self.assertIn("1 到 10", self.refused("lab", "--board", "b", "--json", "-", stdin='[{"content": "a"}, {}]'))

    def test_a_framed_board_a_payload_or_a_list(self):
        got, _ = self.build("lab", "--board", "本週", "--json", "-", stdin='[{"content": "a"}, {"content": "b"}]')
        self.assertEqual((got["board"], len(got["json"]), got["wait"]), ("本週", 2, post.JSON_WAIT))
        got, _ = self.build("lab", "--board", "本週", "--json", "p.json", "--wait", "5")
        self.assertEqual((got["json"], got["wait"]), ({"content": "hi"}, 5))

    def test_a_board_with_an_id_and_a_title(self):
        """i18n 2b: --board <id> --title <words>: board is the title (what a bot of before keys by), board_id the id."""
        got, _ = self.build("lab", "--board", "machines", "--title", "Machines and the bot", "the text")
        self.assertEqual((got["board"], got["board_id"], got["text"]), ("Machines and the bot", "machines", "the text"))
        got, _ = self.build("lab", "--board", "本週", "the text")
        self.assertEqual((got["board"], "board_id" in got), ("本週", False), "no --title: as before")
        got, _ = self.build("lab", "--board", "week", "--title", "本週", "--json", "p.json")
        self.assertEqual((got["board"], got["board_id"]), ("本週", "week"))
        for argv in (("lab", "--title", "t", "x"), ("lab", "--board", "Machines", "--title", "t", "x"),
                     ("lab", "--board", "m", "--title", "", "x"), ("lab", "--board", "m" * 41, "--title", "t", "x")):
            self.assertIn("altention dc post", self.refused(*argv), argv)

    def test_delete_one_or_several(self):
        got, read = self.build("lab", "--delete", "900", "--why", "寫錯了")
        self.assertEqual((got["delete_messages"], got["why"], got["wait"], read), (["900"], "寫錯了", 36, []))
        self.assertNotIn("delete_message", got)
        got, _ = self.build("lab", "--delete", "900", "901", "900", "902", "--why", "清掉")
        self.assertEqual((got["delete_messages"], got["wait"]), (["900", "901", "902"], 48), "one given twice: once")
        got, _ = self.build("lab", "--delete", "900", "--why", "w", "--wait", "9")
        self.assertEqual(got["wait"], 9)
        many = [str(1000 + i) for i in range(post.DELETE_MOST)]
        got, _ = self.build("lab", "--delete", *many, "--why", "w")
        self.assertEqual((len(got["delete_messages"]), got["wait"]), (20, 150))
        self.assertEqual(got["answer_wait"], 150, "dcctl takes \"wait\" for itself: the bot reads this one (rig drill 11-20)")
        for argv, words in ((("lab", "--delete", "x", "--why", "w"), "--delete 要給訊息 ID"),
                            (("lab", "--delete"), "--delete 要給訊息 ID"),
                            (("lab", "--delete", "900"), "要帶 --why"),
                            (("lab", "--delete", "900", "--why", "w", "還有字"), "單獨用"),
                            (("lab", "--delete", "900", "901", "x", "--why", "w"), "單獨用"),
                            (("lab", "--delete", "900", "--unpause", "--why", "w"), "不能一起用"),
                            (("lab", "--delete", "900", "--rename", "x", "--why", "w"), "單獨用"),
                            (("lab", "--delete", "900", "--drop-held", "--why", "w"), "不能一起用"),
                            (("lab", "--delete", "900", "--pause-until", "1h", "--why", "w"), "不能一起用"),
                            (("lab", "--delete", *many, "1999", "--why", "w"), "一次最多 20 則，請分批"),
                            (("lab", "--delete", "900", "901", "--reset", "--why", "w"), "不能跟"),
                            (("lab", "--json", "p.json", "--delete", "900"), "不能再帶")):
            self.assertIn(words, self.refused(*argv), argv)

    def test_move_its_kinds_and_why(self):
        """C-201 2c1: --move session <name> | tmux bot | tmux user <session>, with --why, alone."""
        got, _ = self.build("lab", "--move", "session", "work", "--why", "整理")
        self.assertEqual((got["move_place"], got["move_target"], got["why"]), ("session", "work", "整理"))
        self.assertNotIn("move_session", got)
        self.assertNotIn("move_to", got, "not the category move (--move-to)")
        got, _ = self.build("lab", "--move", "tmux", "user", "main", "--why", "w")
        self.assertEqual((got["move_place"], got["move_target"], got["move_session"]), ("tmux", "user", "main"))
        got, _ = self.build("lab", "--move", "tmux", "bot", "--why", "w")
        self.assertEqual((got["move_place"], got["move_target"]), ("tmux", "bot"))
        for argv, words in ((("lab", "--move", "session", "work"), "要帶 --why"),
                            (("lab", "--move", "jump", "x", "--why", "w"), "--move 的寫法"),
                            (("lab", "--move", "tmux", "there", "--why", "w"), "--move 的寫法"),
                            (("lab", "--move", "tmux", "user", "--why", "w"), "--move 的寫法"),
                            (("lab", "--move", "session", "--why", "w"), "--move 的寫法"),
                            (("lab", "--move", "session", "x", "--why", "w", "還有字"), "單獨用"),
                            (("lab", "--move", "session", "x", "--rename", "y", "--why", "w"), "單獨用"),
                            (("lab", "--json", "p.json", "--move", "session", "x"), "不能再帶")):
            self.assertIn(words, self.refused(*argv), argv)

    def test_a_plain_post_may_answer_a_message_and_go_silently(self):
        got, _ = self.build("lab", "--reply-to", "555", "--silent", "報告")
        self.assertEqual((got["text"], got["reply_to"], got["silent"]), ("報告", "555", True))
        self.assertNotIn("json", got)
        self.assertNotIn("wait", got, "not waited for unless asked, as before")



class Reset(Build):
    """v0.6.1 item 4: --reset --why "…" [--then "…"] (the bot's side: dcbot/tests/test_resets.py)."""
    def test_what_goes_to_the_bot(self):
        got, read = self.build("lab", "--reset", "--why", "context 滿了")
        self.assertEqual((got["reset"], got["why"], got["wait"], got["text"], "then" in got, read),
                         (True, "context 滿了", 30, "", False, []), "stdin not read")
        got, _ = self.build("lab", "--reset", "--why", "w", "--then", " 接續請讀 docs/h.md ")
        self.assertEqual(got["then"], "接續請讀 docs/h.md")

    def test_what_is_refused(self):
        for argv, said in ((("lab", "--reset"), "--why"),
                           (("lab", "--then", "x", "--why", "w"), "只跟 --reset"),
                           (("lab", "--reset", "--why", "w", "--then", " "), "--then 要給"),
                           (("lab", "--reset", "--why", "w", "hello"), "單獨用"),
                           (("lab", "--reset", "--why", "w", "--unpause"), "不能跟"),
                           (("lab", "--reset", "--why", "w", "--json", "p.json"), "--json")):
            self.assertIn(said, self.refused(*argv), argv)

class Model(Build):
    """--model <name>|default --why "…": the model of that channel's next new conversation (the bot's side:
    dcbot/tests/test_models.py)."""
    def test_what_goes_to_the_bot(self):
        for name in ("sonnet", "default", "claude-sonnet-5-5", "opus[1m]"):
            got, read = self.build("lab", "--model", name, "--why", "省用量")
            self.assertEqual((got["set_model"], got["why"], got["wait"], got["text"], read),
                             (name, "省用量", 30, "", []), "stdin not read")

    def test_what_is_refused(self):
        for argv, said in ((("lab", "--model", "sonnet"), "--why"),
                           (("lab", "--model"), "要給模型名字"),
                           (("lab", "--model", "--why", "w"), "要給模型名字"),
                           (("lab", "--model", "a b", "--why", "w"), "要給模型名字"),
                           (("lab", "--model", "sonnet", "--why", "w", "hello"), "單獨用"),
                           (("lab", "--model", "sonnet", "--why", "w", "--reset"), "單獨用"),
                           (("lab", "--model", "sonnet", "--why", "w", "--rename", "x"), "單獨用"),
                           (("lab", "--model", "sonnet", "--why", "w", "--json", "p.json"), "單獨用")):
            self.assertIn(said, self.refused(*argv), argv)


class ChanOps(Build):
    """C-164 stage 0: --detach | --archive [--force] | --unarchive back|new|restore [--force] | --stop, with --why (the
    bot's side: dcbot/tests/test_chanops.py)."""
    def test_what_goes_to_the_bot(self):
        for argv, op in ((("--detach",), {"op": "detach"}), (("--archive",), {"op": "archive"}),
                         (("--archive", "--force"), {"op": "archive", "force": True}),
                         (("--unarchive", "back"), {"op": "unarchive", "how": "back"}),
                         (("--force", "--unarchive", "back"), {"op": "unarchive", "how": "back", "force": True}),
                         (("--unarchive", "new"), {"op": "unarchive", "how": "new"}),
                         (("--unarchive", "restore"), {"op": "unarchive", "how": "restore"}),
                         (("--stop",), {"op": "stop"})):
            got, read = self.build("lab", *argv, "--why", "使用者說的")
            self.assertEqual((got["chanop"], got["why"], got["wait"], got["text"], read), (op, "使用者說的", 120, "", []),
                             argv)

    def test_what_is_refused(self):
        for argv, said in ((("lab", "--detach"), "--why"),
                           (("lab", "--detach", "--stop", "--why", "w"), "一次只能用一個"),
                           (("lab", "--unarchive", "--why", "w"), "back"),
                           (("lab", "--unarchive", "later", "--why", "w"), "back"),
                           (("lab", "--stop", "--force", "--why", "w"), "--force 只跟"),
                           (("lab", "--detach", "--force", "--why", "w"), "--force 只跟"),
                           (("lab", "--unarchive", "new", "--force", "--why", "w"), "--force 只跟"),
                           (("lab", "--force", "--why", "w", "hi"), "--force 只跟"),
                           (("lab", "--archive", "--why", "w", "hello"), "單獨用"),
                           (("lab", "--archive", "--why", "w", "--reset"), "單獨用"),
                           (("lab", "--stop", "--why", "w", "--json", "p.json"), "--json")):
            self.assertIn(said, self.refused(*argv), argv)


class ResumeWhy(Build):
    """C-164 drill 11-21: --resume with --why, for the card and #audit of an attached pane (it was refused)."""
    def test_the_why_goes_with_it(self):
        got, _ = self.build("lab", "--resume", "1a2b", "--why", "使用者說的")
        self.assertEqual((got["resume"], got["why"]), ("1a2b", "使用者說的"))


class StdinNotForEver(Build):
    """C-239: `dc post <channel> --file x` with no text read stdin, and an open pipe with nothing in it held it for
    hours with nothing posted."""

    def test_a_file_takes_the_text_on_stdin_as_a_caption(self):
        f = os.path.join(self.dir, "p.json")
        got, read = self.build("lab", "--file", f, stdin="a caption\n")
        self.assertEqual((read, got["text"], got["file_name"]), ([1], "a caption", "p.json"))
        got, read = self.build("lab", "--file", f, "--file", f, "週報")
        self.assertEqual((read, got["text"], len(got["more_files"])), ([], "週報", 1))

    def test_a_file_with_a_stdin_that_stays_silent_goes_without_text(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(post.read_stdin(0.3, self.pipe(close=False), quiet=True), "")
        self.assertIn("0.3", err.getvalue())  # said on stderr: a command that is only slow would lose its text in silence
        self.assertIn("altention dc post", err.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):  # text that came and ended in time: nothing said
            self.assertEqual(post.read_stdin(0.3, self.pipe(b"whole\n"), quiet=True), "whole\n")
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(callable(post.read_stdin.for_file))  # (main() hands build() this one when a file is given)
        self.assertLessEqual(post.FILE_STDIN_WAIT, 5)

    def test_a_pause_after_the_first_byte_loses_nothing(self):
        # the limit is only for a stdin that gives nothing at all: (echo a; sleep; echo b) | dc post ch (reviewer, C-239)
        r, w = os.pipe()
        self.addCleanup(os.close, r)

        def feed():
            os.write(w, b"part1\n")
            time.sleep(1.0)  # longer than the 0.3 limit below
            os.write(w, b"part2\n")
            os.close(w)
        th = threading.Thread(target=feed)
        th.start()
        self.assertEqual(post.read_stdin(0.3, r), "part1\npart2\n")
        th.join()
        r2, w2 = os.pipe()
        self.addCleanup(os.close, r2)
        self.addCleanup(os.close, w2)
        with self.assertRaises(SystemExit):  # nothing at all: still an error
            post.read_stdin(0.3, r2)
        self.assertGreaterEqual(post.STDIN_WAIT, 120)

    def test_no_text_and_no_file_still_reads_stdin(self):
        got, read = self.build("lab", stdin="from a pipe\n")
        self.assertEqual((read, got["text"]), ([1], "from a pipe"))

    def pipe(self, data=b"", close=True):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        if data:
            os.write(w, data)
        if close:
            os.close(w)
        else:
            self.addCleanup(os.close, w)
        return r

    def test_the_text_on_a_pipe_is_read_to_its_end(self):
        line = "日本語 and more\n"  # (kept under what a pipe holds: the writer here is this test, not another process)
        self.assertEqual(post.read_stdin(1, self.pipe(line.encode() * 2000)), line * 2000)
        self.assertEqual(post.read_stdin(1, self.pipe()), "")

    def test_an_open_pipe_with_nothing_on_it_is_said_not_waited_on(self):
        with self.assertRaises(SystemExit) as e:
            post.read_stdin(0.3, self.pipe(close=False))
        self.assertIn("0.3", str(e.exception.code))

    def test_a_stdin_that_is_no_file_is_read_as_it_was(self):
        with mock.patch("sys.stdin", io.StringIO("put in its place\n")):
            self.assertEqual(post.read_stdin(0.2), "put in its place\n")
        with mock.patch("sys.stdin", io.StringIO("and for a file\n")):
            self.assertEqual(post.read_stdin.for_file(), "and for a file\n")

    def test_a_terminal_is_no_text(self):
        master, slave = __import__("pty").openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.assertEqual(post.read_stdin(0.2, slave), "")


if __name__ == "__main__":
    unittest.main()
