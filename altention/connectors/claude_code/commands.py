"""What a Claude Code can be asked to do with a "/": its commands and skills, asked from Claude Code itself, and
the skills' descriptions, read where it keeps them. Which of them get a menu entry, and under what words, is the
caller's (the bot's catalog.py); this came from there as it was (stage 3b step 1.9).

`claude -p --output-format stream-json` prints an "init" line naming every slash command and skill before it does
anything else; the process is killed right there, so no request is made."""
import asyncio
import glob
import json
import os
import re
import time
import unicodedata

from . import sessions


REAP_SECS = 5  # seconds ask() waits for the killed claude before it closes its pipes itself


async def ask(claude, cwd, env, timeout=60):
    """{"slash_commands": [...], "skills": [...]} for a session started in `cwd`, or None. `claude`: the program;
    `env`: the environment it is started with (the caller's: what must not reach a helper is the caller's to know)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            claude, "-p", "x", "--model", "haiku", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024)
    except OSError:
        return None
    try:
        end = time.time() + timeout
        while time.time() < end:
            line = await asyncio.wait_for(proc.stdout.readline(), max(1, end - time.time()))
            if not line:
                return None
            try:
                d = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if d.get("type") == "system" and d.get("subtype") == "init":
                return {"slash_commands": d.get("slash_commands") or [], "skills": d.get("skills") or []}
    except asyncio.TimeoutError:
        return None
    finally:
        try:
            proc.kill()  # before it asks the model anything
        except ProcessLookupError:
            pass
        try:  # never waited on for ever: Python 3.12's wait() waits for its pipes too, and a child of claude's may
            await asyncio.wait_for(proc.wait(), REAP_SECS)  # hold them (the bot's restart of 11-20; dcbot childwait.py)
        except asyncio.TimeoutError:
            transport = getattr(proc, "_transport", None)
            if transport is not None:
                transport.close()
    return None


def skill_descriptions(cwd):
    """{skill name: description} from the SKILL.md files Claude Code would load for `cwd`."""
    home = sessions.config_dir()
    paths = []
    for pattern in ("skills/*/SKILL.md", "skills/*/*/SKILL.md", "plugins/*/*/*/skills/*/SKILL.md",
                    "plugins/*/*/skills/*/SKILL.md"):
        paths += glob.glob(os.path.join(home, pattern))
    paths += glob.glob(os.path.join(cwd, ".claude", "skills", "*", "SKILL.md"))
    out = {}
    for path in paths:
        if "/.trash/" in path:
            continue
        got = front_description(path)
        if got:
            out.setdefault(*got)
    return out


_YAML_ESCAPES = {
    "\\": "\\", '"': '"', "/": "/", "a": "\a", "b": "\b", "e": "\x1b",
    "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "0": "\0",
    " ": " ", "_": "\xa0", "N": "\x85", "L": "\u2028", "P": "\u2029",
}
_YAML_ESC_RE = re.compile(r'\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)')


def _unescape_double(text):
    """Unescape a YAML double-quoted scalar's contents (inside the outer quotes)."""
    def replace(m):
        esc = m.group(1)
        if len(esc) > 1 and esc[0] in "xuU":
            code = int(esc[1:], 16)
            return chr(code) if code <= 0x10FFFF else m.group(0)
        return _YAML_ESCAPES.get(esc, m.group(0))

    out = _YAML_ESC_RE.sub(replace, text)
    return "".join(
        " " if c != "\n" and unicodedata.category(c) in ("Cc", "Cs") else c
        for c in out
    ).strip()


def front_description(path):
    """(name, description) from a SKILL.md's frontmatter (the folder's name when it says none), or None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(6000)
    except OSError:
        return None
    if not head.startswith("---"):
        return None
    front = head.split("---", 2)[1] if head.count("---") >= 2 else ""
    name = re.search(r"^name:\s*(.+)$", front, re.M)
    desc = re.search(r"^description:\s*(.+(?:\n[ \t]+.+)*)", front, re.M)
    if not desc:
        return None
    key = (name.group(1) if name else os.path.basename(os.path.dirname(path))).strip().strip("\"'")
    raw = " ".join(desc.group(1).split())
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        return key, _unescape_double(raw[1:-1])
    return key, raw.strip("\"'>| ")


def short(name):
    """A skill's name without its plugin: "anthropic-skills:deep-research" -> "deep-research"."""
    return name.rsplit(":", 1)[-1]


# Slash commands that do harm when typed into a conversation by someone who is not at its terminal: which, and what
# the harm is, as a code (the words for it are the reader's). REFUSED: never typed in; CONFIRM: only after the owner
# has said yes. From the bot's two tables as they were (stage 3b step 2.1).
LOGS_OUT, ENDS, LEAVES_PANE, RESTORE_PANEL = "logs_out_everything", "ends_conversation", "leaves_pane", "restore_panel"
REFUSED = {"/logout": LOGS_OUT}
CONFIRM = {"/exit": ENDS, "/quit": ENDS, "/background": LEAVES_PANE, "/fork": LEAVES_PANE, "/teleport": LEAVES_PANE,
           "/remote-control": LEAVES_PANE, "/rewind": RESTORE_PANEL, "/checkpoint": RESTORE_PANEL}


def command_of(text):
    """The slash command a text to be typed begins with, lower case ("/exit" of " /Exit now"), or "" when it is
    not one."""
    text = text if isinstance(text, str) else ""
    return text.split()[0].lower() if text.lstrip().startswith("/") else ""
