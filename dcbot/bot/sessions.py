"""Earlier conversations of a working directory, as the owner sees them in Discord (for !resume, the recap and the
history posted when a session is attached). Where Claude Code keeps them and how they are read is the connector's
(altention/connectors/claude_code/sessions.py, stage 3b step 1.7); here are the words, the lists, and what each
channel remembers of the conversations it has held (st["history"]), so the list can tell this channel's own from
those of other channels or terminals in the same directory.
"""
import calendar
import time

from altention import text as alt_text
from altention.connectors.claude_code import sessions as cc_sessions

from . import masking, toclaude
from .util import split_message

KEEP = 20  # conversations remembered per channel


def remember(st, session_id):
    """Note that this channel held `session_id`, newest last."""
    if session_id:
        st["history"] = ([s for s in st.get("history", []) if s != session_id] + [session_id])[-KEEP:]


def pick(items, ref):
    """The conversation `ref` names: its number in the list (1 = newest) or the start of its id."""
    if ref.isdigit() and len(ref) < 4:
        return items[int(ref) - 1] if 1 <= int(ref) <= len(items) else None
    hits = [s for s in items if s["id"].startswith(ref.lower())] if len(ref) >= 4 else []
    return hits[0] if len(hits) == 1 else None


def midway():
    """Put in front of what the owner typed while a turn was going on."""
    return alt_text.t("sessions.midway")


def summary(text):
    """A background task's summary as shown: its first 300 characters, or that it has none."""
    return text[:300] if text else alt_text.t("sessions.no_summary")


def elsewhere(st):
    """The machine a channel's conversation is on when that is not this one (a window the bot opened in the owner's
    tmux there, a pane attached there), else None: its conversations are files of that machine."""
    return (st.get("home") or {}).get("host") or (st.get("pane") or {}).get("host") or None


# What the bot itself puts into what a Claude is handed, read back so that a recap, a history and the !resume list
# show what was said, not the bot's frame (C-213 (2); C-01; B-13 (4)): one judgment for all of them. The words
# main.py (note_next), posts.py (for_claude, tell) and util.quoted() write are bot/toclaude.py's (English since
# 3b'-frames), known in those and in the zh-TW ones of the versions before (toclaude.FRAMES).
NOTICE_CUT = 300  # as long as a task's summary


def _closed_at(text, w):
    """Just past the bracket closing the one `text` opens with (brackets inside counted; `w`: the frame's words,
    toclaude.FRAMES), None if it is not closed."""
    depth = 0
    for i, c in enumerate(text):
        if c == w["notice_open"][0]:
            depth += 1
        elif c == w["notice_end"]:
            depth -= 1
            if depth == 0:
                return i + 1
    return None


def _plain_end(rest):
    """Where words that are not a frame end in `rest`: before the first line on which a frame begins."""
    pos = rest.find("\n")
    while pos >= 0:
        if _frame_at(rest[pos + 1:]):
            return pos
        pos = rest.find("\n", pos + 1)
    return len(rest)


def _frame_at(rest):
    """The bot's frame `rest` begins with, as (part, what follows it) with part ("note", words: a note told with
    the next message), ("tell", words: a message that is the bot's as a whole) or ("relay", (sender, words)); None
    when it does not begin with one that closes as the bot writes it. In the words of now or of the versions before
    (toclaude.FRAMES: a message handed before the update reads back the same)."""
    for w in toclaude.FRAMES.values():
        got = _frame_in(rest, w)
        if got:
            return got
    return None


def _frame_in(rest, w):
    """_frame_at() in one set of words."""
    NOTICE_OPEN, NOTICE_END = w["notice_open"], w["notice_end"]  # noqa: N806
    if rest.startswith(NOTICE_OPEN):
        after = rest[len(NOTICE_OPEN):]
        if after.startswith(NOTICE_END):  # the bot's as a whole (posts.tell): up to a line where a frame begins
            after = after[len(NOTICE_END):]  # (queued messages handed over as one: #code-review on f7ea44f9)
            cut = _plain_end(after)
            return ("tell", after[:cut].strip()), after[cut:]
        end = _closed_at(rest, w)
        if end is None:
            return None
        body = after[:end - len(NOTICE_OPEN) - len(NOTICE_END)].lstrip("：:").strip()  # i18n: keep (the colon after the notice word, read back)
        return ("note", body), rest[end:]
    first = rest.split("\n", 1)[0]
    RELAY_OPEN, RELAY_FROM = w["relay_open"], w["relay_from"]  # noqa: N806
    if not (rest.startswith(RELAY_OPEN) and RELAY_FROM in first):
        return None
    start = toclaude.quote_start(w["quote_start"]).search(rest)
    closing = w["quote_end"] % start.group(1) if start else None
    end = rest.find(closing, start.end()) if start else -1
    if end < 0:
        return None
    sender = first[len(RELAY_OPEN):first.index(RELAY_FROM)].strip()
    rows = rest[start.end():end].strip("\n").split("\n")
    words = "\n".join(row[2:] if row.startswith("> ") else row[1:] if row.startswith(">") else row for row in rows).strip()
    after = rest[end + len(closing):].lstrip("\n")
    line = after.split("\n", 1)[0]
    if line.startswith(w["files"]):  # its attachments (for_claude): said with it
        words, after = "%s\n%s" % (words, line), after[len(line):]
    return ("relay", (sender, words)), after


def unframed(text):
    """`text` as the parts it is made of, [(who, words)], who "owner" (what the owner typed), "note" or "tell" (the
    bot's, as _frame_at() says) or "relay" (a post from another channel: (sender, its words, unquoted, with its attachments' line)).
    A note told to Claude with the next message (note_next: "(Bot notice: …)", one or more) and a message that is
    a notice as a whole ("(Bot notice) …") are notices (and so in the old words); one message can hold several posts and the owner's words
    (Claude Code hands queued messages over as one, #code-review on 2dd2cb51): each part is read on its own, nothing
    dropped. Anything that does not close as the bot writes it is the owner's, as it is."""
    rest, out = (text or "").strip(), []
    while rest:
        framed = _frame_at(rest)
        if framed:
            out.append(framed[0])
            rest = framed[1].strip()
            continue
        cut = _plain_end(rest)  # the owner's words: up to a line where a frame begins
        out.append(("owner", rest[:cut].strip()))
        rest = rest[cut:].strip()
    return out


def parts(kind, text):
    """How a turn's beginning reads in Discord, from what the connector says it was (sessions.turn_start), as
    [(words, who)]: who "owner" for what the owner typed, else "task", "notice" (a message that is only the bot's
    notes) or "relay" (a post from another channel). Only the notes told in front of the first other words
    (note_next) are not shown; any other notice of the bot's is, as a notice (#code-review on f7ea44f9)."""
    if kind == "task":
        return [(alt_text.t("sessions.task", summary=summary(text)), "task")]
    got = unframed(text)
    if not got:
        return [(midway() if kind == "midway" else "", "owner")]
    if all(who in ("note", "tell") for who, _ in got):
        return [_notice(" ".join(w for _, w in got))]
    out, first, ahead = [], True, True
    for who, words in got:
        if who == "note" and ahead:
            continue
        ahead = False
        if who in ("note", "tell"):
            out.append(_notice(words))
        elif who == "relay":
            out.append((alt_text.t("sessions.relay", sender=words[0], text=words[1]), "relay"))
        elif who == "owner":
            out.append(((midway() if kind == "midway" and first else "") + words, "owner"))
            first = False
    return out


def _notice(words):
    notice = " ".join(words.split())
    return alt_text.t("sessions.notice", text=notice if len(notice) <= NOTICE_CUT else notice[:NOTICE_CUT] + "…"), "notice"


def opened(kind, text):
    """parts() as one: (the words, who) — "owner" when any of it is the owner's, else the first part's."""
    got = parts(kind, text)
    who = "owner" if any(w == "owner" for _, w in got) else got[0][1]
    return "\n".join(words for words, _ in got), who


def worded(kind, text):
    """The words of opened(); `kind` None for a plain prompt (neither midway nor a task)."""
    return opened(kind, text)[0]


def recap(path, turns=3, tail_bytes=4 * 1024 * 1024, stamps=False):
    """The last `turns` exchanges of a transcript as [(what the user typed, Claude's last message of that
    turn)], oldest first; with `stamps`, each also carries the time it was typed. Read by the connector
    (sessions.turns: only the end of the file, unless `turns` and `tail_bytes` are None); the words are put here."""
    rows = cc_sessions.turns(path, turns, tail_bytes)
    return [(worded(kind, text), reply, stamp) if stamps else (worded(kind, text), reply) for kind, text, reply, stamp in rows]


def messages_of(rows, limit=1900):
    """A conversation as the Discord messages to post when a session is attached: for every turn (as the
    connector's sessions.turns gives them, here or on another machine) what the owner typed (quoted, with the
    time) and Claude's last message of that turn, nothing cut."""
    out = []
    for kind, said, answer, stamp in rows:
        text, reply = masking.masked(said or ""), masking.masked(answer) if answer else answer  # (B-12: before it is cut into messages)
        try:
            when = time.strftime("%m-%d %H:%M", time.localtime(
                calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))))
        except ValueError:
            when = ""
        for prompt, who in parts(kind, text):
            if who == "task":  # not something the owner typed
                out += split_message("⚙️ **%s** %s" % (when, summary(text)), limit)
            elif who != "owner":  # the bot's notice, another channel's post: not quoted as the owner's (C-213)
                out += split_message("**%s** %s" % (when, prompt), limit)
            else:
                quoted = "\n".join("> " + row for row in prompt.split("\n"))
                out += split_message("🧑 **%s**\n%s" % (when, quoted), limit)
        out += split_message(reply or alt_text.t("sessions.no_reply"), limit)
    return out


def history_messages(path, limit=1900):
    """The whole conversation of a transcript on this machine as those messages."""
    return messages_of(cc_sessions.turns(path, None, None), limit)


def backfilled(got):
    """The messages to post of what `dcremote backfill` on another machine answered: the conversation's turns, read
    over there by the connector, worded here."""
    turns = got.get("turns")
    return messages_of(turns) if isinstance(turns, list) else []


def recap_text(pairs, prompt_chars=400, reply_chars=1200):
    """The recap as Discord text: each prompt quoted, each reply underneath, long ones cut in the middle of nothing."""
    if not pairs:
        return alt_text.t("sessions.no_recap")
    cut = lambda t, n: t if len(t) <= n else t[:n].rstrip() + alt_text.t("sessions.cut")  # noqa: E731
    parts = []
    for asked, answer in pairs:
        prompt, reply = masking.masked(asked or ""), masking.masked(answer) if answer else answer
        quoted = "\n".join("> " + row for row in cut(prompt, prompt_chars).split("\n"))
        parts.append("%s\n%s" % (quoted, cut(reply, reply_chars) if reply else alt_text.t("sessions.no_reply_yet")))
    return "\n\n".join(parts)


def _short(text, n):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n] + "…"


def label(s, current=None):
    """One line for a conversation in Discord's /resume picker."""
    return "%s · %s%s" % (time.strftime("%m-%d %H:%M", time.localtime(s["mtime"])),
                          _short((s["title"] + alt_text.t("sessions.title_sep") if s["title"] else "")
                                 + worded(None, s["last"]), 70),
                          alt_text.t("sessions.current") if s["id"] == current else "")


def listing(items, current=None, mine=(), taken=()):
    """The !resume list. `mine`: ids this channel has held; `taken`: ids other channels are on right now."""
    if not items:
        return alt_text.t("sessions.none")
    rows = []
    for i, s in enumerate(items, 1):
        tag = alt_text.t("sessions.tag_current") if s["id"] == current else \
            alt_text.t("sessions.tag_taken") if s["id"] in taken else alt_text.t("sessions.tag_mine") if s["id"] in mine else ""
        about = s["title"] or _short(worded(None, s["first"]), 40)
        if s["prompts"] > 1 or s["title"]:
            about += alt_text.t("sessions.last_words") + _short(worded(None, s["last"]), 50)
        rows.append(alt_text.t("sessions.row", i=i, v1=time.strftime("%m-%d %H:%M", time.localtime(s["mtime"])),
                               prompts=s["prompts"], v2=s["id"][:8], tag=tag, about=about))
    return alt_text.t("sessions.listing", v1="\n".join(rows))
