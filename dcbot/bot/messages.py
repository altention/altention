"""What the bot says to the owner, in one place (backlog A-09): from step 2.6 on a sentence is looked up here by a
code, not written where the thing happens. Step 2.6 moves the words of a message that was not sent (the typing
checks of tmux_bridge: may_type, leave_list, resend, clear_leftover, enter, and /btw's); the rest of the bot's
sentences move over as they are touched.

A code has two layers. The few common ones say what kind of thing it is, whatever the tool: "not_ready" (the tool
cannot take it at this moment), "busy_elsewhere", "needs_owner" (somebody has to do something at the terminal),
"refused" (never from here), "unknown". The connector's own ("claude_code.shell_mode") say which case of that tool it
is, and each names its common one. A code this table does not know (a new connector, a dialog a new Claude Code
grew) is said with one general sentence that bears the code and what came with it: nothing in bot/ changes for it.

Each code is also marked: "temporary" (sending again later may well go through: a dialog, the owner's text, a
machine that cannot be reached) or "permanent" (sending the same again changes nothing: a blocked command). The
protocol's "posted, not handed to the agent" carries exactly these two (draft of 2026-10-12, section 7).

The words are in the engine's table of words, area "dcbot" (altention/locale/<language>/dcbot.json, keys
"dcbot.<group>.<code>"; v0.8.0 C-117 stage 1b); the groups below are the codes it has. An installation words a
sentence its own way in its settings ("dcbot.text"). Taking a sentence reads memory only (words()); what the
installation says, and the table of its language, are read by load(), off the event loop.
"""
import os

from altention import text as alt_text

TEMPORARY, PERMANENT = "temporary", "permanent"
COMMON = ("not_ready", "busy_elsewhere", "needs_owner", "refused", "unknown")


def codes(group):
    """The codes of a group: those the table of words has (zh-TW, the words' first language)."""
    head = "dcbot.%s." % group
    return tuple(k[len(head):] for k in alt_text.keys(head))


# code: (its common code, temporary or permanent); the words are "dcbot.not_sent.<code>" in the table. Fields in
# {braces} are the data that comes with it.
NOT_SENT = {
    'claude_code.moving_away': ('not_ready', TEMPORARY),
    'claude_code.agents_list': ('needs_owner', TEMPORARY),
    'claude_code.list_has_text': ('needs_owner', TEMPORARY),
    'claude_code.list_not_left': ('needs_owner', TEMPORARY),
    'claude_code.previous_entered': ('not_ready', TEMPORARY),
    'claude_code.previous_not_resent': ('not_ready', TEMPORARY),
    'claude_code.other_conversation': ('needs_owner', TEMPORARY),
    'claude_code.shell_mode': ('needs_owner', TEMPORARY),
    'claude_code.dialog': ('needs_owner', TEMPORARY),
    'claude_code.previous_left': ('needs_owner', TEMPORARY),
    'claude_code.owners_text': ('needs_owner', TEMPORARY),
    'claude_code.scrolling': ('needs_owner', TEMPORARY),
    'claude_code.changed_while_probing': ('not_ready', TEMPORARY),
    'claude_code.no_colour': ('needs_owner', PERMANENT),
    'claude_code.not_cleared': ('needs_owner', TEMPORARY),
    'claude_code.box_differs': ('not_ready', TEMPORARY),
    'claude_code.blocked_command': ('refused', PERMANENT),
    'claude_code.btw_too_long': ('refused', PERMANENT),
    'claude_code.btw_not_alone': ('needs_owner', TEMPORARY),
    'claude_code.btw_pasted': ('refused', PERMANENT),
    'claude_code.btw_not_command': ('refused', PERMANENT),
    'not_started': ('not_ready', TEMPORARY),
    'machine_unreachable': ('not_ready', TEMPORARY),
    'machine_unreachable_unopened': ('not_ready', TEMPORARY),
}

# What became of the box after a /btw that was not one (the "cleared" of btw_pasted and btw_not_command).
CLEARED = codes('cleared')

# Typed and entered, with no word that it was taken (the protocol's "cannot confirm receipt": never sent again unasked).
UNCONFIRMED = codes('unconfirmed')

# A command of the owner's, or a button, that could not be done because the channel's pane is on another machine
# which did not answer: said instead of "nothing runs here" (the pane may well run). {said}: remote.unreachable().
FAR = codes('far')

# Said along the way: not a failure.
NOTES = codes('notes')

GENERAL_NOTE = "ℹ️ `{code}`{data}"
# C-77 G3b: the 填入 button for a plugin's secret (bot/secretbox.py; #release 10-24)
SECRET = codes('secret')
# C-99a: a usage limit and Claude Code's own wait for its reset (bot/quota.py; #release 10-26)
QUOTA = codes('quota')
# C-103 (bot/calls.py): the one line that @-mentions the owner, when something needs them. What is needed comes first
# (a phone shows a notification's first words), the owner's mention last; {gist} is cut to calls.GIST characters, the
# words before it never. Words: #release 2026-11-03.
CALLS = codes('calls')
# C-162: Claude Code that the bot cannot use as it is (bot/cc_health.py). Words: #release 11-05 (design section 10);
# down_json, back_json, wait_window, retry_trying: #release 11-07 (second batch).
# retry_*, status_* and mode_usage: #release 11-07 (the level is the machine's: "這台" in retry_free; retry_held gains
# "如果還是認不得畫面，會再退回…" once a failed retry goes back down by itself, the detection step).
CC = codes('cc')
# C-163: the lease (bot/lease.py). Words: #release 11-05 (design section 10).
LEASE = codes('lease')
# C-184 (bot/pauses.py): a channel paused until a time by another Claude (altention dc post --pause-until), resumed by
# the bot then. {until}, {at}: clock times (altention/dc/pausetime.shown()); {by}, {who}: "#channel" or "<machine> 上的 Claude".
PAUSE = codes('pause')
# C-189: a dialog on the screen taken in again (the bot restarted; bot/menus.py look_again())
MENUS = codes('menus')
# C-191: the bot's own permissions (bot/perms.py; why and "works without it": manager 11-17)
PERMS = codes('perms')
# C-201: /where's card (bot/where.py card()); 📍 is where and who a channel is (notice-design.md)
WHERE = codes('where')
# C-201: the look (bot/reconcile.py): a channel's pane not where its record says
RECONCILE = codes('reconcile')
# C-201 2b: a rename taken along by the channel, its conversation, its tmux window and session (bot/rename.py);
# marks per #discord-lab 11-18: ✅ done, ❌ tried and not done, ➖ not for this channel (no failure)
RENAME = codes('rename')
# C-205: altention dc post --delete (bot/deleting.py)
DELETE = codes('delete')
# What Claude puts at the start of a final reply that needs the owner (calls.discussed()); in the system note (C-103).
RESET = codes('reset')  # altention dc post --reset (v0.6.1, manager 11-19): bot/resets.py
FOOTER = codes('footer')  # C-177: the model and the reasoning under a reply (events.footer(); never read back)
CHANOP = codes('chanop')  # C-164 stage 0: --detach, --archive, --unarchive, --stop by another channel's Claude (bot/chanops.py)
MODEL = codes('model')  # altention dc post --model (manager 11-30): bot/models.py
MOVE = codes('move')  # C-201 2c1: /move session, /move tmux; 2c2: /move machine, /move folder (bot/moving.py)


def discuss_mark(language=None):
    """The marker in the installation's language (or `language`): dcbot.mark.discuss (v0.8.0 C-117 4d, #release
    11-03: it follows the language, and the bot knows it in every language: discuss_marks())."""
    return alt_text.lookup("dcbot.mark.discuss", language or loaded.get("lang")) or ""


def discuss_marks():
    """The marker in every language, the installation's first (a conversation told before a switch still uses the
    old one for a while)."""
    out = []
    for lang in [loaded.get("lang")] + list(alt_text.LANGUAGES):
        mark = discuss_mark(lang)
        if mark and mark not in out:
            out.append(mark)
    return out
GROUPS = {"not_sent": tuple(NOT_SENT), "unconfirmed": UNCONFIRMED, "notes": NOTES, "far": FAR, "secret": SECRET, "quota": QUOTA,
          "calls": CALLS, "cc": CC, "lease": LEASE, "pause": PAUSE, "menus": MENUS,
          "perms": PERMS, "where": WHERE, "reconcile": RECONCILE, "rename": RENAME, "reset": RESET, "move": MOVE,
          "delete": DELETE, "footer": FOOTER, "chanop": CHANOP, "model": MODEL}


def about(data):
    """What came with a code this table has no words for, short enough for one line."""
    said = items("%s=%s" % (k, str(v)[:80].replace("`", "'")) for k, v in sorted(data.items()))
    return (alt_text.lookup("dcbot.general.data_lead", loaded["lang"]) or ": ") + said if said else ""


def items(things):
    """Things listed in the installation's language (its "text.items_sep", preloaded by load()), from memory."""
    return alt_text.items(things, loaded["lang"])


def general():
    """The general sentence for a message not sent with a code nobody has words for (dcbot.general.not_sent)."""
    return alt_text.lookup("dcbot.general.not_sent", loaded["lang"]) or GENERAL_NOTE


# The installation's say in the words: its language (setting "core.language") and its own wording of single
# sentences (setting "dcbot.text": {"<group>.<code>": "…"}, the keys as in GROUPS and "cleared.<how>"). Read by
# load(), never where a sentence is taken: that is the event loop, and the settings file is read from disk, with
# waits when it is broken (step 2.4b: a broken settings file is not waited for in the event loop).
loaded = {"lang": alt_text.DEFAULT, "chosen": None, "own": {}, "stamp": False, "talk_limit": None, "small_tables": True,
          "json_mentions": "owner"}


def talk_limit_of(said):
    """The installation's "dcbot.talk_limit" as a limit: a whole number of 0 or more (0 = none), else None."""
    return said if isinstance(said, int) and not isinstance(said, bool) and said >= 0 else None


def small_tables_of(said):
    """The installation's "dcbot.small_tables" (C-71a: small tables in a reply made readable): true unless it says
    false; anything but true or false is the default, and one line in the log."""
    if said is None or isinstance(said, bool):
        return said is not False
    print("messages: dcbot.small_tables is %r, not true or false; the default (true) is used" % (said,), flush=True)
    return True


def load():
    """Read what the installation says of the words into memory. Off the event loop (the bridge runs it in a
    thread at start and once a minute); the settings file is read again only when it has changed. Settings that
    cannot be read: the default words, one line in the log, nothing raised. True when it read."""
    stamp, lang, own, talk, tables, pings, chosen = None, alt_text.DEFAULT, {}, None, True, "owner", None
    try:
        inst = alt_text.config.instance_dir()
        path = os.path.join(inst, "plugins.json") if inst else None
        if path:
            try:
                st = os.stat(path)
                stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                stamp = None
        if stamp == loaded["stamp"]:
            return False
        said = alt_text.config.setting("core.language", alt_text.DEFAULT)
        lang = said if isinstance(said, str) and said else alt_text.DEFAULT
        chosen = alt_text.chosen()  # (C-224: none chosen, the bot asks once, bot/language_ask.py)
        said = alt_text.config.setting("dcbot.text")
        own = dict((k, v) for k, v in said.items() if isinstance(k, str) and isinstance(v, str) and v) if isinstance(said, dict) else {}
        talk = talk_limit_of(alt_text.config.setting("dcbot.talk_limit"))  # read here too: off the event loop, once per change
        tables = small_tables_of(alt_text.config.setting("dcbot.small_tables"))
        pings = "any" if alt_text.config.setting("dcbot.json_mentions") == "any" else "owner"  # (whom a tool's message
        # may ping, bot/rules.py: C-172a P1c)
    except Exception as e:
        lang, own, talk, tables, pings = alt_text.DEFAULT, {}, None, True, "owner"
        print("messages: the installation's settings cannot be read (%s: %s); the default words are used" % (type(e).__name__, e),
              flush=True)
    alt_text.preload(lang, ("dcbot", "text"))  # (the table read here, not in the event loop)
    if not chosen:  # the question of bot/language_ask.py, in every language
        for one in alt_text.LANGUAGES:
            alt_text.preload(one, ("language", "plugins"))
    loaded.update(lang=lang, chosen=chosen, own=own, stamp=stamp, talk_limit=talk, small_tables=tables, json_mentions=pings)
    return True


def words(group, code, data, general=None):
    """The words for a code, from memory alone: the installation's own, else the engine's table of text in the
    installation's language, else in the default one; with the data put in (a field left out, or a wording that
    cannot take them, is said as it stands: saying it must not fail). `general`: what to say of a code nobody
    has words for."""
    key = "%s.%s" % (group, code)
    said = loaded["own"].get(key) or alt_text.lookup("dcbot." + key, loaded["lang"])
    if said is None:
        return general.format(code=code, data=about(data)) if general else key
    try:
        return said.format(**data) if data else said
    except (KeyError, IndexError, ValueError):
        return said


def not_sent(code, **data):
    """The sentence for a message that was not sent, by its code; the general one for a code not known here."""
    if "cleared" in data:  # (a /btw that was not one: what became of the box)
        data = dict(data, cleared=words("cleared", data["cleared"] if data["cleared"] in CLEARED else "stuck", {}))
    return words("not_sent", code, data, general())


def unconfirmed(code, **data):
    return words("unconfirmed", code, data, GENERAL_NOTE)


def far(code, **data):
    """What is said of a pane on a machine that did not answer, where nothing was being sent (FAR)."""
    return words("far", code, data, GENERAL_NOTE)


def lease(code, **data):
    return words("lease", code, data, GENERAL_NOTE)


def reconcile(code, **data):
    """C-201's words for the look (RECONCILE)."""
    return words("reconcile", code, data, GENERAL_NOTE)


def rename(code, **data):
    """C-201 2b's words (RENAME)."""
    return words("rename", code, data, GENERAL_NOTE)


def where(code, **data):
    """C-201's words (WHERE)."""
    return words("where", code, data, GENERAL_NOTE)


def perms(code, **data):
    """C-191's words (PERMS)."""
    return words("perms", code, data, GENERAL_NOTE)


def cc(code, **data):
    """C-162's words (CC)."""
    return words("cc", code, data, GENERAL_NOTE)


def menus(code, **data):
    """C-189's words (MENUS)."""
    return words("menus", code, data, GENERAL_NOTE)


def pause(code, **data):
    """C-184's words (PAUSE)."""
    return words("pause", code, data, GENERAL_NOTE)


def move(code, **data):
    """C-201 2c1's words (bot/moving.py)."""
    return words("move", code, data, GENERAL_NOTE)


def footer(code, **data):
    """C-177's words (FOOTER)."""
    return words("footer", code, data, GENERAL_NOTE)


def reset(code, **data):
    """altention dc post --reset's words (RESET)."""
    return words("reset", code, data, GENERAL_NOTE)


def model(code, **data):
    """altention dc post --model's words (MODEL)."""
    return words("model", code, data, GENERAL_NOTE)


def chanop(code, **data):
    """altention dc post --detach/--archive/--unarchive/--stop's words (CHANOP)."""
    return words("chanop", code, data, GENERAL_NOTE)


def note(code, **data):
    return words("notes", code, data, GENERAL_NOTE)


def call(code, **data):
    """A line of bot/calls.py (CALLS), without the mention."""
    return words("calls", code, data, GENERAL_NOTE)


def common(code):
    """The common code a code belongs to: its own when it is one, the table's, else "unknown"."""
    return code if code in COMMON else NOT_SENT.get(code, ("unknown",))[0]


def retry(code):
    """TEMPORARY or PERMANENT; a code not known here is not known to be worth sending again."""
    return NOT_SENT[code][1] if code in NOT_SENT else PERMANENT
