"""Claude's AskUserQuestion tool, shown in Discord as buttons and menus.

In a terminal the tool opens a menu; nobody on Discord can operate that. Instead `dchook --ask` (a
PreToolUse hook for that tool only) sends the questions here as an "Ask" event and waits. Each question
becomes one Discord message: a button per option, or a menu when several may be chosen, plus "其他…" for a
typed answer. When every question is answered, the answers are written to state/answers/<ask_id>.json,
the hook hands them to the tool, and Claude carries on.

Plan mode works the same way (`dchook --plan`, a "Plan" event): the plan is posted with two buttons, approve
or ask for changes, and the click decides in place of the terminal's "ready to code?" dialog.

What is waiting is kept on disk (state/asks/) and the buttons are found by their custom_id, not by an
in-memory view, so a question asked before a bot restart can still be answered after it.
"""
import json
import os
import time
import traceback

import discord

from . import awaiting, config
from . import deliver as outgoing  # (C-172a P1b; this module's own deliver() hands answers to the hook)
from .util import split_message
from altention import text as alt_text

ASKS = os.path.join(config.STATE, "asks")        # questions waiting for the owner
ANSWERS = os.path.join(config.STATE, "answers")  # answers waiting for the hook
PREFIX = "ask"


def cut(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def question_text(q, i, total):
    """The message for one question: what is asked, and each option with its explanation."""
    head = alt_text.t("ask.head", header=cut(q.get("header") or alt_text.t("ask.header"), 60),
                      count=alt_text.t("ask.count", n=i + 1, total=total) if total > 1 else "",
                      question=(q.get("question") or "").strip(), multi=alt_text.t("ask.multi") if q.get("multiSelect") else "")
    rows = []
    for o in q.get("options") or []:
        rows.append("- **%s**%s" % (cut(o.get("label"), 80), alt_text.t("ask.option_about", about=cut(o["description"], 300)) if o.get("description") else ""))
        if o.get("preview"):
            rows.append("```\n%s\n```" % str(o["preview"]).replace("```", "'''")[:500])
    return (head + "\n" + "\n".join(rows))[:1950]


def elsewhere_audit(channel):  # (C-167; words #release)
    return alt_text.t("ask.elsewhere_audit", channel=channel)


def not_taken_line():  # (C-176; words #release)
    return alt_text.t("ask.not_taken_line")


def first_said(by, answer):  # who answered first, and what (a Claude of another channel: "#x's Claude")
    return alt_text.t("ask.first", by=by, answer=answer)


LAST_KEPT = 50
# how a question or plan another channel was told of ended (on_done's code): posts.answered() has the words
DONE = ("answered", "cancelled", "card_deleted", "plan_approved", "plan_revised")


def not_taken():
    return alt_text.t("ask.not_taken")


def not_taken_typed():
    return alt_text.t("ask.not_taken_typed")


def cancelled_here():  # a question or plan cancelled in Claude Code's terminal (C-152; #release)
    return alt_text.t("ask.cancelled_here")


def answered_text(q, answer, done="✅"):
    return alt_text.t("ask.answered", done=done, header=cut(q.get("header") or alt_text.t("ask.header"), 60),
                      question=(q.get("question") or "").strip(), answer=answer)[:1950]


def custom_id(ask_id, qi, what):
    """`what`: an option index (a button), "s" (the menu) or "o" (type your own)."""
    return "%s:%s:%d:%s" % (PREFIX, ask_id, qi, what)


def parse_id(cid):
    parts = (cid or "").split(":")
    if len(parts) != 4 or parts[0] != PREFIX or not parts[2].isdigit():
        return None
    return parts[1], int(parts[2]), parts[3]


def chosen(q, what, values=()):
    """The answer string for a click: the option's label, or the labels picked in the menu."""
    opts = q.get("options") or []
    picks = [int(v) for v in values] if what == "s" else [int(what)] if what.isdigit() else []
    labels = [opts[i]["label"] for i in picks if 0 <= i < len(opts)]
    return ", ".join(labels) or None


def view_for(ask_id, qi, q):
    view = discord.ui.View(timeout=None)
    opts = (q.get("options") or [])[:25]
    if q.get("multiSelect") or len(opts) > 4:
        view.add_item(discord.ui.Select(
            custom_id=custom_id(ask_id, qi, "s"), placeholder=alt_text.t("ask.menu_placeholder"), min_values=1,
            max_values=len(opts) if q.get("multiSelect") else 1,
            options=[discord.SelectOption(label=cut(o.get("label"), 100), value=str(i),
                                          description=cut(o.get("description"), 100) or None)
                     for i, o in enumerate(opts)]))
    else:
        for i, o in enumerate(opts):
            view.add_item(discord.ui.Button(label=cut(o.get("label"), 80), custom_id=custom_id(ask_id, qi, str(i)),
                                            style=discord.ButtonStyle.primary))
    view.add_item(discord.ui.Button(label=alt_text.t("ask.other"), custom_id=custom_id(ask_id, qi, "o"),
                                    style=discord.ButtonStyle.secondary))
    return view


def _path(folder, ask_id):
    return os.path.join(folder, os.path.basename(ask_id) + ".json")


def read(ask_id):
    """The record of a question as it is on disk, or None."""
    try:
        with open(_path(ASKS, ask_id)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load(ask_id):
    """The record of a question that is still open, or None: one that is closed and only owed to its machine (its
    result still on the way there: Asker.hand()) is open to nobody."""
    state = read(ask_id)
    return None if isinstance(state, dict) and "owed" in state else state


CHANGED = None  # called (no arguments) once a question is saved or forgotten: the bot's push_rounds() wakes, so a
# standby has a new question at once, not up to standby.PUSH_SECS later (C-163 drill item 12, manager 11-10)


def changed():
    if CHANGED is not None:
        try:
            CHANGED()
        except Exception:
            pass  # (the loop it wakes gone: nothing to tell)


def save(ask_id, state):
    os.makedirs(ASKS, exist_ok=True)
    tmp = _path(ASKS, ask_id) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, _path(ASKS, ask_id))
    awaiting.note()  # (opened, answered in part, or closed and only owed: what waits for the owner may have changed)
    changed()


def forget(ask_id):
    try:
        os.remove(_path(ASKS, ask_id))
    except OSError:
        pass
    awaiting.note()
    changed()


def ids():
    """The ids of the questions on disk (open, or owed to their machine)."""
    try:
        return sorted(n[:-5] for n in os.listdir(ASKS) if n.endswith(".json"))
    except OSError:
        return []


def folder_name():
    """The questions' folder's name in a bundle (always there: an empty one says there are none)."""
    return os.path.basename(ASKS)


def bundled():
    """(name in a bundle, path) of every question on disk: C-163 pushes them to the standby with the bot's state
    (standby.bundle's `extra`), under this folder's own name."""
    return [(os.path.join(os.path.basename(ASKS), i + ".json"), os.path.join(ASKS, i + ".json")) for i in ids()]


def take_from(root, me, other):
    """C-163, as this machine becomes the bot in place of `other` (a takeover, a failback, a standby gone down):
    the questions the other one pushed (under `root`, its state-standby/) become this machine's, each through
    save() (noted). Where its answer goes is set as this machine sees it: one asked on `other`'s own windows (no
    host) goes to `other` by dcremote, one asked on this machine's is local; another machine's as it was. Questions
    here that the push does not have are let go of (answered or closed meanwhile over there). Nothing when the push
    carried no questions folder (pushed by a version before the folder was always sent: nothing to go by; an empty
    folder says there are none). How many taken."""
    folder = os.path.join(root, os.path.basename(ASKS))
    if not os.path.isdir(folder):
        return 0
    pushed = {}
    for name in os.listdir(folder):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name)) as f:
                st = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(st, dict):
            pushed[name[:-5]] = st
    for ask_id in ids():
        if ask_id not in pushed:
            forget(ask_id)
    for ask_id, st in pushed.items():
        if not st.get("host"):
            if other:
                st["host"] = other
        elif st.get("host") == me:
            st.pop("host")
        save(ask_id, st)
    return len(pushed)


GONE = ("This conversation's Discord channel was deleted, so nobody can answer there. Ask in plain text here in the "
        "terminal instead.")  # to Claude, for a question of a conversation whose channel is no more


CARD_DELETED = ("The Discord card of this {what} was deleted by {by} (reason: {why}), so nobody can answer it there. "
                "The user did not ignore it and gave no answer: ask again if you still need one.")  # (C-205: to the
# Claude that asked, so a deleted card is not taken for the owner saying nothing; manager 11-20)


def card_deleted_here():
    return alt_text.t("ask.card_deleted_here")


def gone_result(plan=False):
    """What the hook of a question (or of a plan) is handed when its channel is no more: a question is refused with
    the reason; a plan is left to the terminal's own dialog."""
    return {} if plan else {"reason": GONE}


def undelivered():
    """The machines a result is still owed to (read from the records: this waits on nothing)."""
    return sorted(set(str(s["host"]) for _, s in waiting(owed=True) if s.get("host")))


async def deliver_to(host, ask_id, result):
    """deliver(), also to a hook waiting on another machine. False when it did not get there (that machine does not
    answer just now)."""
    if host:
        from . import remote
        code, _ = await remote.dcremote(host, "answer", ask_id, input=json.dumps(result, ensure_ascii=False))
        return code == 0
    deliver(ask_id, result)
    return True


def deliver(ask_id, result):
    """Hand the hook its result: {"answers": {question: answer}} or {"reason": why there is none}."""
    os.makedirs(ANSWERS, exist_ok=True)
    tmp = _path(ANSWERS, ask_id) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(result, f, ensure_ascii=False)
    os.replace(tmp, _path(ANSWERS, ask_id))


def waiting(channel_id=None, owed=False):
    """(ask_id, state) of every question still open, optionally only one channel's. `owed`: instead, the ones that
    are closed and whose result is still to be handed to a hook on another machine."""
    try:
        names = [n[:-5] for n in os.listdir(ASKS) if n.endswith(".json")]
    except OSError:
        return []
    out = [(n, read(n)) for n in sorted(names)]
    return [(n, s) for n, s in out if isinstance(s, dict) and ("owed" in s) == owed
            and (channel_id is None or str(s.get("channel")) == str(channel_id))]


def prune(days=1):
    """Answers no hook ever collected."""
    try:
        for n in os.listdir(ANSWERS):
            p = os.path.join(ANSWERS, n)
            if os.path.getmtime(p) < time.time() - days * 86400:
                os.remove(p)
    except OSError:
        pass


class OtherModal(discord.ui.Modal):
    """The "其他…" button: a box to type an answer that is not among the options."""
    def __init__(self, asker, ask_id, qi, q):
        super().__init__(title=alt_text.t("ask.own_title"), timeout=1800)
        self.asker, self.ask_id, self.qi = asker, ask_id, qi
        self.text = discord.ui.TextInput(label=cut(q.get("header") or alt_text.t("ask.own_label"), 45), style=discord.TextStyle.paragraph,
                                         max_length=1500, placeholder=cut(q.get("placeholder") or q.get("question"), 100))
        self.add_item(self.text)

    async def on_submit(self, interaction):
        await self.asker.record(interaction, self.ask_id, self.qi, str(self.text.value).strip())


class Asker(object):
    """`audit` is the bot's audit(text) coroutine."""
    def __init__(self, audit):
        self.audit = audit
        self.last = {}  # ask_id -> the record as it was handed over (answers, and "by": who answered each), the newest
        # LAST_KEPT: a click a step behind says who answered first and what (C-176, #release)
        self.on_done = None  # coroutine (channel, ask_id, code, by=None): bot/posts.py updates its notice. code: one of
        # DONE (data, not words: posts.answered() says it in the installation's language); by: who, when not the owner
        self.on_owed = None  # called when a result is owed to another machine (hand()): the bridge starts its task
        self.on_asked = None   # coroutine (channel, ask_id, code, gist, message id, n): the owner is mentioned (C-103)
        self.on_closed = None  # coroutine (channel, ask_id): answered, approved, sent back or cancelled: that mention's ✅

    async def asked(self, ch, ask_id, code, gist, mid, n=1):
        if self.on_asked is not None:
            try:
                await self.on_asked(ch, ask_id, code, gist, mid, n)
            except Exception:
                traceback.print_exc()

    async def closed(self, ch, ask_id):
        if self.on_closed is not None:
            try:
                await self.on_closed(ch, ask_id)
            except Exception:
                traceback.print_exc()

    async def plan_done(self, ch, ask_id, code, by=None):
        """A plan approved or sent back: the ⏸️ line another channel was given (Posts.asking) says so (notice-design §7
        bug 1: only closed() was called, so that line waited for ever and st["asking"] stayed)."""
        if self.on_done is not None:
            try:
                await self.on_done(ch, ask_id, code, by=by)
            except Exception:
                traceback.print_exc()

    async def post(self, ch, ev):
        """An Ask event: show the questions. Returns False (and tells the hook) if there is nothing to show."""
        ask_id, qs = ev["ask_id"], [q for q in ev.get("questions") or [] if isinstance(q, dict)]
        if not qs:
            await deliver_to(ev.get("host"), ask_id, {"reason": "The question had no content."})
            return False
        state = {"channel": str(ch.id), "questions": qs, "answers": {}, "messages": {}, "ts": time.time(),
                 "host": ev.get("host")}
        try:
            for i, q in enumerate(qs):
                view = view_for(ask_id, i, q)
                msg = await outgoing.deliver(ch, question_text(q, i, len(qs)), view=view, intent="card", key="ask:%s" % ask_id)
                view.stop()  # clicks are handled by custom_id in on_interaction, not by this object
                state["messages"][str(i)] = msg.id
        except Exception as e:
            traceback.print_exc()
            await deliver_to(ev.get("host"), ask_id, {"reason": "The question could not be shown on Discord (%s). Ask in "
                                                             "plain text instead." % type(e).__name__})
            return False
        save(ask_id, state)
        first = qs[0].get("question") or qs[0].get("header") or ""
        await self.asked(ch, ask_id, "ask" if len(qs) == 1 else "ask_many", first, state["messages"]["0"], len(qs))
        return True

    async def post_plan(self, ch, ev):
        """A Plan event: show the plan, with buttons to approve it or to say what should change."""
        ask_id, plan = ev["ask_id"], (ev.get("plan") or "").strip() or alt_text.t("ask.plan_empty")
        q = {"header": alt_text.t("ask.plan_header"), "question": alt_text.t("ask.plan_question")}
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label=alt_text.t("ask.approve"), custom_id=custom_id(ask_id, 0, "y"),
                                        style=discord.ButtonStyle.success))
        view.add_item(discord.ui.Button(label=alt_text.t("ask.revise"), custom_id=custom_id(ask_id, 0, "o"),
                                        style=discord.ButtonStyle.secondary))
        try:
            for part in split_message(alt_text.t("ask.plan_title") + "\n" + plan):
                await outgoing.deliver(ch, part, intent="card", key="plan:%s" % ask_id)
            msg = await outgoing.deliver(ch, alt_text.t("ask.plan_card", header=q["header"], question=q["question"]), view=view, intent="card",
                                        key="plan:%s" % ask_id)
            view.stop()
        except Exception as e:
            traceback.print_exc()
            await deliver_to(ev.get("host"), ask_id, {"reason": "The plan could not be shown on Discord (%s). Describe it "
                                                             "in plain text and ask the user to reply." % type(e).__name__})
            return False
        save(ask_id, {"channel": str(ch.id), "kind": "plan", "questions": [q], "answers": {}, "messages": {"0": msg.id},
                      "plan": plan[:20000],  # (what --waiting shows a Claude that may approve it: C-176)
                      "ts": time.time(), "host": ev.get("host")})
        first = next((r.strip().lstrip("#").strip() for r in plan.splitlines() if r.strip().lstrip("#").strip()), "")
        await self.asked(ch, ask_id, "plan", first, msg.id)
        return True

    async def on_interaction(self, interaction):
        """A click on one of our buttons or menus. Returns True if the interaction was ours."""
        if interaction.type != discord.InteractionType.component:
            return False
        ref = parse_id((interaction.data or {}).get("custom_id"))
        if ref is None:
            return False
        ask_id, qi, what = ref
        if interaction.user.id != config.OWNER_ID:
            await interaction.response.send_message(alt_text.t("ask.owner_only"), ephemeral=True)
            return True
        state = load(ask_id)
        if state is None or not 0 <= qi < len(state["questions"]):
            await interaction.response.edit_message(content=alt_text.t("ask.expired"),
                                                    view=None)
            return True
        q = state["questions"][qi]
        if what == "o":
            await interaction.response.send_modal(OtherModal(self, ask_id, qi, q))
            return True
        if what == "y" and state.get("kind") == "plan":
            forget(ask_id)
            await deliver_to(state.get("host"), ask_id, {"approve": True})
            await interaction.response.edit_message(content=alt_text.t("ask.plan_approved"), view=None)
            await self.closed(interaction.channel, ask_id)  # (after the response: Discord's 3 s, #code-review on 3c7ad8f)
            await self.plan_done(interaction.channel, ask_id, "plan_approved")
            await self.audit(alt_text.t("ask.audit_approved", channel=getattr(interaction.channel, "name", "DM")))
            return True
        answer = chosen(q, what, (interaction.data or {}).get("values") or ())
        if answer is None:
            await interaction.response.send_message(alt_text.t("ask.nothing_picked"), ephemeral=True)
            return True
        await self.record(interaction, ask_id, qi, answer)
        return True

    async def record(self, interaction, ask_id, qi, answer):
        state = load(ask_id)
        if state is None or not answer:
            return await interaction.response.send_message(alt_text.t("ask.expired_or_empty"), ephemeral=True)
        q = state["questions"][qi]
        if state.get("kind") == "plan":  # typed into "要修改…": the plan goes back with this as the reason
            forget(ask_id)
            await deliver_to(state.get("host"), ask_id, {"reason": "The user read the plan on Discord and wants it changed before approving: "
                                       "%s\nRevise the plan and present it again." % answer})
            await interaction.response.edit_message(content=alt_text.t("ask.plan_revised") + "\n" + answer[:1800], view=None)
            await self.closed(interaction.channel, ask_id)  # (after the response: Discord's 3 s)
            await self.plan_done(interaction.channel, ask_id, "plan_revised")
            return await self.audit(alt_text.t("ask.audit_revised", channel=getattr(interaction.channel, "name", "DM"),
                                                   why=cut(answer, 80)))
        await interaction.response.edit_message(content=answered_text(q, answer), view=None)
        if not await self.settle(interaction.channel, ask_id, state, qi, answer):
            # Not taken (#code-review on 1ad499a): answered or closed meanwhile, another channel's Claude perhaps. The card
            # does not keep an answer that never went; the owner is told.
            first = load(ask_id) or self.last.get(ask_id) or {}
            by, theirs = (first.get("by") or {}).get(str(qi)), (first.get("answers") or {}).get(str(qi))
            said = first_said(by, cut(theirs, 200)) if by and theirs else None
            try:
                await interaction.edit_original_response(
                    content=answered_text(q, answer, done="⚠️") + (alt_text.t("ask.not_sent_line", why=said) if said else not_taken_line()))
                await interaction.followup.send(alt_text.t("ask.not_sent", why=said) if said else not_taken(), ephemeral=True)
            except Exception:
                traceback.print_exc()

    async def typed(self, ch, text):
        """A message typed in the channel while Claude waits on exactly one unanswered question (not a plan):
        it is the answer, as if typed into "其他…". Returns True if it was taken as one."""
        open_asks = [(a, s) for a, s in waiting(ch.id) if s.get("kind") != "plan"]
        if len(open_asks) != 1 or not text.strip():
            return False
        ask_id, state = open_asks[0]
        left = [i for i in range(len(state["questions"])) if str(i) not in state["answers"]]
        if len(left) != 1:
            return False  # several questions still open: which one this answers is anybody's guess
        qi, answer = left[0], text.strip()[:1500]
        if not await self.settle(ch, ask_id, state, qi, answer):  # settled first, then the card (#code-review on 1ad499a)
            # answered or closed meanwhile (another channel's Claude, the terminal: C-152): the message goes to Claude
            # as an ordinary one, and the owner is told it was not taken as the answer
            try:
                await outgoing.deliver(ch, not_taken_typed(), silent=True, intent="status")
            except Exception:
                traceback.print_exc()
            return False
        try:
            await outgoing.deliver(ch, content=answered_text(state["questions"][qi], answer), view=None, intent="card",
                                  key="ask:%s" % ask_id, edit=state["messages"][str(qi)])
        except Exception:
            traceback.print_exc()
        return True

    async def settle(self, ch, ask_id, state, qi, answer, by=None, why=None, vouch=""):
        """Record one answer; once every question has one, hand them all to the waiting hook. A question closed
        meanwhile (while the message was being edited: cancelled in the terminal, C-152; the turn ended) stays closed:
        False, nothing written, nothing handed; True when the answer was taken."""
        fresh = load(ask_id)  # the record as it is now (#code-review on 1ad499a): another answer may have come meanwhile
        if fresh is None or str(qi) in fresh.get("answers", {}):
            return False  # closed, or this question answered already (by the owner or another channel's Claude): theirs
        state = fresh
        state["answers"][str(qi)] = answer
        if by:  # who answered it (another channel's Claude, C-176): for a click a step behind
            state.setdefault("by", {})[str(qi)] = by
        if len(state["answers"]) < len(state["questions"]):
            save(ask_id, state)
            return True
        forget(ask_id)
        self.last[ask_id] = state
        while len(self.last) > LAST_KEPT:
            self.last.pop(next(iter(self.last)))
        await self.closed(ch, ask_id)
        await deliver_to(state.get("host"), ask_id, {"answers": dict((qq.get("question") or "", state["answers"][str(i)])
                                         for i, qq in enumerate(state["questions"]))})
        if self.on_done is not None:
            await self.on_done(ch, ask_id, "answered", by=by or None)
        said = alt_text.t("text.clause_sep").join(
            alt_text.t("ask.pair", question=cut(qq.get("header") or qq.get("question"), 30), answer=cut(state["answers"][str(i)], 60))
            for i, qq in enumerate(state["questions"]))
        if by:  # another channel's Claude answered it for the owner (C-176)
            await self.audit(alt_text.t("ask.audit_answered_by", channel=getattr(ch, "name", "DM"), by=by + vouch, answers=said,
                                        why=why or ""))
        else:
            await self.audit(alt_text.t("ask.audit_answered", channel=getattr(ch, "name", "DM"), answers=said))
        return True

    async def hand(self, ask_id, state, result):
        """A question is closed, and its hook is handed `result`. A hook of this machine: at once. One on another
        machine: never waited for here (whoever closes a question may be the bot's round of events, which waits on no
        other machine): the record stays, marked as owed its result, and the bridge's task for that machine sends it
        (`on_owed` starts it; again()), now and until it gets there. One road for every result that goes to another
        machine after its question is closed."""
        if not state.get("host"):
            forget(ask_id)
            await deliver_to(None, ask_id, result)  # (this machine's: a file written, nothing waited for)
            return
        save(ask_id, dict(state, owed=result))
        if self.on_owed is not None:
            self.on_owed()

    async def gone(self, ch):
        """The channel was deleted: whatever it still asks is let go at once (#issues 21: the hook waited for an
        answer nobody could give, up to its limit of half a day, and the conversation under it stood still). Nothing
        is edited: the messages went with the channel. A notice of it in another channel is updated."""
        for ask_id, state in waiting(ch.id):
            await self.hand(ask_id, state, gone_result(plan=state.get("kind") == "plan"))
            await self.closed(ch, ask_id)
            if self.on_done is not None:
                try:
                    await self.on_done(ch, ask_id, "cancelled")
                except Exception:
                    traceback.print_exc()

    async def again(self, host, limit=12 * 3600):
        """What is owed to hooks on `host` (hand()) is sent; how many are still to go. One that has waited past the
        hook's own limit is forgotten. This waits on another machine: never called from the bot's round of events
        (the bridge runs it in a task of its own, one for a machine: refuse_again())."""
        left = 0
        for ask_id, state in waiting(owed=True):
            if state.get("host") != host:
                continue
            if time.time() - (state.get("ts") or 0) > limit or await deliver_to(host, ask_id, state["owed"]):
                forget(ask_id)
            else:
                left += 1
        return left

    async def elsewhere(self, ch, ev):
        """An AskElsewhere event (C-167): dchook --ask saw a question whose tool call never reached the conversation's
        file (Claude Code's background memory pass, run with no transcript, asks with the conversation's session and
        file): no card was made, the hook left it to the terminal. Said in #audit, nothing else."""
        await self.audit(elsewhere_audit(getattr(ch, "name", "?")))

    async def cancelled(self, ch, ev):
        """An AskCancelled event (C-152): the question or plan `ask_id` was cancelled in Claude Code's terminal (Esc,
        Ctrl-C, also through !key), and the hook that waited for its answer has ended. Its buttons close and its record
        goes, so the next message typed in the channel is not taken for its answer (typed()); nothing is handed to the
        hook, which is no more. Whichever comes first counts: a question answered or closed before this came (a click
        a moment earlier, the turn's end), or one not known here, is left as it is, with one line in #audit."""
        ask_id, name = str(ev.get("ask_id") or ""), getattr(ch, "name", "DM")
        state = load(ask_id) if ask_id else None
        if not isinstance(state, dict) or str(state.get("channel")) != str(ch.id):
            return await self.audit(alt_text.t("ask.audit_cancel_late", channel=name))
        forget(ask_id)
        await self.closed(ch, ask_id)  # (C-103: the owner's mention gets its ✅)
        if self.on_done is not None:
            try:
                await self.on_done(ch, ask_id, "cancelled")
            except Exception:
                traceback.print_exc()
        for i, mid in state.get("messages", {}).items():
            if i in state.get("answers", {}):
                continue
            try:
                q = state["questions"][int(i)]
                await outgoing.deliver(ch, content=answered_text(q, cancelled_here(), "⌛"), view=None, intent="card",
                                      key="ask:%s" % ask_id, edit=mid)
            except Exception:
                traceback.print_exc()
        await self.audit(alt_text.t("ask.audit_cancelled", channel=name))

    async def card_deleted(self, ch, mid, by, why):
        """A message of `ch` was taken away (altention dc post --delete, C-205): a question or plan still open whose
        card it was is closed, its hook told why (CARD_DELETED: by whom, the reason given), its other cards say so.
        The ask_id closed, or None (no open question had that card)."""
        for ask_id, state in waiting(ch.id):
            cards = state.get("messages") or {}
            if str(mid) not in (str(v) for v in cards.values()):
                continue
            what = "plan" if state.get("kind") == "plan" else "question"
            await self.hand(ask_id, state, {"reason": CARD_DELETED.format(what=what, by=by, why=why)})
            await self.closed(ch, ask_id)
            if self.on_done is not None:
                try:
                    await self.on_done(ch, ask_id, "card_deleted")
                except Exception:
                    traceback.print_exc()
            for i, other in cards.items():
                if str(other) == str(mid) or i in (state.get("answers") or {}):
                    continue
                try:
                    q = state["questions"][int(i)]
                    await outgoing.deliver(ch, content=answered_text(q, card_deleted_here(), "⌛"), view=None, intent="card",
                                          key="ask:%s" % ask_id, edit=other)
                except Exception:
                    traceback.print_exc()
            return ask_id
        return None

    async def cancel(self, ch, reason="The user interrupted before answering."):
        """The turn that asked is over (stopped, reset, or it ended): close whatever is still open."""
        for ask_id, state in waiting(ch.id):
            await self.hand(ask_id, state, {"reason": reason})
            await self.closed(ch, ask_id)
            if self.on_done is not None:
                await self.on_done(ch, ask_id, "cancelled")
            for i, mid in state.get("messages", {}).items():
                if i in state["answers"]:
                    continue
                try:
                    q = state["questions"][int(i)]
                    await outgoing.deliver(ch, content=answered_text(q, alt_text.t("ask.cancelled"), "⌛"), view=None, intent="card",
                                          key="ask:%s" % ask_id, edit=mid)
                except Exception:
                    pass
