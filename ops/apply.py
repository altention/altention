#!/usr/bin/env python3
"""Make machines match the instance (stage 3a.8): on each, update the engine and the instance, install what the
plugins on it need and write the crontab and the hooks: both through the one installer, install.sh (3a.9), so a
machine set up by hand and one set up from here go the same way.

  python3 ops/apply.py host-a                 # one machine
  python3 ops/apply.py all                    # every machine
  python3 ops/apply.py all --dry-run          # what each would change; nothing updated, installed or written
  python3 ops/apply.py host-b --force-move    # see "single-machine plugins" below
  python3 ops/apply.py mac --allow-time chatlog/sync   # passed on to plugins.py apply there (a line's time changed)
  python3 ops/apply.py lap --moved-from ~/old-engine   # the engine moved and its old folder is gone: its lines go too
  python3 ops/apply.py lap --take-refused     # the engine even past update.py's check (see below)

Where each plugin runs comes from plugin.json and the instance's plugins.json (ops/plugins.py show). A machine where
that cannot be worked out is left alone and said (exit 1); the other machines are done (manager 2026-10-06).

Single-machine plugins (machines: one, and the bot): the machine itself is asked first (plugins.py held); one it
holds already is not a move and nobody else is asked; if it cannot be read, the machine is not done. A plugin it is
to get anew is added only once every other machine on the list has been read to hold none of its lines; machines
that lose one are done first, so their lines go before. Another machine that cannot be reached or read counts as
still holding it: the plugin is not added, and it is said. --force-move adds it anyway, and says the other machine
may still be running it (manager 2026-10-06).

A machine the bot has left (its supervisor lines still there, plugins.py held says "bot") has the bot stopped first
(dcbot/uninstall.sh), then plugins.py apply takes the two lines out (their item's own "on" leaves the
machine out: "elsewhere"). A state/stop someone put there (SUPERVISOR-RESCUE.md) is never removed: the supervisor is
not started, every other step is done, and the exit status is 3. A todo of the installer (a token missing, a file in
a link's place) makes it 2. 1 (something failed) comes before 2, 2 before 3.

--dry-run asks every machine what it holds now and assumes nothing done: in a move, the machine that is to get the
plugin shows "別台還有" (exit 1) until the run for real has taken it off the other one.

Update the controlling machine first: apply.py waits for the installer's last line (ok core.done), which an older
engine on the other machine may not print; it stops there, writing nothing (manager 2026-10-06).

The engine is updated with its own altention/update.py (C-57 U5): --release (the newest release), or a plain round when
the instance's core.update is branch (the branch, as the machines that follow it expect); behind the same syntax and
load check as every update, a refused one not taken (the machine stops there, said). The git lock held meanwhile (exit
75): tried again for about 2 minutes, then that machine stops, saying its engine did not move. --take-refused takes it
anyway, through home-pull --take-refused as before (the way out when that check is wrong; docs/gotchas.md); so does an
engine too old to have update.py.

The instance is updated with `ops/instance.py pull --take-refused`: past the settings check the sync holds a broken
upstream back with (the way out when that check is wrong; docs/gotchas.md), as the engine is with home-pull's.

Any step that fails stops that machine there and names the step; plugins.py apply --write runs only after every step
before it went through.
"""
import json
import os
import re
import subprocess
import sys
import time

from common import engine_on, inventory, run_on

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from altention import config, plugin, text as alt_text  # noqa: E402
import plugins  # noqa: E402

def engine_origin():
    """Where this machine's engine comes from (its origin), for a machine that has none yet. A machine that has one
    keeps its own origin: apply never rewrites it (a fork's or a private copy's stays as it is)."""
    r = subprocess.run(["git", "-C", os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "remote", "get-url",
                        "origin"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True)
    return r.stdout.strip()


def instance_origin():
    """This machine's instance's origin when another machine can reach it too (a URL, or user@host:path; not file://,
    a folder of this machine's like /srv/…), else ""."""
    try:
        inst = config.instance_dir()
    except Exception:
        return ""
    if not inst:
        return ""
    r = subprocess.run(["git", "-C", inst, "remote", "get-url", "origin"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, universal_newlines=True)
    url = r.stdout.strip()
    return url if r.returncode == 0 and re.match(r"^([a-z][a-z0-9+.-]*://|[^/\s]+@[^/\s]+:)", url) \
        and not url.lower().startswith("file:") else ""


def join_from(inv):
    """The instance a machine joins: the list's instance.repo, else this machine's instance's origin (C-84: a list
    without instance.repo left the other machines' instance as it was); "" when neither."""
    return (inv.get("instance") or {}).get("repo") or instance_origin()


JOINED_NOW = "ALT-INSTANCE-JOINED"  # ops/instance.py join's line when it cloned the instance just now
JOINED = "joined.json"  # in apply's own state folder: {machine: {"at", "url"}}, read by doctor (instance.joined-by-apply)


def joined_in(out):
    """([url], the output without those lines): instance.py join's ALT-INSTANCE-JOINED lines as they reach apply,
    indented by the remote script's step() (#code-review of 0b99680)."""
    lines = out.splitlines()
    found = [l.strip()[len(JOINED_NOW) + 1:].strip() for l in lines if l.strip().startswith(JOINED_NOW + " ")]
    return found, "\n".join(l for l in lines if not l.strip().startswith(JOINED_NOW + " "))


def joined_path():
    return os.path.join(os.path.expanduser("~/.local/state/altention"), "apply", JOINED)


def note_joined(machine, url, now=None):
    """Write down that apply joined `machine` to the instance at `url` just now; never fails apply."""
    path = joined_path()
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    d[machine] = {"at": time.time() if now is None else now, "url": url}
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def clone_from(inv):
    """Where a machine without an engine clones it from: the instance's engine_repo when it names one, else this
    engine's origin; "" when neither."""
    return (inv.get("instance") or {}).get("engine_repo") or engine_origin()



SCRIPT = r'''
H={engine}
mkdir -p "$HOME/.cache" || {{ printf '%s\n' {w_no_cache}; exit 1; }}
step() {{  # a step's name, the line it prints once it really ran ("" for none), then its command: run reading
  # /dev/null (not this script), its output indented; a failure, or 0 without that line (something else of the same
  # name ran instead and did nothing: manager 2026-10-06), stops here
  # Read and matched with the shell's own read and case, never grep or sed: a stand-in grep that only gives 0 would
  # make every mark look found (#code-review-2 2026-10-06)
  NAME="$1"; MARK="$2"; shift 2
  "$@" </dev/null > "$HOME/.cache/apply-step.out" 2>&1 && SRC=0 || SRC=$?
  SEEN=0
  while IFS= read -r L || [ -n "$L" ]; do
    case "$L" in
      "ALT-STEP-OK "*) [ "$L" = "$MARK" ] && SEEN=1 ;;
      *) printf '  %s\n' "$L" ;;
    esac
  done < "$HOME/.cache/apply-step.out"
  [ "$SRC" = 0 ] || {{ printf '%s\n' {w_step_failed}; exit 1; }}
  if [ -n "$MARK" ] && [ "$SEEN" = 0 ]; then
    printf '%s\n' {w_step_no_mark}; exit 1
  fi
}}
release_now() {{  # update.py: --release, or a plain round when the instance follows its branch (core.update branch);
  # exit 75 (the git lock held, nothing done) tried again, about 2 minutes in all
  N=0
  while :; do
    ALT_UPDATE_LOCKED_EXIT=1 python3 "$H/altention/update.py" {how} && RC=0 || RC=$?
    [ "$RC" = 75 ] || return "$RC"
    N=$((N+1))
    if [ "$N" -ge 12 ]; then printf '%s\n' {w_git_busy}; return 75; fi
    sleep "${{ALT_APPLY_RETRY_SECS:-10}}"
  done
}}
if [ -d "$H/.git" ]; then
  # the newest release behind update.py's own checks (syntax, load: C-57 U5); --take-refused, or an engine from
  # before update.py: home-pull past them, as it always was
  if [ {take} = 0 ] && [ -f "$H/altention/update.py" ]; then step {w_step_update_checked} "" release_now
  elif [ -x "$H/bin/home-pull" ]; then step {w_step_update} "" "$H/bin/home-pull" --quiet --take-refused; else step {w_step_update} "" git -C "$H" pull -q --ff-only; fi
elif [ -e "$H" ]; then
  printf '%s\n' {w_not_git}; exit 1
elif [ -z {repo} ]; then
  printf '%s\n' {w_no_engine_no_repo}; exit 1
else
  step {w_step_clone} "" git clone -q {repo} "$H"
fi
REV="$(git -C "$H" rev-parse --short HEAD 2>/dev/null)" || REV=""
case "$REV" in
  [0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) printf '%s\n' {w_code} ;;
  *) printf '%s\n' {w_no_rev}; exit 1 ;;
esac
NAME={name}
if [ -n "$NAME" ] && [ ! -s "$HOME/.config/altention/host" ]; then  # a name it already goes by is kept: chatlog's folder follows it
  {{ mkdir -p "$HOME/.config/altention" && printf '%s\n' "$NAME" > "$HOME/.config/altention/host"; }} || {{ printf '%s\n' {w_no_host}; exit 1; }}
fi
INSTANCE={instance}
if [ -n "$INSTANCE" ]; then step {w_step_join} "ALT-STEP-OK instance-join" python3 "$H/ops/instance.py" join "$INSTANCE"; fi
# the instance up to date too, past its settings check (the way out when that check holds back by mistake); also
# when the list names no instance.repo: a machine that joined one before pulls its own (C-84), one with none says so
step {w_step_pull} "ALT-STEP-OK instance-pull" python3 "$H/ops/instance.py" pull --take-refused
if [ {bot_leaves} = 1 ]; then  # the bot has moved away: stop it first, the installer's plugins.py apply then takes its two lines out
  step {w_step_bot_leaves} "ALT-STEP-OK dcbot-uninstall" "$H/dcbot/uninstall.sh"
fi
# the one installer (3a.9): the same steps a person or a new machine runs, one copy of them; not its PATH check,
# which would run the user's rc files on every apply (#code-review on 5601ddb)
ALT_NO_PATH_CHECK=1 "$H/install.sh" {allow} </dev/null > "$HOME/.cache/apply-step.out" 2>&1 && SRC=0 || SRC=$?
DONE=0; STOPPED=0; TODO=0
while IFS= read -r L || [ -n "$L" ]; do
  case "$L" in
    "ok core.done "*) DONE=1 ;;
    "todo dcbot.stopped "*) STOPPED=1 ;;
    "todo "*) TODO=1 ;;
  esac
  printf '  %s\n' "$L"
done < "$HOME/.cache/apply-step.out"
case "$SRC" in 0|2) ;; *) printf '%s\n' {w_install_failed}; exit 1 ;; esac
[ "$DONE" = 1 ] || {{ printf '%s\n' {w_install_no_done}; exit 1; }}
if [ "$TODO" = 1 ]; then exit 2; fi
if [ "$STOPPED" = 1 ]; then exit 3; fi
'''

PREVIEW = r'''
H={engine}
if [ ! -d "$H/.git" ]; then printf '%s\n' {w_preview_no_engine}; exit 0; fi
REV="$(git -C "$H" rev-parse --short HEAD)"
printf '%s\n' {w_preview_code}
OUT="$(python3 "$H/ops/plugins.py" apply {allow} 2>&1)" && R=0 || R=$?
printf '%s\n' "$OUT" | sed 's/^/  /'
exit $R
'''

HELD = r'''
H={engine}
if [ ! -f "$H/ops/plugins.py" ]; then printf '%s\n' {w_held_no_engine}; exit 0; fi
python3 "$H/ops/plugins.py" held {names}
'''


def shell_said(key, **shell):
    """alt_text.t(key) as one shell word for the scripts sent to another machine, which cannot look words up (manager
    on 3i: 1A): looked up here, every character of the words single-quoted; each field named in `shell` becomes that
    shell variable ("$NAME"), double-quoted. Quotes, $ and backquotes in the words stay plain characters."""
    names = list(shell.values())
    said = alt_text.t(key, **{f: "\0%d\0" % i for i, f in enumerate(shell)})
    word = ""
    for i, part in enumerate(re.split("\0(\\d+)\0", said)):
        if i % 2:
            word += '"$%s"' % names[int(part)]
        elif part:
            word += config.shell_quote(part)
    return word or "''"


def shell_words():
    """Every word SCRIPT, PREVIEW and HELD say, as format fields (w_...): in this installation's language when sent."""
    said = {k: shell_said("apply.sh_" + k) for k in (
        "no_cache", "git_busy", "step_update_checked", "step_update", "no_engine_no_repo", "step_clone", "no_rev",
        "no_host", "step_join", "step_pull", "step_bot_leaves", "preview_no_engine")}
    said.update(step_failed=shell_said("apply.sh_step_failed", step="NAME", code="SRC"),
                step_no_mark=shell_said("apply.sh_step_no_mark", step="NAME", mark="MARK"),
                not_git=shell_said("apply.sh_not_git", engine="H"),
                code=shell_said("apply.sh_code", rev="REV"),
                preview_code=shell_said("apply.sh_preview_code", rev="REV"),
                install_failed=shell_said("apply.sh_install_failed", code="SRC"),
                install_no_done=shell_said("apply.sh_install_no_done", code="SRC"),
                held_no_engine=config.shell_quote(json.dumps({"unknown": alt_text.t("apply.sh_held_no_engine")},
                                                             ensure_ascii=False)))
    return {"w_" + k: v for k, v in said.items()}


def singles(rows, machine, bot):
    """The single-machine plugins that run on `machine`: machines one and on here, and "bot" where the bot runs. Not
    one that runs on the standby machines too ("standby": true, C-181) on a standby machine: it is meant to be there."""
    out = [n for n, _, d, where, _ in rows if where == "on" and d is not None and d.get("machines") == "one"
           and machine not in plugin.also_standby(d)]
    return out + (["bot"] if machine == bot else [])


def held_on(m, names):
    """{name: True/False} for the plugins `names` on machine `m`, or a string saying why it cannot be told."""
    alias, code, out, err = run_on(m, HELD.format(engine=engine_on(m), **shell_words(), names=" ".join(config.shell_quote(n) for n in names)),
                                   interpreter="sh", timeout=120)
    if alias is None or code == 255 or code == 124:
        return alt_text.t("apply.unreachable", why=(err or "").strip()[:120] or code)
    try:
        got = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return alt_text.t("apply.held_unreadable", code=code, said=" ".join((out or err or "").split())[:100])
    if not isinstance(got, dict) or "unknown" in got:
        return alt_text.t("apply.held_unknown", why=got.get("unknown") if isinstance(got, dict) else got)
    return got


def old_lines():
    """Why another machine's old-format lines stop a move (looked up when said, not at import)."""
    return (alt_text.t("apply.old_lines"))


# COMPAT: crontab 還是舊格式的機器（# planner、# usage，或沒有標記的行）；每台的 crontab 都沒有舊格式的行（plugins.py plan 沒有 old、unclaimed）之後
def has(v):
    """A plugins.py held answer for one plugin: lines there ("marked", "old"; true from nothing older)."""
    return v not in (False, None)


def still_held(name, needs, inv, alongside=()):
    """[(other machine, [plugins], why)]: the single-machine plugins `needs` another machine still has, or cannot be
    told not to. A standby's supervisor lines are no "bot" held elsewhere (C-163: it runs them too), nor are the
    lines of the plugins `alongside` ("standby": true, C-181: they run there too)."""
    out = []
    standbys = plugin.standby_machines()
    for other, m in inv["machines"].items():
        if other == name:
            continue
        here = [n for n in needs if not ((n == "bot" or n in alongside) and other in standbys)]  # (this machine's own: `needs` stays
        if not here:  # whole for the next one; #code-review-2 on f47de47)
            continue
        got = held_on(m, here)
        if isinstance(got, str):
            out.append((other, here, got))
            continue
        marked = [n for n in here if has(got.get(n, True)) and got.get(n) != "old"]
        old = [n for n in here if got.get(n) == "old"]
        if marked:
            out.append((other, marked, alt_text.t("apply.still_scheduled")))
        if old:
            out.append((other, old, old_lines()))
    return out


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "-h" in args or "--help" in args:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    dry = force = take = False
    allow, moved, names, odd = [], [], [], []
    while args:  # nothing unknown is ignored: a mistyped flag must not turn into a write
        a = args.pop(0)
        if a == "--dry-run":
            dry = True
        elif a == "--force-move":
            force = True
        elif a == "--take-refused":
            take = True  # the engine past update.py's checks (home-pull --take-refused): the way out when they are wrong
        elif a == "--allow-time" and args and not args[0].startswith("-"):
            allow.append(args.pop(0))  # passed on to plugins.py apply on every machine done (the Mac's minute)
        elif a == "--moved-from" and args and not args[0].startswith("-"):
            moved.append(args.pop(0))  # passed on too: an old engine folder that is gone (C-17), ~ is that machine's
        elif a.startswith("-"):
            odd.append(a)
        else:
            names.append(a)
    if odd or not names:
        print(alt_text.t("apply.usage", odd=" ".join(odd or [alt_text.t("apply.no_machine")])))
        return 2
    allow_args = " ".join(["--allow-time " + config.shell_quote(x) for x in allow] +
                          ["--moved-from " + config.shell_quote(x) for x in moved])  # quoted: plugins.py expands ~ there
    try:
        inv = inventory()
    except Exception as e:  # a one-off tool: fail, plainly, before touching any machine
        print(alt_text.t("apply.list_unreadable", e=e))
        return 1
    if inv.get("single"):  # no list: no machine to go by
        print(alt_text.t("apply.no_list"))
        return 1
    names = list(inv["machines"]) if names == ["all"] else names
    # the instance's core.update is one value for every machine: branch follows the branch (update.py's plain round),
    # anything else the newest release (#code-review of 49b8896, manager 2026-10-20)
    how = "" if config.setting("core.update", "notify") == "branch" else "--release"
    unknown = [n for n in names if n not in inv["machines"]]
    if unknown:
        print(alt_text.t("apply.not_listed", names=", ".join(unknown)))
        return 1
    try:
        bot = config.bot_machine()[0]
    except Exception as e:
        bot, why = None, str(e)
    else:
        why = alt_text.t("apply.no_bot_role")
    if not bot:  # not "no machine is the bot's": every machine would be taken for one the bot has left, and stopped
        print(alt_text.t("apply.bot_unknown", why=why))
        return 1
    places = {n: plugins.placements(n) for n in inv["machines"]}
    holders = {}
    for n, (rows, _, _) in places.items():
        for s in singles(rows, n, bot):
            holders.setdefault(s, []).append(n)
    two = [alt_text.t("apply.plugin_on", plugin=s, machines=alt_text.items(h)) for s, h in sorted(holders.items()) if len(h) > 1]
    if two:
        print(alt_text.t("apply.single_on_two", which=alt_text.t("text.clause_sep").join(two)))
        return 1
    # each machine is asked once what it holds now; one that is losing a single-machine plugin goes before one
    # gaining it, so a move is done in one run (#code-review-2 2026-10-06)
    every = sorted(set(holders) | {"bot"})
    standbys = plugin.standby_machines()  # C-163: they run the supervisor too, never "a machine the bot has left"
    mine_all = {n: held_on(inv["machines"][n], every) for n in names if not places[n][2]}

    def order(n):
        got = mine_all.get(n)
        if not isinstance(got, dict):
            return 1
        own = set(singles(places[n][0], n, bot))
        if any(has(got.get(s)) for s in every if s not in own):
            return 0  # loses one
        if any(not has(got.get(s)) for s in own):
            return 2  # gains one
        return 1
    names.sort(key=order)
    rc, stopped, by_hand = 0, False, False
    for n in names:
        m = inv["machines"][n]
        rows, problems, unplaced = places[n]
        on = [r[0] for r in rows if r[3] == "on"] + (["dcbot"] if n == bot else [])
        print(alt_text.t("apply.machine_head", machine=n, plugins=alt_text.items(on) or alt_text.t("apply.no_plugins")))
        if unplaced:
            for line in problems + unplaced:
                print("  ✗ %s" % line)
            print(alt_text.t("apply.skip_unplaced"))
            rc = 1
            continue
        needs = singles(rows, n, bot)
        mine = mine_all[n]  # this machine's own: what it holds already, and an old bot
        if isinstance(mine, str):
            print(alt_text.t("apply.skip_unread", mine=mine))
            rc = 1
            continue
        bot_leaves = n != bot and n not in standbys and has(mine.get("bot"))  # (a standby keeps the supervisor: C-163)
        if bot_leaves:
            print(alt_text.t("apply.bot_leaves"))
            # COMPAT: crontab 還是舊格式的機器（# planner、# usage，或沒有標記的行）；每台的 crontab 都沒有舊格式的行（plugins.py plan 沒有 old、unclaimed）之後
            if mine.get("bot") == "old":
                print(alt_text.t("apply.bot_old_lines"))
        for s in sorted(set(every) - set(needs) - {"bot"}):
            if mine.get(s) == "old":
                print(alt_text.t("apply.old_here", plugin=s, old=old_lines()))
        needs = [s for s in needs if not has(mine.get(s))]  # held here already: not a move, the others not asked
        if needs:
            left = still_held(n, needs, inv, [p for p, _, d, _, _ in rows if isinstance(d, dict) and d.get("standby") is True])
            for other, which, why in left:
                print(alt_text.t("apply.held_elsewhere", mark="⚠" if force else "✗", plugins=alt_text.items(which), other=other, why=why))
            blocked = sorted({p for _, which, _ in left for p in which}) if not force else []
            if blocked:
                # still done, without adding these: what it is to let go of goes now, so a swap of two machines'
                # plugins comes right in the next run (#code-review-2 2026-10-06)
                print(alt_text.t("apply.blocked", plugins=alt_text.items(blocked)))
                rc = 1
            elif left:
                print(alt_text.t("apply.forced"))
        else:
            blocked = []
        holds = "".join(" --hold " + config.shell_quote(p) for p in blocked)  # "bot": only the items whose own on is bot
        if dry:
            script = PREVIEW.format(engine=engine_on(m), **shell_words(), allow=allow_args + holds)  # what is held back is shown as such (#code-review-2)
        else:
            script = SCRIPT.format(engine=engine_on(m), **shell_words(), repo=config.shell_quote(clone_from(inv)), name=config.shell_quote(n),
                                   instance=config.shell_quote(join_from(inv)),
                                   bot_leaves="1" if bot_leaves else "0", allow=allow_args + holds, take="1" if take else "0",
                                   how=how)
        alias, code, out, err = run_on(m, script, interpreter="sh", timeout=900)
        joined, out = joined_in(out)
        if out.strip():
            print(out.rstrip())
        if joined and not dry:  # C-84 (manager 2026-10-22): said, and kept for doctor; nobody is asked
            print(alt_text.t("apply.joined", machine=n, url=joined[0]))
            note_joined(n, joined[0])
        if code == 3 and not dry:  # everything done; only the supervisor someone stopped was left stopped
            print(alt_text.t("apply.supervisor_stopped"))
            stopped = True
        elif code == 2 and not dry:  # done as far as it could go; the todo lines above say what a person has to do
            print(alt_text.t("apply.needs_hand"))
            by_hand = True
        elif code != 0:
            print(alt_text.t("apply.failed", alias=alias, code=code, said=alt_text.t("apply.said_colon") + (err or "").strip()[:300] if (err or "").strip() else ""))
            rc = 1
    if not dry:
        print(alt_text.t("apply.run_doctor"))
    return rc or (2 if by_hand else 3 if stopped else 0)  # 1 failed; 2 a person has to do something; 3 a stopped supervisor


if __name__ == "__main__":
    sys.exit(main())
