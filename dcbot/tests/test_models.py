"""altention dc post <channel> --model <name>|default --why "…" (bot/models.py, through posts.Posts.handle): kept as
the next new conversation's model, taken only when one begins (tmux_bridge.open() without --resume, a print-mode turn
with no session); never in the middle of one."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import asyncio
import types
import unittest
from unittest import mock

from bot import attachments, claude_bridge, config, main, models, posts, tmux_bridge
from tests import fakepane  # noqa: F401  (the guard, and no real installation's settings)
from tests import tmuxguard  # noqa: F401  (no test reaches a real tmux server)
from tests.test_posts import Bot, Chan, Tmux

SETTINGS = {"dcbot.default_permission": "manual"}


class Asked(unittest.TestCase):
    def setUp(self):
        self.bot = Bot()
        self.bot.tmux = Tmux()
        self.a, self.b, self.notes = Chan(1, "st-1"), Chan(2, "st-0"), Chan(3, "notes")
        self.bot.chans = {1: self.a, 2: self.b, 3: self.notes}
        self.bot.guild.text_channels = [self.a, self.b, self.notes]
        self.bot.channels_state = {"1": {"tmux": "dc-a", "session_id": "aaaa-1", "cwd": "/w"},
                                   "2": {"tmux": "dc-x", "session_id": "bbbb-2", "cwd": "/w"},
                                   "3": {"plain": True}}
        self.p = posts.Posts(self.bot)

    def handled(self, **post):
        got = {"messages": []}
        post.setdefault("why", "省用量")
        post.setdefault("from_channel", "1")
        post.setdefault("wait", 30)

        async def go():
            posts.SENT.set(got)
            with mock.patch.object(tmux_bridge, "installation", lambda name: None):
                await self.p.handle(post)
            for _ in range(5):
                await asyncio.sleep(0)
        asyncio.run(go())
        return posts.receipt_of(got)

    def test_kept_for_the_next_conversation_said_there_and_in_audit(self):
        r = self.handled(channel="st-0", set_model="sonnet")
        self.assertTrue(r["ok"], r)
        self.assertIn("#st-0 下一個新對話會用 sonnet", r["text"])
        self.assertIn("這個安裝的預設（%s）" % config.MODEL, r["text"], "what it is now")
        st = self.bot.channels_state["2"]
        self.assertNotIn("model", st, "the conversation running now keeps its own")
        self.assertEqual((st["model_next"]["value"], st["model_next"]["by"], st["model_next"]["why"]),
                         ("sonnet", "#st-1", "省用量"))
        self.assertEqual(st["session_id"], "bbbb-2", "nothing closed")
        self.assertIn("🧠 #st-1 設了這個頻道下一個新對話的模型：sonnet", self.b.sent[-1])
        self.assertEqual(len(self.bot.audits), 1)
        self.assertIn("#st-1 把 #st-0 下一個新對話的模型設成 sonnet", self.bot.audits[0])
        self.assertIn("省用量", self.bot.audits[0])

    def test_default_goes_back_to_the_installations(self):
        self.bot.channels_state["2"]["model"] = "sonnet"
        r = self.handled(channel="st-0", set_model="default")
        self.assertTrue(r["ok"], r)
        self.assertIn("下一個新對話會用 這個安裝的預設", r["text"])
        self.assertIn("現在：sonnet", r["text"])
        st = self.bot.channels_state["2"]
        self.assertIsNone(st["model_next"]["value"])
        self.assertEqual(st["model"], "sonnet", "until a new conversation begins")

    def test_its_own_channel_too(self):
        r = self.handled(channel="st-1", set_model="haiku")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.bot.channels_state["1"]["model_next"]["value"], "haiku")

    def test_what_is_refused(self):
        self.bot.channels_state["2"]["pane"] = {"socket": "/tmp/tmux-1/default", "id": "%5"}
        for post, said in (({"channel": "notes", "set_model": "sonnet"}, "不是有 Claude 對話的頻道"),
                           ({"channel": "st-0", "set_model": "sonnet"}, "使用者自己在 tmux 開的對話"),
                           ({"channel": "st-1", "set_model": "a b"}, "名字不對"),
                           ({"channel": "st-1", "set_model": "--resume"}, "名字不對")):
            r = self.handled(**post)
            self.assertFalse(r["ok"], post)
            self.assertIn(said, r["text"], post)
        self.assertNotIn("model_next", self.bot.channels_state["1"])
        self.assertNotIn("model_next", self.bot.channels_state["2"])
        self.assertEqual(self.bot.audits, [])


class TakeNext(unittest.TestCase):
    def test_taken_once(self):
        st = {"model": "opus", "model_next": {"value": "sonnet"}}
        self.assertEqual(models.take_next(st)["value"], "sonnet")
        self.assertEqual(st, {"model": "sonnet"})
        self.assertIsNone(models.take_next(st), "nothing waiting: nothing changed")
        self.assertEqual(st, {"model": "sonnet"})

    def test_default_clears_the_channels_own(self):
        st = {"model": "sonnet", "model_next": {"value": None}}
        self.assertIsNotNone(models.take_next(st))
        self.assertEqual(st, {})

    def test_a_broken_one_is_dropped(self):
        st = {"model": "opus", "model_next": "sonnet"}
        self.assertIsNone(models.take_next(st))
        self.assertEqual(st, {"model": "opus"})


class Opened(unittest.TestCase):
    """tmux_bridge.open(): the saved conversation taken up keeps the model; a new one takes the one set."""
    def setUp(self):
        from tests.test_turn_end import Ch, Host
        self.ch = Ch()
        self.bridge = tmux_bridge.TmuxBridge(Host(self.ch))
        self.st = self.bridge.host.chan(self.ch)
        self.st.update({"cwd": "/w", "session_id": "aaaa-1"})

    def open(self, ready):
        rt, hows = self.bridge.rt(self.ch), []

        async def start(resume, how, dirs):
            hows.append((resume, how[0]))
            return object()

        async def kept(pane, fresh):
            pass

        async def go():
            with mock.patch.object(self.bridge, "wait_ready", mock.AsyncMock(side_effect=ready)), \
                    mock.patch.object(tmux_bridge.attachments, "folders", mock.AsyncMock(return_value=[])), \
                    mock.patch.object(tmux_bridge, "installation", lambda name: SETTINGS.get(name)):
                return await self.bridge.open(self.ch, self.st, rt, start, kept, mock.AsyncMock(return_value=None), None)
        return asyncio.run(go()), hows, [m.content for m in self.ch.sent]

    def test_the_saved_conversation_taken_up_keeps_its_model(self):
        self.st["model_next"] = {"value": "sonnet"}
        ok, hows, said = self.open([True])
        self.assertTrue(ok)
        self.assertEqual(hows, [("aaaa-1", config.MODEL)])
        self.assertEqual(self.st["model_next"], {"value": "sonnet"}, "still waiting for a new conversation")
        self.assertNotIn("model", self.st)
        self.assertFalse(any("🧠" in s for s in said), said)

    def test_a_new_one_in_place_of_the_saved_takes_it(self):
        self.st["model_next"] = {"value": "sonnet"}
        ok, hows, said = self.open([False, True])
        self.assertTrue(ok)
        self.assertEqual(hows, [("aaaa-1", config.MODEL), (None, "sonnet")])
        self.assertEqual(self.st["model"], "sonnet")
        self.assertNotIn("model_next", self.st)
        self.assertTrue(any("這個新對話用的模型：sonnet" in s for s in said), said)

    def test_no_saved_conversation_and_back_to_default(self):
        self.st.pop("session_id")
        self.st.update({"model": "sonnet", "model_next": {"value": None}})
        ok, hows, said = self.open([True])
        self.assertTrue(ok)
        self.assertEqual(hows, [(None, config.MODEL)])
        self.assertNotIn("model", self.st)
        self.assertTrue(any("這個新對話用的模型：這個安裝的預設" in s for s in said), said)

    def test_said_when_a_later_window_comes_up_once(self):
        """#code-review on cf86dc01: the model taken, the window not up: said with the next one that comes up."""
        self.st.pop("session_id")
        self.st["model_next"] = {"value": "sonnet"}
        ok, hows, said = self.open([False])
        self.assertFalse(ok)
        self.assertEqual(self.st["model"], "sonnet")
        self.assertFalse(any("🧠" in s for s in said), said)
        ok, hows, said = self.open([True])
        self.assertTrue(ok)
        self.assertEqual(hows, [(None, "sonnet")])
        self.assertEqual(len([s for s in said if "這個新對話用的模型：sonnet" in s]), 1, said)
        self.assertNotIn("model_unsaid", self.st)
        ok, hows, said = self.open([True])
        self.assertEqual(len([s for s in said if "🧠" in s]), 1, "not again")

    def test_nothing_set_changes_nothing(self):
        self.st.pop("session_id")
        self.st["model"] = "haiku"
        ok, hows, said = self.open([True])
        self.assertEqual(hows, [(None, "haiku")])
        self.assertFalse(any("🧠" in s for s in said), said)


class PrintMode(unittest.TestCase):
    """main.Bot.turn(), `claude -p` per message: the model is read each turn, so it is taken only with no session."""
    def turn(self, st):
        from tests.test_print_permission import Ch
        ch = Ch()

        async def chosen_for(s):
            return tmux_bridge.TmuxBridge.with_(None, s)
        host = types.SimpleNamespace(chan=lambda c: st, note=lambda c, s: "you are in #c", active=0, procs={},
                                     save=lambda: None, tmux=types.SimpleNamespace(chosen_for=chosen_for))
        host.mode = lambda s: main.Bot.mode(host, s)
        host.held = lambda s: main.Bot.held(host, s)
        ran = mock.AsyncMock(return_value=claude_bridge.TurnResult("done", "s1"))
        with mock.patch.object(tmux_bridge, "installation", lambda name: SETTINGS.get(name)), \
                mock.patch.object(main, "run_turn", ran), \
                mock.patch.object(attachments, "DIR", fakepane.attachments_dir()):
            try:
                asyncio.run(main.Bot.turn(host, types.SimpleNamespace(channel=ch), "hello"))
            except Exception:  # what comes after the run needs more of the bot than this
                pass
        return ran.call_args.kwargs["model"], ch.sent

    def test_in_the_middle_of_a_conversation_not_taken(self):
        st = {"cwd": "/tmp", "session_id": "aaaa-1", "model_next": {"value": "sonnet"}}
        model, sent = self.turn(st)
        self.assertEqual(model, config.MODEL)
        self.assertIn("model_next", st)

    def test_a_new_conversation_takes_it(self):
        st = {"cwd": "/tmp", "model_next": {"value": "sonnet"}}
        model, sent = self.turn(st)
        self.assertEqual(model, "sonnet")
        self.assertEqual(st.get("model"), "sonnet")
        self.assertNotIn("model_next", st)
        self.assertTrue(any("這個新對話用的模型：sonnet" in s for s in sent), sent)


if __name__ == "__main__":
    unittest.main()
