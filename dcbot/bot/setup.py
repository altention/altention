"""The setup card of a new channel: where its Claude Code should live.

When the owner opens a text channel (or first talks in one that has never had a conversation), the bot asks
before starting anything:
- 🆕 a new tmux session in the owner's own tmux: session name, window name (may be empty), folder;
- ➕ a new window in one of the owner's tmux sessions (picked from a menu): window name, folder;
- or the default: a session on the bot's own tmux server, as channels have always worked.
📁 picks the folder by clicking through it (the file browser, bot/files.py, in "pick" mode, drawn on the card
itself); the modals then offer it as the working folder. A files channel (📂) is a browser of one folder.
The first two put Claude where the owner sees it from a terminal (`tmux attach -t <session>`). Messages sent
before the choice is made wait and are delivered right after.
"""
import os
import traceback

import discord

import json

from . import config, deliver, files, remote, routes, tmuxio
from . import where as where_mod
from altention import text as alt_text

PREFIX = "setup"


def configured(st):
    """Has this channel ever been given a place for its Claude (or a conversation)?"""
    return bool(st.get("tmux") or st.get("pane") or st.get("home") or st.get("session_id") or st.get("mode") == "print"
                or st.get("configured") or st.get("plain"))


def card_text(channel_name, cwd):
    """Step 1: what the channel is for."""
    return (alt_text.t("dcsetup.card", channel_name=channel_name, cwd=routes.short_cwd(cwd)))


def kind_of(terminal):
    """The card's `terminal` argument: False (a Claude), True (a terminal) or "files"."""
    return "files" if terminal == "files" else "term" if terminal else "claude"


def where_text(channel_name, cwd, terminal, host=None, hosts=(), folder=None):
    """Step 2: where it lives (and on which machine)."""
    if kind_of(terminal) == "files":
        return (alt_text.t("dcsetup.files_where", channel_name=channel_name, host=host or remote.this_machine(), can_change=alt_text.t("dcsetup.menu_changes") if hosts else "", start="~" if host else routes.short_cwd(cwd)))
    picked = alt_text.t("dcsetup.folder_picked", folder=folder if host else routes.short_cwd(folder)) if folder else \
        alt_text.t("dcsetup.folder_pick_first")
    return where_body(channel_name, cwd, terminal, host, hosts) + picked


def where_body(channel_name, cwd, terminal, host=None, hosts=()):
    if host:
        return (alt_text.t("dcsetup.where_remote", icon="💻" if terminal else "🤖", channel_name=channel_name, host=host))
    machines = alt_text.t("dcsetup.machine_can_change", host=remote.this_machine()) if hosts else ""
    return (alt_text.t("dcsetup.where", icon="💻" if terminal else "🤖", channel_name=channel_name, machines=machines, cwd=routes.short_cwd(cwd), tmux_socket=config.TMUX_SOCKET))


def card_view(cid):
    v = discord.ui.View(timeout=None)
    for what, label, style in (("claude", alt_text.t("dcsetup.kind_claude"), discord.ButtonStyle.primary),
                               ("term", alt_text.t("dcsetup.kind_term"), discord.ButtonStyle.primary),
                               ("files", alt_text.t("dcsetup.kind_files"), discord.ButtonStyle.primary),
                               ("plain", alt_text.t("dcsetup.kind_plain"), discord.ButtonStyle.secondary)):
        v.add_item(discord.ui.Button(label=label, custom_id="%s:%d:%s" % (PREFIX, cid, what), style=style))
    return v


def where_view(cid, terminal, host=None, hosts=()):
    t = {"files": "f", "term": "t", "claude": ""}[kind_of(terminal)]
    v = discord.ui.View(timeout=None)
    if hosts:  # it can live on another machine
        here = remote.this_machine()
        v.add_item(discord.ui.Select(custom_id="%s:%d:%shost" % (PREFIX, cid, t), placeholder=alt_text.t("dcsetup.machine"),
                                     options=[discord.SelectOption(label=alt_text.t("dcsetup.this_machine", here=here), value="-", default=not host)] +
                                     [discord.SelectOption(label=h, value=h, default=h == host) for h in hosts]))
    buttons = (("new", alt_text.t("dcsetup.new_tmux"), discord.ButtonStyle.primary),
               ("add", alt_text.t("dcsetup.add_tmux"), discord.ButtonStyle.primary),
               ("default", alt_text.t("dcsetup.bot_tmux"), discord.ButtonStyle.secondary),
               ("browse", alt_text.t("dcsetup.pick_folder"), discord.ButtonStyle.secondary),
               ("back", alt_text.t("dcsetup.back"), discord.ButtonStyle.secondary))
    if t == "f":
        buttons = (("browse", alt_text.t("dcsetup.browse"), discord.ButtonStyle.primary),
                   ("type", alt_text.t("dcsetup.type_path"), discord.ButtonStyle.secondary),
                   ("back", alt_text.t("dcsetup.back"), discord.ButtonStyle.secondary))
    for what, label, style in [b for b in buttons if not (host and b[0] == "default")]:
        v.add_item(discord.ui.Button(label=label, custom_id="%s:%d:%s" % (PREFIX, cid, what if what == "back" else t + what),
                                     style=style))
    return v


def shown(path, host=None):
    """A path as the card and its dialogs show it: on this machine with ~ for its home; on another machine as it is
    (this machine's home means nothing there: /mnt/…/me/x shortened to ~/x is another folder where the home is
    elsewhere; 2026-10-07, a channel set up on another machine)."""
    return routes.short_cwd(path, host)


class Picks(object):
    """What was picked on a channel's card (the machine, the 📁 folder), kept in the channel's state so a restart
    halfway through the setup keeps it (2026-10-07: lost, the next click went to this machine). Used like a dict
    keyed by channel id."""
    def __init__(self, bot, key):
        self.bot, self.key = bot, key

    def _st(self, cid, make=False):
        st = self.bot.channels_state.get(str(cid))
        if st is None and make:
            st = self.bot.channels_state.setdefault(str(cid), {})
        return st

    def get(self, cid, default=None):
        return ((self._st(cid) or {}).get("setup_picks") or {}).get(self.key, default)

    def __getitem__(self, cid):
        return self.get(cid)

    def __setitem__(self, cid, value):
        self._st(cid, make=True).setdefault("setup_picks", {})[self.key] = value
        self.bot.save()

    def pop(self, cid, default=None):
        st = self._st(cid) or {}
        picks = st.get("setup_picks") or {}
        if self.key not in picks:
            return default
        value = picks.pop(self.key)
        if not picks:
            st.pop("setup_picks", None)
        self.bot.save()
        return value


def where_searched(host):
    """"on <machine>": a folder not found always says where it was looked for."""
    return host or remote.this_machine()


def expand(path, fallback):
    path = os.path.expanduser((path or "").strip()) or fallback
    return path if os.path.isdir(path) else None


class NewModal(discord.ui.Modal):
    def __init__(self, setup, ch, cwd, terminal=False, host=None):
        super().__init__(title=alt_text.t("dcsetup.new_title") + (alt_text.t("dcsetup.new_title_term") if terminal else ""), timeout=1800)
        self.setup, self.ch, self.terminal = setup, ch, terminal
        self.session = discord.ui.TextInput(label=alt_text.t("dcsetup.session_name"), default=tmuxio.safe_session(ch.name), max_length=50)
        self.window = discord.ui.TextInput(label=alt_text.t("dcsetup.window_name"), required=False, max_length=50)
        self.cwd = discord.ui.TextInput(label=alt_text.t("dcsetup.cwd"), default=shown(cwd, host), max_length=300)
        for item in (self.session, self.window, self.cwd):
            self.add_item(item)

    async def on_submit(self, interaction):
        await self.setup.choose(interaction, self.ch, tmuxio.safe_session(str(self.session.value)),
                                str(self.window.value).strip(), str(self.cwd.value), new=True, terminal=self.terminal)


class AddModal(discord.ui.Modal):
    def __init__(self, setup, ch, session, cwd, terminal=False, host=None):
        super().__init__(title=alt_text.t("dcsetup.add_title", session=session[:30]), timeout=1800)
        self.setup, self.ch, self.session_name, self.terminal = setup, ch, session, terminal
        self.window = discord.ui.TextInput(label=alt_text.t("dcsetup.window_name"), required=False, max_length=50)
        self.cwd = discord.ui.TextInput(label=alt_text.t("dcsetup.cwd"), default=shown(cwd, host), max_length=300)
        for item in (self.window, self.cwd):
            self.add_item(item)

    async def on_submit(self, interaction):
        await self.setup.choose(interaction, self.ch, self.session_name, str(self.window.value).strip(),
                                str(self.cwd.value), new=False, terminal=self.terminal)


class FolderModal(discord.ui.Modal):
    def __init__(self, setup, ch, default):
        super().__init__(title=alt_text.t("dcsetup.files_title"), timeout=1800)
        self.setup, self.ch = setup, ch
        self.path = discord.ui.TextInput(label=alt_text.t("dcsetup.folder_path"), default=default, max_length=300)
        self.add_item(self.path)

    async def on_submit(self, interaction):
        host = self.setup.host_of(self.ch.id)
        await interaction.response.defer()
        got = await files.call(host, {"op": "resolve", "cwd": "~", "paths": [str(self.path.value).strip() or "~"]})
        found = [f for f in got.get("found") or [] if f[2]]
        if not found:
            return await interaction.followup.send(alt_text.t("dcsetup.folder_not_found_view", where=where_searched(host), value=self.path.value),
                                                   ephemeral=True)
        await self.setup.files_done(self.ch, self.setup.bot.chan(self.ch), host, found[0][1])


class Setup(object):
    """`bot` is the Discord bot (chan(), save(), tmux, audit())."""

    def __init__(self, bot):
        self.bot, self.held, self.cards = bot, {}, {}  # channel id -> [(message, text)] / setup card message id
        self.machine = Picks(bot, "machine")  # channel id -> the other machine picked on the card (none: this one)
        self.folder = Picks(bot, "folder")    # channel id -> the folder picked with 📁 (on that machine)

    def host_of(self, cid):
        """The machine picked on the card, while it is still one to attach to (kept through a restart, the list may
        have changed since: then it is dropped, with its folder, and the card is on this machine again)."""
        host = self.machine.get(cid)
        if host and host not in remote.hosts() and remote.problem is None:  # a broken list says nothing about it
            self.machine.pop(cid, None)
            self.folder.pop(cid, None)
            return None
        return host

    async def offer(self, ch, held=None):
        """Show the card (once) and keep `held` = (message, text) to deliver once a place is chosen."""
        if held:
            self.held.setdefault(ch.id, []).append(held)
        if ch.id in self.cards:
            return
        st = self.bot.chan(ch)
        try:
            v = card_view(ch.id)
            msg = await deliver.deliver(ch, card_text(ch.name, st["cwd"]), view=v, intent="card")
            v.stop()
            self.cards[ch.id] = msg.id
        except Exception:
            traceback.print_exc()

    async def on_interaction(self, interaction):
        """A click on a setup card. Returns True if it was one."""
        if interaction.type != discord.InteractionType.component:
            return False
        parts = ((interaction.data or {}).get("custom_id") or "").split(":")
        if len(parts) != 3 or parts[0] != PREFIX:
            return False
        if interaction.user.id != config.OWNER_ID:
            await interaction.response.send_message(alt_text.t("dcsetup.owner_only"), ephemeral=True)
            return True
        ch, what = interaction.channel, parts[2]
        st = self.bot.chan(ch)
        if configured(st):
            await interaction.response.edit_message(content=alt_text.t("dcsetup.done_already"), view=None)
            return True
        hosts, host = sorted(remote.hosts()), self.host_of(ch.id)
        if what in ("claude", "term", "files", "back", "host", "thost", "fhost"):  # between the card's steps, or a machine
            terminal = "files" if what in ("files", "fhost") else what in ("term", "thost")
            self.folder.pop(ch.id, None)  # a folder belongs to its machine
            if what in ("host", "thost", "fhost"):
                picked = ((interaction.data or {}).get("values") or ["-"])[0]
                host = self.machine[ch.id] = picked if picked in hosts else None
            else:
                host = self.machine.pop(ch.id, None) and None
            v = card_view(ch.id) if what == "back" else where_view(ch.id, terminal, host, hosts)
            text = card_text(ch.name, st["cwd"]) if what == "back" else \
                where_text(ch.name, st["cwd"], terminal, host, hosts)
            await interaction.response.edit_message(content=text, view=v)
            v.stop()
        elif what in ("browse", "tbrowse", "fbrowse"):  # 📁: the card becomes a folder picker
            await interaction.response.defer()
            purpose = {"browse": "claude", "tbrowse": "term", "fbrowse": "files"}[what]
            root = self.folder.get(ch.id) or ("~" if host else st["cwd"])
            b = self.bot.files.new_state(host, root, "pick", purpose=purpose)
            content, comps, _ = await self.bot.files.render(b)
            v = files.view(comps)
            await interaction.edit_original_response(content=content, view=v)
            v.stop()
            self.bot.files.remember(ch, interaction.message.id, b)
        elif what == "ftype":
            await interaction.response.send_modal(FolderModal(self, ch, "~" if host else shown(st["cwd"])))
        elif what == "plain":
            await interaction.response.defer()
            st["plain"] = True
            await self.done(ch, st, alt_text.t("dcsetup.plain_done"))
        elif what == "tdefault":  # a shell on the bot's own tmux server
            await interaction.response.defer()
            if self.folder.get(ch.id):
                st["cwd"] = self.folder.pop(ch.id)
            st.update({"kind": "terminal", "mode": "tmux"})
            where_mod.put(st, getattr(ch, "name", None), home={"socket": os.path.join(tmuxio.socket_dir(), config.TMUX_SOCKET),
                                             "session": tmuxio.session_name(ch.name, ch.id), "window": ""})
            await self.done(ch, st, alt_text.t("dcsetup.term_bot_tmux", tmux_socket=config.TMUX_SOCKET, session=st["home"]["session"], cwd=routes.short_cwd(st["cwd"])))
        elif what in ("new", "tnew"):
            cwd = self.folder.get(ch.id) or ("~" if host else st["cwd"])
            await interaction.response.send_modal(NewModal(self, ch, cwd, terminal=what == "tnew", host=host))
        elif what in ("add", "tadd"):
            if host:
                await interaction.response.defer(ephemeral=True, thinking=True)
                info = await self.info(host)
                found = await tmuxio.user_sessions(info.get("socket"), host) if info else []
                if not found:
                    return await interaction.followup.send(alt_text.t("dcsetup.remote_no_sessions", host=host),
                                                           ephemeral=True) or True
                v = self.session_menu(ch, "tpick" if what == "tadd" else "pick", found, host)
                await interaction.followup.send(alt_text.t("dcsetup.remote_which_session", host=host), view=v, ephemeral=True)
                v.stop()
                return True
            found = await tmuxio.user_sessions()
            if not found:
                await interaction.response.send_message(alt_text.t("dcsetup.no_sessions"), ephemeral=True)
                return True
            v = self.session_menu(ch, "tpick" if what == "tadd" else "pick", found)
            await interaction.response.send_message(alt_text.t("dcsetup.which_session"), view=v, ephemeral=True)
            v.stop()
        elif what in ("pick", "tpick"):
            name = ((interaction.data or {}).get("values") or [""])[0]
            if host:
                info = await self.info(host)
                cwd = dict(await tmuxio.user_sessions(info.get("socket"), host) if info else []).get(name) or "~"
            else:
                cwd = dict(await tmuxio.user_sessions()).get(name) or st["cwd"]
            cwd = self.folder.get(ch.id) or cwd
            await interaction.response.send_modal(AddModal(self, ch, name, cwd, terminal=what == "tpick", host=host))
        elif what == "default":
            await interaction.response.defer()
            if self.folder.get(ch.id):
                st["cwd"] = self.folder.pop(ch.id)
            await self.done(ch, st, alt_text.t("dcsetup.bot_tmux_done", tmux_socket=config.TMUX_SOCKET, cwd=routes.short_cwd(st["cwd"])))
        return True

    def session_menu(self, ch, what, found, host=None):
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Select(custom_id="%s:%d:%s" % (PREFIX, ch.id, what), placeholder=alt_text.t("dcsetup.pick_session"),
                                     options=[discord.SelectOption(label=name[:100], value=name[:100],
                                                                   description=shown(cwd, host)[:100])
                                              for name, cwd in found[:25]]))
        return v

    async def picked(self, interaction, b, path):
        """The folder picker on the card is done: `path` was chosen (None: ← 返回, nothing chosen)."""
        ch = interaction.channel
        st = self.bot.chan(ch)
        purpose, host = b.get("purpose") or "claude", b.get("host")
        self.bot.files.states(ch).pop(str(interaction.message.id), None)
        if path and purpose == "files":
            await interaction.response.defer()
            return await self.files_done(ch, st, host, path)
        if path:
            self.folder[ch.id] = path
        terminal = {"files": "files", "term": True}.get(purpose, False)
        hosts = sorted(remote.hosts())
        v = where_view(ch.id, terminal, host, hosts)
        await interaction.response.edit_message(
            content=where_text(ch.name, st["cwd"], terminal, host, hosts, self.folder.get(ch.id)), view=v, attachments=[])
        v.stop()

    async def files_done(self, ch, st, host, path):
        st.update({"kind": "files", "files": {"host": host, "root": path}})
        if not host:
            st["cwd"] = path
        self.machine.pop(ch.id, None)
        await self.done(ch, st, alt_text.t("dcsetup.files_done", on=alt_text.t("dcsetup.files_on", host=host) if host else "", path=path if host else routes.short_cwd(path)))

    async def info(self, host, folder=None):
        """{"socket", "home", "folder"} of the owner on another machine (dcremote info), or {} if unreachable."""
        code, out = await remote.dcremote(host, "info", *([folder] if folder else []), timeout=20)
        try:
            return json.loads(out) if code == 0 else {}
        except ValueError:
            return {}

    async def on_remote(self, st, host, folder, session, window, new, terminal=False):
        """A channel's place in the owner's tmux on another machine (the card, altention dc post --new-claude): the
        folder looked for over there, `session` (new: one that is not there yet), written into `st`. (why not, None)
        with `st` untouched, or (None, what to say)."""
        info = await self.info(host, folder.strip() or "~")
        if not info:
            return alt_text.t("dcsetup.unreachable", why=remote.unreachable(host)), None
        if not info.get("folder"):
            return alt_text.t("dcsetup.remote_no_folder", host=host, folder=folder), None
        if new and session in dict(await tmuxio.user_sessions(info["socket"], host)):
            return alt_text.t("dcsetup.remote_session_taken", host=host, session=session), None
        st.update({"cwd": info["folder"], "mode": "tmux"})
        if terminal:
            st["kind"] = "terminal"
        where_mod.put(st, home={"socket": info["socket"], "session": session, "window": window, "host": host})
        return None, alt_text.t("dcsetup.remote_opens", term=alt_text.t("dcsetup.term_prefix") if terminal else "", host=host, session=session, which=alt_text.t("dcsetup.window_first") if new else alt_text.t("dcsetup.window_new"), name=alt_text.t("dcsetup.window_named", window=window) if window else "", cwd=info["folder"].replace(info.get("home") or "\0", "~"))

    async def choose(self, interaction, ch, session, window, cwd_text, new, terminal=False):
        st = self.bot.chan(ch)
        host = self.host_of(ch.id)
        if not session:
            return await interaction.response.send_message(alt_text.t("dcsetup.session_empty"), ephemeral=True)
        if host:
            await interaction.response.defer()
            why, where = await self.on_remote(st, host, cwd_text, session, window, new, terminal)
            if why:
                return await interaction.followup.send(why, ephemeral=True)
            self.machine.pop(ch.id, None)
            return await self.done(ch, st, where)
        cwd = expand(cwd_text, st["cwd"])
        if cwd is None:
            return await interaction.response.send_message(alt_text.t("dcsetup.no_folder", where=where_searched(None), cwd_text=cwd_text),
                                                           ephemeral=True)
        exists = session in dict(await tmuxio.user_sessions())
        if new and exists:
            return await interaction.response.send_message(
                alt_text.t("dcsetup.session_taken", session=session), ephemeral=True)
        await interaction.response.defer()
        st.update({"cwd": cwd, "mode": "tmux"})
        if terminal:
            st["kind"] = "terminal"
        where_mod.put(st, getattr(ch, "name", None), home={"socket": tmuxio.user_socket(), "session": session, "window": window})
        await self.done(ch, st, alt_text.t("dcsetup.opens", term=alt_text.t("dcsetup.term_prefix") if terminal else "", session=session, which=alt_text.t("dcsetup.window_first") if new else alt_text.t("dcsetup.window_new"), name=alt_text.t("dcsetup.window_named", window=window) if window else "", cwd=routes.short_cwd(cwd), after=alt_text.t("dcsetup.term_after") if terminal else ""))

    async def left(self, ch, rec, cwd):
        """archive.leave() for a channel set up here; what it says (False: it was not in the archive)."""
        archive = getattr(self.bot, "archive", None)
        if archive is None:
            return False
        try:
            return await archive.leave(ch, rec, cwd)
        except Exception:  # (Discord refused the move: set up all the same, said in the log)
            traceback.print_exc()
            return False

    async def done(self, ch, st, where):
        st["configured"] = True
        self.folder.pop(ch.id, None)
        self.machine.pop(ch.id, None)
        st.pop("cwd_from", None)
        rec = st.pop("archived", None)  # a channel brought out of the archive by hand no longer stands for its old pane
        self.bot.save()
        out = await self.left(ch, rec, st.get("cwd"))
        if out is not False:  # it was in the archive: moved back where it came from (owner's report 2026-10-20)
            where += alt_text.t("dcsetup.unarchived", category=out.name if out is not None else alt_text.t("dcsetup.no_category"))
        card = self.cards.pop(ch.id, None)
        if card is not None:
            try:
                await deliver.deliver(ch, content="✅ " + where, view=None, intent="card", edit=card)
            except Exception:
                pass
        await self.bot.audit(alt_text.t("dcsetup.audit", channel=getattr(ch, "name", "DM"), where=where))
        held = self.held.pop(ch.id, [])
        if st.get("plain"):
            return  # what was typed before the choice stays in the channel, unanswered, as wanted
        if st.get("kind") == "files":
            await self.bot.files.start_channel(ch)
            for message, text in held:
                await self.bot.files.typed(ch, text)
            return
        if st.get("kind") == "terminal":
            try:
                await self.bot.terminal.ensure(ch, st)
            except Exception as e:
                return await deliver.deliver(ch, alt_text.t("dcsetup.error", e=e), intent="status")
            for message, text in held:
                await self.bot.terminal.run(ch, text)
            return
        if not held:  # nothing to say yet: open it now, so it is already there in tmux
            return await self.bot.tmux.start_now(ch)
        for message, text in held:
            await self.bot.tmux.submit(message, text)
