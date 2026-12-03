#!/usr/bin/env python3
"""altention update: updating the engine from #update's card (C-57 U2), or from a terminal.

  altention update check [--json]         look first: can this machine take the newest release as it is (nothing moved)
  altention update go <vX.Y.Z> [--card <id>]
                                          the whole way: check, update.py --release, ./install.sh, setup.py reconcile,
                                          doctor; each step on the card (--card: the bot's machine only, the bot passes
                                          it); without --card it is said on this terminal only
  altention update save <vX.Y.Z>          keep the edits not committed as one commit ("local edits before vX.Y.Z"), so
                                          go can take them on top of the release (asked first: Claude does)
  altention update aside <vX.Y.Z>         rename the files not tracked here that have the name of one the release adds
                                          to <name>.mine (asked first: Claude does), so go can put the release's in
  altention update apply <vX.Y.Z>         take the copy Claude merged (go makes it under #setup's folder when your
                                          changes meet the release's), after the person agreed
  altention update undo                   back to before the last update (altention/before-vX, update.py marks it;
                                          the plugins that update moved go back too)
  altention update plugin <name> <vX.Y.Z> [--anyway] [--hooks-ok]
                                          one plugin moved to that release, once the person saw what it brings (the
                                          bot's machine; --anyway: even though its own test fails; --hooks-ok: it adds
                                          a hook or a rewrite of replies and the person said yes to that); a version
                                          that does more here is followed by install, the other machines named
  altention update follow                 this machine's plugins to the versions the instance says (lead_others runs it
                                          on each other machine; update.py's rounds do it through plugins-round)
  altention update card <vX.Y.Z>          the 🆕 card for that release with its buttons (update.py calls it on the bot's
                                          machine; exit 3 elsewhere, and update.py posts its notice in words)
  altention update settle <vX.Y.Z>        this machine now runs that release (update.py, after an update nobody pressed a
                                          card for): the 🆕 card of that release or an older one loses its 更新 button and
                                          says so (C-230); exit 3 when the bot runs elsewhere, nothing when no card stands.
                                          Without the release: the one this machine runs (the bot at its start, C-257)

The check (check()) tries the update aside and moves nothing: the newest release this machine does not have yet,
then what this machine has of its own. Nothing of its own, or commits that go on top of the release cleanly
(sync.try_rebase, in a throwaway worktree), and go goes on by itself. Anything else waits for a person: edits not
committed (asked every time, owner 2026-10-19), a file not tracked here with the name of one the release adds,
commits that do not go on top, rollbacks mixed with other commits, an engine detached from its branch, git that
cannot say; the card then says why in plain words and hands it to #setup's Claude (the "請 Claude 幫忙" button).
An engine unpacked from an archive cannot update this way: said, no button.
go: its own lock (update-go.lock), one at a time. It holds the git lock only while it checks; update.py --release
takes it as every round does, with ALT_UPDATE_CARD set so that round pushes no ✅ or ⚠️ of its own (the card says
it). The release asked for may be older than the newest by now: the newest is taken, and the card says so and lists
what was really installed. Once the engine moved, the rest (install, reconcile, doctor) runs in the new version's
own update_go (exec, --after-move; what was done so far in update-go.json). A go interrupted after the move (the
record still there) is taken up by the next go: the steps left, when the record's version is what runs here; a
record that does not match is said and removed. A step that fails: the card says which,
whether the engine moved, and offers Claude's help. Only the bot's machine writes cards (the bot judges a card's
freshness by the writer's clock: manager 2026-10-20); other machines' progress comes in U5 through the bot's.
Several machines (U5): only the bot's machine writes cards and tells a new release; once it went through, its go
takes every other machine on the list (ssh, `altention update go vX` there, no card) one after another, each a line
under the ✅; one stopping does not stop the rest, and an engine there too old for this updates the old way.
Every move to a release leaves altention/before-vX where HEAD was (update.py); undo goes back to the newest one,
only from where that move went and only when the engine does not update by itself. save keeps edits as one commit
once the person said yes (Claude asks: decision 4), and nothing is ever stashed, reset hard or thrown away (C-57 U3).
External plugins (C-61 E3, plugin_update does the moving): the 🆕 card lists every plugin with a newer release
under the engine, one card for all (its id from the whole set: the same set is not posted again); 更新 takes the
engine first, then the plugins whose check is clean (in their requires order: one failing keeps those needing it,
never the engine back), sets the instance's versions once and pushes it; the others wait under 請 Claude 幫忙
(`altention update plugin`). Plugins that update by themselves (update "release") move in update.py's rounds
(plugins-round, outside the git lock); every machine's round and lead_others take its plugins to the instance's
versions (follow). Moves are kept in plugin-moves.json for undo.
Text handed to Claude: in the button itself up to ASK_INLINE characters; longer, in a file under #setup's folder
(setup/update-work/: #setup's Claude reads there without asking, M0 2026-10-19), the button saying to read it.
"""
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

ENGINE_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ENGINE_HERE not in sys.path:
    sys.path.insert(0, ENGINE_HERE)

from altention import botmove, catalog, config, plugin, plugin_update, sync, update  # noqa: E402
from altention import text as text_  # noqa: E402
from altention.dc import card as cards  # noqa: E402

GO_KINDS = ("clean", "commits")  # what go takes on by itself
ASK_INLINE = 3000                # characters handed to Claude in the button itself (the bot refuses over 6000)
NOT_THE_BOT_MACHINE = update.NOT_THE_BOT_MACHINE
LOCK_WAIT = 120                  # seconds the check waits for the git lock (a sync round holds it a while)
STEPS = (("update", "update_go.step_update"), ("install", "update_go.step_install"), ("plugins", "update_go.step_plugins"),
         ("reconcile", "update_go.step_reconcile"), ("doctor", "update_go.step_doctor"))  # (key, its words' key: steps())
TIMEOUTS = {"update": 900, "install": 1200, "reconcile": 300, "doctor": 300, "machine": 3600}


def engine():
    return update.ENGINE  # at call time (the tests point it at a rig)


def pinned():
    """Whether this engine is a git checkout detached from its branch (pinned to a fixed version: no round moves it,
    C-57), so its plugins move without it (E3, manager 11-02). An unpacked engine or an unreadable one: False."""
    eng = engine()
    if not os.path.exists(os.path.join(eng, ".git")):
        return False
    try:
        r = subprocess.run(["git", "-C", eng, "symbolic-ref", "-q", "HEAD"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 1  # (1: not a symbolic ref, detached; 128 and others: not readable)


def state_dir():
    return update.state_dir()


def work_dir():
    """#setup's folder's update-work/: what #setup's Claude is handed to read (its own folder, so no question)."""
    return os.path.join(os.path.expanduser("~/.local/state/altention"), "setup", "update-work")


def git(*args, timeout=120):
    return sync.Repo(engine()).git(*args, timeout=timeout)


def lines(r):
    return [l for l in (r.stdout or "").splitlines() if l.strip()]


class git_lock(object):
    """The engine's git lock for the check: the one update.py hands over (ALT_GIT_LOCK_FD: it holds it), else taken
    here, waiting up to LOCK_WAIT. .fd is None when it could not be had."""

    def __init__(self, repo):
        self.repo, self.f, self.fd = repo, None, None

    def __enter__(self):
        given = os.environ.get("ALT_GIT_LOCK_FD", "")
        if given.isdigit():
            self.fd = int(given)
            return self
        gd = self.repo.git_dir()
        if gd is None:
            return self
        self.f = open(os.path.join(gd, update.LOCK_NAME), "a")
        until = time.time() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.fd = self.f.fileno()
                return self
            except OSError:
                if time.time() > until:
                    return self
                time.sleep(2)

    def __exit__(self, *exc):
        if self.f is not None:
            self.f.close()
        return False


def found(kind, **more):
    d = {"kind": kind, "tag": None, "now": None, "files": [], "commits": [], "why": ""}
    d.update(more)
    return d


def check(fetch=True):
    """What this machine would do to take the newest release, nothing moved (see the module's docstring):
    {"kind", "tag" (the newest release, None when none), "now" (the release HEAD has), "files", "commits", "why"}."""
    eng = engine()
    if not os.path.lexists(os.path.join(os.path.realpath(eng), ".git")):
        return found("archive")
    repo = sync.Repo(eng)
    gd = repo.git_dir()
    if gd is None:
        return found("unreadable", why=text_.t("update_go.why_no_git_dir"))
    if any(os.path.exists(os.path.join(gd, n)) for n in ("rebase-merge", "rebase-apply", "index.lock")):
        return found("busy", why=text_.t("update_go.why_rebase_or_lock"))
    with git_lock(repo) as lock:
        if lock.fd is None:
            return found("busy", why=text_.t("update_go.why_lock_held", lock_wait=LOCK_WAIT))
        repo.lock_fd = lock.fd
        rnd = update.Round()
        now = update.release_in(rnd)[0]
        if repo.git("symbolic-ref", "-q", "HEAD", timeout=20).returncode != 0:
            head = repo.git("rev-parse", "HEAD", timeout=20).stdout.strip()
            return found("detached", now=now, why="detached HEAD %s" % head[:12])
        if fetch:
            r = repo.git("fetch", "-q", "--tags")
            if r.returncode != 0:
                return found("offline", now=now, why=text_.t("update_go.why_fetch_failed", error=(r.stderr.strip() or r.stdout.strip())[:200]))
        rel = update.latest_release(rnd)
        head = repo.git("rev-parse", "HEAD", timeout=20).stdout.strip()
        if not rel or not head:
            return found("none", now=now, why=text_.t("update_go.why_no_release") if not rel else text_.t("update_go.why_no_head"))
        tag, up = rel
        if repo.git("merge-base", "--is-ancestor", up, head, timeout=20).returncode == 0:
            return found("none", tag=tag, now=now, why=text_.t("update_go.why_has_tag", tag=tag))
        base = dict(tag=tag, now=now)
        edits = repo.git("status", "--porcelain", "--untracked-files=no", timeout=60)
        if edits.returncode != 0:
            return found("unreadable", why=text_.t("update_go.why_status_failed", error=edits.stderr.strip()[:200]), **base)
        changed = [l[3:].split(" -> ")[-1] for l in edits.stdout.splitlines() if l.strip()]
        if changed:
            return found("edits", files=changed, why=text_.t("update_go.why_edits", files=text_.t("update_go.list_sep").join(changed[:10])), **base)
        loose = in_the_way(repo, head, up)
        if loose:
            return found("untracked", files=loose, why=text_.t("update_go.why_untracked", files=text_.t("update_go.list_sep").join(loose[:10])), **base)
        if repo.git("rev-list", "--count", head, "--not", up, timeout=20).stdout.strip() in ("", "0"):
            return found("clean", **base)
        backs, steps, others = sync.local_commits(repo, up)
        if backs is None:
            return found("unreadable", why=text_.t("update_go.why_no_local_commits", error=others), **base)
        if any(looks for _, looks in others) or ((backs or steps) and others):
            return found("mixed", commits=[h[:7] for h in backs + steps] + [h[:7] for h, _ in others],
                         why=text_.t("update_go.why_mixed"), **base)
        if not others:
            return found("clean", why=text_.t("update_go.why_only_rollbacks"), **base)
        subjects = lines(repo.git("log", "--format=%h %s", "%s..HEAD" % up, timeout=20))
        code, why, stuck = sync.try_rebase(repo, up)
        if code:
            return found("conflict", files=stuck, commits=subjects, why=why, **base)
        return found("commits", commits=subjects, **base)


def in_the_way(repo, head, up):
    return update.in_the_way(repo, head, up)  # one copy, update.py's (it checks before a move of its own too)


PLAIN = {  # one line for the 🆕 card, by kind: words' keys (plain_words(); manager 2026-10-20: plain words)
    "clean": "update_go.plain_clean",
    "commits": "update_go.plain_commits",
    "edits": "update_go.plain_edits",
    "untracked": "update_go.plain_untracked",
    "conflict": "update_go.plain_conflict",
    "mixed": "update_go.plain_mixed",
    "detached": "update_go.plain_detached",
    "unreadable": "update_go.plain_unreadable",
    "busy": "update_go.plain_busy",
    "offline": "update_go.plain_offline",
    "archive": "update_go.plain_archive",
    "none": "update_go.plain_none",
}

PINNED_GOES = "update_go.pinned_goes"  # (go_first: E3) its words' key

EXPLAIN = {  # what stopped go, for its card (explain()): what happened, whether anything is lost, what
    # can be done (C-57 U3; the person may not be an engineer: no commit, rebase, HEAD, and no "saved", manager 2026-10-19)
    "edits": "update_go.explain_edits",
    "untracked": "update_go.explain_untracked",
    "conflict": "update_go.explain_conflict",
    "mixed": "update_go.explain_mixed",
    "detached": "update_go.explain_detached",
    "unreadable": "update_go.explain_unreadable",
}


def explain(f):
    return text_.t(EXPLAIN[f["kind"]], files=named(f["files"]))


def plain_words(kind):
    """The 🆕 card's plain line for a check's kind (an unknown kind: unreadable's), in the language of the call."""
    return text_.t(PLAIN.get(kind, PLAIN["unreadable"]))


def steps():
    """[(key, words)]: go's steps, in order, their words in the language of the call."""
    return [(key, text_.t(words)) for key, words in STEPS]


def plugin_plain(kind):
    """Why a plugin does not go with 更新 (PLUGIN_PLAIN), plain words; an unknown kind: the kind itself."""
    return text_.t(PLUGIN_PLAIN[kind]) if kind in PLUGIN_PLAIN else kind


def busy():
    return text_.t(BUSY_KEY)


def __getattr__(name):  # (PEP 562) update_go.BUSY, as ops/install.py reads it: the words when read, not at import
    if name == "BUSY":
        return busy()
    raise AttributeError(name)


def named(files):
    return text_.t("update_go.named_files", files=text_.t("update_go.list_sep").join(files[:5] + (["…"] if len(files) > 5 else []))) if files else ""


def technical(f):
    """The check in technical words: for 看要做什麼 and for Claude."""
    out = [text_.t("update_go.tech_check", kind=f["kind"])]
    if f.get("now") or f.get("tag"):
        out.append(text_.t("update_go.tech_versions", now=f.get("now") or text_.t("update_go.none"), newest=f.get("tag") or text_.t("update_go.none")))
    if f.get("why"):
        out.append(text_.t("update_go.tech_why", why=f["why"]))
    if f.get("files"):
        out.append(text_.t("update_go.tech_files") + text_.t("update_go.list_sep").join(f["files"][:20]))
    if f.get("commits"):
        out.append(text_.t("update_go.tech_commits") + "\n".join("  " + c for c in f["commits"][:20]))
    if f.get("copy"):
        out.append(text_.t("update_go.tech_copy", copy=f["copy"]))
    return "\n".join(out)


def for_agents(rnd, tag, versions):
    """The "For agents" part of each of `versions` in `tag`'s CHANGELOG, newest first ("" when none says anything)."""
    log = rnd.git("show", "%s:CHANGELOG.md" % tag).stdout
    parts = []
    for v in versions:
        section, inside, part, said = [], False, None, []
        for line in log.splitlines():
            if line.startswith("## "):
                if inside:
                    break
                inside = line[3:].split(" ")[0] == v
            elif inside:
                section.append(line)
        for line in section:
            if line.startswith("### "):
                part = line[4:].strip().lower()
            elif part == "for agents" and line.strip():
                said.append(line)
        if said:
            parts.append(text_.t("update_go.for_agents", version=v, said="\n".join(said)))
    return "\n\n".join(parts)


def bot_machine_here():
    """This machine is the bot's, by name (config.bot_machine): only then cards and leading the others (U5). A
    machine on a list that does not know its name cannot tell: not taken for the bot's (manager 2026-10-20)."""
    try:
        return bool(config.bot_machine()[2]) and (config.known_here() or not config.inventory().get("machines"))
    except Exception:
        return False


def bot_elsewhere():
    """The machine list names another machine as the bot's, and knows this one by name (its 🆕 is told there)."""
    try:
        name, _, here = config.bot_machine()
        return bool(name) and not here and config.known_here()
    except Exception:
        return False


class Say(object):
    """Where go tells what it does: the card (card_id), else this terminal. A card that cannot be posted is said on
    the terminal (the log, under the bot) and go goes on: the update matters more than its card."""

    def __init__(self, card_id):
        self.card_id = card_id

    def __call__(self, text, buttons=(), details=None):
        print(text, flush=True)
        if not self.card_id:
            return
        try:
            cards.show(self.card_id, text, buttons, details)
        except cards.CardError as e:
            print(text_.t("update_go.card_not_updated", card_id=self.card_id, error=e), flush=True)


def handed(card_id, text):
    """What the 請 Claude 幫忙 button carries: `text` itself, or (long) the path of a file in work_dir() with it."""
    if len(text) <= ASK_INLINE:
        return text
    os.makedirs(work_dir(), exist_ok=True)
    path = os.path.join(work_dir(), "%s-%d.md" % (card_id or "update", time.time()))
    with open(path, "w") as f:
        f.write(text)
    return text_.t("update_go.ask_read_file", path=path)


def ask_text(f, version, step=None, said=""):
    """For #setup's Claude: what happened, in technical words, and what is asked of it."""
    head = (text_.t("update_go.ask_head"))
    body = [text_.t("update_go.ask_to", version=version)]
    if step:
        body.append(text_.t("update_go.ask_stopped_at", step=step))
    body.append(technical(f))
    if f["kind"] in NEXT:
        body.append(text_.t("update_go.ask_can_do") + text_.t(NEXT[f["kind"]], version=version))
    if said:
        body.append(text_.t("update_go.ask_last_output") + said[-2000:])
    return head + "\n\n" + "\n".join(body)


NEXT = {  # for Claude, by kind: the subcommands that take it on (U3; U4 adds the merged copy's apply)
    "edits": "update_go.next_edits",
    "untracked": "update_go.next_untracked",
    "conflict": "update_go.next_conflict",
    "mixed": "update_go.next_mixed",
    "detached": "update_go.next_detached",
}


def help_buttons(card_id, f, version, step=None, said=""):
    return [{"id": "ask", "label": text_.t("update_go.button_ask"), "style": "primary", "action": "ask_claude",
             "arg": handed(card_id, ask_text(f, version, step, said))},
            {"id": "details", "label": text_.t("update_go.button_details"), "style": "secondary", "action": "details"}]


def progress_path():
    return os.path.join(state_dir(), "update-go.json")


def write_progress(d):
    os.makedirs(state_dir(), exist_ok=True)
    with open(progress_path() + ".tmp", "w") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(progress_path() + ".tmp", progress_path())


def board(version, done, now=None, first=None, only_plugins=False):
    """The ⏳ card: the steps done (✓), the one going (…), the rest (only the plugins': no engine steps)."""
    out = [text_.t("update_go.board_plugins") if only_plugins else
           text_.t("update_go.board_engine", version=version),
           first or text_.t("update_go.go_tried") + text_.t("update_go.go_tried_clean")]
    for key, words in steps():
        if only_plugins and key in ("update", "install"):
            continue
        out.append(("✓ " if key in done else "… " if key == now else text_.t("update_go.board_step_pending")) + words)
    return "\n".join(out)


def run(argv, key, env=None):
    """One step's command in the engine folder, in a process group of its own: (exit status, what it printed).
    Taking longer than TIMEOUTS[key], the whole group is killed (its git clone or pip too, as setup.py's script()), and
    then everything left in its session, as the supervisor does: install's external-plugin setup items run in groups
    of their own within it (C-61 E2) and stop with it."""
    try:
        p = subprocess.Popen(argv, cwd=engine(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, universal_newlines=True, errors="replace", env=env,
                             start_new_session=True)
    except OSError as e:
        return 127, str(e)
    try:
        out, _ = p.communicate(timeout=TIMEOUTS[key])
        return p.returncode, out or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:  # its session's other groups (start_new_session: the session id is its pid)
            subprocess.run(["pkill", "-KILL", "-s", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.TimeoutExpired):  # no pkill here (a bare container): the group went at least
            pass
        try:  # one that left the session (setsid) may still hold the pipe: not waited for
            p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            p.stdout.close()
        return 124, text_.t("update_go.run_timeout", seconds=TIMEOUTS[key])


def alerts_since(t):
    """The plain words of update.py's own alerts written since `t` (its ⚠️, which it does not push under a card)."""
    try:
        with open(os.path.join(state_dir(), "alerts"), errors="replace") as f:
            rows = f.read().splitlines()
    except OSError:
        return []
    out = []
    for row in rows:
        parts = row.split("\t", 3)
        if len(parts) == 4 and parts[1] == "update":
            try:
                at = time.mktime(time.strptime(parts[0][:19], "%Y-%m-%dT%H:%M:%S"))
            except ValueError:
                continue
            if at >= int(t) - 1:
                out.append(parts[3])
    return out


GO_LOCK_HELD = "ALT_UPDATE_GO_LOCK"  # "1": a parent holds update-go.lock (go's or undo's install.sh): not taken again
BUSY_KEY = "update_go.busy_update"  # busy(); update_go.BUSY still reads as the words (module __getattr__)


class go_lock(object):
    """`with go_lock() as held:` update-go.lock, not waited for: held False when another update has it. Every path
    that moves a plugin's folder takes it (go, plugins_round, update plugin, follow, undo; install.sh's
    core.plugins-external), so follow never takes a plugin back between a switch and set_versions (#code-review of
    c0b20b7, manager 2026-10-20). Held already: GO_LOCK_HELD in the environment, which only the holder's
    install.sh is given (holder_env), or parent=True (ops/install.py takes that variable out of its environment as
    it starts, so nothing it starts carries it on: #code-review of e73418a)."""

    def __init__(self, parent=False):
        self.parent = parent

    def __enter__(self):
        self.f = None
        if self.parent or os.environ.get(GO_LOCK_HELD) == "1":
            return True
        os.makedirs(state_dir(), exist_ok=True)
        self.f = open(os.path.join(state_dir(), "update-go.lock"), "a")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            self.f = None
            return False
        return True

    def __exit__(self, *exc):
        if self.f is not None:
            self.f.close()
        return False


def holder_env():
    """The environment for install.sh run by a holder of update-go.lock: it moves plugins' folders under that lock."""
    return dict(os.environ, **{GO_LOCK_HELD: "1"})


def go(version, card_id=None, after_move=False):
    say = Say(card_id)
    os.makedirs(state_dir(), exist_ok=True)
    lock = open(os.path.join(state_dir(), "update-go.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        say(text_.t("update_go.go_already_running"))
        return 1
    try:
        if after_move:
            return go_on(say, version, card_id)
        return go_first(say, version, card_id)
    finally:
        lock.close()
        if card_id:
            mark_pressed(card_id, version)


def go_running():
    """An update go holds its lock or left its steps to take up (update-go.json): the card it was pressed on is its
    own, not to be closed by settle() meanwhile (C-257: the bot, restarted by that go, settles at its start)."""
    if read_progress():
        return True
    if not os.path.isdir(state_dir()):
        return False
    try:
        with open(os.path.join(state_dir(), "update-go.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    return False


def mark_pressed(card_id, version):
    """The 🆕 card pressed is the one update-card names and this machine now runs its release (or a newer one): that
    card says what its go did, so it is marked (pressed); settle() would otherwise close it as "not updated from this
    card" at the next round (C-257: it settles at every round now). The card of the next release still closes it."""
    d = card_state()
    if card_id != d.get("id") or d.get("stuck") or d.get("pressed"):
        return
    try:
        now = update.release_in(update.Round())[0]
    except Exception:
        return
    if now and update.vtuple(now) >= update.vtuple(version):
        try:
            write_card_state(dict(d, pressed=time.time()))
        except OSError:
            pass


def go_first(say, version, card_id):
    resumed = resume(say, card_id)
    if resumed is not None and (resumed != 0 or update.vtuple(update.release_in(update.Round())[0]) >= update.vtuple(version)):
        return resumed  # the steps an interrupted go left are done (or stopped); nothing newer was asked
    say(text_.t("update_go.go_trying"))
    f = check()
    tag = f.get("tag") or version
    if f["kind"] == "none" and f.get("now") and update.vtuple(f["now"]) >= update.vtuple(version):
        if bot_machine_here() and any(o["tag"] for o in offers(fetch=True)):  # a card for plugins only (C-61 E3)
            return only_plugins(say, card_id, f["now"], version)
        say(text_.t("update_go.go_already_there", now=f["now"]))
        return 0
    if f["kind"] == "detached" and f.get("now") and bot_machine_here() and any(
            o["tag"] and o["check"]["kind"] in PLUGIN_GO for o in checked(offers(fetch=True), f["now"])):
        return only_plugins(say, card_id, f["now"], version, pinned=True)  # E3: the plugins move, the engine stays
    if f["kind"] in ("busy", "offline", "archive", "none"):
        say(text_.t("update_go.go_not_updated", plain=plain_words(f["kind"])), details=technical(f))
        mark_stuck(card_id)
        return 1
    if f["kind"] not in GO_KINDS:
        if f["kind"] == "conflict":  # the copy Claude merges in, under #setup's folder (U4)
            made = make_copy(tag)
            f["copy"], f["files"] = made if made[0] else (None, f["files"])
        wait = text_.t("update_go.go_plugins_wait") if bot_machine_here() and any(o["tag"] for o in offers()) else ""
        say(text_.t("update_go.go_stopped", tag=tag, explain=explain(f), wait=wait), help_buttons(card_id, f, tag), technical(f))
        mark_stuck(card_id)
        return 1
    newer = text_.t("update_go.go_newer", version=version, tag=tag) if tag != version else ""
    first = text_.t("update_go.go_tried") + (text_.t("update_go.go_tried_clean") if f["kind"] == "clean" else text_.t("update_go.go_tried_commits"))
    write_progress({"card": card_id, "asked": version, "tag": tag, "start": f.get("now"), "first": first,
                    "newer": newer, "done": [], "notes": [], "at": time.time()})
    say(board(tag, [], "update", first) + ("\n" + newer if newer else ""))
    started = time.time()
    env = dict(os.environ, **{update.ON_A_CARD: card_id or "terminal"})
    env.pop("ALT_GIT_LOCK_FD", None)
    code, out = run([sys.executable, os.path.join(engine(), "altention", "update.py"), "--release"], "update", env)
    now = update.release_in(update.Round())[0]
    if code == update.LOCKED and (not now or update.vtuple(now) < update.vtuple(tag)):
        say(text_.t("update_go.go_locked"), details=out[-3000:])
        mark_stuck(card_id)
        return 1
    if not now or update.vtuple(now) < update.vtuple(tag):
        why = alerts_since(started)
        plain = why[-1] if why else text_.t("update_go.go_move_failed")
        say(text_.t("update_go.go_not_updated_to", tag=tag, plain=re.sub(r"（細節：.*$", "", plain, flags=re.S)),  # i18n: keep (update.py's alert row has no separate detail)
            help_buttons(card_id, f, tag, text_.t("update_go.step_update_tech"), out), technical(f) + "\n\n" + out[-3000:])
        mark_stuck(card_id)
        return 1
    d = read_progress()
    d["done"], d["tag"] = ["update"], now
    write_progress(d)
    # the rest in the new version's own code (it may know steps this one does not)
    argv = [sys.executable, os.path.join(engine(), "altention", "update_go.py"), "go", now, "--after-move"]
    if card_id:
        argv += ["--card", card_id]
    sys.stdout.flush()
    try:
        os.execv(sys.executable, argv)
    except OSError as e:
        print(text_.t("update_go.go_exec_failed", error=e), flush=True)
        return go_on(say, now, card_id)


def steps_left(d):
    """The words of the steps a go's record `d` has not done, in order (setup.py status): without 換插件 when the
    instance declares no plugin with a source (plugin_update.enabled, as follow reads it); all of them when the
    settings cannot be read."""
    done = d.get("done") if isinstance(d.get("done"), list) else []
    try:
        plugins = bool(plugin_update.enabled(config.settings()))
    except Exception:
        plugins = True
    return [words for key, words in steps() if key not in done and (plugins or key != "plugins")]


def only_plugins(say, card_id, now, asked, pinned=False):
    """The engine is the newest already (or `pinned` to a fixed version, E3) and plugins have newer releases: go's
    steps from 換插件 on (the record says so: an interrupted one is taken up as any other)."""
    write_progress({"card": card_id, "asked": asked, "tag": now, "start": now, "newer": "", "notes": [],
                    "first": (text_.t("update_go.only_plugins_pinned") if pinned else
                              text_.t("update_go.only_plugins_newest")) % now, "done": ["update", "install"],
                    "only_plugins": True, "pinned": bool(pinned), "at": time.time()})
    return go_on(say, now, card_id)


def read_progress():
    try:
        with open(progress_path()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def close_old(d, card_id, on_a_card, on_a_terminal):
    """The card the record names, when it is not this go's, closed with a plain line: it would stay at its ⏳
    (#code-review-2 of f5fc771; the record dropped as well, #code-review of 394f260). The bot's machine only."""
    old = d.get("card")
    if old and old != card_id and bot_machine_here():
        try:
            cards.close(old, on_a_card if card_id else on_a_terminal)
        except cards.CardError as e:
            print(text_.t("update_go.old_card_not_closed", old=old, error=e), flush=True)


def resume(say, card_id):
    """A go that was interrupted after the move (update-go.json there, the update done): its remaining steps, from
    where it stopped, when the record's version is what this machine runs; else the record said and removed
    (manager 2026-10-20). The result of the steps, or None when there was nothing to take up."""
    d = read_progress()
    if not d:
        return None
    now = update.release_in(update.Round())[0]
    if not d.get("done") and d.get("tag") == now and now:  # killed between update.py moving HEAD and the record
        d["done"] = ["update"]  # saying so: the move is there, so it was done (#code-review of e3e4267)
    if "update" not in (d.get("done") or []) or d.get("tag") != now:
        say(text_.t("update_go.resume_mismatch", recorded=d.get("tag") or "?", now=now or text_.t("update_go.no_release_yet")))
        close_old(d, card_id, text_.t("update_go.closed_restarted_card"),
                  text_.t("update_go.closed_restarted_terminal"))
        try:
            os.remove(progress_path())
        except OSError:
            pass
        return None
    close_old(d, card_id, text_.t("update_go.closed_resumed_card"), text_.t("update_go.closed_resumed_terminal"))
    d["card"] = card_id  # carried on where this go is told (another card, or a terminal)
    d["first"] = text_.t("update_go.resumed_first", now=now)
    write_progress(d)
    return go_on(say, now, card_id)


def go_on(say, version, card_id):
    """After the move: install, reconcile, doctor; then ✅ (what was installed) or ❌ (where it stopped)."""
    d = read_progress()
    if d.get("card") != card_id or d.get("tag") != version or "update" not in (d.get("done") or []):
        say(text_.t("update_go.go_on_mismatch", path=progress_path()))
        return 1
    first, notes = d.get("first") or text_.t("update_go.go_tried_short"), d.get("notes") or []
    f = found("clean", tag=version, now=d.get("start"))
    for key, words in steps()[1:]:
        if said_taken_back(say, version, card_id, f):
            return 1
        if key in d["done"]:  # an interrupted go taken up (resume): what it did already is not done again
            continue
        say(board(version, d["done"], key, first, d.get("only_plugins")))
        if key == "plugins":  # a plugin that does not move is a line on the card, not a stop (the engine stays)
            try:
                _, d["plugins"] = plugins_step(version, d)
            except Exception as e:  # a line, and on: the engine moved, the rest still to do (#code-review of c0b20b7)
                d["plugins"] = [text_.t("update_go.plugins_step_error", name=type(e).__name__, error=str(e)[:200])]
            d["done"].append(key)
            write_progress(d)
            continue
        code, out = step(key)
        if code is None:  # nothing to do on this machine or version
            d["done"].append(key)
            continue
        if key == "install" and code == 2:
            notes.append(text_.t("update_go.note_install"))
        elif key == "reconcile" and code == 0:
            asks = [l for l in out.splitlines() if l == "ALT-RECONCILE ask"]  # (setup.py of this same engine)
            if asks:
                notes.append(text_.t("update_go.note_reconcile", n=len(asks)))
        elif key == "doctor" and code != 0:
            notes.append(text_.t("update_go.note_doctor"))
        elif code != 0:
            d["notes"] = notes
            write_progress(d)
            say(text_.t("update_go.go_on_step_failed", version=version, words=words, why=last_line(out)), help_buttons(card_id, f, version, words, out), out[-3000:])
            return 1
        d["done"].append(key)
        d["notes"] = notes
        write_progress(d)
    if said_taken_back(say, version, card_id, f):
        return 1
    text = done_text(d, version, notes)
    if d.get("only_plugins") and not any(l.startswith("✅") for l in d.get("plugins") or []):
        mark_stuck(card_id)  # 更新 pressed, no plugin moved: posted again once one can go (manager 11-20)
    waiting = d.get("waiting") or []
    buttons = [{"id": "ask", "label": text_.t("update_go.button_ask"), "style": "primary", "action": "ask_claude",
                "arg": handed(card_id, plugin_ask(waiting))}] if waiting and card_id else []
    say(text, buttons)
    try:
        os.remove(progress_path())
    except OSError:
        pass
    if bot_machine_here():  # this machine done: the others, one after another, each a line on this card (U5)
        lead_others(say, text, version, buttons)
    return 0


OTHER = {"ok": "✅", "person": "📝", "fail": "❌", "unreached": "⚠️", "going": "⏳", "waiting": "　"}  # i18n: keep (layout, not words)


def others():
    """[(name, machine)]: the other machines on the list, in its order (not this one, not one reached locally)."""
    try:
        machines = config.inventory().get("machines") or {}
        me = config.this_machine()
    except Exception:
        return []
    return [(n, m) for n, m in machines.items() if n != me and isinstance(m, dict) and m.get("ssh")
            and "local" not in m["ssh"]]


def lead_others(say, text, version, buttons=()):
    """altention update go <version> on each other machine (ssh, as ops/apply.py reaches them), after this one
    went through: each its own check, update, install and doctor; one stopping (its edits, a refused release,
    not reached) does not stop the rest. Their state as lines under this card's ✅, whose buttons stay (a card
    updated without them loses them: #code-review-2 of c0b20b7)."""
    rows = others()
    if not rows:
        return
    state = dict((n, ("waiting", text_.t("update_go.other_waiting"))) for n, _ in rows)

    def board():
        return text + text_.t("update_go.others_head") + "\n".join(text_.t("update_go.other_line", icon=OTHER[state[n][0]], name=n, words=state[n][1]) for n, _ in rows)
    plugins = bool(plugin_update.declared())
    for n, m in rows:
        state[n] = ("going", text_.t("update_go.other_going"))
        say(board(), buttons)
        state[n] = go_there(m, version)
        if plugins and state[n][0] == "ok":  # its plugins to the instance's versions, pulled there first (C-61 E3)
            state[n] = (state[n][0], text_.without_end(state[n][1]) + text_.t("text.clause_sep") + follow_there(m))
    say(board(), buttons)


def verdict(code, out):
    """(state, words) from what `altention update go` printed on another machine: its last card's first line."""
    heads = [l.strip() for l in out.splitlines() if l.strip()[:1] in ("✅", "📝", "❌")]
    last = heads[-1] if heads else ""
    words = re.sub(r"^\S+\s*", "", last)
    words = text_.first_sentence(words)[:160] or text_.t("update_go.verdict_none")  # its result, not the "這版的重點：" that follows it
    # (#code-review-2 of 49b8896); in whatever language that machine says it (C-117 2b)
    if code == 0 and last.startswith("✅"):
        return "ok", words
    if last.startswith("📝"):
        return "person", words + text_.t("update_go.verdict_person")
    return "fail", words if heads else text_.t("update_go.not_finished_code", code=code, why=last_line(out))


OLD_ENGINE = "one entry point for the whole system"  # bin/altention's help: an engine from before `altention update`


def go_there(m, version):
    """(state, words) of updating machine `m` to `version` the way this one was. An engine too old for
    `altention update` updates as ops/apply.py did: update.py --release, then install.sh."""
    engine = config.shell_path(config.engine_raw(m))
    code, out, alias = on_machine(m, "%s/bin/altention update go %s" % (engine, version))
    if alias is None:
        return "unreached", text_.t("update_go.unreached", error=out[-120:])
    if code == 2 and OLD_ENGINE in out:
        code, out, _ = on_machine(m, "cd %s && python3 altention/update.py --release && ./install.sh" % engine)
        return ("ok", text_.t("update_go.updated_old_way")) if code in (0, 2) else \
            ("fail", text_.t("update_go.not_finished_code", code=code, why=last_line(out)))
    return verdict(code, out)


def follow_there(m):
    """Words for machine m's line: its plugins after `altention update follow` there."""
    code, out, alias = on_machine(m, "%s/bin/altention update follow" % config.shell_path(config.engine_raw(m)))
    if alias is None:
        return text_.t("update_go.follow_unreached")
    if code == 2 and "altention update follow" not in out:
        return text_.t("update_go.follow_old_engine")
    bad = [l.strip() for l in out.splitlines() if l.strip().startswith("❌")]
    if not bad and code != 0:
        bad = [text_.t("update_go.not_finished_code", code=code, why=last_line(out))]
    return text_.t("update_go.follow_result", result=text_.t("update_go.clause_sep").join(re.sub(r"^❌\s*", "", l) for l in bad)[:200] if bad else text_.t("update_go.follow_all_caught_up"))


def on_machine(m, cmd):
    """`cmd` on machine `m` over its SSH aliases in order: (exit status, output, alias) — alias None when none
    answered. Killed whole after TIMEOUTS["machine"]."""
    last = ""
    for alias in config.ssh_aliases(m):
        code, out = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", alias, cmd], "machine")
        if code == 255:
            last = out.strip()
            continue
        return code, out, alias
    return 255, last or text_.t("update_go.no_ssh_alias"), None


def said_taken_back(say, version, card_id, f):
    """The bot's trial of the new version failed and the supervisor went back (update.taken_back, as the ✅ of a plain
    round judges it): said instead of the ✅, the steps left undone (#code-review of a5ae915). True when so."""
    if not update.taken_back(update.Round(), version):
        return False
    say(text_.t("update_go.taken_back", version=version),
        help_buttons(card_id, f, version, text_.t("update_go.taken_back_step")), technical(f))
    try:
        os.remove(progress_path())
    except OSError:
        pass
    return True


def last_line(out):
    """The line that says why (install.sh's "fail <id> <words>": the words), else the last one."""
    got = [l for l in out.splitlines() if l.startswith("fail ")] or [l for l in out.splitlines() if l.strip()]
    return re.sub(r"^fail \S+ ", "", got[-1])[:300] if got else text_.t("update_go.no_output")


def step(key):
    """(exit status, output) of one step after the move; (None, "") when it has nothing to do here."""
    eng = engine()
    if key == "install":  # under go's update-go.lock: its plugins step (core.plugins-external) does not take it again
        return run([os.path.join(eng, "install.sh")], key, holder_env())
    if key == "reconcile":
        if not os.path.exists(os.path.join(eng, "ops", "setup.py")):
            return None, ""
        return run([sys.executable, os.path.join(eng, "ops", "setup.py"), "reconcile", "--codes"], key)
    if key == "doctor":
        return run([sys.executable, os.path.join(eng, "ops", "doctor.py"), config.this_machine()], key)
    raise ValueError(key)


def done_text(d, version, notes):
    plugins = d.get("plugins") or []
    if d.get("only_plugins"):
        text = text_.t("update_go.done_plugins", result=text_.t("update_go.done_plugins_moved") if any(l.startswith("✅") for l in plugins) else text_.t("update_go.done_plugins_none"), engine=text_.t("update_go.done_engine_pinned") if d.get("pinned") else text_.t("update_go.done_engine_newest"), version=version, lines="\n".join(plugins))
        if notes:
            text += "\n\n" + "\n".join(notes)
        return text + text_.t("update_go.undo_hint")
    rnd = update.Round()
    start = d.get("start")
    versions = update.releases_between(rnd, update.vtuple(start) if start else None, version)
    between = [v for v in versions if v != version]
    text = text_.t("update_go.done_engine", version=version)
    if between:
        text += text_.t("update_go.done_between", versions=text_.t("update_go.list_sep").join(sorted(between, key=update.vtuple)))
    text += text_.t("update_go.period") + (d.get("newer") or "") + update.notes_of(rnd, version, versions)
    if plugins:
        text += text_.t("update_go.done_plugins_head") + "\n".join(plugins)
    if notes:
        text += "\n\n" + "\n".join(notes)
    return text + text_.t("update_go.undo_hint")


def new_card(tag, if_new=False):
    """The 🆕 card for `tag` (update.py, notify mode, on the bot's machine): what it brings since the release this
    machine has, a plain line of the check, the buttons; the card of an older release closed. With plugins that have
    newer releases (C-61 E3), each one's line on the same card, and 更新 takes the engine and those that can go; the
    others wait under 請 Claude 幫忙. `tag` no newer than this machine's: a card for the plugins alone (none:
    nothing posted). if_new (plugins_round, every round): not posted again while what it offers is the same."""
    if bot_elsewhere():  # the bot's machine tells it, on its own card (U5: one 🆕, not one per machine)
        print(text_.t("update_go.card_not_bot_machine"))
        return NOT_THE_BOT_MACHINE
    if not bot_machine_here():
        print(text_.t("update_go.card_no_bot_machine"))
        return 1
    rnd = update.Round()
    now = update.release_in(rnd)[0]
    engine_new = not now or update.vtuple(tag) > update.vtuple(now)
    shown = tag if engine_new else now
    got = offers()  # newer() as the last round's fetch left it (plugins_round fetches, outside the git lock)
    card_id = card_id_of(shown, got)
    if not engine_new and not any(o["tag"] for o in got):
        print(text_.t("update_go.card_nothing_new"))
        return 0
    last = card_state()
    stuck = False
    if if_new and card_id == last.get("base", last.get("id")):
        if not last.get("stuck"):
            print(text_.t("update_go.card_same", card_id=card_id))
            return 0
        stuck = True  # pressed and not updated (its 更新 button gone): posted again once nothing stops it
    fixed = pinned()
    checked(got, now if fixed else shown)  # (a pinned engine stays at `now`: E3)
    goes = [o for o in got if o["tag"] and o["check"]["kind"] in PLUGIN_GO]
    waiting = [o for o in got if o["tag"] and o["check"]["kind"] not in PLUGIN_GO]
    details = []
    if engine_new:
        f = check(fetch=False)  # update.py fetched just now
        versions = update.releases_between(rnd, update.vtuple(now) if now else None, tag)
        text = update.unchosen_lines(tag) + text_.t("update_go.card_new", tag=tag) + (text_.t("update_go.card_new_now", now=now) if now else text_.t("update_go.period"))
        text += update.notes_of(rnd, tag, versions)
        text += "\n\n" + (text_.t(PINNED_GOES) if f["kind"] == "detached" and goes else plain_words(f["kind"]))
        engine_goes = f["kind"] not in ("archive", "none")
        agents = for_agents(rnd, tag, versions)
        details.append(technical(f) + ("\n\n" + agents if agents else ""))
    elif fixed:  # E3: the engine never moves; what fits it goes, the rest waits as the pin (PLUGIN_PLAIN)
        text, engine_goes = text_.t("update_go.card_plugins_pinned", now=now), False
    else:
        text, engine_goes = text_.t("update_go.card_plugins", now=now), False
    if got:
        text += "\n\n" + "\n".join(plugin_lines(got))
        details.append(plugin_technical(got))
    buttons = [{"id": "go", "label": text_.t("update_go.button_update"), "style": "primary", "action": "update_go", "arg": shown}] \
        if engine_goes or goes else []
    buttons += [{"id": "later", "label": text_.t("update_go.button_later"), "style": "secondary", "action": "later"},
                {"id": "details", "label": text_.t("update_go.button_details"), "style": "secondary", "action": "details"}]
    if waiting:  # the plugins a person looks at first, all in one: a card takes 5 buttons at most
        buttons.append({"id": "ask", "label": text_.t("update_go.button_ask"), "style": "secondary", "action": "ask_claude",
                        "arg": handed(card_id, plugin_ask(waiting))})
    details = "\n\n".join(details)
    base, words = card_id, None
    if stuck:
        # (a pinned engine's 更新 takes the plugins alone, E3: what goes, not its "detached")
        if not ((engine_new and not fixed and f["kind"] in GO_KINDS) or ((not engine_new or fixed) and goes)):
            print(text_.t("update_go.card_stuck_still", cause=f["kind"] if engine_new else text_.t("update_go.cause_plugins")))
            return 0
        card_id, words = "%s-r%d" % (base, time.time()), text_.t(STUCK_GONE)  # a card of its own: the old one keeps its words
    try:
        cards.show(card_id, text, buttons, details[:cards.DETAILS_MAX])
    except cards.CardError as e:
        print(text_.t("update_go.card_not_posted", error=e))
        return 1
    close_older(card_id, tag, base, words, engine=now)
    return 0


STUCK_GONE = "update_go.stuck_gone"  # (#release 11-02) its words' key


def card_state():
    """update-card: {"id" (the 🆕 card posted last), "base" (the id it stands for, when posted again: card_id_of's),
    "stuck" (pressed and not updated)}; {} when none."""
    try:
        with open(os.path.join(state_dir(), "update-card")) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def last_card():
    """The id of the 🆕 card posted last (update-card), None when none."""
    return card_state().get("id")


def write_card_state(d):
    path = os.path.join(state_dir(), "update-card")
    with open(path + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(path + ".tmp", path)


def close_older(card_id, tag, base=None, words=None, engine=None):
    """The card of the release told before (update-card: {id}) loses its buttons and says a newer one is out (or
    `words`). `base`: the id card_id stands for (card_id_of's), when it differs (posted again). `engine`: the release
    this machine ran when the card was posted (update.out_of_date: a card for the plugins alone is not out of date)."""
    old = last_card()
    base = base or card_id
    if old and old != card_id:
        try:
            cards.close(old, words or (text_.t("update_go.card_older_version", tag=tag)
                                       if base == "update-%s" % tag else text_.t("update_go.card_older_set")))
        except cards.CardError as e:
            print(text_.t("update_go.old_card_left", old=old, error=e))
    write_card_state(dict({"id": card_id, "at": time.time()}, **({"base": base} if base != card_id else {}),
                          **({"engine": engine} if engine else {})))


CARD_TAG = re.compile(r"^update-(v\d+\.\d+\.\d+)(?:-|$)")


def settle(now=None):
    """This machine runs `now` and the 🆕 card posted last (update-card) offers that release or an older one: it is
    closed with a plain line, its 更新 button gone (C-230: update.py --release in a terminal left it saying the old
    version, with a button that would do nothing). A card for a newer release stays; so does none. The record of the
    card is dropped once it is closed. `now` None: the release HEAD has (the bot at its start, C-257: an update from a
    terminal done by a version without C-230 wrote nothing for it). 0 done or nothing to do, 3 the bot runs elsewhere."""
    if bot_elsewhere():
        print(text_.t("update_go.card_not_bot_machine"))
        return NOT_THE_BOT_MACHINE
    if not bot_machine_here():
        return 0
    if go_running():
        return 0  # (a press's go owns its card: mark_pressed marks it when it is through)
    old = last_card()
    if old and now is None:
        now = update.release_in(update.Round())[0]
    if not old or not update.out_of_date(card_state(), now):
        return 0
    try:
        cards.close(old, text_.t("update_go.card_updated_elsewhere", now=now))
    except cards.CardError as e:
        print(text_.t("update_go.old_card_left", old=old, error=e))
        return 1
    try:
        os.remove(os.path.join(state_dir(), "update-card"))
    except OSError:
        pass
    return 0


def mark_stuck(card_id):
    """A press of the 🆕 card `card_id` that did not update: the card keeps no 更新 button. Marked, so a later round
    posts a new card once nothing stops it (11-02 real test: the same card id was never posted again)."""
    d = card_state()
    if card_id and card_id == d.get("id") and not d.get("stuck"):
        try:
            write_card_state(dict(d, stuck=time.time()))
        except OSError:
            pass


def stuck_card():
    return bool(card_state().get("stuck"))


PLUGIN_GO = ("clean",)  # what 更新 takes on by itself (C-61 E3); the rest waits on the card for a person
PLUGIN_STOP = ("unreachable", "broken", "origin", "edits", "engine", "pinned", "interface")  # `update plugin` does not take these either
PLUGIN_PLAIN = {  # why a plugin does not go with 更新, for the card (plugin_plain())
    "unreachable": "update_go.plugin_plain_unreachable",
    "broken": "update_go.plugin_plain_broken",
    "origin": "update_go.plugin_plain_origin",
    "edits": "update_go.plugin_plain_edits",
    "engine": "update_go.plugin_plain_engine",
    "pinned": "update_go.plugin_plain_pinned",
    "interface": "update_go.plugin_plain_interface",
    "test": "update_go.plugin_plain_test",
    "perms": "update_go.plugin_plain_perms",
}
PLUGIN_NEXT = {  # for #setup's Claude, by kind: what can be done (update skill's 插件 section)
    "perms": "update_go.plugin_next_perms",
    "test": "update_go.plugin_next_test",
    "engine": "update_go.plugin_next_engine",
    "pinned": "update_go.plugin_next_pinned",
    "interface": "update_go.plugin_next_interface",
    "edits": "update_go.plugin_next_edits",
    "origin": "update_go.plugin_next_origin",
    "broken": "update_go.plugin_next_broken",
    "unreachable": "update_go.plugin_next_unreachable",
}
FOLLOW_LIMIT = 600   # seconds a machine's plugins get to follow the instance in one go (setup items: later)
MOVES_KEPT = 3       # plugin moves remembered for undo


def offers(fetch=False, deadline=None, backoff=False):
    """[{"p", "tags", "tag", "check"}]: the plugins the instance declares with a source that have newer releases
    (plugin_update: tags newest first; tags None when the source could not be read, kept only when fetched: without
    a fetch, a plugin not looked at yet is not known, not unreachable). check is filled by checked()."""
    try:
        declared = plugin_update.enabled()
    except Exception:
        return []
    out = []
    for p in declared:
        try:
            tags = plugin_update.newer(p, fetch=fetch, deadline=deadline, backoff=backoff)
        except Exception:
            tags = None
        if tags == [] or (tags is None and not fetch):
            continue
        out.append({"p": p, "tags": tags, "tag": tags[0] if tags else None, "check": None})
    return out


def checked(got, engine_version):
    """`got` with each one's check against `engine_version` (the engine this round ends with: it may run the new
    version's own test), as a pinned engine's when it is one (pinned(): E3)."""
    fixed = pinned() if any(o["tag"] and o["check"] is None for o in got) else False
    for o in got:
        if o["tag"] and o["check"] is None:
            try:
                o["check"] = plugin_update.check(o["p"], o["tag"], engine_version, pinned=fixed)
            except Exception as e:
                o["check"] = {"kind": "broken", "kinds": ["broken"], "why": text_.t("update_go.check_error", name=type(e).__name__, error=e),
                              "added": []}
    return got


def card_id_of(tag, got):
    """update-<tag> while no plugin moves (the card U2 posts), else update-<tag>-<hash of what all would move>: the
    same set, the same card (not posted again); another set, a new card (the older closed)."""
    moving = sorted("%s@%s" % (o["p"]["name"], o["tag"]) for o in got if o["tag"])
    if not moving:
        return "update-%s" % tag
    return "update-%s-%s" % (tag, hashlib.sha1(("%s %s" % (tag, " ".join(moving))).encode()).hexdigest()[:8])


def plugin_lines(got):
    """The card's lines for the plugins: each one's move, why it does not go with 更新 when so, its points."""
    out = []
    for o in got:
        p = o["p"]
        if not o["tag"]:
            out.append(text_.t("update_go.plugin_unknown", name=p["name"]))
            continue
        kind = (o["check"] or {}).get("kind", "clean")
        out.append(text_.t("update_go.plugin_line", name=p["name"], version=p["version"], tag=o["tag"], waits="" if kind in PLUGIN_GO else
                                       text_.t("update_go.plugin_waits", why=plugin_plain(kind))))
        try:
            notes = plugin_update.notes(p, o["tags"], update.notes_language())
        except Exception:
            notes = []
        many = len(notes) > 1
        for t, points, _cut in notes[:3]:
            out += [text_.t("update_go.plugin_point", release=text_.t("update_go.plugin_point_release", release=t) if many else "", point=point) for point in points]
        if len(notes) > 3:
            out.append(text_.t("update_go.plugin_more_notes", n=len(notes) - 3))
    return out


def plugin_technical(got):
    out = []
    for o in got:
        c = o["check"] or {}
        out.append(text_.t("update_go.plugin_tech", name=o["p"]["name"], version=o["p"]["version"], tag=o["tag"] or text_.t("update_go.tag_unknown"), kinds=text_.t("update_go.list_sep").join(c.get("kinds") or [c.get("kind") or text_.t("update_go.check_not_done")]), why=text_.t("update_go.plugin_tech_why", why=c["why"]) if c.get("why") else ""))
        out += [text_.t("update_go.plugin_added", added=a) for a in c.get("added") or []]
    return "\n".join(out)


def plugin_ask(got):
    """For #setup's Claude: the plugins that wait for a person, each with what can be done."""
    head = (text_.t("update_go.plugin_ask_head"))
    body = []
    for o in got:
        c = o["check"]
        body.append(text_.t("update_go.plugin_ask_line", name=o["p"]["name"], version=o["p"]["version"], tag=o["tag"], kind=c["kind"], why=c["why"]))
        body += [text_.t("update_go.plugin_added", added=a) for a in c.get("added") or []]
        body.append(text_.t("update_go.plugin_ask_can_do") + text_.t(PLUGIN_NEXT.get(c["kind"], PLUGIN_NEXT["broken"]), name=o["p"]["name"], version=o["tag"]))
    return head + "\n\n" + "\n".join(body)


def push_instance():
    """The instance's new commit pushed now (under its own lock), so the other machines can follow it: "" when
    pushed or nothing to push, else why (the sync pushes it within its next round)."""
    inst = config.instance_dir()
    if not inst:
        return text_.t("update_go.no_instance")
    repo = sync.Repo(inst)
    try:
        with sync.locked(repo):
            ok, why = sync.push(repo)
    except sync.Busy as e:
        return str(e)
    return "" if ok else why or text_.t("update_go.push_failed")


def moves_path():
    return os.path.join(state_dir(), "plugin-moves.json")


def plugin_moves():
    """[{at, mark, from, to}], oldest first: the plugin moves an update made here (mark: the engine's before-mark of
    the same go, None when only plugins moved), for undo."""
    try:
        with open(moves_path()) as f:
            got = json.load(f)
        return [m for m in got if isinstance(m, dict) and isinstance(m.get("from"), dict)] if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def write_moves(moves):
    os.makedirs(state_dir(), exist_ok=True)
    with open(moves_path() + ".tmp", "w") as f:
        json.dump(moves[-MOVES_KEPT:], f, ensure_ascii=False)
    os.replace(moves_path() + ".tmp", moves_path())


def note_move(mark, was, now):
    try:
        write_moves(plugin_moves() + [{"at": time.time(), "mark": mark, "from": was, "to": now}])
    except OSError:  # moved all the same: undo then says it has nothing of theirs to go back from
        pass


def move_plugins(todo, mark=None, deadline=None):
    """Each of `todo` (offers with a clean check) moved to its tag here, in the order their requires give, one whose
    required one did not move left as it is; then the instance's versions set once and pushed (the other machines
    follow it). The instance not written: every one moved goes back, or the next round's follow would. (lines,
    moved {name: (was, tag)}): a line per plugin for the card."""
    by = dict((o["p"]["name"], o) for o in todo)
    names = plugin_update.order(list(by))
    lines, moved, failed = [], {}, []
    for n in names:
        if n in plugin_update.blocked_by(failed, names):
            failed.append(n)
            lines.append(text_.t("update_go.move_blocked", name=n))
            continue
        o = by[n]
        try:
            ok, why = plugin_update.switch(o["p"], o["tag"], deadline=deadline)
        except Exception as e:
            ok, why = False, "%s: %s" % (type(e).__name__, e)
        if ok:
            moved[n] = (o["p"]["version"], o["tag"])
            lines.append(text_.t("update_go.move_ok", name=n, version=o["p"]["version"], tag=o["tag"], note=text_.t("update_go.paren_why", why=why) if why else ""))
        else:
            failed.append(n)
            lines.append(text_.t("update_go.move_failed", name=n, version=o["p"]["version"], why=why))
    if not moved:
        return lines, moved
    ok, why = plugin_update.set_versions(dict((n, t) for n, (_, t) in moved.items()))
    if not ok:
        for n, (was, tag) in moved.items():
            plugin_update.switch(dict(by[n]["p"], version=tag), was)
        lines = [l for l in lines if not l.startswith("✅")] + [
            text_.t("update_go.move_put_back", name=n, was=was, why=why) for n, (was, _) in sorted(moved.items())]
        return lines, {}
    note_move(mark, dict((n, w) for n, (w, _) in moved.items()), dict((n, t) for n, (_, t) in moved.items()))
    unpushed = push_instance()
    if unpushed:
        lines.append(text_.t("update_go.move_unpushed", unpushed=unpushed))
    return lines, moved


def plugins_step(version, d):
    """go's 換插件 step (the bot's machine: the others follow the instance, lead_others). (code, lines): None when no
    plugin has anything newer."""
    if not bot_machine_here():
        return None, []
    got = checked(offers(fetch=True, deadline=time.time() + FOLLOW_LIMIT), version)
    if not got:
        return None, []
    todo = [o for o in got if o["tag"] and o["check"]["kind"] in PLUGIN_GO]
    lines = []
    for o in got:
        if o not in todo:
            lines.append(text_.t("update_go.step_plugin_waits", name=o["p"]["name"], why=text_.t("update_go.step_plugin_unknown") if not o["tag"] else text_.t("update_go.step_plugin_not_moved", tag=o["tag"], why=plugin_plain(o["check"]["kind"]))))
    mark = update.BEFORE % version if not d.get("only_plugins") and (update.BEFORE % version) in update.befores() else None
    moved_lines, _ = move_plugins(todo, mark, time.time() + FOLLOW_LIMIT) if todo else ([], {})
    d["waiting"] = [o for o in got if o not in todo and o["tag"]]
    return 0, moved_lines + lines


def follow_here():
    with go_lock() as held:
        if not held:
            print("❌ " + busy())
            return 1
        return _follow_here()


def _follow_here():
    """altention update follow: this machine's instance pulled (as the sync does), then each plugin it should have
    taken to the instance's version (plugin_update.follow). lead_others runs it on each other machine after its
    engine; every update round does the same (plugins_round)."""
    inst = config.instance_dir()
    if inst:
        repo = sync.Repo(inst)
        try:
            with sync.locked(repo):
                code, note, held = sync.update_instance(repo)
            if code or held:
                print(text_.t("update_go.follow_not_pulled", why=held or note))
        except sync.Busy as e:
            print(text_.t("update_go.follow_not_pulled", why=e))
    got = plugin_update.follow(deadline=time.time() + FOLLOW_LIMIT)
    for n, ok, why in got:
        print((text_.t("update_go.follow_ok") if ok else text_.t("update_go.follow_failed")) % (n, why or text_.t("update_go.follow_moved")))
    if not got:
        print(text_.t("update_go.follow_all_there"))
    return 0 if all(ok for _, ok, _ in got) else 1


def plugins_round(deadline, tell=None):
    """update.py's every round, after the engine (its git lock let go): this machine's plugins follow the instance;
    on the bot's machine, plugins that update by themselves ("release") and can go move, a notice in #update says
    so, and the others with a newer release get the 🆕 card (posted only when what it offers changed). `tell`: the
    engine release update.py's notify left for this card (one card a round, manager 2026-10-20); told, a line
    update.TOLD + tag says so (else update.py tells it the old way). Not while a go runs (it moves plugins itself).
    [words] for the round's line."""
    os.makedirs(state_dir(), exist_ok=True)
    lock = open(os.path.join(state_dir(), "update-go.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return [text_.t("update_go.round_busy")]
    said = []
    try:
        for n, ok, why in plugin_update.follow(deadline=deadline, backoff=True):  # a round: a silent source waits
            said.append(text_.t("update_go.round_follow", name=n, result=text_.t("update_go.round_caught_up") if ok else text_.t("update_go.round_not_caught_up", why=why)))
        said += catalog_look(deadline)
        if not bot_machine_here():
            if tell:
                with redirect_out():
                    code = new_card(tell)
                if code == NOT_THE_BOT_MACHINE:  # the bot's machine tells it (U5)
                    said.append(update.TOLD + tell)
            return said
        said += catalog_news()
        now = update.release_in(update.Round())[0]
        got = offers(fetch=True, deadline=deadline, backoff=True)
        auto = checked([o for o in got if o["tag"] and o["p"]["update"] == "release"], now)
        go_now = [o for o in auto if o["check"]["kind"] in PLUGIN_GO]
        if go_now:
            lines, moved = move_plugins(go_now, None, deadline)
            said += [l.lstrip("✅❌ ") for l in lines]
            if moved:
                update.send(text_.t("update_go.round_moved", moves=text_.t("update_go.list_sep").join("%s %s → %s" % (n, w, t) for n, (w, t) in sorted(moved.items()))))
        if tell or any(o not in go_now and o["tag"] for o in got) or stuck_card():
            tag = tell or available_tag() or now
            if tag:
                with redirect_out() as out:
                    code = new_card(tag, if_new=not tell)
                if tell and code == 0:
                    said.append(update.TOLD + tell)
                elif not tell:
                    said.append(text_.t("update_go.round_new") + " ".join(out.getvalue().split())[:160])
        return said
    finally:
        lock.close()


CATALOG_LIMIT = 90  # seconds of a round the official plugin list may take (it looks once a day; mostly nothing)


def catalog_look(deadline):
    """The official plugin list looked at when due (catalog.refresh, C-81), on every machine: [words] for the
    round's line when it looked (an unchanged list says nothing). Never raises."""
    try:
        state, words = catalog.refresh(deadline=min(deadline, time.time() + CATALOG_LIMIT))
    except Exception as e:  # the list is a convenience: the round goes on
        return [text_.t("update_go.catalog_error", name=type(e).__name__, error=str(e)[:120])]
    return [words] if words and state != "same" else []


def catalog_news():
    """On the bot's machine: the official list's plugins not told yet, one line in #update (catalog.news); [words]
    for the round's line. Never raises."""
    try:
        named = set((config.settings().get("plugins") or {}).keys())
        new = catalog.news(named)
        if not new:
            return []
        if update.send(catalog.news_text(new)):
            catalog.mark_told(n for n, _ in new)
            return [text_.t("update_go.catalog_new_told", names=text_.t("update_go.list_sep").join(n for n, _ in new))]
        return [text_.t("update_go.catalog_new_unsent", names=text_.t("update_go.list_sep").join(n for n, _ in new))]
    except Exception as e:
        return [text_.t("update_go.catalog_news_error", name=type(e).__name__, error=str(e)[:120])]


def available_tag():
    """The engine's release update.py saw and did not take (notify: update-available), else None."""
    try:
        with open(os.path.join(state_dir(), "update-available")) as f:
            tag = json.load(f).get("tag")
        return tag if isinstance(tag, str) and update.RELEASE_TAG.match(tag) else None
    except (OSError, ValueError, AttributeError):
        return None


class redirect_out(object):
    """with redirect_out() as out: what is printed inside kept in `out` (a StringIO), not on stdout."""

    def __enter__(self):
        self.was, self.out = sys.stdout, io.StringIO()
        sys.stdout = self.out
        return self.out

    def __exit__(self, *exc):
        sys.stdout = self.was
        return False


def one_plugin(name, version, anyway=False, hooks_ok=False):
    with go_lock() as held:
        if not held:
            print(busy())
            return 1
        return _one_plugin(name, version, anyway, hooks_ok)


def _one_plugin(name, version, anyway=False, hooks_ok=False):
    """altention update plugin <name> <vX>: one plugin moved, once the person saw what it brings (Claude asks first:
    perms is theirs to say, decision 4; a failed test only with --anyway, manager 2026-10-20). The bot's machine
    only (it writes the instance's version); the others follow it."""
    if not bot_machine_here():
        print(text_.t("update_go.one_not_bot_machine"))
        return 2
    p = next((x for x in plugin_update.enabled() if x["name"] == name), None)
    if p is None:
        print(text_.t("update_go.one_unknown", name=name))
        return 1
    if p["version"] == version:
        print(text_.t("update_go.one_already", name=name, version=version))
        return 0
    plugin_update.newer(p, fetch=True, deadline=time.time() + FOLLOW_LIMIT)
    c = plugin_update.check(p, version, update.release_in(update.Round())[0], pinned=pinned())
    if c["kind"] in PLUGIN_STOP:
        print(text_.t("update_go.one_stopped", name=name, version=version, plain=plugin_plain(c["kind"]), why=c["why"]))
        return 1
    if "test" in c["kinds"] and not anyway:
        print(text_.t("update_go.one_test_failed", name=name, version=version, why=c["why"]))
        return 1
    if c.get("watchers") and not hooks_ok:  # seeing the conversations is asked on its own (manager 11-02, 6b)
        print(text_.t("update_go.one_watchers", name=name, version=version, watchers=text_.t("update_go.list_sep").join(c["watchers"]), current=p["version"]))
        return 1
    ok, said = plugin_update.switch(p, version, deadline=time.time() + FOLLOW_LIMIT)
    if not ok:
        print(text_.t("update_go.one_switch_failed", name=name, version=version, why=said))
        return 1
    ok, why = plugin_update.set_versions({name: version})
    if not ok:
        plugin_update.switch(dict(p, version=version), p["version"])
        print(text_.t("update_go.one_put_back", name=name, version=p["version"], why=why))
        return 1
    note_move(None, {name: p["version"]}, {name: version})
    unpushed = push_instance()
    print(text_.t("update_go.one_moved", name=name, version=version, note=text_.t("update_go.paren_note", note=said) if said else "", others=text_.t("update_go.others_follow") if not unpushed else text_.t("update_go.others_unpushed", unpushed=unpushed)))
    return install_after(name, version, c) if c.get("added") else 0


def install_after(name, version, c):
    """A plugin moved to a version that does more here (its 「多了」 lines: hooks, schedules, a rewrite, skills,
    channels): install run here at once, so they are in place, said as it went (manager 11-02, 6b); each other
    machine it runs on named with the line that puts them in there (core.auto_apply never writes: a person runs it).
    0 when the install here went through."""
    code, out = step("install")
    if code == 0:
        print(text_.t("update_go.install_done", added=text_.t("update_go.clause_sep").join(c["added"])[:300]))
    elif code == 2:  # done, with things left to a person (go's steps and standby read 2 so too)
        print(text_.t("update_go.install_done_todo", added=text_.t("update_go.clause_sep").join(c["added"])[:300], output="\n".join((out or "").strip().splitlines()[-8:])))
    else:
        print(text_.t("update_go.install_failed", code=code, output="\n".join((out or "").strip().splitlines()[-8:])))
    there = []
    try:
        entry = (config.settings().get("plugins") or {}).get(name) or {}
        d = plugin.load(os.path.join(plugin_update.folder_of(name), "plugin.json"))
        there = [m for m in plugin.machines_for(name, entry, d) if m != config.this_machine()]
    except Exception as e:  # the list is the person's to read: say it was not worked out, not that there is none
        print(text_.t("update_go.install_others_unknown", name=name, error=e))
    if there:
        print(text_.t("update_go.install_others", version=version, lines="\n".join(
            text_.t("update_go.install_other_line", machine=m) for m in there)))
    return 0 if code in (0, 2) else 1


def undo_plugins(move):
    """The plugins of one recorded move taken back to where they were (switch, then the instance's versions);
    words for the person."""
    by = dict((p["name"], p) for p in plugin_update.enabled())
    back, kept = {}, []
    for n, was in sorted(move["from"].items()):
        p = by.get(n)
        if p is None or p["version"] != move["to"].get(n):
            kept.append(text_.t("update_go.undo_kept_changed", name=n, version=move["to"].get(n)))
            continue
        ok, why = plugin_update.switch(p, was)
        if ok:
            back[n] = was
        else:
            kept.append(text_.t("update_go.undo_kept_why", name=n, why=why))
    if back:
        ok, why = plugin_update.set_versions(back)
        if not ok:
            for n, was in back.items():
                plugin_update.switch(dict(by[n], version=was), move["to"][n])
            return text_.t("update_go.undo_plugins_failed", why=why)
        push_instance()
    write_moves([m for m in plugin_moves() if m != move])
    return "%s%s" % (text_.t("update_go.undo_plugins_back", plugins=text_.t("update_go.list_sep").join("%s %s" % kv for kv in sorted(back.items()))) if back else "",
                     text_.t("update_go.undo_plugins_kept", plugins=text_.t("update_go.list_sep").join(kept)) if kept else "")


def aside(version):
    """altention update aside <v>: the files not tracked here that have the name of one `version` adds (the check's
    "untracked", nothing else) renamed to <name>.mine beside them, <name>.mine.2 and on when that is taken (never
    over anything, nor onto a name the release adds), so go can put the release's in (C-66, manager 2026-10-20;
    asked first: Claude does). Their contents are not touched."""
    repo = sync.Repo(engine())
    with git_lock(repo) as lock:
        if lock.fd is None:
            print(text_.t("update_go.busy_files"))
            return 1
        repo.lock_fd = lock.fd
        head = repo.git("rev-parse", "HEAD", timeout=20).stdout.strip()
        up = repo.git("rev-parse", "-q", "--verify", "%s^{commit}" % version, timeout=20).stdout.strip()
        if not up:  # not fetched here yet (the 🆕 came from another round): fetched now, nothing else
            repo.git("fetch", "-q", "--tags")
            up = repo.git("rev-parse", "-q", "--verify", "%s^{commit}" % version, timeout=20).stdout.strip()
        if not head or not up:
            print(text_.t("update_go.aside_no_version", version=version))
            return 1
        loose = in_the_way(repo, head, up)
        if not loose:
            print(text_.t("update_go.aside_nothing", version=version))
            return 0
        added = set(lines(repo.git("ls-tree", "-r", "--name-only", up, timeout=60)))
        eng, moved = engine(), []
        for rel in loose:
            src = os.path.join(eng, rel)
            n, new = 1, rel + ".mine"
            while os.path.lexists(os.path.join(eng, new)) or new in added:
                n += 1
                new = "%s.mine.%d" % (rel, n)
            try:
                os.rename(src, os.path.join(eng, new))  # a name nothing has (looked at just above, under the lock)
            except OSError as e:
                print(text_.t("update_go.aside_rename_failed", path=rel, error=e, done=(text_.t("update_go.aside_renamed_so_far", moves=text_.t("update_go.list_sep").join("%s → %s" % m for m in moved))) if moved
                                                 else text_.t("update_go.nothing_changed")))
                return 1
            moved.append((rel, new))
    print(text_.t("update_go.aside_done", moves=text_.t("update_go.list_sep").join("%s → %s" % m for m in moved), version=version))
    return 0


def save(version):
    """altention update save <v>: the edits not committed kept as one commit, "local edits before <v>" (owner
    2026-10-19, decision 4: asked once first, by Claude), so go can take them on top of the release. Only files
    git tracks; nothing else touched."""
    repo = sync.Repo(engine())
    with git_lock(repo) as lock:
        if lock.fd is None:
            print(text_.t("update_go.busy_edits"))
            return 1
        repo.lock_fd = lock.fd
        if repo.git("symbolic-ref", "-q", "HEAD", timeout=20).returncode != 0:
            print(text_.t("update_go.save_detached"))
            return 1
        edits = repo.git("status", "--porcelain", "--untracked-files=no", timeout=60)
        files = [l[3:].split(" -> ")[-1] for l in edits.stdout.splitlines() if l.strip()]
        if edits.returncode != 0:
            print(text_.t("update_go.save_status_failed", error=edits.stderr.strip()[:200]))
            return 1
        if not files:
            print(text_.t("update_go.save_nothing"))
            return 0
        r = repo.git(*(sync.ident_args(repo) + ["commit", "-q", "-a", "-m", "local edits before %s" % version]), timeout=120)
        if r.returncode != 0:
            print(text_.t("update_go.save_failed", error=(r.stderr.strip() or r.stdout.strip())[:300]))
            return 1
    print(text_.t("update_go.save_done", files=named(files), version=version))
    return 0


def undo():
    with go_lock() as held:
        if not held:
            print(busy())
            return 1
        return _undo()


def _undo():
    """altention update undo: back to the newest altention/before-vX mark (made just before a move to a release),
    only from where that move went (anything since would be lost: refused, said) and only when the engine does not
    update by itself (release or branch would take it again next round: said what to do first). reset --keep: edits
    not committed stay, or nothing moves. Then as after any move: the bot's restart flag or its packages, install.sh.
    Plugins (C-61 E3): the plugins that go moved with that mark go back too; when the last update moved plugins only
    (after the newest mark), only those go back."""
    moves = plugin_moves()
    last = moves[-1] if moves else None
    if last and last.get("mark") is None and last.get("at", 0) > max(
            [r.get("at") or 0 for r in update.befores().values() if isinstance(r, dict)] or [0]):
        by = dict((p["name"], p) for p in plugin_update.enabled())
        auto = sorted(n for n in last["from"] if (by.get(n) or {}).get("update") == "release")
        if auto:
            print(text_.t("update_go.undo_plugin_auto", names=text_.t("update_go.list_sep").join(auto), name=auto[0]))
            return 1
        print(undo_plugins(last))
        return 0
    mode = update.update_mode()[0]
    if mode in ("release", "branch"):
        print(text_.t("update_go.undo_engine_auto"))
        return 1
    repo = sync.Repo(engine())
    with git_lock(repo) as lock:
        if lock.fd is None:
            print(text_.t("update_go.busy"))
            return 1
        repo.lock_fd = lock.fd
        rnd = update.Round()
        rnd.lock = lock.f
        marks, there = update.befores(), set(repo.git("tag", "-l", update.BEFORE % "v*", timeout=20).stdout.split())
        known = sorted((update.vtuple(n[len(update.BEFORE % ""):]), n) for n in marks if n in there
                       and update.RELEASE_TAG.match(n[len(update.BEFORE % ""):]))
        if not known:
            print(text_.t("update_go.undo_no_mark", before_kept=update.BEFORE_KEPT))
            return 1
        name = known[-1][1]
        rec = marks[name]
        head = repo.git("rev-parse", "HEAD", timeout=20).stdout.strip()
        if repo.git("symbolic-ref", "-q", "HEAD", timeout=20).returncode != 0:
            print(text_.t("update_go.undo_detached"))
            return 1
        if head != rec.get("after"):
            print(text_.t("update_go.undo_moved_since", name=name, after=str(rec.get("after"))[:12], head=head[:12]))
            return 1
        restored = ""
        if not botmove.reads_new(name, engine()):  # C-110 (manager 2026-11-03, A): that version reads the bot's old
            # settings file alone: written back first, read back; not written, not gone back to
            ok, restored = botmove.restore_old()
            if not ok:
                print(text_.t("update_go.undo_restore_failed", restored=restored))
                return 1
        repo.git("update-index", "-q", "--refresh", timeout=60)  # a file rewritten as it was is no edit (stat only)
        r = repo.git("reset", "-q", "--keep", name, timeout=120)
        if r.returncode != 0:
            print(text_.t("update_go.undo_reset_failed", error=(r.stderr.strip() or r.stdout.strip())[:300]))
            return 1
        back = update.release_in(rnd)[0]
        update.drop_before(rnd, name)
        restart = update.after_move(rnd, head, rec["before"])
    update.install_pending()
    code, out = run([os.path.join(engine(), "install.sh")], "install", holder_env())
    print(text_.t("update_go.undo_done", version=text_.t("update_go.paren_version", version=back) if back else "", restart=text_.t("update_go.undo_restart") if restart else "", restored=restored, install="" if code in (0, 2) else text_.t("update_go.undo_install_failed", why=last_line(out)), plugins=undo_plugins(last) if last and last.get("mark") == name else ""))
    return 0


def copy_path(version):
    return os.path.join(work_dir(), "engine-%s" % version)


def copy_record_path():
    return os.path.join(state_dir(), "update-copy.json")


def in_copy(path, *args, timeout=300, env=None):
    try:
        return subprocess.run(["git", "-C", path] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              env=dict(os.environ, GIT_EDITOR="true", **(env or {})))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", text_.t("update_go.git_timeout", command=args[0], timeout=timeout))


def remove_copy(repo, path, version):
    """The copy of `version` removed, and its record. Only the folder copy_path(version) is ever removed: a record
    that names another (edited by hand, broken) has nothing deleted (#code-review of ea426b3). True when removed."""
    if os.path.realpath(path) != os.path.realpath(copy_path(version)):
        print(text_.t("update_go.copy_elsewhere_kept", path=path, expected=copy_path(version)))
        return False
    if os.path.isdir(path):
        in_copy(path, "rebase", "--abort")
        repo.git("worktree", "remove", "--force", path, timeout=120)
        shutil.rmtree(path, ignore_errors=True)
    repo.git("worktree", "prune", timeout=60)
    try:
        os.remove(copy_record_path())
    except OSError:
        pass
    return True


def stuck_in(path):
    return lines(in_copy(path, "diff", "--name-only", "--diff-filter=U"))


def make_copy(version):
    """A copy of the engine under #setup's folder (U4; M0: #setup's Claude edits there without asking), this
    machine's commits being put on top of `version` and stopped where they meet it, for Claude to merge and
    `apply` to take. (path, the files to merge), or (None, why). Never touches the engine's own tree or branch."""
    repo = sync.Repo(engine())
    with git_lock(repo) as lock:
        if lock.fd is None:
            return None, text_.t("update_go.lock_held")
        repo.lock_fd = lock.fd
        path = copy_path(version)
        remove_copy(repo, path, version)
        os.makedirs(work_dir(), exist_ok=True)
        head = repo.git("rev-parse", "HEAD", timeout=20).stdout.strip()
        up = repo.git("rev-parse", "-q", "--verify", "%s^{commit}" % version, timeout=20).stdout.strip()
        r = repo.git("worktree", "add", "-q", "--detach", path, head, timeout=120)
        if r.returncode != 0 or not up:
            return None, text_.t("update_go.copy_failed", error=(r.stderr.strip() or text_.t("update_go.cannot_read_version", version=version))[:200])
        in_copy(path, *(sync.ident_args(repo) + ["rebase", "-q", up]))
        with open(copy_record_path() + ".tmp", "w") as f:
            json.dump({"version": version, "path": path, "head": head, "up": up, "at": time.time()}, f)
        os.replace(copy_record_path() + ".tmp", copy_record_path())
        return path, stuck_in(path)


def rebasing(path):
    p = in_copy(path, "rev-parse", "--git-path", "rebase-merge").stdout.strip()
    return bool(p) and os.path.isdir(p if os.path.isabs(p) else os.path.join(path, p))


MARKERS = re.compile(r"^(<{7}|>{7})( |$)", re.M)


def apply(version):
    """altention update apply <v>: the copy Claude merged (make_copy), once the person agreed, taken: what is
    merged goes on, a commit whose part is not merged yet says the next files; when all of it is on `version`,
    checked (syntax, load) as update.py checks, marked (before-vX) and taken with reset --keep, the copy removed,
    then the rest of go (install, reconcile, doctor; on the card when on the bot's machine). Under go's own lock:
    a button pressed meanwhile waits its turn."""
    os.makedirs(state_dir(), exist_ok=True)
    lock = open(os.path.join(state_dir(), "update-go.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        print(text_.t("update_go.apply_busy"))
        return 1
    try:
        return applied(version)
    finally:
        lock.close()


def applied(version):
    try:
        with open(copy_record_path()) as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    path = rec.get("path")
    if rec.get("version") != version or not path or not os.path.isdir(path):
        print(text_.t("update_go.apply_no_copy", version=version))
        return 1
    if os.path.realpath(path) != os.path.realpath(copy_path(version)):  # a record edited or broken: nothing taken from there
        print(text_.t("update_go.apply_copy_elsewhere", path=path, expected=copy_path(version), version=version))
        return 1
    repo = sync.Repo(engine())
    with git_lock(repo) as lock:
        if lock.fd is None:
            print(text_.t("update_go.busy"))
            return 1
        repo.lock_fd = lock.fd
        rnd = update.Round()
        rnd.lock = lock.f
        head = repo.git("rev-parse", "HEAD", timeout=20).stdout.strip()
        if head != rec.get("head"):
            remove_copy(repo, path, version)
            print(text_.t("update_go.apply_moved_since", version=version))
            return 1
        while rebasing(path):
            left = []
            for name in stuck_in(path):
                try:
                    with open(os.path.join(path, name), errors="replace") as f:
                        if MARKERS.search(f.read()):
                            left.append(name)
                except OSError:
                    pass  # deleted on purpose: add -A takes that
            if left:
                print(text_.t("update_go.apply_markers_left", files=text_.t("update_go.list_sep").join(left)))
                return 1
            in_copy(path, "add", "-A")
            r = in_copy(path, *(sync.ident_args(repo) + ["rebase", "--continue"]))
            if r.returncode != 0 and rebasing(path) and not stuck_in(path) \
                    and in_copy(path, "diff", "--cached", "--quiet").returncode == 0:
                r = in_copy(path, "rebase", "--skip")  # merged to what the new version has already: nothing left of it
            if rebasing(path) and stuck_in(path):
                print(text_.t("update_go.apply_next_part", files=text_.t("update_go.list_sep").join(stuck_in(path))))
                return 1
            if r.returncode != 0 and rebasing(path):
                print(text_.t("update_go.apply_rebase_failed", error=(r.stderr.strip() or r.stdout.strip())[:300]))
                return 1
        if lines(in_copy(path, "status", "--porcelain")):  # changed after its commits were made: a fix after a
            # failed check (#code-review-2 of ea426b3; manager: amend), taken into the last one, then checked
            in_copy(path, "add", "-A")
            on_release = in_copy(path, "rev-parse", "HEAD").stdout.strip() == rec.get("up")  # all of it merged down to
            # the release (skipped): the release's own commit is never amended, the fix goes on top (#code-review of 1cb4b97)
            r = in_copy(path, *(sync.ident_args(repo) + (["commit", "-q", "-m", "local edits merged into %s" % version]
                                                         if on_release else ["commit", "-q", "--amend", "--no-edit"])))
            if r.returncode != 0:
                print(text_.t("update_go.apply_commit_failed", error=(r.stderr.strip() or r.stdout.strip())[:300]))
                return 1
        new = in_copy(path, "rev-parse", "HEAD").stdout.strip()
        up = rec.get("up")
        if not new or in_copy(path, "merge-base", "--is-ancestor", up, new).returncode != 0:
            print(text_.t("update_go.apply_not_on_release", version=version))
            return 1
        changed = lines(repo.git("diff", "--name-only", "--diff-filter=d", head, new, timeout=60))
        why = update.check_tree(rnd, new, sorted(set(changed) | set(update.ALWAYS)))
        if why:
            print(text_.t("update_go.apply_check_failed", why=why))
            return 1
        start = update.release_in(rnd)[0]
        before = update.mark_before(rnd, head, version)
        repo.git("update-index", "-q", "--refresh", timeout=60)  # a file rewritten as it was is no edit (stat only)
        r = repo.git("reset", "-q", "--keep", new, timeout=120)
        if r.returncode != 0:
            update.drop_before(rnd, before)
            print(text_.t("update_go.apply_reset_failed", error=(r.stderr.strip() or r.stdout.strip())[:300]))
            return 1
        update.note_after(before, head, new)
        update.after_move(rnd, head, new)
        remove_copy(repo, path, version)
    update.install_pending()
    card_id = "update-%s" % version if bot_machine_here() else None
    write_progress({"card": card_id, "asked": version, "tag": version, "start": start, "done": ["update"], "notes": [],
                    "first": text_.t("update_go.apply_first"), "newer": "", "at": time.time()})
    return go_on(Say(card_id), version, card_id)


def main(argv):
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    if argv[:1] == ["check"] and set(argv[1:]) <= {"--json"}:
        f = check()
        if "--json" in argv:
            print(json.dumps(f, ensure_ascii=False, indent=1))
        else:
            print(plain_words(f["kind"]))
            print(technical(f))
        return 0 if f["kind"] in GO_KINDS + ("none",) else 1
    if argv[:1] == ["card"] and len(argv) == 2 and update.RELEASE_TAG.match(argv[1]):
        return new_card(argv[1])
    if argv[:1] == ["settle"] and len(argv) == 2 and update.RELEASE_TAG.match(argv[1]):
        return settle(argv[1])
    if argv == ["settle"]:
        return settle()
    if argv[:1] == ["aside"] and len(argv) == 2 and update.RELEASE_TAG.match(argv[1]):
        return aside(argv[1])
    if argv[:1] == ["save"] and len(argv) == 2 and update.RELEASE_TAG.match(argv[1]):
        return save(argv[1])
    if argv == ["undo"]:
        return undo()
    if argv[:1] == ["plugin"] and 3 <= len(argv) <= 5 and update.RELEASE_TAG.match(argv[2]) and \
            set(argv[3:]) <= {"--anyway", "--hooks-ok"} and len(set(argv[3:])) == len(argv[3:]):
        return one_plugin(argv[1], argv[2], anyway="--anyway" in argv[3:], hooks_ok="--hooks-ok" in argv[3:])
    if argv == ["follow"]:
        return follow_here()
    if argv[:1] == ["plugins-round"] and len(argv) in (2, 4) and argv[1].isdigit() and (
            len(argv) == 2 or (argv[2] == "--tell" and update.RELEASE_TAG.match(argv[3]))):
        for line in plugins_round(int(argv[1]), argv[3] if len(argv) == 4 else None):
            print(line)
        return 0
    if argv[:1] == ["apply"] and len(argv) == 2 and update.RELEASE_TAG.match(argv[1]):
        return apply(argv[1])
    if argv[:1] == ["go"] and len(argv) >= 2 and update.RELEASE_TAG.match(argv[1]):
        rest, card_id, after = argv[2:], None, False
        while rest:
            if rest[0] == "--card" and len(rest) >= 2 and cards.ID.match(rest[1]):
                card_id, rest = rest[1], rest[2:]
            elif rest[0] == "--after-move":
                after, rest = True, rest[1:]
            else:
                break
        if not rest:
            if card_id and not bot_machine_here():
                print(text_.t("update_go.main_card_not_bot"))
                return 2
            return go(argv[1], card_id, after)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
