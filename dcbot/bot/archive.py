"""Archived channels: what !detach leaves behind, and how to bring a channel back.

!detach keeps a record in the channel's state: {"archived": {"pane", "pane_session", "home", "session_id",
"cwd"}}. Typing in an archived channel then offers two buttons instead of a flat refusal:
- 接回原本的對話: the pane it followed, if it still runs Claude and no other channel follows it; if another
  channel does, the owner is asked whether to move it here (that channel is then detached); if the pane is
  gone, the conversation is opened again in a new window of the same tmux session (--resume).
- 在這裡開新對話: the channel leaves the archive and shows the setup card, like a new one.
A pane is followed by one channel at most. /attach of a pane that an archived channel remembers brings that
channel back instead of making a new one, so the normal way never ends with two channels on one pane.

/archive (C-63) puts away a channel of any kind (put()): a conversation as !detach does, except that a window the
bot opened is closed, as the idle reaper does, and its conversation taken back later; a terminal's shell window is
closed (not while a command runs); a record channel, a board, a files channel only move. Every archived channel
remembers where it was (record: "from", the category {id, name}, None for none; "at"; "topic", the topic it had)
and its topic starts with a note saying so; taking it back puts it there again (home_category()). The archive is
the category config.ARCHIVE_CATEGORY, then "<name> 2", "<name> 3"…: a Discord category holds 50 channels (shelf()).
A conversation's state while archived is {"archived": record, "cwd"} (and a board's keys); any other kind keeps its
state as it was, with "archived" added (rec "kind").
"""
import json
import os
import time
import traceback

import discord

from . import categories, config, deliver, framewords, kinds, layout, messages, remote, routes, tmuxio
from .framewords import Either, pattern
from .util import target
from . import where as where_mod
from altention import text as alt_text

PREFIX = "arch"
SHELF_MAX = 50  # Discord's limit of channels in one category
LEGACY = "archive"  # the category tools/dcctl archive moved channels into before C-63: archived as well
KEEP = ("permission", "talk_limit", "talk_free", "agent_answers")  # a conversation's own settings, back with it
KEPT_HISTORY = ("shown", "history")  # what a channel has shown and held: kept when it is put away (owner's report 2026-10-20)
STAY = ("boards", "board_titles", "board_fails") + KEPT_HISTORY  # kept in an archived conversation's state: a board in it is still
# edited in place; and the conversations it has (a !resume of one of them posts only its last turns)
UNKNOWN = object()  # noted(): a note that does not know where the channel was (taken back by its folder)
NOTE_RE = Either(lambda w: "^" + pattern(w("archived"), category="(?P<category>.*?)", day=r"(?P<day>\d{4}-\d{2}-\d{2})")
                 + r"(?:\n|$)")  # the note /archive puts on top of the topic (any language's words)
SYSTEM_NAMES = lambda: (config.AUDIT_CHANNEL, config.GUIDE_CHANNEL, config.UPDATE_CHANNEL, config.SETUP_CHANNEL,  # noqa: E731
                        "notifications")


LEFT_SAID = "archive-left-said.json"  # in config.STATE: the channels adopt_all() left alone and has said so (ids)


def left_said():
    """The ids (str) adopt_all() last said it left alone; empty when there is no such file or it cannot be read."""
    try:
        with open(os.path.join(config.STATE, LEFT_SAID)) as f:
            return set(str(i) for i in json.load(f))
    except (OSError, ValueError, TypeError):
        return set()


def note_left_said(ids):
    path = os.path.join(config.STATE, LEFT_SAID)
    try:
        os.makedirs(config.STATE, exist_ok=True)
        with open(path + ".tmp", "w") as f:
            json.dump([str(i) for i in ids], f)
        os.replace(path + ".tmp", path)
    except OSError:
        traceback.print_exc()


def record(st, why=None):
    """What an archived channel remembers, from the state it had while attached; and why it was put away (`why`:
    kinds.DETACHED, kinds.MOVED, kinds.BY_OWNER; a record of before stage 3b step 2.5 does not say). `tmux`: the
    session on the bot's own server it had (opened again there, by the channel's name, when taken back)."""
    rec = {"pane": st.get("pane"), "pane_session": st.get("pane_session"), "home": st.get("home"),
           "session_id": st.get("session_id"), "cwd": st.get("cwd")}
    if st.get("tmux"):
        rec["tmux"] = st["tmux"]
    place = (st.get("where") or {}).get("place") if isinstance(st.get("where"), dict) else None
    if isinstance(place, dict):  # C-201's record of where it ran (what the look saw of a rename or a move-window
        rec["place"] = dict(place)  # included): taken back there (C-164 D6; before, the window's session came from
        # pane_session, else the channel's name)
    kept = dict((k, st[k]) for k in KEEP if k in st)
    if kept:
        rec["kept"] = kept
    if why:
        rec["why"] = why
    return rec


def shelf_number(category, cats=None):
    """N for archive shelf N (by its kept id, else its name: bot/categories.py, v0.8.0 C-117 4c), 1 for the old
    "archive" too, None for any other category. `cats`: the guild's categories, when at hand."""
    n = categories.shelf_number(category, cats)
    if n is None and getattr(category, "name", None) == LEGACY:
        return 1
    return n


def is_shelf(category):
    return category is not None and shelf_number(category) is not None


def shelves(guild):
    """[(N, category)] of the archive categories new channels go into (not the old "archive"), by N."""
    cats = list(guild.categories)
    out = [(shelf_number(c, cats), c) for c in cats if c.name != LEGACY or LEGACY == config.ARCHIVE_CATEGORY]
    return sorted(((n, c) for n, c in out if n is not None), key=lambda x: (x[0], x[1].position))


async def shelf(guild):
    """The archive category to put one more channel in: the first with room, else the next one made (right after
    the last, the system category kept as layout keeps it). Empty ones are left there (nothing is deleted)."""
    have = shelves(guild)
    for n, cat in have:
        if len(cat.channels) < SHELF_MAX:
            return cat
    n = have[-1][0] + 1 if have else 1
    cat = await layout.new_category(guild, config.ARCHIVE_CATEGORY if n == 1 else "%s %d" % (config.ARCHIVE_CATEGORY, n))
    categories.keep("archive", cat.id, n)
    if have and cat.position != have[-1][1].position + 1:
        try:
            await cat.edit(position=have[-1][1].position + 1)  # (discord.py: before the first at that position or past)
        except discord.HTTPException as e:
            print("[archive] could not put %s after %s: %s" % (cat.name, have[-1][1].name, e), flush=True)
    return cat


def day(at):
    return time.strftime("%Y-%m-%d", time.localtime(at))


def topic_with(topic, rec):
    """The topic of an archived channel: the note of where it was, then the one it had (cut to Discord's 1024)."""
    name = (((rec["from"] or {}).get("name") or framewords.said("no_category")) if "from" in rec
            else framewords.said("unknown_category"))
    note = framewords.said("archived", category=name, day=day(rec.get("at") or time.time()))
    return (note + ("\n" + topic if topic else ""))[:1024]


def topic_without(topic):
    return NOTE_RE.sub("", topic or "", count=1)


def noted(topic):
    """(category name, None for none or UNKNOWN; the day's time) from an archived channel's note, or None without
    one."""
    m = NOTE_RE.match(topic or "")
    if not m:
        return None
    try:
        at = time.mktime(time.strptime(m.group("day"), "%Y-%m-%d"))
    except ValueError:
        at = None
    name = m.group("category")  # (the words for none or for not known: any language's, as it was written)
    return (None if name in framewords.every("no_category") else UNKNOWN if name in framewords.every("unknown_category")
            else name), at


def where_from(ch, guild):
    """The record's "from", "at", "topic" for a channel being archived. One that is in an archive category already
    (moved there by hand: the note its topic has, if any) says where the note says; without a note "from" is left
    out, and taking it back goes by its folder."""
    cat, now = getattr(ch, "category", None), time.time()
    if not is_shelf(cat):
        return {"from": {"id": cat.id, "name": cat.name} if cat is not None else None, "at": now, "topic": ch.topic or ""}
    out = {"at": now, "topic": topic_without(ch.topic)}
    said = noted(ch.topic)
    if said:
        name, at = said
        found = next((c for c in guild.categories if c.name == name and not is_shelf(c)), None) if name else None
        if name is not UNKNOWN:
            out["from"] = {"id": found.id if found is not None else None, "name": name} if name else None
        out["at"] = at or now
    return out


async def home_category(guild, rec, cwd, fallback=None):
    """Where a channel taken out of the archive goes: the category it came from (by id; one made again by the same
    name), no category if it had none; for a record that does not say (or whose category is gone): `fallback` when
    given, else the category of its folder's project, else none."""
    if "from" in rec:
        f = rec["from"]
        if f is None:
            return None
        cat = next((c for c in guild.categories if f.get("id") and c.id == f["id"]), None)
        cat = cat or next((c for c in guild.categories if c.name == f.get("name")), None)
        if cat is not None and not is_shelf(cat):
            return cat
    if fallback is not None:
        return fallback
    project = routes.project_name(cwd) if cwd else None
    return await layout.category(guild, project) if project else None


def same_pane(a, b):
    return bool(a and b) and a.get("host") == b.get("host") and a.get("socket") == b.get("socket") and \
        a.get("id") == b.get("id") and \
        (not a.get("pid") or not b.get("pid") or str(a["pid"]) == str(b["pid"]))


def remembered_by(channels_state, pane):
    """The archived channel (id) that remembers this pane, if any."""
    for cid, st in channels_state.items():
        if same_pane((st.get("archived") or {}).get("pane"), pane):
            return int(cid)
    return None


def followed_by(channels_state, pane, besides=None):
    """The channel (id) following this pane right now, if any."""
    for cid, st in channels_state.items():
        if int(cid) != besides and same_pane(st.get("pane"), pane):
            return int(cid)
    return None


def view(cid, can_return=True, restore=False):
    v = discord.ui.View(timeout=None)
    if restore:  # not a conversation: put back as it was
        v.add_item(discord.ui.Button(label=alt_text.t("archive.btn_restore"), custom_id="%s:%d:restore" % (PREFIX, cid),
                                     style=discord.ButtonStyle.primary))
        return v
    if can_return:
        v.add_item(discord.ui.Button(label=alt_text.t("archive.btn_back"), custom_id="%s:%d:back" % (PREFIX, cid),
                                     style=discord.ButtonStyle.primary))
    v.add_item(discord.ui.Button(label=alt_text.t("archive.btn_new"), custom_id="%s:%d:new" % (PREFIX, cid),
                                 style=discord.ButtonStyle.secondary))
    return v


def conversation_record(rec):
    """Is this the record of a conversation's channel (one of !detach, or of /archive of a conversation)?"""
    return (rec or {}).get("kind", kinds.CONVERSATION) == kinds.CONVERSATION


class Archive(object):
    """`bot` is the Discord bot (channels_state, chan(), save(), tmux, terminal, setup, detach(), audit())."""

    def __init__(self, bot):
        self.bot, self.offered = bot, set()
        self.asked_from = {}  # channel id → the card 〔接回原本的對話〕 was pressed on, while 〔移到這裡〕 is asked

    async def offer(self, ch):
        """Someone typed in an archived channel: say so, with the ways back (once per channel per run)."""
        if ch.id in self.offered:
            return
        self.offered.add(ch.id)
        rec = (self.bot.channels_state.get(str(ch.id)) or {}).get("archived")
        if rec and not conversation_record(rec):
            v = view(ch.id, restore=True)
            await deliver.deliver(ch, alt_text.t("archive.card_restore"), view=v, intent="card")
            return v.stop()
        v = view(ch.id, can_return=bool(rec and (rec.get("pane") or rec.get("session_id"))))
        await deliver.deliver(ch, alt_text.t("archive.card_conversation"), view=v,
                              intent="card")
        v.stop()

    async def unarchive(self, ch, rec, cwd, fallback=None):
        """Move the channel out of the archive: where it came from (home_category()), its topic without the note.
        The category it ends in (None: none)."""
        guild = ch.guild
        category = await home_category(guild, rec or {}, cwd, fallback)
        topic = ch.topic or ""
        if rec and "topic" in rec and topic == topic_with(rec["topic"], rec):
            topic = rec["topic"]  # untouched since: the whole of it (the note may have cut its end)
        else:
            topic = topic_without(topic)
        if topic != (ch.topic or ""):
            await ch.edit(category=category, topic=topic)
        else:
            await ch.edit(category=category)
        return category

    async def leave(self, ch, rec, cwd, fallback=None):
        """A channel that becomes something again (the setup card, /attach into it, altention dc post --new-claude)
        while it sits in an archive category: out of it, as unarchive() (where it came from, else by its folder,
        else no category; never left in the archive: typing there would offer the archive's buttons). The category
        it ends in, or False when it was not in the archive (owner's report 2026-10-20: set up from the card, it stayed there)."""
        if not is_shelf(getattr(ch, "category", None)):
            return False
        try:
            return await self.unarchive(ch, rec or {}, cwd, fallback)
        except Exception:  # Discord refused the move (a full category, no permission): the channel goes on being set up
            traceback.print_exc()  # where it is, never left half done by the caller (#code-review); moved by hand later
            try:
                await deliver.deliver(ch, alt_text.t("archive.move_out_failed"), intent="status")
            except Exception:
                traceback.print_exc()
            return False

    def refused(self, ch, st):
        """Why this channel cannot be archived, or None."""
        if isinstance(ch, discord.Thread):
            return alt_text.t("archive.refuse_thread")
        if st.get("archived"):
            return alt_text.t("archive.refuse_archived")
        if categories.is_system(getattr(ch, "category", None)) or ch.name in SYSTEM_NAMES():
            return alt_text.t("archive.refuse_system")
        return None

    async def still_working(self, st):
        """Busy or with background work, as far as anyone knows. What the channel remembers of a window that is gone
        (a reboot with nobody attaching: the count stayed, and /archive was refused for it, #teach-explain-0 2026-10-30)
        is let go of here; a machine that does not answer says nothing, the count stays."""
        if not (st.get("busy") or st.get("bg")):
            return False
        if target(st) and await tmuxio.standing(target(st)) != "gone":
            return True
        st["busy"] = False
        st.pop("bg", None)
        self.bot.save()
        return False

    async def put(self, ch, force=False, adopt=False):
        """/archive: put the channel away (see the module's note). (what to say, a view or None): a conversation
        working right now is not touched unless `force` (the view asks for it). `adopt` (adopt_all(): nobody asked,
        so only what the idle reaper itself closes is closed): a session on the bot's own server is closed, a window
        in the owner's tmux (the bot's or attached) only let go of, a terminal's shell left as it is."""
        st = self.bot.chan(ch)
        why = self.refused(ch, st)
        if why:
            return why, None
        guild, kind = ch.guild, kinds.channel_kind(st)
        conversation = kind == kinds.CONVERSATION
        if conversation and not force and await self.still_working(st):
            v = discord.ui.View(timeout=None)
            v.add_item(discord.ui.Button(label=alt_text.t("archive.btn_force"), custom_id="%s:%d:force" % (PREFIX, ch.id),
                                         style=discord.ButtonStyle.danger))
            return alt_text.t("archive.ask_busy"), v
        if kind == kinds.TERMINAL and ch.id in getattr(self.bot.terminal, "running", {}):
            return alt_text.t("archive.refuse_terminal_busy"), None
        place = where_from(ch, guild)
        if conversation:
            rec = dict(record(st, kinds.ADOPTED if adopt else kinds.BY_OWNER), **place)
            attached = bool(st.get("pane") and not st.get("home"))
            where = tmuxio.label(st["pane"]) if attached else None
            host = (st.get("pane") or {}).get("host")
            kill = not st.get("pane") if adopt else not attached
            await self.bot.tmux.close(ch, kill=kill)  # a window the bot opened: closed as the idle reaper does
            gone = st.get("pane")
            where_mod.put(st, pane=None)  # (out of the record before the awaits: a look meanwhile binds no route again, #code-review-2 on 1a4cad50)
            await routes.unbind_any(ch.id, host, gone)
            kept = dict((k, st[k]) for k in STAY if k in st)
            self.bot.channels_state[str(ch.id)] = dict(kept, archived=rec, cwd=st.get("cwd"))
            said = (alt_text.t("archive.said_attached", where=where) if attached
                    else alt_text.t("archive.said_window_closed") if rec.get("session_id") else alt_text.t("archive.said_no_conversation"))
        else:
            rec = dict(place, why=kinds.ADOPTED if adopt else kinds.BY_OWNER, kind=kind)
            said = ""
            if kind == kinds.TERMINAL and st.get("pane") and not adopt:
                gone = st["pane"]
                where_mod.put(st, pane=None)
                if await tmuxio.exists(gone):
                    await tmuxio.kill_pane(gone)
                said = alt_text.t("archive.said_shell_closed")
            elif st.get("plain"):
                said = alt_text.t("archive.said_plain")
            st["archived"] = rec
        self.bot.save()
        self.offered.discard(ch.id)
        try:
            here = getattr(ch, "category", None)  # in an archive category already (moved there by hand): it stays there
            cat = here if is_shelf(here) and here.name != LEGACY else await shelf(guild)
            topic = topic_with(place.get("topic") or "", rec)
            if cat is here:
                if topic != (ch.topic or ""):
                    await ch.edit(topic=topic)
            else:
                await ch.edit(category=cat, topic=topic)
        except discord.HTTPException as e:
            await self.bot.audit(alt_text.t("archive.audit_not_moved", channel=ch.name, e=e))
            return alt_text.t("archive.put_not_moved", said=said or alt_text.t("archive.said_noted"), e=e), None
        came = (rec.get("from") or {}).get("name") or framewords.said("no_category" if "from" in rec else "unknown_category")
        await self.bot.audit(alt_text.t("archive.audit_adopted" if adopt else "archive.audit_put", channel=ch.name,
                                        came=came, category=cat.name))
        if conversation:
            back = alt_text.t("archive.back_either" if rec.get("pane") or rec.get("session_id") else "archive.back_new_only")
            return alt_text.t("archive.put_conversation", said=said, category=cat.name, back=back), None
        if said:
            return alt_text.t("archive.put_other_said", said=said, category=cat.name), None
        return alt_text.t("archive.put_other", category=cat.name), None

    async def adopt_all(self, guild):
        """At every start (C-63): a channel in an archive category without a record (moved there by hand: the owner's
        batch of 2026-10-20 with dcctl move and a note written in its topic) gets one, as /archive would make it,
        its category taken from the note (put(adopt=True)); one in the old "archive" category moves into "封存" (50 to
        a category). Left as it is, and listed: a conversation at work or spoken to within IDLE_HOURS (the owner may
        be using it there). What was done is said in #audit, in one line (each channel's own line comes from put());
        nothing when nothing was adopted or moved and no channel left alone is one not said before (LEFT_SAID keeps
        those said: the same list again at every start was noise, manager 2026-10-20). The "archive" category
        emptied is said, never deleted."""
        idle, adopted, from_legacy, moved, left, kept_open = config.IDLE_HOURS * 3600, [], [], [], [], []
        legacy = [c for c in guild.categories if c.name == LEGACY and LEGACY != config.ARCHIVE_CATEGORY]
        for cat in sorted((c for c in guild.categories if is_shelf(c)), key=lambda c: c.position):
            for ch in list(cat.text_channels):
                st = self.bot.channels_state.get(str(ch.id)) or {}
                try:
                    if st.get("archived"):
                        if cat in legacy:  # put away before, then moved by hand: only the category changes
                            await ch.edit(category=await shelf(guild))
                            moved.append(ch.name)
                        continue
                    if kinds.channel_kind(st) == kinds.CONVERSATION and (
                            await self.still_working(st) or time.time() - st.get("last_active", 0) <= idle):
                        left.append((ch.id, ch.name))
                        continue
                    if st.get("pane") and kinds.channel_kind(st) == kinds.CONVERSATION:
                        kept_open.append(ch.name)
                    await self.put(ch, adopt=True)
                    adopted.append(ch.name)
                    if cat in legacy:
                        from_legacy.append(ch.name)
                except Exception as e:
                    traceback.print_exc()
                    left.append((ch.id, alt_text.t("archive.left_error", channel=ch.name, e=e)))
        said = left_said()
        new_left = [i for i, _ in left if str(i) not in said]
        note_left_said([i for i, _ in left])
        if not (adopted or moved or new_left):
            return
        parts = [alt_text.tn("archive.adopted_legacy", len(adopted), legacy=LEGACY, m=len(from_legacy)) if from_legacy
                 else alt_text.tn("archive.adopted", len(adopted))]
        if moved:
            parts.append(alt_text.tn("archive.moved_from_legacy", len(moved), legacy=LEGACY, category=config.ARCHIVE_CATEGORY))
        if kept_open:
            parts.append(alt_text.t("archive.kept_open", channels=alt_text.items("#" + n for n in kept_open)))
        if left:
            parts.append(alt_text.tn("archive.left_in_use", int(config.IDLE_HOURS), channels=alt_text.items("#" + n for _, n in left)))
        if (moved or from_legacy) and legacy and not any(c.channels for c in legacy):
            parts.append(alt_text.t("archive.legacy_empty", legacy=LEGACY))
        await self.bot.audit(alt_text.t("text.clause_sep").join(parts))

    async def restore(self, interaction, ch, st):
        """「恢復這個頻道」: a channel that is not a conversation, back where it was, its state as before."""
        await interaction.response.edit_message(content=alt_text.t("archive.restoring"), view=None)
        await self.restore_now(ch, st)

    async def restore_now(self, ch, st, say=True):
        """The button's restore, or another channel's Claude's (altention dc post --unarchive restore: bot/chanops.py).
        What it said (in the channel too unless `say` is False: chanops says who restored it and why there, C-213 (4))."""
        rec = st.pop("archived", None) or {}
        self.bot.save()
        cat = await self.unarchive(ch, rec, st.get("cwd"))
        self.offered.discard(ch.id)
        said = alt_text.t("archive.restored", category=cat.name if cat is not None else framewords.said("no_category"))
        if say:
            await deliver.deliver(ch, said, intent="status")
        return said

    async def on_interaction(self, interaction):
        if interaction.type != discord.InteractionType.component:
            return False
        parts = ((interaction.data or {}).get("custom_id") or "").split(":")
        if len(parts) != 3 or parts[0] != PREFIX:
            return False
        if interaction.user.id != config.OWNER_ID:
            await interaction.response.send_message(alt_text.t("archive.owner_only"), ephemeral=True)
            return True
        ch, what = interaction.channel, parts[2]
        st = self.bot.channels_state.get(str(ch.id)) or {}
        rec = st.get("archived") or {}
        try:
            if what == "force":  # /archive of a channel at work: the owner says go
                await interaction.response.edit_message(content=alt_text.t("archive.archiving"), view=None)  # (closing can take longer than Discord waits)
                text, _ = await self.put(ch, force=True)
                await deliver.deliver(ch, text, intent="status")
                return True
            if what == "restore":
                if not st.get("archived") or conversation_record(rec):
                    await interaction.response.edit_message(content=alt_text.t("archive.not_archived"), view=None)
                    return True
                await self.restore(interaction, ch, st)
                return True
            if st.get("pane") or st.get("tmux") or st.get("home"):
                await interaction.response.edit_message(content=alt_text.t("archive.in_use"), view=None)
                return True
            if what == "new":
                await interaction.response.edit_message(content=alt_text.t("archive.will_open_new"), view=None)
                await self.new_here(ch, rec)
            elif what in ("back", "move"):
                await self.back(interaction, ch, rec, move=what == "move")
        except Exception as e:
            traceback.print_exc()
            try:
                await interaction.followup.send(alt_text.t("archive.error", e=e), ephemeral=True)
            except Exception:
                pass
        return True

    async def new_here(self, ch, rec):
        """「在這裡開新對話」, or another channel's Claude's (--unarchive new): out of the archive, the setup card."""
        self.bot.channels_state.pop(str(ch.id), None)
        await self.unarchive(ch, rec, rec.get("cwd"))
        self.offered.discard(ch.id)
        await self.bot.setup.offer(ch)

    async def back_check(self, ch, rec):
        """Before 「接回原本的對話」 touches anything: ("unknown", the words) when the window's machine does not answer
        (it may be there and running: taken for gone, a new window would be opened on the same conversation), else
        (whether the window is alive, the channel that follows it now or None)."""
        pane = rec.get("pane")
        how = await tmuxio.standing(pane) if pane else "gone"
        if how == "unknown":
            from . import remote
            return "unknown", alt_text.t("archive.back_unreachable", why=remote.unreachable(pane.get("host")))
        alive = how == "alive"
        other = followed_by(self.bot.channels_state, pane, besides=ch.id) if alive else None
        return alive, (self.bot.get_channel(other) if other else None)

    async def back(self, interaction, ch, rec, move=False):
        alive, other_ch = await self.back_check(ch, rec)
        if alive == "unknown":  # nothing is changed; the card stays as it is
            return await interaction.response.send_message(other_ch, ephemeral=True)
        if other_ch is not None and not move:
            other = other_ch.id
            v = discord.ui.View(timeout=None)
            v.add_item(discord.ui.Button(label=alt_text.t("archive.btn_move"), custom_id="%s:%d:move" % (PREFIX, ch.id),
                                         style=discord.ButtonStyle.danger))
            await interaction.response.send_message(
                alt_text.t("archive.ask_move", other=other),
                view=v, ephemeral=True)
            if getattr(interaction, "message", None) is not None:  # the card asked from: its buttons put away when 〔移到這裡〕 is pressed
                self.asked_from[ch.id] = interaction.message
            return v.stop()
        await interaction.response.edit_message(content=messages.note("taking_back"), view=None)
        card = self.asked_from.pop(ch.id, None) if move else None
        if card is not None:  # C-213 (1): the answer above went to the ephemeral question; the card said the same
            try:
                await deliver.deliver(ch, content=messages.note("taking_back"), view=None, intent="card", edit=card)
            except discord.HTTPException:
                pass  # (deleted meanwhile: nothing left to put away)
        await self.back_now(ch, rec, alive, other_ch)

    async def back_now(self, ch, rec, alive, other_ch):
        """The rest of 「接回原本的對話」 (the button's, or --unarchive back's), once back_check() said go."""
        pane = rec.get("pane")
        if other_ch is not None:  # move: the channel that has it now lets go first
            await self.bot.detach(other_ch, self.bot.chan(other_ch), kinds.MOVED, to=ch)
        st = self.bot.channels_state.setdefault(str(ch.id), {})
        st.clear()
        st.update({"cwd": rec.get("cwd") or self.bot.chan(ch)["cwd"], "mode": "tmux", "configured": True})
        st.update(rec.get("kept") or {})
        if rec.get("session_id"):
            st["session_id"] = rec["session_id"]
        if alive:
            where_mod.put(st, getattr(ch, "name", None), pane=pane, pane_session=rec.get("pane_session"), home=rec.get("home"))
            if not rec.get("home") or (pane or {}).get("host"):
                # (a window the bot opened on another machine reports by that machine's route table, as an attached
                # pane does, and !detach let go of its route: bound again here, or every event of it was lost until
                # a look bound it, and none at all while a look could not: C-240, a reply after a new /login never
                # posted. One on this machine reports by its own hooks, with no route.)
                await routes.bind_any(pane, ch.id)
            self.bot.save()
            await self.unarchive(ch, rec, st["cwd"])
            self.offered.discard(ch.id)
            return await deliver.deliver(ch, alt_text.t("archive.back_done", pane=tmuxio.label(pane)), intent="status")
        if not rec.get("session_id"):
            self.bot.channels_state.pop(str(ch.id), None)
            self.bot.save()
            return await deliver.deliver(ch, alt_text.t("archive.back_ended"), intent="status")
        if rec.get("tmux") and not rec.get("home") and not pane:  # a session on the bot's own server (/archive): opened
            # again there, as after the idle reaper, resuming the conversation
            self.bot.save()
            await self.unarchive(ch, rec, st["cwd"])
            self.offered.discard(ch.id)
            await deliver.deliver(ch, alt_text.t("archive.back_going"), intent="status")
            if await self.bot.tmux.start_now(ch):
                await deliver.deliver(ch, alt_text.t("archive.back_here"), intent="status")
            return
        # the window is gone: open the conversation again, in a new window of the same tmux session, on the machine
        # it was on (a pane of another machine's: its tmux there, where the conversation's file is; until 2026-10-14
        # one was opened on the bot's machine, which has no such conversation)
        far = (pane or {}).get("host")
        place = rec.get("place") if isinstance(rec.get("place"), dict) else {}
        if place.get("machine") and place.get("machine") != (far or remote.this_machine()):
            place = {}  # (a record of another machine than the pane's: not trusted for the session; a pane of
            # this machine's has no host, so the record names this machine or is not taken: a takeover's)
        where_mod.put(st, getattr(ch, "name", None), home=rec.get("home") or dict(
            {"socket": pane.get("socket") if far else tmuxio.user_socket(), "window": "",
             "session": place.get("session") or rec.get("pane_session") or tmuxio.safe_session(ch.name)},
            **({"host": far} if far else {})))
        self.bot.save()
        await self.unarchive(ch, rec, st["cwd"])
        self.offered.discard(ch.id)
        where = st["home"].get("host")
        await deliver.deliver(ch, alt_text.t("archive.reopening_on" if where else "archive.reopening", host=where,
                                             session=st["home"]["session"]), intent="status")
        if await self.bot.tmux.start_now(ch):  # (not opened: start_now has said why)
            # said when it is there: "opening…" alone, and the owner took a window that had opened and taken the
            # conversation back for one that had failed (manager 2026-10-14, #real-stochastic-0)
            await deliver.deliver(ch, alt_text.t("archive.reopened_on" if where else "archive.reopened", host=where,
                                                 session=st["home"]["session"]), intent="status")
