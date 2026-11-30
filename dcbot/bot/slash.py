"""Discord's own "/" menu: a small set of commands registered in the owner's server.

Typing "/" in Discord then offers them with descriptions and argument hints. Two kinds:
- the bot's built-ins (the same code as the "!" commands, which stay: they need no registration and are
  the lifeline when this breaks);
- a few Claude Code commands, typed into the channel's tmux session exactly like a "/…" text message.
Anything not registered here (/model, skills, …) is still sent as an ordinary message starting with "/".

A registered command arrives as an interaction, not a message, and must be answered within 3 seconds:
every handler defers first and replies through the follow-up.
"""
import hashlib
import json
import os
import traceback
from typing import Optional

import discord
from discord import app_commands

from altention.connectors.claude_code import sessions as cc_sessions

from . import catalog, config, messages, routes, sessions, tmuxio
from .util import split_message

SYNCED = os.path.join(config.STATE, "slash-synced")  # digest of what was last registered
# name -> (text handed to Bot.command, answer visible only to the owner); the description is "dcbot.slash.cmd.<name>"
PLAIN = {
    "status": ("!status", True),
    "reset": ("!reset", False),
    "stop": ("!stop", False),
    "screen": ("!screen", False),
    "setup": ("!setup", False),
    "detach": ("!detach", False),
    "archive": ("!archive", False),
}
# name -> what is typed into Claude Code; the description is "dcbot.slash.cmd.<name>"
CLAUDE = {
    "usage": "/usage",
    "context": "/context",
}


def label(code, **data):
    """The menu's words ("dcbot.slash.<code>"), in the language messages.load() last read (v0.8.0 C-117 4b)."""
    return messages.words("slash", code, data)


def has(code):
    return messages.words("slash", code, {}) != "slash." + code


def relabel(tree):
    """The menu's words put into the commands already built, when the language messages.load() read is not the one
    they are in (v0.8.0 C-117 4b): the same command objects, so sync() sees the digest change and registers them
    again; no second path. True when it changed them (then add_catalog() again for Claude Code's entries)."""
    lang = messages.loaded["lang"]
    if getattr(tree, "lang", None) == lang:
        return False
    # (Command.description and Command._params are discord.py 2.7.1's; to_dict() reads them. A discord.py that
    # changes them fails tests/test_slash_language.py's Version first: requirements.txt has no upper bound)
    for cmd in tree.get_commands(guild=tree.guild):
        if cmd.name not in tree.own:
            continue
        if has("cmd." + cmd.name):
            cmd.description = label("cmd." + cmd.name)
        for name, param in cmd._params.items():
            if has("arg.%s.%s" % (cmd.name, name)):
                param.description = label("arg.%s.%s" % (cmd.name, name))
            for choice in param.choices or []:
                if has("choice.%s.%s" % (cmd.name, choice.value)):
                    choice.name = label("choice.%s.%s" % (cmd.name, choice.value))
    tree.lang = lang
    return True


class Origin(object):
    """Stands in for a Discord message where only its channel matters."""
    def __init__(self, channel):
        self.channel = channel


def setup(bot):
    """Build the command tree on `bot` (needs command(), chan(), mode(), tmux, audit())."""
    tree = app_commands.CommandTree(bot)
    guild = discord.Object(id=config.GUILD_ID)

    async def begin(interaction, private):
        """Check the caller and defer. Returns the function that sends the answer, or None if refused."""
        if interaction.user.id != config.OWNER_ID:
            await interaction.response.send_message(label("owner_only"), ephemeral=True)
            return None
        if getattr(bot, "lease", None) is not None and not bot.leader_ok():  # C-163 (only with a standby): 3 s to answer
            await interaction.response.send_message(messages.lease("busy"), ephemeral=True)
            return None
        await interaction.response.defer(ephemeral=private)

        async def send(text, view=None, file=None):
            parts, msg = split_message(text), None
            for i, part in enumerate(parts):
                extra = {"view": view} if view is not None and i == len(parts) - 1 else {}
                if file is not None and i == len(parts) - 1:
                    extra["file"] = file
                msg = await interaction.followup.send(part, ephemeral=private, wait=True, **extra)
            return msg
        return send

    async def builtin(interaction, text, private):
        send = await begin(interaction, private)
        if send:
            await bot.command(interaction.channel, text, send)

    async def claude(interaction, text):
        if interaction.user.id == config.OWNER_ID and bot.mode(bot.chan(interaction.channel)) != "tmux":
            return await interaction.response.send_message(
                label("print_mode"), ephemeral=True)
        send = await begin(interaction, False)
        if send:
            await bot.tmux.submit(Origin(interaction.channel), text, out=send)
            await bot.audit(label("audit_command", channel=getattr(interaction.channel, "name", "DM"), command=text[:100]))

    def plain(name, desc, text, private):
        @tree.command(name=name, description=desc, guild=guild)
        async def run(interaction: discord.Interaction):
            await builtin(interaction, text, private)

    def passthrough(name, desc, text):
        @tree.command(name=name, description=desc, guild=guild)
        async def run(interaction: discord.Interaction):
            await claude(interaction, text)

    for name, (text, private) in PLAIN.items():
        plain(name, label("cmd." + name), text, private)
    for name, text in CLAUDE.items():
        passthrough(name, label("cmd." + name), text)

    @tree.command(name="compact", description=label("cmd.compact"), guild=guild)
    @app_commands.describe(instructions=label("arg.compact.instructions"))
    async def compact(interaction: discord.Interaction, instructions: Optional[str] = None):
        await claude(interaction, ("/compact " + " ".join((instructions or "").split())).strip())

    @tree.command(name="btw", description=label("cmd.btw"), guild=guild)
    @app_commands.describe(question=label("arg.btw.question"))
    async def btw(interaction: discord.Interaction, question: str):
        if interaction.user.id == config.OWNER_ID and bot.mode(bot.chan(interaction.channel)) != "tmux":
            return await interaction.response.send_message(label("btw_print_mode"), ephemeral=True)
        send = await begin(interaction, True)  # the answer goes into a thread; this reply only points at it
        if send:
            await bot.tmux.btw_open(interaction.channel, " ".join(question.split()), out=send)

    @tree.command(name="files", description=label("cmd.files"), guild=guild)
    @app_commands.describe(path=label("arg.files.path"))
    async def files(interaction: discord.Interaction, path: Optional[str] = None):
        await builtin(interaction, "!files " + (path or ""), False)

    @tree.command(name="key", description=label("cmd.key"), guild=guild)
    @app_commands.describe(keys=label("arg.key.keys"))
    async def key(interaction: discord.Interaction, keys: str):
        await builtin(interaction, "!key " + keys, True)

    @tree.command(name="mode", description=label("cmd.mode"), guild=guild)
    @app_commands.describe(mode=label("arg.mode.mode"))
    @app_commands.choices(mode=[
        app_commands.Choice(name=label("choice.mode.tmux"), value="tmux"),
        app_commands.Choice(name=label("choice.mode.print"), value="print"),
        app_commands.Choice(name=label("choice.mode.retry"), value="retry")])
    async def mode(interaction: discord.Interaction, mode: Optional[app_commands.Choice[str]] = None):
        await builtin(interaction, "!mode " + (mode.value if mode else ""), mode is None)

    @tree.command(name="recap", description=label("cmd.recap"), guild=guild)
    @app_commands.describe(turns=label("arg.recap.turns"))
    async def recap(interaction: discord.Interaction, turns: Optional[app_commands.Range[int, 1, 20]] = None):
        await builtin(interaction, "!recap %s" % (turns or ""), True)

    @tree.command(name="where", description=label("cmd.where"), guild=guild)
    async def where(interaction: discord.Interaction):
        await builtin(interaction, "!where", False)

    @tree.command(name="rename", description=label("cmd.rename"), guild=guild)
    @app_commands.describe(name=label("arg.rename.name"))
    async def rename(interaction: discord.Interaction, name: str):
        await builtin(interaction, "!rename " + name, False)

    @tree.command(name="move", description=label("cmd.move"), guild=guild)
    @app_commands.describe(kind=label("arg.move.kind"),
                           target=label("arg.move.target"))
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in ("session", "tmux", "machine", "folder")])
    async def move(interaction: discord.Interaction, kind: app_commands.Choice[str], target: str):
        await builtin(interaction, "!move %s %s" % (kind.value, target), False)

    @tree.command(name="run", description=label("cmd.run"), guild=guild)
    @app_commands.describe(command=label("arg.run.command"))
    async def run(interaction: discord.Interaction, command: str):
        st = bot.chan(interaction.channel)
        if interaction.user.id == config.OWNER_ID and st.get("kind") != "terminal":
            return await interaction.response.send_message(label("run_terminal_only"), ephemeral=True)
        send = await begin(interaction, True)
        if send:
            await send("▶️ `%s`" % command[:300])
            await bot.terminal.run(interaction.channel, command)

    @run.autocomplete("command")
    async def run_choices(interaction: discord.Interaction, current: str):
        if interaction.user.id != config.OWNER_ID:
            return []
        from . import terminal
        return [app_commands.Choice(name=c[:100], value=c[:100]) for c in terminal.history(bot.chan(interaction.channel), current)][:25]

    @tree.command(name="talklimit", description=label("cmd.talklimit"), guild=guild)
    @app_commands.describe(limit=label("arg.talklimit.limit"))
    async def talklimit(interaction: discord.Interaction, limit: Optional[str] = None):
        await builtin(interaction, "!talklimit " + (limit or ""), limit is None)

    @tree.command(name="cwd", description=label("cmd.cwd"), guild=guild)
    @app_commands.describe(path=label("arg.cwd.path"))
    async def cwd(interaction: discord.Interaction, path: str):
        await builtin(interaction, "!cwd " + path, False)

    @tree.command(name="resume", description=label("cmd.resume"), guild=guild)
    @app_commands.describe(conversation=label("arg.resume.conversation"))
    @app_commands.describe(quiet=label("arg.resume.quiet"))
    async def resume(interaction: discord.Interaction, conversation: Optional[str] = None, quiet: bool = False):
        await builtin(interaction, "!resume " + (conversation or "") + (" --quiet" if quiet and conversation else ""),
                      conversation is None)

    @tree.command(name="attach", description=label("cmd.attach"), guild=guild)
    @app_commands.describe(session=label("arg.attach.session"), project=label("arg.attach.project"))
    async def attach(interaction: discord.Interaction, session: Optional[str] = None, project: Optional[str] = None):
        text = "!attach " + (session or "") + (" " + " ".join(project.split()) if session and project else "")
        await builtin(interaction, text, session is None)

    @attach.autocomplete("session")
    async def attach_choices(interaction: discord.Interaction, current: str):
        if interaction.user.id != config.OWNER_ID:
            return []
        table = routes.load()
        panes = await tmuxio.claude_panes(everywhere=True)
        picks = [(label("attach_project", name=name, n=len(ps)), routes.PROJECT + name)
                 for name, ps in routes.by_project(panes, table).items() if len(ps) > 1]
        picks += [(routes.label(p), routes.key(p)) for p in panes if not routes.routed_to(p, table)]
        return [app_commands.Choice(name=text[:100], value=value[:100]) for text, value in picks
                if current.lower() in text.lower()][:25]

    @resume.autocomplete("conversation")
    async def resume_choices(interaction: discord.Interaction, current: str):
        if interaction.user.id != config.OWNER_ID:
            return []
        st = bot.chan(interaction.channel)
        if sessions.elsewhere(st):
            return []  # (another machine's conversations: not this machine's folder; !resume says so)
        labelled = [(sessions.label(s, st.get("session_id")), s["id"]) for s in cc_sessions.recent(st["cwd"], 25)]
        return [app_commands.Choice(name=text[:100], value=sid) for text, sid in labelled
                if current.lower() in text.lower() or sid.startswith(current.lower())][:25]

    @tree.error
    async def on_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
        traceback.print_exception(type(error), error, error.__traceback__)
        text = label("error", error=str(error)[:300])
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            pass

    @tree.command(name="cc", description=label("cmd.cc"), guild=guild)
    @app_commands.describe(command=label("arg.cc.command"), args=label("arg.cc.args"))
    async def cc(interaction: discord.Interaction, command: str, args: Optional[str] = None):
        await claude(interaction, ("/%s %s" % (command.strip().lstrip("/"), " ".join((args or "").split()))).strip())

    @cc.autocomplete("command")
    async def cc_choices(interaction: discord.Interaction, current: str):
        names = (catalog.load() or {}).get("all") or []
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names if current.lower().lstrip("/") in n.lower()][:25]

    @tree.command(name="commands", description=label("cmd.commands"), guild=guild)
    @app_commands.describe(refresh=label("arg.commands.refresh"))
    async def commands(interaction: discord.Interaction, refresh: Optional[bool] = False):
        await builtin(interaction, "!commands" + (" refresh" if refresh else ""), True)

    tree.guild, tree.claude, tree.dynamic, tree.lang = guild, claude, [], messages.loaded["lang"]
    tree.own = [c.name for c in tree.get_commands(guild=guild)]  # names Claude Code's entries may not take
    return tree


def add_catalog(tree, cat):
    """Put Claude Code's commands and skills (catalog.load()) into the menu, replacing the previous set."""
    for name in tree.dynamic:
        tree.remove_command(name, guild=tree.guild)
    tree.dynamic = []

    def entry(e):
        @tree.command(name=e["name"], description=catalog.describe(e), guild=tree.guild)
        @app_commands.describe(args=label("arg.catalog.args"))
        async def run(interaction: discord.Interaction, args: Optional[str] = None):
            await tree.claude(interaction, ("/%s %s" % (e["run"], " ".join((args or "").split()))).strip())

    for e in (cat or {}).get("entries") or []:
        if e["name"] not in tree.own and catalog.NAME.match(e["name"]):
            entry(e)
            tree.dynamic.append(e["name"])


def digest(tree):
    payload = [c.to_dict(tree) for c in tree.get_commands(guild=tree.guild)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


async def sync(tree):
    """Register the commands with Discord if they changed since last time. Returns how many, or None."""
    want = digest(tree)
    try:
        with open(SYNCED) as f:
            if f.read().strip() == want:
                return None
    except OSError:
        pass
    done = await tree.sync(guild=tree.guild)
    with open(SYNCED, "w") as f:
        f.write(want)
    return len(done)
