"""What Claude Code can be asked to do with a "/": its commands and skills, for Discord's "/" menu.

Discord only lets the owner pick commands the bot has registered, so `/deep-research` typed on a phone goes
nowhere unless it is in the menu. The list is asked from Claude Code itself: `claude -p --output-format
stream-json` prints an "init" line naming every slash command and skill before it does anything else (the
process is killed right there, so no request is made). Descriptions come from the skills' SKILL.md files.
The result is cached in state/catalog.json and refreshed once a day.
"""
import glob
import json
import os
import re
import time

from altention import background
from altention.connectors.claude_code import commands as cc_commands

from . import cc_health, config, messages

CACHE = os.path.join(config.STATE, "catalog.json")
MAX_AGE = 24 * 3600
NAME = re.compile(r"^[a-z0-9_-]{1,32}$")  # what Discord accepts as a command name
MAX_DYNAMIC = 70                          # Discord allows 100 commands per server; the bot's own come first

# Built-in commands worth a menu entry of their own (the rest are reachable through /cc); described by
# "dcbot.slash.builtin.<name>" in the table of words (v0.8.0 C-117 4b).
BUILTIN = ("model", "effort", "fast", "init", "security-review", "rename", "goal", "insights", "mcp", "agents")
# Skills that ship inside Claude Code have no SKILL.md on disk to read a description from: "dcbot.slash.known.<name>".
KNOWN = ("deep-research", "code-review", "simplify", "loop", "schedule", "run", "doctor", "fewer-permission-prompts", "morning", "skill-creator")
# Skills that are reference material Claude reads on its own, not something the owner would start.
HIDDEN = {"built-in-browser", "chrome-browser", "computer-use", "docs", "docx", "pdf", "pptx", "xlsx", "google-workspace",
          "dataviz", "claude-api", "workflow-authoring", "plugin-authoring", "design-sync", "import-memory",
          "run-skill-generator", "cowork-plugin-customizer", "create-cowork-plugin", "git-workflow", "update-config"}
# The skills the engine ships (skills/, .claude/skills/): described in the bot's language by "dcbot.slash.engine.<name>"
# when the skill Claude Code found is the engine's own (its description's first sentence the same), C-228.
ENGINE = os.path.dirname(config.ROOT)


def engine_sentences():
    """{name: the first sentence of its SKILL.md description} for each skill the engine ships."""
    out = {}
    for pattern in ("skills/*/SKILL.md", ".claude/skills/*/SKILL.md"):
        for path in sorted(glob.glob(os.path.join(ENGINE, pattern))):
            got = cc_commands.front_description(path)
            if got:
                out.setdefault(got[0], first_sentence(got[1]))
    return out


def clean_env():
    """The environment for a helper `claude`: it must not look like a session that reports to a channel, and it is
    a background Claude (altention/background.py: the hooks every Claude runs leave it alone)."""
    return background.env(dict((k, v) for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "DCBOT_ROOT", "DCBOT_CHANNEL")))


async def ask_claude(cwd, timeout=60):
    """{"slash_commands": [...], "skills": [...]} for a session started in `cwd`, or None."""
    return await cc_commands.ask(cc_health.binary(), cwd, clean_env(), timeout)  # the file the bot runs (C-162)


def build(found, descriptions, reserved=()):
    """The menu entries for what Claude Code reported: [{"name", "run", "description"}], skills first.

    `name` is the Discord command, `run` what is typed into Claude Code (without the slash). Names the bot
    uses itself (`reserved`) and names Discord would refuse are left out; they remain reachable through /cc."""
    all_names = found.get("slash_commands") or []
    entries, seen = [], set(reserved)

    def add(run, kind, own, description, **more):
        name = cc_commands.short(run)
        if name in seen or not NAME.match(name):
            return
        seen.add(name)
        entries.append(dict({"name": name, "run": cc_commands.short(run) if cc_commands.short(run) in all_names else run,
                             "description": description, "kind": kind, "text": own}, **more))

    ours = engine_sentences()
    for run in found.get("skills") or []:
        if cc_commands.short(run) not in HIDDEN:
            short = cc_commands.short(run)
            own = "" if short in KNOWN else first_sentence(descriptions.get(short) or descriptions.get(run) or "")
            engine = {"engine": True} if own and own == ours.get(short) else {}  # (another skill of that name: its own words)
            add(run, "skill", own, describe(dict({"name": short, "kind": "skill", "text": own}, **engine)), **engine)
    for run in BUILTIN:
        if run in all_names:
            add(run, "builtin", "", describe({"name": run, "kind": "builtin"}))
    return entries[:MAX_DYNAMIC]


def describe(e):
    """An entry's description in the bot's language (v0.8.0 C-117 4b): ours for a built-in command, a skill
    shipped in Claude Code and one the engine ships (C-228), the skill's own first sentence else (its SKILL.md, in
    whatever language it is written).
    An entry cached by an older bot (no "kind") keeps the description it was written with."""
    name = e.get("name") or ""
    if e.get("kind") == "builtin" and name in BUILTIN:
        said = messages.words("slash", "builtin." + name, {})
    elif e.get("kind") == "skill":
        own = messages.words("slash", "known." + name, {}) if name in KNOWN else \
            messages.words("slash", "engine." + name, {}) if e.get("engine") else e.get("text") or \
            messages.words("slash", "skill_builtin", {})
        said = messages.words("slash", "skill", {"text": own})
    else:
        said = e.get("description") or name
    return cut(said, 100)


def first_sentence(text):
    text = " ".join(text.split())
    for found in re.finditer(r"[。！？]|[.!?](?=\s|$)", text):  # i18n: keep (sentence ends of any language, found in a skill's own text)
        if found.start() > 12:  # not a full stop inside "e.g." or after a two-word opener
            return text[:found.start() + 1]
    return text


def cut(text, n):
    return text if len(text) <= n else text[:n - 1] + "…"


def load():
    """The cached catalog: {"ts", "all": [every slash command], "entries": [...]}, or None."""
    try:
        with open(CACHE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("entries"), list) else None
    except (OSError, ValueError):
        return None


def stale(cat):
    return cat is None or time.time() - cat.get("ts", 0) > MAX_AGE


async def refresh(cwd, reserved=()):
    """Ask Claude Code again and rewrite the cache. Returns the new catalog, or None if Claude did not answer."""
    found = await ask_claude(cwd)
    if not found:
        return None
    cat = {"ts": time.time(), "cwd": cwd, "all": sorted(found["slash_commands"]),
           "entries": build(found, cc_commands.skill_descriptions(cwd), reserved)}
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cat, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE)
    return cat
