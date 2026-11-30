"""Claude Code's own on-screen menus, answered with Discord buttons.

Some dialogs have no hook the bot can answer through: permission prompts, the plan dialog in a session that
started before the plan hook existed, a picker opened by a slash command. Claude Code announces them with a
Notification event. The bot then reads the menu off the screen and posts it with one button per numbered
option (pressing a number in a Claude Code menu picks that option), plus "type text…" (for options that turn
into a text box, like "tell Claude what to change"), Enter and Escape. After a click the message shows the
screen again, or the buttons go away once the dialog is gone. Buttons belong to one menu only; a stale one
does nothing.
"""
import asyncio
import re
import time
import traceback

import discord

from altention import text as alt_text
from altention.connectors.claude_code import panels, screen

from . import awaiting, blocked, config, deliver, masking, messages, tmuxio
from .util import target

PREFIX = "key"
MOVES = {"previous": "menus.move_previous", "next": "menus.move_next"}  # the connector names a list's moves; the words
# are the bot's (keys of the table of words, looked up when a panel is read)


DIALOG_TOP = re.compile(r"^\s*(─{20,}|▔{20,})")  # the full-width rule a dialog is drawn under (a permission's, /model's; the last cell may be drawn otherwise)


def asked(view):
    """What a dialog on the screen `view` asks, to tell one question from the next (F3): its rows from the rule it is
    drawn under down to its first option (a permission's title and the command or file, another menu's title and
    words). What runs above it (output, timers, spinners) is not part of it, nor the row counting down to an
    automatic denial (2.1.302: it changes every second). No such rule: the three rows above the first option."""
    rows = panels.without_auto_deny(view.rstrip("\n").split("\n"))
    first = [i for i, r in enumerate(rows) if (lambda m: m is not None and m.group(1) == "1")(panels.OPTION.match(r))]
    if not first:
        return ""
    first = first[-1]
    top = [i for i in range(first) if DIALOG_TOP.match(rows[i])]
    part = rows[top[-1] + 1:first] if top else rows[max(0, first - 3):first]
    return "\n".join(r.strip() for r in part if r.strip() and not panels.MENU_RULE.match(r))


def gist_of(excerpt, title, permission):
    """The gist of a dialog for its mention (C-103): for a permission, what it is for (its first rows: the tool, the
    command), masked; else the notification's own words."""
    if permission:
        rows = [r.strip(" │┃|") .strip() for r in (excerpt or "").splitlines()]
        rows = [r for r in rows if r and not set(r) <= set("─━═-╌╍ ")]
        if rows:
            return masking.masked(" ".join(rows[:2]))
    return masking.masked(title or "")


def panel_of(view, has_box):
    """panels.parse_panel(), with the moves of a list worded for the owner."""
    content = panels.parse_panel(view, has_box)
    for action in (content or {}).get("actions", []):
        if action.get("move") in MOVES:
            action["label"] = "%s %s" % (action["label"], alt_text.t(MOVES[action["move"]]))
    return content
def cut(text, n):
    """What a menu shows of a line read off the screen (a title, a button's label, what was typed): keys masked
    first (bot/masking.py; before it is cut, so no key is cut in two: C-127), on one line, at most n characters."""
    text = masking.mask(" ".join(text.split()))[0]
    return text if len(text) <= n else text[:n - 1] + "…"


def body(title, excerpt, note="", deadline=None):
    """The message a dialog or a panel is posted as: its title, and what the screen shows of it in a code block.
    That excerpt is Claude Code's screen: a command waiting for a yes, a file's lines, a tool's output. Keys in it
    are masked before it is posted (C-127, as everything the bot posts of what Claude and its tools show: B-12),
    masked before it is cut (the last 1500 characters), with the small line saying so. `deadline`: when Claude
    Code denies the dialog by itself (epoch seconds), said under the screen; Discord counts the time down by
    itself."""
    due = alt_text.t("menus.auto_deny", deadline=deadline) if deadline else ""
    shown, said = masking.screen(excerpt.replace("```", "'''"))
    return ("🔔 **%s**\n```\n%s\n```%s%s%s" % (masking.mask(title)[0], shown[-1500:] or alt_text.t("menus.empty_screen"), due, said, note))[:1990]


def deadline_of(view):
    """When the dialog on `view` is denied by itself (epoch seconds), or None."""
    left = panels.auto_deny(view)
    return None if left is None else int(time.time() + left)


class TypeModal(discord.ui.Modal):
    """"輸入文字…": text typed into the terminal, then Enter."""
    def __init__(self, menus, token):
        super().__init__(title=alt_text.t("menus.type_title"), timeout=1800)
        self.menus, self.token = menus, token
        self.text = discord.ui.TextInput(label=alt_text.t("menus.type_label"), style=discord.TextStyle.paragraph, max_length=1500)
        self.add_item(self.text)

    async def on_submit(self, interaction):
        await self.menus.act(interaction, self.token, "text", str(self.text.value))


PLAIN_KEYS = {"Up", "Down", "Escape", "Tab", "Enter"}  # a dialog's own keys (a permission's, a question's) besides numbers


def plain_menu(view):
    """C-189: a dialog of numbered options whose hint names no keys of its own besides moving, Tab, Enter and Escape
    (a permission, Claude Code's own question), unlike a panel (/model's ←/→ and "s"): what is taken in on a restart
    with no card of it known (the screens of 2.1.296's samples)."""
    content = panel_of(view, screen.has_prompt(view)) or {}
    return all(set(a.get("keys") or ()) <= PLAIN_KEYS for a in content.get("actions") or [])


class Menus(object):
    """`bridge` is the TmuxBridge (for host, target lookup); menus live in memory: after a restart look_again()
    takes in a dialog still on the screen (C-189), and /screen and /key work as ever."""

    def __init__(self, bridge):
        self.bridge, self.open = bridge, awaiting.Shown()  # token -> {"channel", "msg", "title", "since"[, "actions"]}
        awaiting.menus = self.open  # what is shown waits for the owner: state/waiting-on-owner.json follows this dict
        self.locks = {}  # token -> asyncio.Lock, one click at a time on a panel

    def view(self, token, options):
        v = discord.ui.View(timeout=None)
        for n, label in options[:9]:
            v.add_item(discord.ui.Button(label=cut("%d. %s" % (n, label), 80), custom_id="%s:%s:%d" % (PREFIX, token, n),
                                         style=discord.ButtonStyle.primary if n == 1 else discord.ButtonStyle.secondary))
        for what, label in (("text", alt_text.t("menus.type_button")), ("enter", "Enter"), ("esc", "Esc")):
            v.add_item(discord.ui.Button(label=label, custom_id="%s:%s:%s" % (PREFIX, token, what),
                                         style=discord.ButtonStyle.secondary))
        return v

    def panel_view(self, token, actions):
        """Buttons for a panel's actions (panels.parse_panel): exactly the keys its hint line names."""
        v = discord.ui.View(timeout=None)
        for a in actions:  # the key itself in the id, not a position: checked against the screen when pressed
            v.add_item(discord.ui.Button(label=cut(a["label"], 80), custom_id="%s:%s:k%s" % (PREFIX, token, a["keys"][0]),
                                         style=discord.ButtonStyle.secondary))
        return v

    async def show_panel(self, ch, t, send, title):
        """A slash command left a panel open: post its screen with one button per action its hint line names
        (none named: just the screen, and /key). `send(text, view=None)` posts and returns the message."""
        view = await tmuxio.raw_screen(t)
        content = panel_of(view, screen.has_prompt(view))
        if content is None:
            return False
        await self.resolve(ch)
        token = "%d" % (time.time() * 1000)
        note = "" if content["actions"] else alt_text.t("menus.panel_no_keys")
        v = self.panel_view(token, content["actions"]) if content["actions"] else None
        try:
            msg = await send(body(title, content["text"], note), view=v)
        except Exception:
            traceback.print_exc()
            return False
        if v is not None:
            v.stop()
            self.open[token] = {"channel": ch.id, "msg": getattr(msg, "id", None), "title": title,
                                "actions": content["actions"]}
        return True

    async def post(self, ch, st, ev):
        """A Notification: Claude Code wants the owner. Show the dialog with buttons."""
        t = target(st)
        title = cut(ev.get("message") or alt_text.t("menus.needs_you"), 200)
        if not t or not await tmuxio.alive(t):
            far = self.bridge.unanswered(ch)  # its machine did not answer: the dialog is there, only it cannot be read
            return await self.bridge.say(ch, "🔔 %s%s" % (title, messages.far("menu", said=far) if far else ""))
        await asyncio.sleep(0.5)  # the dialog finishes drawing just after the notification
        view = await tmuxio.raw_screen(t)
        excerpt, options = panels.parse_menu(view)
        await self.resolve(ch)
        token = "%d" % (time.time() * 1000)
        try:
            v = self.view(token, options)
            due = deadline_of(view)
            msg = await deliver.deliver(ch, body(title, excerpt, "" if options else alt_text.t("menus.no_options"), due),
                                        view=v, intent="card", key="menu:%s" % token)
            v.stop()
        except Exception:
            traceback.print_exc()
            return
        self.open[token] = {"channel": ch.id, "msg": msg.id, "title": title, "shown": [asked(view), options], "deadline": due,
                            "call": "menu:%s" % msg.id,  # (C-103: by its message, which no other menu has)
                            "excerpt": excerpt}  # what the card shows of it (C-176: agentanswer.last_check() reads it)
        blocked.put(st, "dialog", self.bridge.machine_of(st) if self.bridge is not None else None, detail=title, msg=msg.id)  # (C-101)
        if self.bridge is not None:  # (C-103) what it asks: a permission, or another choice
            permission = ev.get("notification_type") == "permission_prompt" or "permission" in str(ev.get("message") or "").lower()
            await self.bridge.call(ch, self.open[token]["call"], "permission" if permission else "menu", gist_of(excerpt, title, permission),
                                   about=msg.id)

    async def look_again(self, ch, st, title=None):
        """C-189: a dialog may be on the screen with no menu of ours for it (the bot restarted: self.open is in memory
        only; or no Notification came). Read the screen once (pressing nothing) and, when it shows a menu with
        options, take it in: the card the channel's state still names (blocked "dialog": its message id) gets new
        buttons, no new card and no new ring; with no such card, one is posted as for a Notification. A screen with
        the plain input box: the dialog was answered meanwhile, its old card and mention are closed. True when a menu
        is open for the channel after it. Run on a task of its own (it reads a screen, maybe on another machine).
        `title`: a card posted anew says this (C-205: the title of the card just taken away), not "restored"."""
        if ch is None or not isinstance(st, dict) or any(m.get("channel") == ch.id for m in self.open.values()):
            return any(m.get("channel") == ch.id for m in self.open.values()) if ch is not None else False
        t = target(st)
        if not t or not await tmuxio.alive(t):
            return False
        view = await tmuxio.raw_screen(t)
        old = blocked.of(st, "dialog")
        state = screen.pane_state(view)
        if state == "box":
            if old is not None:  # answered at the terminal while nobody here knew: the old card and mention closed
                blocked.clear(st, "dialog")
                self.bridge.host.save()
                if old.get("msg") and self.bridge is not None:
                    await self.bridge.call_done(ch, "menu:%s" % old["msg"])
                    try:
                        await deliver.deliver(ch, view=None, intent="card", edit=old["msg"])
                    except Exception:
                        pass
            return False
        excerpt, options = panels.parse_menu(view)
        if state != "dialog" or not options or any(m.get("channel") == ch.id for m in self.open.values()):
            return any(m.get("channel") == ch.id for m in self.open.values())
        if old is None or not old.get("msg"):
            if not plain_menu(view):  # (a panel a slash command left open, /model's: the owner's, never taken in)
                return False
            await self.post(ch, st, {"message": title or messages.menus("restored_title")})
            return any(m.get("channel") == ch.id for m in self.open.values())
        token = "%d" % (time.time() * 1000)
        title = messages.menus("restored_title")  # (not the old card's: another dialog may stand there now; reviews on d5bfa13c)
        due = deadline_of(view)
        self.open[token] = {"channel": ch.id, "msg": old["msg"], "title": title, "shown": [asked(view), options],
                            "deadline": due, "call": "menu:%s" % old["msg"], "excerpt": excerpt}  # (before any await: a
        try:  # Notification meanwhile finds it open, never two menus for one channel; reviews on d5bfa13c)
            v = self.view(token, options)
            await deliver.deliver(ch, content=body(title, excerpt, "\n-# " + messages.menus("restored"), due), view=v,
                                  intent="card", key="menu:%s" % token, edit=old["msg"])
            v.stop()
        except Exception as e:
            self.open.pop(token, None)
            if type(e).__name__ != "NotFound":
                traceback.print_exc()
                return False
            # (the card is gone: taken away by altention dc post --delete, C-205, or by hand. Not edited again each
            # round: its record let go, its mention closed, and a card posted anew as when none is known)
            blocked.clear(st, "dialog")
            if self.bridge is not None:
                self.bridge.host.save()
                await self.bridge.call_done(ch, "menu:%s" % old["msg"])
            await self.post(ch, st, {"message": title})
            return any(m.get("channel") == ch.id for m in self.open.values())
        return True

    async def closed(self, ch, m):
        """The menu `m` (one of self.open's) is over (answered, gone from the screen): its mention gets its ✅ (C-103)."""
        if self.bridge is not None and m.get("call"):
            try:
                await self.bridge.call_done(ch, m["call"])
            except Exception:
                traceback.print_exc()

    async def resolve(self, ch):
        """The session moved on: drop the buttons of whatever menu is still shown in this channel."""
        st = self.bridge.host.channels_state.get(str(ch.id)) if self.bridge is not None else None
        if st is not None:
            blocked.clear(st, "dialog")
        for token, m in list(self.open.items()):
            if m["channel"] != ch.id:
                continue
            self.open.pop(token, None)
            await self.closed(ch, m)
            try:
                await deliver.deliver(ch, view=None, intent="card", edit=m["msg"])
            except Exception:
                pass

    async def card_deleted(self, ch, mid):
        """C-205: the card of a menu still open was taken away (altention dc post --delete): its record let go, its
        mention closed, and the screen looked at again on a task of its own (look_again: a dialog still there gets a
        card posted anew). The title of what it was, or None when no open menu had that card."""
        hit = [t for t, m in self.open.items() if m.get("channel") == ch.id and str(m.get("msg")) == str(mid)]
        if not hit:
            return None
        title = self.open[hit[0]].get("title") or ""
        for token in hit:
            m = self.open.pop(token, None)
            self.locks.pop(token, None)
            if m is not None:
                await self.closed(ch, m)
        st = self.bridge.host.channels_state.get(str(ch.id)) if self.bridge is not None else None
        if isinstance(st, dict):
            old = blocked.of(st, "dialog")
            if old is not None and str(old.get("msg")) == str(mid):
                blocked.clear(st, "dialog")
                self.bridge.host.save()
            self.again = asyncio.ensure_future(self.look_again(ch, st, title=title or None))  # (kept: a test awaits it)
        return title

    def gone(self, ch):
        """The channel was deleted: its menus went with it (nothing to edit), and wait for nobody."""
        for token, m in list(self.open.items()):
            if m["channel"] == ch.id:
                self.open.pop(token, None)
                self.locks.pop(token, None)

    async def on_interaction(self, interaction):
        """A click on one of our buttons. Returns True if it was ours."""
        if interaction.type != discord.InteractionType.component:
            return False
        parts = ((interaction.data or {}).get("custom_id") or "").split(":")
        if len(parts) != 3 or parts[0] != PREFIX:
            return False
        if interaction.user.id != config.OWNER_ID:
            await interaction.response.send_message(alt_text.t("menus.owner_only"), ephemeral=True)
            return True
        token, what = parts[1], parts[2]
        if token not in self.open:
            await interaction.response.edit_message(view=None)
            return True
        if what == "text":
            await interaction.response.send_modal(TypeModal(self, token))
            return True
        await self.act(interaction, token, what)
        return True

    async def act(self, interaction, token, what, text=""):
        m = self.open.get(token)
        st = self.bridge.host.chan(interaction.channel)
        t = target(st)
        alive = bool(m is not None and t and await tmuxio.alive(t))
        if not alive and m is not None and tmuxio.unanswered(t):
            # asked and not answered: the dialog may well be open still. The buttons stay; nothing was pressed.
            return await interaction.response.send_message(
                messages.far("button", said=self.bridge.unanswered(interaction.channel)), ephemeral=True)
        if not alive:
            return await interaction.response.edit_message(view=None)
        await interaction.response.defer()
        # the channel's queue for whatever is typed into its pane (TmuxBridge.submit holds it from typing to receipt,
        # C-73): a key or text from a button never goes in between a message's typing and its Enter
        async with self.bridge.rt(interaction.channel).lock:
            said = await self.press(interaction, token, what, text, m, t)
        unsent = getattr(self.bridge, "unsent", None)
        if unsent is not None:  # the dialog answered: posts it held up may go now (C-74; the box is looked at first)
            unsent.moved(interaction.channel, st)
        return said

    async def press(self, interaction, token, what, text, m, t):
        """act() once the channel's lock is held: read the dialog again, press, show what is there now."""
        if what != "esc" and not what.startswith("k"):
            # A key onto a dialog goes only onto the dialog the buttons were made for: answered at the terminal, timed
            # out, or another question in its place, a number pressed now answers that other one (or lands in the input
            # box). Read again: the same choices and the same question (asked(): two permission dialogs in a row
            # offer the same choices for another command), or nothing is pressed (F3: as the panels' buttons already
            # were, act_panel()). What runs above the dialog may change meanwhile.
            view = await tmuxio.raw_screen(t)
            if not view.strip() and not await tmuxio.alive(t) and tmuxio.unanswered(t):
                # Its machine did not answer this time (a failed read is an empty screen): the dialog may well be
                # open still. Nothing pressed, the buttons stay (as above).
                return await interaction.followup.send(
                    messages.far("button", said=self.bridge.unanswered(interaction.channel)), ephemeral=True)
            excerpt, options = panels.parse_menu(view)
            if "shown" in m and [asked(view), list(options)] != [m["shown"][0], list(m["shown"][1])]:
                return await self.changed(interaction, token, m, view, excerpt, options)
        if what == "text":
            await tmuxio.type_text(t, text)
            await asyncio.sleep(0.3)
            await tmuxio.keys(t, "Enter")
            did = alt_text.t("menus.typed", text=cut(text, 200))
        elif what == "esc":  # only onto a panel still open: on an empty input box two of them open Rewind
            did = alt_text.t("menus.pressed_esc") if await tmuxio.escape(t, screen.panel_shown) else alt_text.t("menus.panel_closed")
        elif what.startswith("k") and "actions" in m:  # a panel's own key
            return await self.act_panel(interaction, token, m, t, what[1:])
        else:
            await tmuxio.keys(t, {"enter": "Enter"}.get(what, what))
            did = alt_text.t("menus.picked", option=what) if what.isdigit() else \
                alt_text.t("menus.pressed", name={"enter": "Enter"}.get(what, what))  # (a named key: C-189)
        by = getattr(interaction, "by", None)  # a Claude pressed it (C-176: agentanswer.Press), not the owner's button
        note = getattr(interaction, "note", None)
        if note is not None:
            note(did)
        shown_did = did + (alt_text.t("menus.answered_by", by=by) if by else "")
        await asyncio.sleep(1.2)
        view = await tmuxio.raw_screen(t)
        excerpt, options = panels.parse_menu(view)
        msg = interaction.channel.get_partial_message(m["msg"])
        try:
            if options:  # still a menu on screen (or a new one): show it again, buttons follow it
                v = self.view(token, options)
                m["deadline"] = deadline_of(view)
                await deliver.deliver(interaction.channel, content=body(m["title"], excerpt, "\n-# " + shown_did, m["deadline"]), view=v,
                                      intent="card", key="menu:%s" % token, edit=msg)
                v.stop()
                m["shown"], m["excerpt"] = [asked(view), options], excerpt
            else:
                self.open.pop(token, None)
                await self.closed(interaction.channel, m)
                await deliver.deliver(interaction.channel, content=body(m["title"], excerpt, "\n✅ " + shown_did), view=None,
                                      intent="card", key="menu:%s" % token, edit=msg)
        except Exception:
            traceback.print_exc()
        if by:
            return await self.bridge.host.audit(alt_text.t("menus.audit_by", channel=getattr(interaction.channel, "name", "DM"), by=by + getattr(interaction, "vouch", "") + " ", did=did, why=getattr(interaction, "why", "")))
        await self.bridge.host.audit(alt_text.t("menus.audit_menu", channel=getattr(interaction.channel, "name", "DM"), did=did))

    async def changed(self, interaction, token, m, view, excerpt, options):
        """The dialog on screen is not the one the buttons were made for: nothing was pressed. The message shows what
        is there now, with buttons for it if it is a dialog still, and says so."""
        note_of = getattr(interaction, "note", None)
        if note_of is not None:  # (a Claude's press, C-176: it is told so)
            note_of(changed=True)
        msg = interaction.channel.get_partial_message(m["msg"])
        note = alt_text.t("menus.changed", buttons=alt_text.t("menus.changed_buttons") if options else "")
        if not options and m.get("deadline") and time.time() >= m["deadline"] - 2:  # its own deadline passed
            note = alt_text.t("menus.expired")
        try:
            if options:
                v = self.view(token, options)
                m["deadline"] = deadline_of(view)
                await deliver.deliver(interaction.channel, content=body(m["title"], excerpt, note, m["deadline"]), view=v,
                                      intent="card", key="menu:%s" % token, edit=msg)
                v.stop()
                m["shown"], m["excerpt"] = [asked(view), options], excerpt
            else:
                self.open.pop(token, None)
                await self.closed(interaction.channel, m)
                await deliver.deliver(interaction.channel, content=body(m["title"], excerpt, note), view=None,
                                      intent="card", key="menu:%s" % token, edit=msg)
        except Exception:
            traceback.print_exc()
        await self.bridge.host.audit(alt_text.t("menus.audit_changed", channel=getattr(interaction.channel, "name", "DM")))

    async def act_panel(self, interaction, token, m, t, key):
        """One of a panel's hint-line keys was pressed. Sent only if the screen, read again now, still shows a panel
        offering that same key (a second click, a panel closed at the terminal, a turn running: nothing goes out,
        since a stale Ctrl+C or Shift+Tab would land on the session itself); then the panel is shown as it is."""
        lock = self.locks.setdefault(token, asyncio.Lock())
        async with lock:  # a second click waits for the first to be done and the screen read again
            if token not in self.open:
                return
            view = await tmuxio.raw_screen(t)
            now = panel_of(view, screen.has_prompt(view))
            action = next((a for a in (now or {}).get("actions", []) if a["keys"] == [key]), None)
            if action is None:
                did = alt_text.t("menus.panel_changed")
            elif key == "Escape":
                did = (alt_text.t("menus.pressed_label", label=cut(action["label"], 80))) if await tmuxio.escape(t, screen.panel_shown) else alt_text.t("menus.panel_closed")
            else:
                await tmuxio.keys(t, key)
                did = alt_text.t("menus.pressed_label", label=cut(action["label"], 80))
            if action is not None:
                await asyncio.sleep(1.2)
                view = await tmuxio.raw_screen(t)
                now = panel_of(view, screen.has_prompt(view))
            msg = interaction.channel.get_partial_message(m["msg"])
            try:
                if now is not None and now["actions"]:
                    v = self.panel_view(token, now["actions"])
                    await deliver.deliver(interaction.channel, content=body(m["title"], now["text"], "\n-# " + did), view=v,
                                          intent="card", key="menu:%s" % token, edit=msg)
                    v.stop()
                else:
                    self.open.pop(token, None)
                    self.locks.pop(token, None)
                    excerpt = now["text"] if now else panels.parse_menu(view)[0]
                    await deliver.deliver(interaction.channel, content=body(m["title"], excerpt, "\n✅ " + did), view=None,
                                          intent="card", key="menu:%s" % token, edit=msg)
            except Exception:
                traceback.print_exc()
        await self.bridge.host.audit(alt_text.t("menus.audit_panel", channel=getattr(interaction.channel, "name", "DM"), did=did))
