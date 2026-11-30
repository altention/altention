"""i18n 2b-d: when a board kept by its title may move to its id (posts.adopt()), from facts only (manager 11-21).

A board moved to its id is posted anew by a bot without ids (one keeping boards by their titles finds none), so the
move waits until no bot that could run next lacks them (migration-survives-rollback). All three must hold:

1. this machine's last_good (state/last_good, what a failed trial goes back to) has adopt();
2. every other machine of the lease (a standby; the primary, while a standby is the bot) runs an engine whose HEAD
   holds that last_good: its core.engine record in doctor --watch's last whole round (doctor-records.json), that
   round no older than three watch intervals (intervals.json, as apply wrote it; two hours without it). That HEAD is
   what it starts after a takeover, and what its supervisor goes back to on a failed trial is this machine's
   last_good (good_here(): the other machine's, when it is in its HEAD's history);
3. this machine's state, with that last_good in its meta, has reached it since: its standby-sync.json entry ok and
   pushed after state/last_good was written (one push's time later: the bundle is made before the push).

Anything not read, not plain, or not known to git here: not yet (kept by the title: what it did before). Each time
it is not yet for a reason other than the last one, that reason is said once in the log (supervisor.out), code
first, for doctor to show later. The other machine telling its own HEAD with state-in would be cleaner (backlog).
"""
import json
import os
import re
import subprocess
import time

from . import config

ADOPT = "\ndef adopt("  # (in dcbot/bot/posts.py of a version that moves boards to their ids)
FRESH_DEFAULT = 2 * 3600  # doctor --watch's round, when intervals.json has no watch interval
FRESH_ROUNDS = 3
PUSH_SLACK = 120  # a push (remote.dcremote state-in) takes at most this long after its bundle is made
_git_seen = {}  # (kind, commits): True/False (commits never change; a git that could not answer is not kept)
_said = {}  # the last reason said


def git_answer(root, kind, *commits):
    """True/False from git here, None when git could not answer (asked again next time)."""
    key = (kind,) + commits
    if key in _git_seen:
        return _git_seen[key]
    try:
        if kind == "adopt":
            r = subprocess.run(["git", "-C", root, "show", "%s:dcbot/bot/posts.py" % commits[0]], capture_output=True,
                               text=True, timeout=20)
            got = r.returncode == 0 and ADOPT in r.stdout
            if r.returncode != 0:
                got = None if not commit_known(root, commits[0]) else False
        else:  # "holds": commits[0] is in commits[1]'s history
            r = subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", commits[0], commits[1]],
                               capture_output=True, text=True, timeout=20)
            got = True if r.returncode == 0 else False if r.returncode == 1 else None
    except (OSError, subprocess.TimeoutExpired):
        return None
    if got is not None:
        _git_seen[key] = got
    return got


def commit_known(root, rev):
    """The full commit id `rev` (a short one too) names here, or None."""
    if not isinstance(rev, str) or not re.fullmatch(r"[0-9a-f]{7,40}", rev):
        return None
    try:
        r = subprocess.run(["git", "-C", root, "rev-parse", "--verify", "--quiet", rev + "^{commit}"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = r.stdout.strip()
    return out if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", out) else None


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def fresh_secs(alt_state):
    """How old doctor's round may be: three watch intervals (intervals.json, as apply wrote it), else two hours."""
    got = load(os.path.join(alt_state, "intervals.json"))
    every = got.get("watch") if isinstance(got, dict) else None
    return FRESH_ROUNDS * every if type(every) is int and every > 0 else FRESH_DEFAULT


def why_not(root=None, alt_state=None, machines=None, me=None, now=None, repo=None):
    """None when a board kept by its title may move to its id now; else (code, machine or "") saying why not. `root`:
    the dcbot folder whose state/ is read; `repo`: where git is asked (the same by default)."""
    root = root or config.ROOT
    repo = repo or root
    alt_state = alt_state or os.path.expanduser("~/.local/state/altention")
    now = time.time() if now is None else now
    state = os.path.join(root, "state")
    try:
        with open(os.path.join(state, "last_good"), encoding="utf-8") as f:
            good = f.read().strip()
        good_at = os.path.getmtime(os.path.join(state, "last_good"))
    except OSError:
        return ("no-last-good", "")
    if not re.fullmatch(r"[0-9a-f]{40}", good):
        return ("no-last-good", "")
    has = git_answer(repo, "adopt", good)
    if has is None:
        return ("git-unknown", "")
    if not has:
        return ("last-good-without-ids", "")
    if machines is None or me is None:
        from . import remote
        if machines is None:
            machines = remote.inventory().get("machines") or {}
        if me is None:
            me = remote.this_machine()
    from . import lease
    others = [n for n in lease.members(machines) if n != me]
    if not others:
        return None  # (no standby: nothing else could run next)
    got = load(os.path.join(alt_state, "doctor-records.json"))
    at, records = (got.get("at"), got.get("records")) if isinstance(got, dict) else (None, None)
    if not isinstance(records, list) or not isinstance(at, (int, float)) or isinstance(at, bool):
        return ("no-records", "")
    if now - at > fresh_secs(alt_state):
        return ("records-old", "")
    pushed = load(os.path.join(state, "standby-sync.json"))
    for name in others:
        heads = [r.get("value") for r in records
                 if isinstance(r, dict) and r.get("id") == "core.engine" and r.get("machine") == name]
        if len(heads) != 1 or not isinstance(heads[0], str) or not heads[0]:
            return ("no-engine", name)
        head = commit_known(repo, heads[0])
        if head is None:
            return ("engine-unknown", name)
        holds = git_answer(repo, "holds", good, head)
        if holds is None:
            return ("git-unknown", name)
        if not holds:
            return ("engine-behind", name)
        sync = pushed.get(name) if isinstance(pushed, dict) else None
        when = sync.get("at") if isinstance(sync, dict) else None
        if not (isinstance(sync, dict) and sync.get("ok") is True and isinstance(when, (int, float))
                and not isinstance(when, bool) and when - PUSH_SLACK > good_at):
            return ("not-pushed", name)
    return None


def safe(say=print, **kw):
    """why_not() is None; a new reason not to is said once (code first), an earlier one not again."""
    why = why_not(**kw)
    if why is not None and _said.get("why") != why:
        from altention import text as alt_text
        say("[board] ALT-BOARD-IDS-WAIT %s %s: %s" % (why[0], why[1] or "-", alt_text.t(
            "dcbot.board.ids_wait." + why[0], machine=why[1])), flush=True)
    _said["why"] = why
    return why is None
