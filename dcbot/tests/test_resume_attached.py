"""C-164 C1: `!resume <id>` in a channel attached to the owner's own pane (and another Claude's --resume there), as /move
does it (bot/moving.py resume_attached()): the card first; the old Claude ended at its empty box; the owner's way with
`--resume <new>` typed into their shell; not up: the old conversation typed again. Never two Claudes on one."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import types  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)
from tests.test_moving import Base, BOT, USER  # noqa: E402

from bot import main, moving  # noqa: E402


class Resume(Base):
    def setUp(self):
        super().setUp()
        self.k = self.world.add(USER, "main", claude="s1", shell=True)
        self.b, self.ch = self.bot({"pane": {"socket": USER, "id": self.k, "pid": self.world.panes[self.k]["pid"]},
                                    "pane_session": "main", "session_id": "s1", "cwd": "/w"})
        self.st = self.b.channels_state["7"]
        self.picked = {"id": "s2", "title": "舊的那個", "path": "/w/s2.jsonl", "first": ""}
        self.shown = []

        async def resume_pick(ch, st, ref):
            if ref != "s2":
                return None, None, "找不到 `%s`。" % ref
            return dict(self.picked), None, None

        async def resume_show(ch, st, far, s, held, quiet):
            self.shown.append((s["id"], s["path"], held, quiet))
        self.b.resume_pick, self.b.resume_show = resume_pick, resume_show

        async def shell_under(p):
            return True
        self.b.mover.shell_under = shell_under
        self.b.mover.claude_line = lambda p: ["claude", "--model", "opus"]

    def card(self):
        cards = []
        msg = types.SimpleNamespace()

        async def edit(content=None, view=None):
            cards.append(content)
        msg.edit = edit
        return msg, cards

    def job(self, **more):
        job, why = self.go(self.b.mover.resume_job(self.ch, self.st, "s2" + more.pop("words", "")))
        self.assertIsNone(why)
        return dict(job, **more)

    def test_the_card_asks_first(self):
        said = []

        async def send(text, view=None):
            said.append((text, view))
        self.go(self.b.mover.resume_command(self.ch, self.st, "s2", send))
        text, view = said[0]
        self.assertIn("確認｜換對話", text)
        self.assertIn("`s2`（舊的那個）", text)
        self.assertEqual([c.label for c in view.children], ["換", "取消"])
        self.assertEqual(list(self.b.mover.asked.values())[0]["kind"], "resume")
        self.assertEqual(self.world.resumed, [], "nothing typed before it is pressed")
        said.clear()
        self.go(self.b.mover.resume_command(self.ch, self.st, "nope", send))
        self.assertEqual(said, [("找不到 `nope`。", None)])

    def test_switched_in_the_same_pane_the_owners_way(self):
        msg, cards = self.card()
        self.go(self.b.mover.go(self.ch, self.job(card=msg)))
        self.assertEqual(self.world.resumed, ["claude --model opus --permission-mode default --resume s2"])
        self.assertEqual(self.world.panes[self.k]["claude"], "s2")
        self.assertEqual(self.world.max_same, 1)
        self.assertEqual(self.st["session_id"], "s2")
        self.assertIn("s1", self.st.get("history") or [], "the old one kept for !resume")
        self.assertEqual(self.shown, [("s2", "/w/s2.jsonl", [], False)])
        self.assertIn("✅ 換好了：#a 現在接著 `s2`", cards[-1])
        self.assertIn("🔁 #a 換對話：s1 → s2（擁有者）", self.b.audits[-1])

    def test_quiet_posts_no_history(self):
        msg, _ = self.card()
        self.go(self.b.mover.go(self.ch, self.job(card=msg, words=" --quiet")))
        self.assertEqual(self.shown[0][3], True)

    def test_not_up_the_old_one_taken_up_again(self):
        self.world.outcome[USER] = "other"
        first = self.world.start_claude

        def start_claude(socket, sid):
            got = first(socket, sid)
            self.world.outcome.pop(USER, None)
            return got
        self.world.start_claude = start_claude
        msg, cards = self.card()
        self.go(self.b.mover.go(self.ch, self.job(card=msg)))
        self.assertEqual(self.world.resumed, ["claude --model opus --permission-mode default --resume s2", "claude --model opus --permission-mode default --resume s1"])
        self.assertEqual((self.world.panes[self.k]["claude"], self.st["session_id"]), ("s1", "s1"))
        self.assertEqual(self.world.max_same, 1)
        self.assertIn("❌ 沒換成", cards[-1])
        self.assertIn("已經接回原本的對話", cards[-1])
        self.assertIn("沒換成對話", self.b.audits[-1])
        self.assertEqual(self.shown, [])
        rt = self.b.tmux.rt(self.ch)
        self.assertIn("s2", [p.get("session") for p in rt.closed], "the end the one not up still sends is held back")

    def test_typed_and_not_ended_left_as_it_is(self):
        self.world.outcome[USER] = "other"
        self.world.typed_hangs = True
        msg, cards = self.card()
        self.go(self.b.mover.go(self.ch, self.job(card=msg)))
        self.assertEqual(len(self.world.resumed), 1, "nothing more typed into a Claude still there")
        self.assertIn("打進去的 Claude", cards[-1])
        self.assertEqual(self.st["session_id"], "s1")

    def test_not_at_an_empty_box_nothing_typed(self):
        self.world.busy = True
        msg, cards = self.card()
        self.go(self.b.mover.resume_attached(self.ch, self.st, self.job(card=msg)))
        self.assertEqual((self.world.resumed, self.world.panes[self.k]["claude"]), ([], "s1"))
        self.assertIn("❌ 沒換成：Claude 不是停在空的輸入框", cards[-1])
        self.assertIn("原本的對話沒動", cards[-1])
        self.assertNotIn("搬", cards[-1])

    def test_a_pane_of_another_machine_that_does_not_answer_nothing_sent(self):
        self.st["pane"]["host"] = "far"
        probed = []

        async def probe(pane):
            probed.append(pane["host"])
            return None
        self.b.mover.probe = probe
        msg, cards = self.card()
        self.go(self.b.mover.resume_attached(self.ch, self.st, self.job(card=msg)))
        self.assertEqual(probed, ["far"])
        self.assertIn("問不到 far", cards[-1])
        self.assertEqual((self.world.resumed, self.world.panes[self.k]["typed"]), ([], ""))

    def test_broken_on_the_way_the_old_id_kept(self):
        async def take_up_typed(*a):
            raise RuntimeError("x")
        self.b.mover.take_up_typed = take_up_typed
        with self.assertRaises(RuntimeError):
            self.go(self.b.mover.resume_attached(self.ch, self.st, self.job(card=self.card()[0])))
        self.assertEqual(self.st["session_id"], "s1")

    def test_taken_by_another_channel_since_the_card_nothing_typed(self):
        msg, cards = self.card()
        job = self.job(card=msg)
        self.b.channels_state["8"] = {"tmux": "dc-b", "session_id": "s2"}  # (#code-review-2: the card has no end)
        self.go(self.b.mover.go(self.ch, job))
        self.assertEqual((self.world.resumed, self.world.panes[self.k]["claude"], self.st["session_id"]), ([], "s1", "s1"))
        self.assertIn("被另一個頻道（<#8>）用著", cards[-1])
        self.assertIn("原本的對話沒動", cards[-1])

    def test_on_it_already_by_then_nothing_typed(self):
        msg, cards = self.card()
        job = self.job(card=msg)
        self.st["session_id"] = "s2"
        self.go(self.b.mover.go(self.ch, job))
        self.assertEqual(self.world.resumed, [])
        self.assertIn("已經在 `s2` 這個對話上", cards[-1])

    def test_the_command_hands_it_to_the_card_not_the_window_way(self):
        handed, closed = [], []

        async def resume_command(ch, st, arg, send):
            handed.append(arg)

        async def close(*a, **k):
            closed.append(a)
        self.b.mover.resume_command = resume_command
        self.b.tmux.close = close
        self.b.chan = lambda ch: self.st
        self.b.mode = lambda st: "tmux"
        self.go(main.Bot.command(self.b, self.ch, "!resume s2", lambda *a, **k: None))
        self.assertEqual((handed, closed), (["s2"], []))

    def test_the_flow_says_switch_not_move(self):  # (#code-review-2: words in the flow, not only refused())
        self.world.busy = True
        msg, cards = self.card()
        self.go(self.b.mover.resume_attached(self.ch, self.st, self.job(card=msg, by="#st-1")))
        self.assertIn("沒有換對話", self.b.audits[-1])
        self.assertNotIn("搬", self.b.audits[-1])

        async def take_up_typed(*a):
            raise RuntimeError("x")
        self.world.busy = False
        self.b.mover.take_up_typed = take_up_typed
        msg, cards = self.card()
        with mock.patch.object(moving.traceback, "print_exc"):
            self.go(self.b.mover.go_logged(self.ch, self.job(card=msg)))
        self.assertIn("換對話換到一半出錯了", cards[-1])
        self.assertNotIn("搬", cards[-1])

    def test_each_reason_end_old_gives_said_as_a_switch(self):  # (#code-review, #code-review-2 nit on 7b500e37)
        say, secs = moving.say, moving.EXIT_SECS
        for host in (None, "far"):
            here = host or moving.remote.this_machine()
            for got, want in ((say("not_idle"), say("resume_not_idle")), (say("no_shell"), say("resume_no_shell")),
                              (say("daemon"), say("resume_daemon")),
                              (say("not_ended", secs=secs), say("resume_not_ended", secs=secs)),
                              (say("exit_not_sent", machine=here), say("resume_exit_not_sent", machine=here)),
                              (say("exit_unknown", machine=host, secs=secs), say("resume_exit_unknown", machine=host, secs=secs))):
                self.st["pane"].pop("host", None)
                if host:
                    self.st["pane"]["host"] = host

                async def probe(pane):
                    return True

                async def end_old(*a, got=got):
                    return False, got
                self.b.mover.probe, self.b.mover.end_old = probe, end_old
                msg, cards = self.card()
                self.go(self.b.mover.resume_attached(self.ch, self.st, self.job(card=msg)))
                self.assertIn(want, cards[-1], (host, got))
                self.assertNotEqual(want, got)
                self.assertEqual(self.world.resumed, [])

    def test_a_turn_running_waits_for_it(self):
        self.st["busy"] = True
        msg, cards = self.card()
        self.go(self.b.mover.go(self.ch, self.job(card=msg)))
        self.assertEqual(cards, ["⏳ 等這一輪做完再換"])
        self.assertEqual(self.st["move_after"]["kind"], "resume")
        self.assertEqual(self.world.resumed, [])

    def test_refused_where_it_does_not_apply(self):
        self.st["bg"] = 2
        job, why = self.go(self.b.mover.resume_job(self.ch, self.st, "s2"))
        self.assertIsNone(job)
        self.assertIn("換對話會讓它們中斷", why)
        del self.st["bg"]
        self.st.update(home={"socket": BOT, "session": "x", "window": ""})  # (a window the bot opened: plain !resume)
        job, why = self.go(self.b.mover.resume_job(self.ch, self.st, "s2"))
        self.assertIn("直接 `!resume`", why)

    def test_another_claude_asks_no_card_said_whose(self):
        posted = []

        async def post(ch, text):
            posted.append(text)
            msg, cards = self.card()
            self.cards = cards
            return msg
        self.b.mover.post = post
        sender = types.SimpleNamespace(name="st-1", id=9)
        ok, said = self.go(self.b.mover.resume_by_agent(self.ch, sender, {"resume": "s2", "why": "使用者說的"}))
        self.assertTrue(ok)
        self.assertIn("開始換對話了", said)
        self.assertEqual(posted, ["⏳ 換對話中（st-1 要求的：使用者說的）"])
        for _ in range(3):  # (it runs on its own)
            self.go(moving.asyncio.sleep(0))
        ok, said = self.go(self.b.mover.resume_by_agent(self.ch, sender, {"resume": "nope", "why": "w"}))
        self.assertFalse(ok)
        self.assertIn("沒有換對話", self.b.audits[-1])
        self.assertIn("st-1", self.b.audits[-1])


if __name__ == "__main__":
    unittest.main()
