"""Typing into a pane by its tmux:// identifier (C-92 b-1, `altention tmux send`): run on the machine the pane is on,
in one process from the first look to the keys (dcremote tmux-send), so little can change in between.

The order (manager 2026-10-24):
1. The identifier must carry the pane's #% id; what is to be typed is looked at (no new line or control character in
   text: a new line is an Enter; only key names tmux knows; nothing starting with sudo, su or doas, typed or spelled
   out in keys; anywhere a command can start — best effort: sent in two goes, or inside `bash -c "…"`, it is not
   caught; the real bounds are when this is used at all and #audit).
2. A look that changes nothing: the pane at that place is the one #% names; on a Claude Code pane only its ordinary
   input box takes keys (a dialog, its ! shell mode and its agents list are refused), and only while nobody's text
   is in it: what is there and not grey (a placeholder or a suggestion is) may be the owner's half-typed line, and
   on a screen without colours grey cannot be told, so that is a refusal too (the bot's own typist does the same,
   claude_code.owners_text; #code-review on 0303aec); every process in the pane's foreground is this user's, and not
   knowing is a refusal.
3. A line in #audit, and its answer awaited (`audit` is handed it): no answer, nothing is typed (and when the line
   may still come, a second one says it was not sent).
4. The same look again, right before the keys: anything changed (another pane, another process, the screen, the
   foreground), nothing is typed and #audit is told.
5. The keys.

Clearing the box (manager 11-21, `--keys C-u --why "…"`): C-u alone, with a reason, into a Claude Code pane in its
ordinary input box (still: no dialog, no ! mode, no agents list) even when someone's text is in it; what it clears is
written to #audit first, in full (masked), so the owner's half-typed line can be found again; changed between the two
looks, nothing is pressed (the line in #audit would not be what was cleared).

Exit codes (the "code" of a refusal): 2 a wrong identifier or arguments, 3 no such pane or another one there now, 4
refused, 5 #audit did not take the line. Standard library and altention.text (its words) only; the screen and
Claude checks are handed in."""
import re
import time

from altention import text as alt_text

from . import tmuxref

KEY = re.compile(r"^(?:[CMS]-)*(?:[!-~]|Enter|Escape|Tab|BTab|BSpace|Space|Up|Down|Left|Right|Home|End|PageUp|"
                 r"PageDown|PPage|NPage|IC|DC|F(?:[1-9]|1[0-2]))$")
# sudo, su, doas or pkexec where a command starts (the text's start, after ; & | ( { or a backquote: && || $( too),
# perhaps after env (with its NAME=value words), command, exec, nohup or time; inside quotes it is refused all the same
ROOT_WORDS = re.compile(r"(?:^|[;&|({`])\s*(?:(?:env(?:\s+[A-Za-z_][A-Za-z0-9_]*=\S*)*|command|exec|nohup|time)\s+)*"
                        r"(?:sudo|su|doas|pkexec)(?=$|[\s;&|)}`])", re.M)
NEW_LINE_KEYS = ("Enter", "C-m", "C-j")
# Keys that change what was typed already (manager on #code-review's finding on afce55b): with them, what the box
# ends up holding is not what spelled() reads ("x BSpace ! l s" is "!ls" there), so no guess is made of it
EDIT_KEYS = ("BSpace", "C-h", "C-u", "C-w", "Left", "Right", "Home", "End", "C-a", "C-e")
AUDIT_MOST = 300  # characters of what is typed that #audit shows (masked first)
CLEARED_MOST = 1500  # characters of a cleared box #audit shows (one Discord message with the rest of the line)
CLEAR_KEYS = ["C-u"]


def box_check(screen):
    """`box_text` for look() from the connector's screen readers (input_text, input_dim, colourless): (raw screen,
    screen with colours or None) -> None when nobody's text is in the input box, else why not to type."""
    def check(view, colour_view):
        text = screen.input_text(view)
        if not text:
            return None
        quoted = text[:60]
        if colour_view is not None and screen.input_dim(colour_view):
            return None  # grey: a placeholder or a suggestion, typed over
        if colour_view is None or screen.colourless(colour_view):
            return alt_text.t("tmuxsend.no_colours", quoted=quoted) \
                + alt_text.t("tmux.keys.how_to_clear")
        return alt_text.t("tmuxsend.box_has_text", quoted=quoted) + alt_text.t("tmux.keys.how_to_clear")
    return check


class Refused(Exception):
    def __init__(self, why, code=4):
        Exception.__init__(self, why)
        self.code = code


def spelled(keys):
    """The text a run of keys types: single characters, Space, and a new line for each Enter; every other key is
    passed over (manager on #code-review-2's finding: stopping at the first one let Enter s u d o … through)."""
    out = []
    for k in keys:
        if len(k) == 1:
            out.append(k)
        elif k == "Space":
            out.append(" ")
        elif k in NEW_LINE_KEYS:
            out.append("\n")
    return "".join(out)


def what_is_typed(text, keys):
    """Refused (code 2) for arguments that are wrong, (code 4) for what is not typed: see the module."""
    if (text is None) == (not keys):
        raise Refused(alt_text.t("tmuxsend.text_or_keys"), 2)
    if text is not None:
        if not text:
            raise Refused(alt_text.t("tmuxsend.text_empty"), 2)
        if any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise Refused(alt_text.t("tmuxsend.text_control"))
        if ROOT_WORDS.search(text):
            raise Refused(alt_text.t("tmuxsend.text_root"))
    for k in keys:
        if not KEY.match(k):
            raise Refused(alt_text.t("tmuxsend.unknown_key", name=k), 2)
    if keys and ROOT_WORDS.search(spelled(keys)):
        raise Refused(alt_text.t("tmuxsend.keys_root"))


def look(ref, is_claude, pane_state, folder=None, box_text=None, box_read=None):
    """{"pane", "socket", "pid", "command", "claude", "state", "box"} of the pane `ref` names, or Refused (code 3: not
    there or another one; 4: not to be typed into). `box_read(raw screen)`: clearing — the box's text is read
    (into "box") and not checked; only a Claude Code pane is cleared."""
    if not ref.get("pane_id"):
        raise Refused(alt_text.t("tmuxsend.need_pane_id"), 2)
    path, now = tmuxref.at(ref, folder)
    if now is None:
        raise Refused(alt_text.t("tmuxsend.no_pane", session=ref["session"], window=ref["window"], pane=ref["pane"]), 3)
    if now != ref["pane_id"]:
        raise Refused(alt_text.t("tmuxsend.other_pane", now=now, pane_id=ref["pane_id"]), 3)
    code, out, _ = tmuxref.tmux(path, "display-message", "-p", "-t", now, "#{pane_id}\t#{pane_pid}\t#{pane_current_command}")
    f = out.rstrip("\n").split("\t")
    if code != 0 or len(f) != 3 or f[0] != now:
        raise Refused(alt_text.t("tmuxsend.pane_unreadable", now=now), 3)
    pid, command = f[1], f[2]
    claude = bool(is_claude(command, pid))
    state = box = None
    if box_read is not None and not claude:
        raise Refused(alt_text.t("tmux.keys.clear_claude_only"))
    if claude:
        code, view, _ = tmuxref.tmux(path, "capture-pane", "-p", "-t", now)
        state = pane_state(view) if code == 0 else None
        if state != "box":
            why = {"dialog": alt_text.t("tmuxsend.state_dialog"),
                   "shell": alt_text.t("tmuxsend.state_shell"),
                   "agents": alt_text.t("tmuxsend.state_agents")}.get(state, alt_text.t("tmuxsend.state_unknown"))
            raise Refused(why)
        if box_read is not None:
            box = box_read(view)
            if box is None:  # no input box (a panel has the keys), though the state says box: not known, not cleared
                raise Refused(alt_text.t("tmux.keys.clear_no_box"))  # (#code-review on a2a2bcd2)
        else:
            code, colour_view, _ = tmuxref.tmux(path, "capture-pane", "-p", "-e", "-t", now)
            why = box_text(view, colour_view if code == 0 else None) if box_text else alt_text.t("tmuxsend.box_unreadable")
            if why:
                raise Refused(why)
    others = tmuxref.foreground(pid)
    if others is None:
        raise Refused(alt_text.t("tmuxsend.foreground_unknown"))
    if others:
        raise Refused(alt_text.t("tmuxsend.foreground_others", users=alt_text.t("tmuxsend.list_sep").join(others)))
    return {"pane": now, "socket": path, "pid": pid, "command": command, "claude": claude, "state": state, "box": box}


def audit_line(ident, text, keys, enter, caller, reason):
    caller, reason = (tmuxref.masked(x).rstrip("\n") if x else x for x in (caller, reason))
    shown = tmuxref.masked(text if text is not None else " ".join(keys)).rstrip("\n")
    if len(shown) > AUDIT_MOST:
        shown = shown[:AUDIT_MOST] + alt_text.t("tmuxsend.more", n=len(shown))
    what = (alt_text.t("tmuxsend.typed", shown=shown)) if text is not None else (alt_text.t("tmuxsend.keys", shown=shown))
    return alt_text.t("tmuxsend.audit_line", what=what, enter=alt_text.t("tmuxsend.then_enter") if enter else "", ident=ident, caller=caller or alt_text.t("tmuxsend.who_unknown"), reason=alt_text.t("tmuxsend.reason", reason=reason) if reason else "")


def clear_line(ident, box, caller, reason):
    """#audit's line for clearing a box: what was in it, in full (masked), so it can be typed again."""
    caller, reason = (tmuxref.masked(x).rstrip("\n") for x in (caller, reason))
    shown = tmuxref.masked(box).rstrip("\n") if box else ""
    if len(shown) > CLEARED_MOST:
        shown = shown[:CLEARED_MOST] + alt_text.t("tmux.keys.clear_more", n=len(shown))
    what = alt_text.t("tmux.keys.clear_text", text=shown.replace("```", "`\u200b``")) if shown else \
        alt_text.t("tmux.keys.clear_empty")
    return alt_text.t("tmux.keys.clear_line", ident=ident, caller=caller or alt_text.t("tmux.keys.clear_who"),
                      reason=reason, what=what)


def type_into(look_, text, keys, enter, pace=None):
    """The keys. `pace`: (characters, seconds) — text longer than that goes in stretches with a pause between, as the
    bot types (Claude Code takes what arrives in one go as pasted: the connector's TYPE_CHUNK and TYPE_PAUSE)."""
    path, pane = look_["socket"], look_["pane"]
    if text is not None:
        size, pause = pace or (len(text), 0)
        for i in range(0, len(text), size):
            if i:
                time.sleep(pause)
            part = text[i:i + size]
            if part.endswith(";"):  # an argument ending in ";" ends a tmux command: "\\;" types it
                if part[:-1]:
                    tmuxref.tmux(path, "send-keys", "-t", pane, "-l", "--", part[:-1])
                part = "\\;"
            tmuxref.tmux(path, "send-keys", "-t", pane, "-l", "--", part)
    if keys:
        tmuxref.tmux(path, "send-keys", "-t", pane, *[k[:-1] + "\\;" if k.endswith(";") else k for k in keys])
    if enter:
        tmuxref.tmux(path, "send-keys", "-t", pane, "Enter")


def send(ref, ident, text=None, keys=(), enter=False, caller="", reason="", audit=None, is_claude=None,
         pane_state=None, folder=None, pace=None, box_text=None, audit_later=None, clear=False, box_read=None):
    """{"sent": True, "pane"} or {"error", "code"}: the order of the module. `audit(line)` posts to #audit and says
    whether it got there: True only then, None when not known (the time was up: it may still come), False when it
    did not; `audit_later(line)` posts a line without waiting for it (default: audit); `is_claude(command, pid)`,
    `pane_state(raw screen)`, `box_text` (box_check) and `box_read` (input_text: clearing) are the connector's.
    `clear`: the box cleared (the module), `reason` its --why."""
    keys = list(keys or [])
    if clear:
        if text is not None or keys != CLEAR_KEYS or enter:
            return {"error": alt_text.t("tmux.keys.clear_keys"), "code": 2}
        if not (reason or "").strip():
            return {"error": alt_text.t("tmux.keys.clear_no_reason"), "code": 2}
        if box_read is None:
            return {"error": alt_text.t("tmux.keys.clear_no_reader"), "code": 4}
        try:
            first = look(ref, is_claude, pane_state, folder, box_read=box_read)
        except Refused as e:
            return {"error": str(e), "code": e.code}
        return cleared(ref, ident, first, caller, reason, audit, audit_later, is_claude, pane_state, folder, box_read)
    try:
        what_is_typed(text, keys)
        first = look(ref, is_claude, pane_state, folder, box_text)
    except Refused as e:
        return {"error": str(e), "code": e.code}
    # (manager on #code-review-2's) any line, keys split by Enter as for sudo: an empty box takes Enter as nothing,
    # and the "!" after it opens ! mode all the same (#code-review-2 on e5f710b)
    if first["claude"] and any(line.startswith("!") for line in (text if text is not None else spelled(keys)).split("\n")):
        return {"error": alt_text.t("tmuxsend.bang"), "code": 4}
    if first["claude"] and any(k in EDIT_KEYS for k in keys) and any(len(k) == 1 or k == "Space" for k in keys):
        return {"error": alt_text.t("tmuxsend.edit_and_type", edit_keys=alt_text.t("tmuxsend.list_sep").join(k for k in EDIT_KEYS if k in keys)), "code": 4}
    took = audit(audit_line(ident, text, keys, enter, caller, reason))
    if took is None:  # it may still be posted: then it says what was not done
        # not waited for: the caller's own time (altention tmux: SEND_TIMEOUT) is not to run out on a second wait
        (audit_later or audit)(alt_text.t("tmuxsend.audit_late"))
    if not took:
        return {"error": alt_text.t("tmuxsend.audit_failed"), "code": 5}
    try:
        again = look(ref, is_claude, pane_state, folder, box_text)
        if (again["pane"], again["pid"], again["command"], again["state"]) != \
                (first["pane"], first["pid"], first["command"], first["state"]):
            raise Refused(alt_text.t("tmuxsend.changed", before="%s %s %s" % (first["pane"], first["pid"], first["command"]), after="%s %s %s" % (again["pane"], again["pid"], again["command"])))
    except Refused as e:
        audit(alt_text.t("tmuxsend.not_sent_audit", e=e))
        return {"error": alt_text.t("tmuxsend.not_sent", e=e), "code": 4}  # any change between the looks is a refusal (the design's 4)
    type_into(again, text, keys, enter, pace)
    return {"sent": True, "pane": again["pane"]}


def cleared(ref, ident, first, caller, reason, audit, audit_later, is_claude, pane_state, folder, box_read):
    """send()'s clearing, from #audit on: the box's text written there first, looked at again (the same pane, process,
    screen state and text), then C-u."""
    took = audit(clear_line(ident, first["box"], caller, reason))
    if took is None:
        (audit_later or audit)(alt_text.t("tmux.keys.clear_audit_late"))
    if not took:
        return {"error": alt_text.t("tmux.keys.clear_audit_failed"), "code": 5}
    keys = ("pane", "pid", "command", "state", "box")
    try:
        again = look(ref, is_claude, pane_state, folder, box_read=box_read)
        if tuple(again[k] for k in keys) != tuple(first[k] for k in keys):
            raise Refused(alt_text.t("tmux.keys.clear_changed"))
    except Refused as e:
        audit(alt_text.t("tmux.keys.clear_not_done_audit", why=e))
        return {"error": alt_text.t("tmux.keys.clear_not_done", why=e), "code": 4}
    type_into(again, None, CLEAR_KEYS, False)
    return {"sent": True, "pane": again["pane"], "cleared": len(first["box"] or "")}
