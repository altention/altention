"""Files the owner attaches in Discord: saved locally so Claude can open them with its own tools.

A Discord attachment URL is signed and expires, and Claude cannot look at an image through a URL anyway.
Saved under state/attachments/<channel>/ (not in git) and pruned after KEEP_DAYS. A channel whose Claude works on
another machine gets the file there too (dcremote attach, into that machine's state/attachments/<channel>/, pruned
there), and the path over there (C-107): the one here does not exist where its Claude reads.
"""
import asyncio
import base64
import os

from . import attachcore, config, remote, toclaude

DIR = os.path.join(config.STATE, "attachments")
KEEP_DAYS = attachcore.KEEP_DAYS
MAX_BYTES = 100 * 1024 * 1024
REMOTE_MAX = 25 * 1024 * 1024  # sent over SSH as base64 (a third more): bigger ones stay here (manager 2026-10-28)
REMOTE_SECS = 60  # the message waits for this before it goes to Claude; past it, it goes with the path here
safe_name = attachcore.safe_name


FOLDER_SECS = 30  # making the folder on another machine before its Claude is opened


def folder_here(channel_id):
    """This machine's attachments folder of the channel, made (attachcore.folder); None when it cannot be (written
    to the log: the conversation is opened all the same, and asks before it reads an attachment)."""
    try:
        return attachcore.folder(DIR, channel_id)
    except (ValueError, OSError) as e:
        print("attachments: the folder of %s was not made (%s): opened without it" % (channel_id, e), flush=True)
        return None


async def far_folder(host, channel_id):
    """The channel's attachments folder on `host`, made there (dcremote attachdir), as that machine's engine names it:
    its path, or None (written to the log, as folder_here())."""
    err = []
    code, out = await remote.dcremote(host, "attachdir", str(channel_id), timeout=FOLDER_SECS, err=err)
    there = out.strip().splitlines()[-1] if code == 0 and out.strip() else ""
    if there.startswith("/"):
        return there
    print("attachments: the folder of %s on %s was not made (%s): opened without it"
          % (channel_id, host, " / ".join(err) or toclaude.ATTACH_EXIT.format(code=code)), flush=True)
    return None


async def folders(host, channel_id):
    """What the channel's Claude is handed to read without asking when it is opened (in its settings, cc_launch.command(); C-151): the
    channel's own attachments folder on the machine it works on (`host`; None: this one), made first (a folder that
    is not there when Claude Code starts is dropped without a word, and one made later does not count: tried on
    2.1.316). A list: empty when it could not be made."""
    here = remote.this_machine()
    there = folder_here(channel_id) if not host or host == here else await far_folder(host, channel_id)
    return [there] if there else []


def target(channel_id, message_id, attachment_id, name):
    return attachcore.target(DIR, channel_id, message_id, attachment_id, name)


def name_of(a):
    """The name the owner's file had. Discord gives a name that is not plain ASCII (「截圖.png」) a made-up one in
    `filename` and keeps the real one in `title` (discord.py 2.5); filename's suffix is added when the title lacks it."""
    title = getattr(a, "title", None)
    if not isinstance(title, str) or not title.strip():
        return a.filename
    ext = os.path.splitext(a.filename or "")[1]
    return title if not ext or title.lower().endswith(ext.lower()) else title + ext


def read_b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


async def send(host, channel_id, message_id, attachment_id, name, path, other=None):
    """Hand a saved file to `host`'s dcremote, once (remote.run: never sent twice). (its path there, None) or
    (None, why not). Run as a subprocess the loop waits on: only this message waits, no other channel. `other`, a
    second name: tried when that machine refused `name` (exit 2, nothing written there), as an engine that takes
    fewer names would; a send whose answer is not known is never repeated."""
    data = await asyncio.get_running_loop().run_in_executor(None, read_b64, path)
    err = []
    code, out = await remote.dcremote(host, "attach", channel_id, message_id, attachment_id, name, input=data,
                                      timeout=REMOTE_SECS, err=err)
    there = out.strip().splitlines()[-1] if code == 0 and out.strip() else ""
    if code == 2 and other and other != name:
        return await send(host, channel_id, message_id, attachment_id, other, path)
    if there.startswith("/"):
        return there, None
    why = " / ".join(err) or toclaude.ATTACH_EXIT.format(code=code)
    return None, toclaude.ATTACH_ENGINE_OLD if remote.unknown_command(code, err, "attach") else why


async def save(message, host=None):
    """Save the message's attachments; `host`, the machine the channel's Claude works on (None: this one) gets
    them too. Returns the lines to add to the text Claude receives."""
    here = remote.this_machine()
    host = None if host == here else host
    lines = []
    for a in message.attachments:
        name = name_of(a)
        path = target(message.channel.id, message.id, a.id, name)
        try:
            if a.size and a.size > MAX_BYTES:
                raise ValueError("too large")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            await a.save(path)
        except Exception as e:
            lines.append(toclaude.ATTACH_NOT_SAVED.format(name=name, error=type(e).__name__, url=a.url))
            continue
        if host and os.path.getsize(path) > REMOTE_MAX:
            lines.append(toclaude.ATTACH_TOO_BIG.format(name=name, mb=REMOTE_MAX // (1024 * 1024), host=host, here=here, path=path, url=a.url))
            continue
        if host:
            there, why = await send(host, message.channel.id, message.id, a.id, safe_name(name), path,
                                   safe_name(a.filename))
            if there is None:
                lines.append(toclaude.ATTACH_NOT_SENT.format(name=name, host=host, why=why, here=here, path=path, url=a.url))
                continue
            path = there
        lines.append(toclaude.ATTACH_SAVED.format(name=name, path=path, url=a.url))
    return lines


def prune(root=None, days=KEEP_DAYS, now=None):
    """Delete saved attachments older than `days`. Returns how many were removed."""
    return attachcore.prune(root or DIR, days, now)
