"""A Claude answering, for the owner, what another channel's Claude waits on (C-176 batch 2, manager 11-11).

`altention dc post <channel> --waiting` lists what that channel waits on (questions, plans, Claude Code's menus shown
with buttons), each with an id; `--answer <id>` with `--pick`/`--text`/`--key`/`--approve`/`--revise` and `--why`
answers one. The answer goes the way the owner's buttons go (ask.py's settle and plan results, menus.py's act/press
with its look at the screen again), so whatever the buttons refuse is refused here too. What is not done:
- a channel that turned it off (its state's `agent_answers` false: `!agentanswers off`);
- a sender with no channel of its own, or a channel answering itself;
- a menu counting down to Claude Code's own denial (auto mode's last check: manager 11-11, owner's only);
- a question already answered or closed, a menu changed or gone, a plan dealt with.
The reminder of a pinned Claude Code (cc_watch.remind(), C-187) is one of them too, in the channel it was posted in.
Every answer, and every one refused, is one #audit line; the card says who answered. The result goes back to the
sending Claude through its post's receipt (posts.replied()).
"""
import traceback

from . import ask, cc_health, deliver, messages
from altention import text as alt_text

FLAG = "agent_answers"   # channels.json: False = this channel's Claude may not be answered by another (default: may)
WHY_MAX = 300

# words (C-176; #release): altention/locale/*/agentanswer.json, looked up when said (say())
PIN = "p-ccpin"  # the one reminder of a pinned Claude Code (C-187): one at a time, so one fixed id
KEYS = {"enter": "enter", "esc": "esc", "up": "Up", "down": "Down", "left": "Left", "right": "Right", "tab": "Tab",
        "space": "Space"}  # C-189 (manager 11-12): what a Claude may press on a menu besides a number or text


def say(word, **fields):
    """The words agentanswer.<word> in the installation's language."""
    return alt_text.t("agentanswer." + word, **fields)


def allowed(st):
    return st.get(FLAG) is not False


def who(sender_ch):
    return say("who", channel="#%s" % sender_ch.name)


def vouch(post):
    """For the #audit lines only, after who(): whether the sender was looked up or only said (C-186 P0-2)."""
    from .posts import vouched
    return vouched(post)


def items(bridge, ch):
    """[(id, kind, text)] of what `ch` waits on now: questions and plans (state/asks), menus (Menus.open)."""
    out = []
    for ask_id, state in ask.waiting(ch.id):
        if state.get("kind") == "plan":
            out.append(("q-" + ask_id, "plan", plan_text(state)))
        else:
            out.append(("q-" + ask_id, "question", question_text(state)))
    for token, m in list(getattr(getattr(bridge, "menus", None), "open", {}).items()):
        if m.get("channel") == ch.id and menu_kind(m):
            out.append(("m-" + token, "menu", menu_text(m)))
    pinned, watch = cc_health.pin_asking(), getattr(bridge, "cc", None)
    if pinned and watch is not None and pinned["card"][0] == ch.id:  # (C-187) the reminder of a pinned Claude Code
        keep, new = watch.pin_choices(pinned)
        out.append((PIN, "pin", "%s\n- %s\n- %s" % (messages.cc("pin_long", old=pinned.get("version"),
                                                                  days=cc_health.pin_days()), keep, new)))
    return out


def menu_kind(m):
    """A numbered dialog (its buttons press a number, Enter, or type text, after the screen is read again: "shown"),
    not a panel (/model and the like: its own keys, `actions`), which stays the owner's (#code-review on 0fc0847)."""
    return "shown" in m and "actions" not in m


def last_check(m):
    """Does this menu look like Claude Code's last check before a risky call, whether or not its countdown was read
    (manager 11-11, after 2.1.322 reworded it): a row starting "⚠ Claude Code will" in what its card shows of it
    (menus.py keeps the excerpt), or "Dangerous" in its title, what it asks or that excerpt. Refused when in doubt: Claude Code rewording it again makes it the
    owner's to press, never a Claude's."""
    from altention.connectors.claude_code import panels
    shown = (m.get("shown") or [""])[0] or ""
    text = "\n".join([m.get("title") or "", shown, m.get("excerpt") or ""])
    return any(panels.AUTO_DENY_START.match(r) for r in text.split("\n")) or "dangerous" in text.lower()


def question_text(state):
    lines = []
    for i, q in enumerate(state.get("questions") or []):
        if str(i) in (state.get("answers") or {}):
            continue
        lines.append(say("question", v1=(q.get("question") or "").strip(), v2=say("multi") if q.get("multiSelect") else ""))
        lines += ["    - %s%s" % (o.get("label"), say("option_sep") + o["description"] if o.get("description") else "")
                  for o in q.get("options") or []]
    return "\n".join(lines)


def plan_text(state):
    """The plan itself (ask.post_plan keeps it in the record), its first 60 rows; a record from before that: the card's
    question, as before."""
    text = state.get("plan") or ((state.get("questions") or [{}])[0].get("question") or "")
    rows = text.strip().splitlines()
    return say("plan_head") + "\n".join("    " + line for line in rows[:60]) + (say("plan_more", v1=len(rows) - 60) if len(rows) > 60 else "")


def menu_text(m):
    shown = m.get("shown") or ["", []]
    lines = ["  %s" % (m.get("title") or say("menu")), "  " + (shown[0] or "").replace("\n", "\n  ")]
    lines += ["    %s. %s" % (n, label) for n, label in shown[1]]
    if m.get("deadline") or last_check(m):
        lines.append(say("menu_last_check"))
    return "\n".join(lines)


def waiting_said(bridge, ch):
    got = items(bridge, ch)
    if not got:
        return say("nothing", name=ch.name)
    head = say("waiting_head", name=ch.name, v1="" if allowed(bridge.host.chan(ch)) else say("waiting_off"))
    return "\n".join([head] + ["[%s] %s\n%s" % (i, say("kind_" + k), t) for i, k, t in got])


async def answer(bridge, ch, sender_ch, post):
    """(ok, what to tell the sending Claude). Refusals are said in #audit too."""
    audit = bridge.host.audit
    why = " ".join(str(post.get("why") or "").split())[:WHY_MAX]
    ref = str(post.get("answer") or "")

    async def refuse(text):
        by = (who(sender_ch) + vouch(post) + " ") if sender_ch is not None else ""
        await audit(say("refused_audit", name=ch.name, v1=by, ref=ref, text=text))
        return False, say("not_sent") + text
    if sender_ch is None:
        return await refuse(say("no_sender"))
    if sender_ch.id == ch.id:
        return await refuse(say("self"))
    if not allowed(bridge.host.chan(ch)):
        return await refuse(say("off"))
    if ref.startswith("q-"):
        return await answer_ask(bridge, ch, sender_ch, ref[2:], post, why, refuse)
    if ref.startswith("m-"):
        return await answer_menu(bridge, ch, sender_ch, ref[2:], post, why, refuse)
    if ref == PIN:
        return await answer_pin(bridge, ch, sender_ch, post, why, refuse)
    return await refuse(say("unknown", name=ch.name))


def picked(q, pick):
    """The answer string for one question from `--pick`: an option's label as written (ask.chosen()'s shape: labels
    joined by ", " for several); None if a label is not one of its options."""
    labels = [o.get("label") for o in q.get("options") or []]
    if pick in labels:
        return pick
    parts = [p.strip() for p in pick.split(",")] if q.get("multiSelect") else [pick]
    return ", ".join(parts) if parts and all(p in labels for p in parts) else None


async def answer_ask(bridge, ch, sender_ch, ask_id, post, why, refuse):
    asks = bridge.asks
    state = ask.load(ask_id)
    if state is None or str(state.get("channel")) != str(ch.id):
        return await refuse(say("gone_ask"))
    by = who(sender_ch)
    if state.get("kind") == "plan":
        if post.get("approve"):
            ask.forget(ask_id)
            await ask.deliver_to(state.get("host"), ask_id, {"approve": True})
            await edit(ch, state, "0", say("approved_card") + say("by", who=by))
            await asks.closed(ch, ask_id)
            await asks.plan_done(ch, ask_id, "plan_approved", by=by)
            await bridge.host.audit(say("approved_audit", name=ch.name, v1=by + vouch(post) + " ", why=why))
            return True, say("approved", name=ch.name)
        revise = str(post.get("revise") or "").strip()
        if not revise:
            return await refuse(say("plan_how"))
        ask.forget(ask_id)
        await ask.deliver_to(state.get("host"), ask_id, {"reason": "The user's other Claude read the plan for the user and "
                                                                    "wants it changed before approving: %s\nRevise the plan "
                                                                    "and present it again." % revise})
        await edit(ch, state, "0", say("revised_card") + revise[:1700] + say("by", who=by))
        await asks.closed(ch, ask_id)
        await asks.plan_done(ch, ask_id, "plan_revised", by=by)
        await bridge.host.audit(say("revised_audit", name=ch.name, v1=by + vouch(post) + " ", v2=ask.cut(revise, 80), why=why))
        return True, say("revised", name=ch.name)
    left = [i for i in range(len(state["questions"])) if str(i) not in state["answers"]]
    picks, text = list(post.get("pick") or []), str(post.get("text") or "").strip()
    if text:
        if len(left) != 1 or picks:
            return await refuse(say("text_only"))
        given = [(left[0], text[:1500])]
    else:
        if len(picks) != len(left):
            return await refuse(say("picks_count", n=len(left)))
        given = []
        for qi, pick in zip(left, picks):
            got = picked(state["questions"][qi], pick)
            if got is None:
                return await refuse(say("not_option", pick=pick, v1=qi + 1))
            given.append((qi, got))
    done = []
    for qi, got in given:
        # Each answer on the record as it is now (#code-review on 0fc0847): read again, the owner may have answered a
        # question meanwhile (that one is theirs, never written over), or the question been closed; then settled at
        # once (settle(): no await from its look to its save), and only then the card edited.
        fresh = ask.load(ask_id)
        if fresh is None:
            return await refuse(say("gone_ask") + (partly(done) if done else ""))
        if str(qi) in fresh["answers"]:
            return await refuse(say("user_answered", v1=qi + 1, v2=partly(done)))
        if not await asks.settle(ch, ask_id, fresh, qi, got, by=by, why=why, vouch=vouch(post)):
            return await refuse(say("gone_ask") + (partly(done) if done else ""))
        done.append(got)
        await edit(ch, fresh, str(qi), ask.answered_text(fresh["questions"][qi], got) + say("by", who=by))
    return True, say("answered", name=ch.name, v1=say("answers_sep").join(done))


def partly(done):
    return say("partly", v1=say("answers_sep").join(done)) if done else ""


async def edit(ch, state, qi, content):
    try:
        await deliver.deliver(ch, content=content[:1990], view=None, intent="card", edit=(state.get("messages") or {})[qi])
    except Exception:  # (the card is what shows it; the answer itself still goes)
        import traceback
        traceback.print_exc()


class Press(object):
    """What menus.act() needs of an interaction, for a key a Claude presses (C-176): the channel, who (`by`, `why`:
    the card's line, #audit), and what it would have been told (`told`: a refusal; `did`: what was pressed;
    `changed`: the screen was another one)."""

    def __init__(self, channel, by, why):
        self.channel, self.by, self.why = channel, by, why
        self.told, self.did, self.changed, self.vouch = [], None, False, ""
        press = self

        class Response(object):
            async def defer(self):
                pass

            async def send_message(self, text=None, ephemeral=False, **kw):
                press.told.append(text or "")

            async def edit_message(self, **kw):
                press.told.append(say("gone_menu"))

            async def send_modal(self, modal):
                press.told.append(say("gone_menu"))

        class Followup(object):
            async def send(self, text=None, ephemeral=False, **kw):
                press.told.append(text or "")
        self.response, self.followup = Response(), Followup()

    def note(self, did=None, changed=False):
        self.did, self.changed = did, changed


async def answer_menu(bridge, ch, sender_ch, token, post, why, refuse):
    menus = bridge.menus
    m = menus.open.get(token)
    if m is None or m.get("channel") != ch.id:
        return await refuse(say("gone_menu"))
    if not menu_kind(m):
        return await refuse(say("panel"))
    if m.get("deadline") or last_check(m):
        return await refuse(say("countdown"))
    key, text = str(post.get("key") or "").strip().lower(), str(post.get("text") or "")
    if text and not key:
        what = "text"
    elif key.isdigit() and 0 < int(key) < 10 and not text:
        what = key
    elif key in KEYS and not text:  # (C-189: the keys the owner's /key would press on a menu, as named keys only)
        what = KEYS[key]
    else:
        return await refuse(say("menu_how", keys=say("keys_sep").join(KEYS)))
    if what.isdigit() and int(what) not in [n for n, _ in (m.get("shown") or ["", []])[1]]:
        return await refuse(say("no_option", what=what))
    p = Press(ch, who(sender_ch), why)
    p.vouch = vouch(post)
    await menus.act(p, token, what, text)
    if p.changed:
        return False, say("changed", name=ch.name)
    if p.did is None:
        return await refuse(p.told[-1] if p.told else say("gone_menu"))
    return True, say("pressed", name=ch.name, did=p.did)


async def answer_pin(bridge, ch, sender_ch, post, why, refuse):
    """C-187 (manager 11-12): the reminder of a pinned Claude Code answered as its buttons would: --pick one of their
    labels. Its buttons come off, the channel is told who chose, and how to change it back."""
    pinned, watch = cc_health.pin_asking(), getattr(bridge, "cc", None)
    if not pinned or watch is None or pinned["card"][0] != ch.id:
        return await refuse(say("gone_pin"))
    keep, new = watch.pin_choices(pinned)
    picks = list(post.get("pick") or [])
    if len(picks) != 1 or picks[0] not in (keep, new):
        return await refuse(say("pick_pin", keep=keep, new=new))
    said = await watch.choose_pin(picks[0] == keep, by=who(sender_ch), why=why, mark=vouch(post))
    if said is None:
        return await refuse(say("gone_pin"))
    try:
        await deliver.deliver(ch, view=None, intent="card", key="ccpin", edit=pinned["card"][1])
    except Exception:
        traceback.print_exc()
    try:
        await deliver.deliver(ch, said, silent=True, intent="status")
    except Exception:
        traceback.print_exc()
    return True, say("pin_answered", name=ch.name, v1=picks[0])
