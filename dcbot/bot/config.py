"""Configuration (bot/envfile.py): the token and the two IDs from the core's secrets (~/.config/altention/secrets/core/,
one file each, mode 600), the rest from the instance's plugins.json under "dcbot", and the old settings file for what
those do not have."""
import os

from . import envfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = envfile.path()  # the old settings file (still read in 0.x)
STATE = os.path.join(ROOT, "state")  # gitignored runtime state


def load_env(path=None):
    """The settings by their old names (envfile.load): a path given, that file alone."""
    return envfile.load(path)


_env = load_env()
TOKEN = _env.get("DISCORD_TOKEN", "")
OWNER_ID = int(_env.get("OWNER_ID", "0") or 0)
GUILD_ID = int(_env.get("GUILD_ID", "0") or 0)
CLAUDE = _env.get("CLAUDE_BIN") or os.path.expanduser("~/.local/bin/claude")
MODEL = _env.get("CLAUDE_MODEL", "opus")
MAX_PARALLEL = int(_env.get("MAX_PARALLEL", "3"))
TURN_TIMEOUT = int(_env.get("TURN_TIMEOUT", "1800"))  # seconds per Claude turn


def channel_name(key, default):
    """The name of one of the bot's own channels: the instance's settings (plugins.json "dcbot.channels.<key>", e.g.
    {"dcbot": {"channels": {"guide": "manual"}}}), else the env file's <KEY>_CHANNEL, else `default`. Unreadable
    settings: the default, nothing raised (this runs on import, in the tools too)."""
    try:
        from altention import config as alt
        said = alt.setting("dcbot.channels." + key)
    except Exception:
        said = None
    if isinstance(said, str) and said.strip().lstrip("#"):
        return said.strip().lstrip("#")
    return _env.get(key.upper() + "_CHANNEL") or default


AUDIT_CHANNEL = channel_name("audit", "audit")
CHAT_CHANNEL = channel_name("chat", "chat")  # made once, on a new installation's first start: a conversation in the instance folder
DIVIDER = "━"  # a category named so is the owner's divider ("━━ 專案 ━━"), empty, standing for no project (manager 2026-10-20)


def __getattr__(attr):
    """ARCHIVE_CATEGORY (where a detached session's channel goes), SYSTEM_CATEGORY (the bottom category: #audit and
    #guide, C-57) and NOT_PROJECTS, read when asked: their names follow the installation's language (v0.8.0 C-117 4c;
    which category is which is known by id: bot/categories.py)."""
    from . import categories
    if attr == "ARCHIVE_CATEGORY":
        return categories.name("archive")
    if attr == "SYSTEM_CATEGORY":
        return categories.name("system")
    if attr == "NOT_PROJECTS":
        return tuple(categories.not_project_names() + categories.names("archive") + categories.names("system"))
    raise AttributeError("module %r has no attribute %r" % (__name__, attr))


def not_a_project(category):
    """Does this category (or a category's name) stand for no project folder (the bot's own, the archive, Discord's
    own, a divider)?"""
    from . import categories
    cat_name = getattr(category, "name", category)
    if not isinstance(category, str) and categories.is_bots(category):
        return True
    return cat_name in __getattr__("NOT_PROJECTS") or categories.numbered(cat_name) is not None or \
        str(cat_name).startswith(DIVIDER)


LEASE_CHANNEL = channel_name("lease", "bot-lease")  # C-163: who is the bot (only with a standby; made by doctor/#setup)
GUIDE_CHANNEL = channel_name("guide", "guide")  # the manual (GUIDE.md) lives here; the bot never answers in it
SETUP_CHANNEL = channel_name("setup", "setup")  # the setup conversation (C-48); update cards hand it what needs a person (C-57)


def update_channel():
    """The channel the engine's updates are told in (C-57): the instance's core.update_channel, else "update".
    Unreadable settings: the default, nothing raised."""
    try:
        from altention import config as alt
        said = alt.setting("core.update_channel")
    except Exception:
        said = None
    return said.strip().lstrip("#") if isinstance(said, str) and said.strip().lstrip("#") else "update"


UPDATE_CHANNEL = update_channel()
BRIDGE = _env.get("BRIDGE", "tmux")  # default mode for a channel: "tmux" (interactive session) or "print" (claude -p)
USER_TMUX = _env.get("USER_TMUX", "")  # the owner's own tmux socket; empty: the default one (plain `tmux`)
TMUX_SOCKET = _env.get("TMUX_SOCKET", envfile.BOT_SERVER)  # the bot's own tmux server: tmux -L dcbot attach -t <session>
INTERIM = _env.get("INTERIM", "1") != "0"  # tmux mode: also post what Claude says between tool calls
AGENT_THREADS = _env.get("AGENT_THREADS", "1") != "0"  # subagents and workflows get a thread each
IDLE_HOURS = float(_env.get("IDLE_HOURS", "12"))  # close an idle tmux session after this long (it resumes on demand)
