"""C-164 stage 0: altention dc post <channel> --detach | --archive [--force] | --unarchive back|new|restore [--force] |
--stop --why "…" (bot/chanops.py): the owner's commands and buttons, through the same code, by another channel's
Claude; what a button would ask is refused with why, --force goes where the button would. And D6: an archived
conversation whose window is gone is opened again where its C-201 record says (a session renamed in tmux included)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import types
import unittest
from unittest import mock

from bot import archive, chanops, config, main, posts, remote, routes, where
from tests import fakepane
from tests.test_archive import Chan as ArchChan, FakeBot

P = {"socket": "/s", "id": "%5", "pid": "100"}


class Chan(ArchChan):
    def __init__(self, cid, name):
        super().__init__(cid)
        self.name = name

    async def send(self, text=None, view=None, **kw):
        self.sent.append(text if text is not None else kw.get("content"))


class Bot(FakeBot):
    def __init__(self, chans):
        super().__init__(chans)
        self.audits, self.offered, self.stopped = [], [], []
        self.setup = types.SimpleNamespace(offer=self.offer)
        self.stop_said = (True, "已中止。")

    async def offer(self, ch):
        self.offered.append(ch.id)

    async def audit(self, text):
        self.audits.append(text)

    async def stop_work(self, ch, st):
        self.stopped.append(ch.id)
        return self.stop_said

    async def detach(self, ch, st, why="detached", to=None):
        await super().detach(ch, st, why, to)
        return "已卸下。"


class Base(unittest.TestCase):
    def setUp(self):
        self.alive = True

        async def alive(t):
            return self.alive
        for patcher in fakepane.patchers(alive=alive):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.bound = []
        q = mock.patch.object(routes, "bind", lambda pane, cid: self.bound.append(cid))
        q.start()
        self.addCleanup(q.stop)
        self.a, self.b, self.c = Chan(1, "st-1"), Chan(2, "st-0"), Chan(3, "other")
        self.bot = Bot([self.a, self.b, self.c])
        self.bot.archive = self.arch = archive.Archive(self.bot)

        async def unarchive(ch, rec, cwd, fallback=None):
            ch.category = "project"
        self.arch.unarchive = unarchive
        self.ops = chanops.ChanOps(types.SimpleNamespace(bot=self.bot))

    def ask(self, cid, op, sender=1, **more):
        ch = self.bot.chans[cid]
        sender_ch = self.bot.chans.get(sender)
        post = {"chanop": dict({"op": op}, **more), "why": "使用者說的"}
        return asyncio.run(self.ops.ask(ch, sender_ch, "#%s" % sender_ch.name if sender_ch else "lap 上的 Claude", post))

    def archived_conversation(self, cid=2, **rec):
        self.bot.channels_state[str(cid)] = {"archived": dict({"pane": P, "pane_session": "st", "home": None,
                                                               "session_id": "sid", "cwd": "/w"}, **rec)}


class Unarchive(Base):
    def test_back_to_its_pane_said_there_and_in_audit(self):
        self.archived_conversation()
        ok, said = self.ask(2, "unarchive", how="back")
        self.assertTrue(ok, said)
        self.assertIn("#st-0 接回原本的對話了", said)
        st = self.bot.channels_state["2"]
        self.assertEqual((st["pane"], st["session_id"], self.bound), (P, "sid", [2]))
        self.assertIn("🔗 由 #st-1 接回原本的對話：使用者說的", self.b.sent)
        self.assertEqual(len(self.bot.audits), 1)
        self.assertIn("--unarchive back：#st-1 對 #st-0（使用者說的）", self.bot.audits[0])

    def test_followed_elsewhere_refused_then_moved_with_force(self):
        self.archived_conversation()
        self.bot.channels_state["3"] = {"pane": dict(P), "cwd": "/w"}
        ok, said = self.ask(2, "unarchive", how="back")
        self.assertFalse(ok)
        self.assertIn("現在接在 #other", said)
        self.assertIn("--force", said)
        self.assertIn("archived", self.bot.channels_state["2"], "nothing taken without --force")
        self.assertEqual((self.bot.detached, self.bot.audits, self.b.sent), ([], [], []))
        ok, said = self.ask(2, "unarchive", how="back", force=True)
        self.assertTrue(ok, said)
        self.assertEqual(self.bot.detached, [3], "the channel following it lets go, as 「移到這裡」")
        self.assertEqual(self.bot.taken_to, 2, "and is told the conversation went to #st-0 (C-213 (3))")
        self.assertEqual(self.bot.channels_state["2"]["pane"], P)
        self.assertIn("--force", self.bot.audits[-1])

    def test_a_machine_that_does_not_answer_nothing_opened(self):
        self.archived_conversation(pane=dict(P, host="far"))
        self.alive = None
        with mock.patch.object(archive.tmuxio, "standing", mock.AsyncMock(return_value="unknown")):
            ok, said = self.ask(2, "unarchive", how="back")
        self.assertFalse(ok)
        self.assertIn("沒有接回", said)
        self.assertEqual(self.bot.tmux.started, [])
        self.assertIn("archived", self.bot.channels_state["2"])

    def test_new_puts_the_setup_card(self):
        self.archived_conversation()
        ok, said = self.ask(2, "unarchive", how="new")
        self.assertTrue(ok)
        self.assertEqual(self.bot.offered, [2])
        self.assertNotIn("2", self.bot.channels_state, "a new start, as the button")
        self.assertIn("--new-claude", said)

    def test_restore_only_what_is_not_a_conversation(self):
        self.bot.channels_state["2"] = {"plain": True, "archived": {"why": "by_owner", "kind": "plain"}}
        ok, said = self.ask(2, "unarchive", how="back")
        self.assertFalse(ok)
        self.assertIn("--unarchive restore", said)
        self.b.sent.clear()
        ok, said = self.ask(2, "unarchive", how="restore")
        self.assertTrue(ok, said)
        self.assertNotIn("archived", self.bot.channels_state["2"])
        self.assertIn("搬回", said, "the sender is told where it went")
        self.assertEqual(len(self.b.sent), 1, "one line in the channel, who restored it and why (C-213 (4)): %r" % self.b.sent)
        self.assertIn("使用者說的", self.b.sent[0])
        self.archived_conversation(cid=3)
        ok, said = self.ask(3, "unarchive", how="restore")
        self.assertFalse(ok)
        self.assertIn("--unarchive back", said)

    def test_not_archived_or_nothing_to_take_back(self):
        self.bot.channels_state["2"] = {"tmux": "dc-x", "session_id": "s", "cwd": "/w"}
        self.assertIn("沒有封存", self.ask(2, "unarchive", how="back")[1])
        self.archived_conversation(pane=None, session_id=None)
        ok, said = self.ask(2, "unarchive", how="back")
        self.assertFalse(ok)
        self.assertIn("--unarchive new", said)


class RecordPlace(Base):
    """D6: the C-201 record's place is kept when archived, and a gone window is opened where it says."""
    def this_machine(self, name):
        q = mock.patch.object(remote, "this_machine", lambda: name)
        q.start()
        self.addCleanup(q.stop)

    def test_a_record_of_another_machine_than_this_one_for_a_pane_here_not_taken(self):
        """#code-review low 3 / #code-review-2 item 2: a pane of this machine has no host; a record naming another
        machine (written before a takeover) is not this pane's place."""
        self.this_machine("lap")
        self.archived_conversation(place={"machine": "old-bot", "session": "x"})
        self.alive = False
        self.ask(2, "unarchive", how="back")
        self.assertEqual(self.bot.channels_state["2"]["home"]["session"], "st")

    def test_archived_with_its_place_reopened_in_the_session_seen(self):
        self.this_machine("lap")
        st = {"pane": P, "pane_session": "st", "session_id": "sid", "cwd": "/w"}
        st["where"] = dict(where.record(st, "st-0", "lap", "dcbot"))
        st["where"]["place"] = dict(st["where"]["place"], session="renamed")  # (what the look saw after a rename)
        rec = archive.record(st)
        self.assertEqual(rec["place"]["session"], "renamed")
        self.bot.channels_state["2"] = {"archived": rec}
        self.alive = False
        ok, said = self.ask(2, "unarchive", how="back")
        self.assertTrue(ok, said)
        self.assertEqual(self.bot.channels_state["2"]["home"]["session"], "renamed", "not pane_session's old name")
        self.assertEqual(self.bot.tmux.started, [2])

    def test_a_record_of_another_machine_is_not_taken_for_the_session(self):
        self.archived_conversation(pane=dict(P, host="far"), place={"machine": "lap", "session": "x"})
        self.alive = False
        with mock.patch.object(archive.tmuxio, "standing", mock.AsyncMock(return_value="gone")):
            ok, said = self.ask(2, "unarchive", how="back")
        self.assertTrue(ok, said)
        self.assertEqual(self.bot.channels_state["2"]["home"]["session"], "st")

    def test_in_use_already_refused(self):
        self.archived_conversation()
        self.bot.channels_state["2"]["tmux"] = "dc-x"
        ok, said = self.ask(2, "unarchive", how="back")
        self.assertFalse(ok)
        self.assertIn("已經在用", said)
        self.assertEqual((self.bound, self.bot.audits), ([], []))

    def test_an_old_record_without_a_place_as_before(self):
        self.archived_conversation()
        self.alive = False
        self.ask(2, "unarchive", how="back")
        self.assertEqual(self.bot.channels_state["2"]["home"]["session"], "st")


class Archive(Base):
    def setUp(self):
        super().setUp()
        self.put = []

        async def put(ch, force=False, adopt=False):
            self.put.append((ch.id, force))
            self.bot.channels_state[str(ch.id)] = {"archived": {"why": "by_owner"}}
            return "📦 已封存：x。", None
        self.arch.put = put
        self.bot.channels_state["2"] = {"tmux": "dc-x", "session_id": "s", "cwd": "/w"}

    def test_idle_archived(self):
        ok, said = self.ask(2, "archive")
        self.assertTrue(ok)
        self.assertEqual(self.put, [(2, False)])
        self.assertIn("📦 由 #st-1 封存：使用者說的", self.b.sent)

    def test_at_work_refused_unless_force(self):
        self.bot.channels_state["2"]["busy"] = True
        with mock.patch.object(archive.Archive, "still_working", mock.AsyncMock(return_value=True)):
            ok, said = self.ask(2, "archive")
            self.assertFalse(ok)
            self.assertIn("--force", said)
            self.assertEqual(self.put, [])
            ok, said = self.ask(2, "archive", force=True)
        self.assertTrue(ok)
        self.assertEqual(self.put, [(2, True)], "as 「還是封存」")

    def test_busy_only_as_put_sees_it_refused_without_its_question(self):
        """still_working() said idle, put() a moment later saw it at work and asked with its buttons: nothing was
        archived, and the Claude is told busy, not the owner's question with no button."""
        async def put(ch, force=False, adopt=False):
            self.put.append((ch.id, force))
            return "要等它做完，還是現在就封存？", object()
        self.arch.put = put
        ok, said = self.ask(2, "archive")
        self.assertFalse(ok)
        self.assertIn("--force", said)
        self.assertNotIn("要等它做完", said)
        self.assertEqual((self.bot.audits, self.b.sent), ([], []))

    def test_its_own_conversation_refused(self):
        ok, said = self.ask(2, "archive", sender=2)
        self.assertFalse(ok)
        self.assertIn("自己的頻道", said)
        self.assertEqual(self.put, [])

    def test_a_system_channel_refused_by_archive_itself(self):
        self.c.name = "audit"
        with mock.patch.object(archive, "SYSTEM_NAMES", lambda: ("audit",)):
            ok, said = self.ask(3, "archive")
        self.assertFalse(ok)
        self.assertIn("不能封存", said)


class DetachStop(Base):
    def test_detach_an_attached_pane(self):
        self.bot.channels_state["2"] = {"pane": P, "cwd": "/w", "session_id": "s"}
        ok, said = self.ask(2, "detach")
        self.assertTrue(ok)
        self.assertEqual(self.bot.detached, [2])
        self.assertIn("🔌 由 #st-1 卸下：使用者說的", self.b.sent)

    def test_detach_an_archived_channel_refused(self):
        self.archived_conversation()
        ok, said = self.ask(2, "detach")
        self.assertFalse(ok)
        self.assertIn("--unarchive back", said)
        self.assertEqual(self.bot.detached, [])

    def test_detach_with_nothing_attached_refused(self):
        self.bot.channels_state["2"] = {"tmux": "dc-x", "cwd": "/w"}
        ok, said = self.ask(2, "detach")
        self.assertFalse(ok)
        self.assertIn("--reset", said)
        self.assertEqual((self.bot.detached, self.bot.audits), ([], []))

    def test_stop_another_channel(self):
        self.bot.channels_state["2"] = {"tmux": "dc-x", "cwd": "/w", "busy": True}
        ok, said = self.ask(2, "stop")
        self.assertEqual((ok, said, self.bot.stopped), (True, "已中止。", [2]))
        self.assertIn("⏹️ 由 #st-1 中止這一輪：使用者說的", self.b.sent)
        self.bot.stop_said = (False, "這個頻道沒有正在跑的工作。")
        ok, said = self.ask(2, "stop")
        self.assertFalse(ok)
        self.assertEqual(len(self.bot.audits), 1, "nothing stopped: not in #audit")

    def test_stop_its_own_or_nothing_there_refused(self):
        self.bot.channels_state["2"] = {"tmux": "dc-x", "cwd": "/w", "busy": True}
        self.assertIn("自己的頻道", self.ask(2, "stop", sender=2)[1])
        self.bot.channels_state["3"] = {"plain": True}
        self.assertIn("--stop 不適用", self.ask(3, "stop")[1])
        self.assertEqual(self.bot.stopped, [])

    def test_unknown_op(self):
        ok, said = self.ask(2, "explode")
        self.assertFalse(ok)


class RealStop(Base):
    """#code-review-2 item 3/4: --stop through the bot's own stop_work() and mode(), print by default included."""
    def setUp(self):
        super().setUp()
        self.bot.stop_work = types.MethodType(main.Bot.stop_work, self.bot)
        self.bot.mode = types.MethodType(main.Bot.mode, self.bot)
        self.bot.procs = {}
        self.stops = []

        async def stop(ch):
            self.stops.append(ch.id)
            return self.stopped
        self.bot.tmux.stop, self.bot.tmux.unanswered = stop, lambda ch: None
        self.stopped = True

    def test_tmux(self):
        self.bot.channels_state["2"] = {"tmux": "dc-x", "cwd": "/w", "session_id": "s", "mode": "tmux"}
        self.assertEqual(self.ask(2, "stop"), (True, "已中止。"))
        self.stopped = False
        self.assertEqual(self.ask(2, "stop"), (False, "這個頻道沒有正在跑的工作。"))
        self.assertEqual(self.stops, [2, 2])

    def test_terminal_ctrl_c(self):
        keys = []

        async def press(pane, *k):
            keys.append((pane["id"], k))
        self.bot.channels_state["2"] = {"kind": "terminal", "pane": {"socket": "s", "id": "%1"}, "cwd": "/w"}
        with fakepane.replace("keys", press):
            self.assertEqual(self.ask(2, "stop"), (True, "已送出 Ctrl-C。"))
        self.assertEqual((keys, self.stops), ([("%1", ("C-c",))], []))

    def test_print_by_default_with_no_mode_written(self):
        killed = []
        with mock.patch.object(config, "BRIDGE", "print"):
            self.bot.channels_state["2"] = {"cwd": "/w"}  # (a first claude -p: no conversation id kept yet)
            self.bot.procs["2"] = types.SimpleNamespace(kill=lambda: killed.append(1))
            self.assertEqual(self.ask(2, "stop"), (True, "已中止。"))
            self.bot.channels_state["2"] = {"cwd": "/w", "session_id": "s"}
            self.bot.procs.clear()
            self.assertEqual(self.ask(2, "stop"), (False, "這個頻道沒有正在跑的工作。"))
        self.assertEqual((killed, self.stops), ([1], []))


class Through(unittest.TestCase):
    """posts.Posts.handle() hands a chanop post to ChanOps.ask() and answers with what it said."""
    def test_routed(self):
        from tests.test_posts import Bot as PBot, Chan as PChan
        bot = PBot()
        a, b = PChan(1, "st-1"), PChan(2, "st-0")
        bot.chans = {1: a, 2: b}
        bot.guild.text_channels = [a, b]
        bot.channels_state = {"1": {"tmux": "dc-a", "cwd": "/w"}, "2": {"tmux": "dc-x", "cwd": "/w"}}
        p = posts.Posts(bot)
        asked = []

        async def ask(ch, sender_ch, sender, post):
            asked.append((ch.id, sender_ch.id, sender, post["chanop"]))
            return True, "好了"
        p.chanops.ask = ask
        got = {"messages": []}

        async def go():
            posts.SENT.set(got)
            await p.handle({"channel": "st-0", "chanop": {"op": "stop"}, "why": "w", "from_channel": "1", "wait": 120})
        asyncio.run(go())
        self.assertEqual(asked, [(2, 1, "#st-1", {"op": "stop"})])
        r = posts.receipt_of(got)
        self.assertEqual((r["ok"], r["text"]), (True, "好了"))


if __name__ == "__main__":
    unittest.main()
