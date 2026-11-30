"""!resume, the recap and the history of a conversation as the owner reads them (bot/sessions.py), and dcctl history. Where
Claude Code keeps conversations and how they are read is the connector's (its sessions.py, tested beside it since stage 3b
step 1.7); here the words, the lists, and what a channel remembers."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py; 11-08: one left a real dcremote-owner)
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest

import bot  # noqa: F401  (first: it puts the engine's folder on the path; the connectors lie beside dcbot/)
from altention.connectors.claude_code import sessions as cc_sessions
from bot import sessions, toclaude
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def line(kind, content, **extra):
    return json.dumps(dict({"type": kind, "message": {"role": kind, "content": content}}, **extra),
                      ensure_ascii=False, separators=(",", ":")) + "\n"


def human(text):
    return line("user", text, origin={"kind": "human"})


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.tmp.name
        self.dir = cc_sessions.project_dir("/work/my.proj")
        os.makedirs(self.dir)

    def tearDown(self):
        if self.old is None:
            del os.environ["CLAUDE_CONFIG_DIR"]
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old
        self.tmp.cleanup()

    def write(self, sid, text, mtime):
        path = os.path.join(self.dir, sid + ".jsonl")
        with open(path, "w") as f:
            f.write(text)
        os.utime(path, (mtime, mtime))
        return path

    def test_pick_and_listing(self):
        self.write("aaaa1111-x", human("old one"), 100)
        self.write("bbbb2222-y", human("new one") + human("its last"), 200)
        self.write("cccc3333-z", line("assistant", [{"type": "text", "text": "nobody typed here"}]), 300)
        items = cc_sessions.recent("/work/my.proj")
        self.assertEqual([s["id"] for s in items], ["bbbb2222-y", "aaaa1111-x"])
        self.assertEqual(sessions.pick(items, "2")["id"], "aaaa1111-x")
        self.assertEqual(sessions.pick(items, "bbbb")["id"], "bbbb2222-y")
        self.assertIsNone(sessions.pick(items, "3"))
        self.assertIsNone(sessions.pick(items, "bb"))
        text = sessions.listing(items, current="bbbb2222-y", mine=["aaaa1111-x"])
        self.assertIn("`bbbb2222`　← 目前", text)
        self.assertIn("`aaaa1111`　★", text)
        self.assertIn("its last", text)
        self.assertIn("其他頻道使用中", sessions.listing(items, taken=["aaaa1111-x"]))
        self.assertIn("還沒有", sessions.listing(cc_sessions.recent("/nowhere")))

    def test_remember_keeps_order_without_duplicates(self):
        st = {}
        for sid in ("a", "b", None, "a"):
            sessions.remember(st, sid)
        self.assertEqual(st["history"], ["b", "a"])


class History(unittest.TestCase):
    def test_format_message(self):
        loader = importlib.machinery.SourceFileLoader("dcctl", os.path.join(ROOT, "tools", "dcctl"))
        dcctl = importlib.util.module_from_spec(importlib.util.spec_from_loader("dcctl", loader))
        loader.exec_module(dcctl)
        m = {"id": "42", "timestamp": "2026-10-02T17:00:00+00:00", "author": {"username": "owner"},
             "content": "x" * 30, "reactions": [{"emoji": {"name": "👀"}}],
             "attachments": [{"filename": "a.png", "url": "https://cdn/a.png"}]}
        out = dcctl.format_message(m, 10)
        self.assertIn("owner 👀 (id 42)", out)
        self.assertIn("x" * 10 + "…（共 30 字", out)
        self.assertIn("[附件] a.png https://cdn/a.png", out)
        self.assertIn("x" * 30, dcctl.format_message(m, 0))
        self.assertIn("機器人", dcctl.format_message({"id": "1", "timestamp": "2026-10-02T17:00:00+00:00",
                                                     "author": {"bot": True}, "content": ""}))


class Recap(unittest.TestCase):
    def test_last_exchanges_from_the_end_of_a_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            say = lambda t: line("assistant", [{"type": "text", "text": t}])  # noqa: E731
            with open(path, "w") as f:
                f.write(human("one") + say("thinking aloud") + line("assistant", [{"type": "tool_use", "name": "Bash"}])
                        + line("user", [{"type": "tool_result", "content": "x"}]) + say("answer one")
                        + line("assistant", [{"type": "text", "text": "side"}], isSidechain=True)
                        + human("two") + say("answer two") + human("three"))
            self.assertEqual(sessions.recap(path, 2), [("two", "answer two"), ("three", "")])
            self.assertEqual(sessions.recap(path, 9)[0], ("one", "answer one"))
            self.assertEqual(sessions.recap(os.path.join(tmp, "missing")), [])
            small = sessions.recap(path, 9, tail_bytes=200)  # only the end is read; a cut first line is dropped
            self.assertEqual(small[-1], ("three", ""))
            self.assertLess(len(small), 3)

    def test_whole_history_as_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            with open(path, "w") as f:
                f.write(line("user", "first\nprompt", origin={"kind": "human"}, timestamp="2026-10-02T17:00:00.000Z")
                        + line("assistant", [{"type": "text", "text": "x" * 3000}]) + human("second"))
            msgs = sessions.history_messages(path)
            self.assertTrue(msgs[0].startswith("🧑 **"))
            self.assertIn("> first\n> prompt", msgs[0])
            self.assertEqual(sum(m.count("x") for m in msgs), 3000, "nothing is cut")
            self.assertTrue(all(len(m) <= 2000 for m in msgs))
            self.assertEqual(msgs[-1], "（這一輪沒有文字回覆）")
            self.assertEqual(sessions.recap(path, None, None, stamps=True)[0][2], "2026-10-02T17:00:00.000Z")

    def test_background_tasks_and_queued_messages_open_turns_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            note = "<task-notification>\n<task-id>T1</task-id>\n<status>completed</status>\n<summary>Run B1b finished</summary>\n</task-notification>"
            att = lambda prompt, mode: json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "prompt": prompt,  # noqa: E731
                                                                                         "commandMode": mode}}) + "\n"
            with open(path, "w") as f:
                f.write(human("start the run") + line("assistant", [{"type": "text", "text": "Started."}])
                        + att(note, "task-notification") + line("assistant", [{"type": "text", "text": "B1b: loss 0.12"}])
                        + line("user", note, origin={"kind": "task-notification"})  # the same one, delivered: not twice
                        + att("also log it", "prompt") + line("assistant", [{"type": "text", "text": "Logged."}]))
            pairs = sessions.recap(path, None, None)
            self.assertEqual(pairs, [("start the run", "Started."), ("⚙️ 背景工作完成：Run B1b finished", "B1b: loss 0.12"),
                                     ("（處理中途補充）also log it", "Logged.")])
            msgs = sessions.history_messages(path)
            self.assertTrue(any(m.startswith("⚙️ **") and "Run B1b finished" in m for m in msgs))
            self.assertIn("B1b: loss 0.12", msgs)

    def test_recap_text(self):
        text = sessions.recap_text([("line a\nline b", "reply " + "x" * 3000), ("q", "")], 400, 50)
        self.assertIn("> line a\n> line b\n", text)
        self.assertIn("…（略）", text)
        self.assertIn("> q\n（這一輪還沒有回覆）", text)
        self.assertIn("讀不到", sessions.recap_text([]))

    def test_the_words_for_what_opened_a_turn(self):
        self.assertEqual(sessions.worded(None, "typed"), "typed")
        self.assertEqual(sessions.worded("midway", "also log it"), "（處理中途補充）also log it")
        self.assertEqual(sessions.worded("task", "Run B1b finished"), "⚙️ 背景工作完成：Run B1b finished")
        self.assertEqual(sessions.worded("task", None), "⚙️ 背景工作完成：（沒有說明）")
        self.assertEqual(sessions.worded("task", "x" * 400), "⚙️ 背景工作完成：" + "x" * 300, "a long summary is cut here, not in the connector")

    def test_a_conversation_read_on_another_machine_reads_the_same(self):
        """tools/dcremote backfill sends the turns as the connector gives them (plain data, through JSON); the bot words
        them with the same function as for a transcript of its own machine."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            note = "<task-notification>\n<task-id>T1</task-id>\n<summary>Run B1b finished</summary>\n</task-notification>"
            with open(path, "w") as f:
                f.write(line("user", "first\nprompt", origin={"kind": "human"}, timestamp="2026-10-02T17:00:00.000Z")
                        + line("assistant", [{"type": "text", "text": "x" * 3000}])
                        + line("user", note, origin={"kind": "task-notification"}, timestamp="2026-10-02T18:00:00.000Z")
                        + line("assistant", [{"type": "text", "text": "B1b: loss 0.12"}]) + human("second"))
            sent = json.loads(json.dumps(cc_sessions.turns(path, None, None)))
            self.assertEqual(sessions.messages_of(sent), sessions.history_messages(path))
            self.assertEqual(sessions.messages_of([]), [])
            self.assertEqual(sessions.backfilled({"session_id": "s", "turns": sent}), sessions.history_messages(path))
            self.assertEqual(sessions.backfilled({"session_id": "s", "messages": ["made over there"]}), [],
                             "the ready-made messages of stage 3b step 1.7 are no longer read (nor sent)")
            self.assertEqual(sessions.backfilled({"session_id": "s", "turns": []}), [])
            self.assertEqual(sessions.backfilled({}), [])



# The words the bot puts in front of a message, as their writers make them (C-213 (2)): main.py's attach note_next
# (copied: it is made inside Bot.attach), its rename note, bot/moving.py's notes (the locale's), posts.tell's and
# posts.for_claude's own frame (called).
ATTACH_NOTE = ("（機器人通知：這個對話已接到 Discord 的 #%s（頻道 ID %d），使用者會在那裡跟你對話。你每輪最後的回覆會貼到 "
               "Discord：Discord 不支援表格，用清單。要給使用者看檔案（PDF、圖片、報告）就用 `%s dc post %d "
               "--file <路徑> \"說明\"` 傳到頻道（上限 8 MB），不要只在這台電腦上打開。）" % ("lab", 42, "altention", 42))
RENAME_NOTE = "（機器人通知：這個頻道已從 #%s 改名為 #%s，頻道 ID %d。之後提到或讀這個頻道請用新名字或 ID。）" % ("a", "b", 42)


class BotWords(unittest.TestCase):
    """A recap, a history and the !resume list show what was said, not what the bot put around it (C-213 (2), C-01)."""

    def test_a_note_told_with_the_next_message_is_not_shown(self):
        self.assertEqual(sessions.worded(None, ATTACH_NOTE + "\nhi there"), "hi there")
        self.assertEqual(sessions.opened(None, RENAME_NOTE + "\nnext"), ("next", "owner"))
        moved = (toclaude.NOTE % (toclaude.MOVED_PANE % ("s", "lap:1.0")) + toclaude.NOTE % (toclaude.MOVED_FOLDER % ("/a", "/b")))
        self.assertEqual(sessions.worded(None, moved + "\ngo on"), "go on", "two notes, one after the other")
        self.assertEqual(sessions.worded("midway", ATTACH_NOTE + "\nalso this"), sessions.midway() + "also this")

    def test_a_message_that_is_only_the_bots(self):
        words, who = sessions.opened(None, ATTACH_NOTE)
        self.assertEqual(who, "notice")
        self.assertNotIn("（機器人通知", words)
        self.assertIn("#lab", words)
        long_one = sessions.opened(None, "（機器人通知：" + "x" * 500 + "）")[0]
        self.assertIn("x" * sessions.NOTICE_CUT + "…", long_one)
        self.assertNotIn("x" * (sessions.NOTICE_CUT + 1), long_one, "a long note is cut, as a task's summary")
        words, who = sessions.opened(None, "（機器人通知）#b 的 Claude 正在等使用者，暫時不會回你。")
        self.assertEqual(who, "notice")
        self.assertIn("#b 的 Claude 正在等使用者", words)
        self.assertNotIn("（機器人通知）", words)

    def test_a_post_from_another_channel_is_its_sender_and_its_words(self):
        from bot import posts
        handed = posts.for_claude("#side", "100000000000000042", "line one\n> quoted already\n\nline three")
        words, who = sessions.opened(None, handed)
        self.assertEqual(who, "relay")
        self.assertIn("#side", words)
        self.assertIn("line one\n> quoted already\n\nline three", words)
        self.assertNotIn("<<<", words)
        self.assertNotIn("要回覆就用", words)
        self.assertEqual(sessions.opened(None, ATTACH_NOTE + "\n" + handed)[1], "relay", "a note in front of a post")
        before = posts.for_claude("#side", None, "x", before="（暫停期間留著的）")
        self.assertEqual(sessions.opened(None, before), (sessions.alt_text.t("sessions.relay", sender="#side", text="x"), "relay"))

    def test_nothing_after_a_post_is_dropped(self):
        """#code-review on 2dd2cb51: what follows a post's quote was lost. Claude Code hands queued messages over as
        one: two posts, a post and the owner's words, a post with attachments."""
        from bot import posts
        a = posts.for_claude("#a", "100000000000000041", "hello A")
        b = posts.for_claude("#b", "100000000000000042", "hello B\nline 2")
        relay = lambda sender, text: (sessions.alt_text.t("sessions.relay", sender=sender, text=text), "relay")  # noqa: E731
        self.assertEqual(sessions.parts(None, a + "\n" + b), [relay("#a", "hello A"), relay("#b", "hello B\nline 2")])
        self.assertEqual(sessions.parts(None, a + "\nand my own words\nover two lines"),
                         [relay("#a", "hello A"), ("and my own words\nover two lines", "owner")])
        self.assertEqual(sessions.parts(None, "first mine\n" + a + "\nthen mine"),
                         [("first mine", "owner"), relay("#a", "hello A"), ("then mine", "owner")])
        with_files = posts.for_claude("#a", None, "see these", files=["a.png", "b.pdf"])
        got = sessions.parts(None, with_files + "\nok")
        self.assertEqual([who for _, who in got], ["relay", "owner"])
        self.assertIn("a.png", got[0][0])
        self.assertIn("b.pdf", got[0][0])
        self.assertEqual(got[1][0], "ok")
        self.assertEqual(sessions.parts("midway", a + "\nmine"), [relay("#a", "hello A"), (sessions.midway() + "mine", "owner")])
        self.assertEqual(sessions.parts("midway", "one\n" + a + "\ntwo"),
                         [(sessions.midway() + "one", "owner"), relay("#a", "hello A"), ("two", "owner")], "said midway once")
        words, who = sessions.opened(None, a + "\nmine")
        self.assertEqual(who, "owner", "any of it the owner's")
        self.assertIn("hello A", words)
        self.assertIn("mine", words)
        msgs = sessions.messages_of([["asked", a + "\nmine", "reply", "2026-10-02T17:00:00.000Z"]])
        self.assertTrue(msgs[0].startswith("**") and "hello A" in msgs[0], msgs)
        self.assertTrue(msgs[1].startswith("🧑 **") and msgs[1].endswith("> mine"), msgs)
        self.assertEqual(msgs[2], "reply")

    def test_a_whole_notice_does_not_take_what_follows(self):
        """#code-review on f7ea44f9: 「（機器人通知）…」 ran to the end of the message, taking the posts and words
        queued after it; and a notice among the owner's words is shown, not dropped."""
        from bot import posts
        a = posts.for_claude("#a", "100000000000000041", "hello A")
        tell = "（機器人通知）#x 的 Claude 正在等使用者"
        notice = lambda w: (sessions.alt_text.t("sessions.notice", text=w), "notice")  # noqa: E731
        relay = (sessions.alt_text.t("sessions.relay", sender="#a", text="hello A"), "relay")
        self.assertEqual(sessions.parts(None, tell + "\n" + a), [notice("#x 的 Claude 正在等使用者"), relay])
        self.assertEqual(sessions.parts(None, "mine\n（機器人通知）#x 暫停了\n" + a + "\nlast words"),
                         [("mine", "owner"), notice("#x 暫停了"), relay, ("last words", "owner")])
        self.assertEqual(sessions.parts(None, "mine\n（機器人通知：改名了）\nmore"),
                         [("mine", "owner"), notice("改名了"), ("more", "owner")], "a note after other words is shown")
        self.assertEqual(sessions.parts(None, "（機器人通知：接上了）" + tell + "\n" + a),
                         [notice("#x 的 Claude 正在等使用者"), relay], "only the leading note is left out")
        self.assertEqual(sessions.parts(None, tell + "\nline 2"), [notice("#x 的 Claude 正在等使用者 line 2")],
                         "a notice may run over lines: up to a frame, not to a line")
        self.assertEqual(sessions.opened(None, tell + "\n" + a)[1], "notice")

    def test_what_does_not_close_as_the_bot_writes_it_is_left(self):
        for text in ("（機器人通知：not closed\nhi", "say （機器人通知：x） later", "（這是 #a 傳到這個頻道的訊息；no quote",
                     "plain words"):
            self.assertEqual(sessions.opened(None, text), (text, "owner"), text)
        self.assertEqual(sessions.worded("task", ATTACH_NOTE), "⚙️ 背景工作完成：" + ATTACH_NOTE[:300], "a task's summary as it was")

    def test_recap_history_and_list_show_the_owners_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            with open(path, "w") as f:
                f.write(line("user", "PROMPT_B2 second", origin={"kind": "human"}, timestamp="2026-10-02T17:00:00.000Z")
                        + line("assistant", [{"type": "text", "text": "done."}])
                        + line("user", ATTACH_NOTE + "\nhi", origin={"kind": "human"}, timestamp="2026-10-02T18:00:00.000Z")
                        + line("assistant", [{"type": "text", "text": "hello"}])
                        + line("user", "（機器人通知）#b is waiting", origin={"kind": "human"}, timestamp="2026-10-02T19:00:00.000Z")
                        + line("assistant", [{"type": "text", "text": "ok"}]))
            text = sessions.recap_text(sessions.recap(path))
            self.assertNotIn("機器人通知：這個對話已接到", text)
            self.assertIn("> hi\nhello", text)
            msgs = sessions.history_messages(path)
            self.assertFalse(any("已接到 Discord" in m for m in msgs))
            self.assertTrue(any(m.startswith("🧑 **") and "> hi" in m for m in msgs))
            self.assertTrue(any(m.startswith("**") and "#b is waiting" in m for m in msgs), "not quoted as the owner's")
            self.assertFalse(any(m.startswith("🧑") and "#b is waiting" in m for m in msgs))
        item = {"id": "aaaa1111-x", "mtime": 0, "title": "", "first": ATTACH_NOTE + "\nfirst words",
                "last": ATTACH_NOTE + "\nlast words", "prompts": 2}
        listed = sessions.listing([item])
        self.assertIn("first words", listed)
        self.assertIn("last words", listed)
        self.assertNotIn("已接到 Discord", listed)
        self.assertIn("last words", sessions.label(item))


if __name__ == "__main__":
    unittest.main()
