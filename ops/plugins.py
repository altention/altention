#!/usr/bin/env python3
"""alt plugins: the plugins this engine knows and where each one runs (stage 3a; read only for now).

  python3 ops/plugins.py list               # every plugin found, its schedules as they run (the instance's
                                            # plugins.<name>.schedules overrides, C-37), any plugin.json that cannot be read
  python3 ops/plugins.py questions [--json] # the install's question for each optional plugin, word for word
  python3 ops/plugins.py questions --setup [--json]  # the install's first questions (time zone … talk limit, secretary)
  python3 ops/plugins.py questions --times [--json]  # the secretary's three times, once they chose to open it
  python3 ops/plugins.py questions --backup [--json] # back up now or later, and which ones (C-25, after the instance)
  python3 ops/plugins.py show [machine]     # where each plugin stands on a machine (default: this one)
  python3 ops/plugins.py show --json        # the same as JSON
  python3 ops/plugins.py apply [--write] [--codes] [--allow-time 插件/項目]… [--moved-from 舊引擎資料夾]…
                                            # without --write: what would change (nothing is written);
                                            # with --write: plan's result written into this machine's crontab and
                                            # settings.json (ops/applycore.py: markers, missing items; backup first);
                                            # --codes: also "ALT-CHANGE <code> <item>" for each change (ops/install.py)
  python3 ops/plugins.py list --codes        # also "ALT-PROBLEM <words>" for each problem (ops/setup.py reads it)
  python3 ops/plugins.py list --catalog      # also the official list's left-out repositories and why (C-81)
  python3 ops/plugins.py list --catalog-now  # look at the official list now (at most once every 10 minutes), then list
  python3 ops/plugins.py add <插件> [vX.Y.Z] [--yes [--hooks-ok]]
                                            # a plugin from the official list (C-81 K2): without --yes, what it
                                            # would do on this computer (nothing written); with --yes, written into
                                            # the instance (source, version), committed and pushed; one with hooks
                                            # or a rewrite of replies also needs --hooks-ok, asked on its own
  python3 ops/plugins.py uses <插件> [--json] # which of its "uses" can be used here now, and why not (plugin.format 2)
  python3 ops/plugins.py lose <插件>          # what turning it off loses (its plugin.json "lose", what needs it,
                                            # its schedules, hooks and channels), to say before turning it off (C-85)
  python3 ops/plugins.py setup <插件> <項目>  # one setup item of an external plugin on here, by hand (C-61 E2: a
                                            # lazy one, or one given up on after failing twice); written down
  python3 ops/plugins.py report             # 3a.12: what apply --write would change here, as JSON; reads only
  python3 ops/plugins.py backups | restore <時間> # the backups apply made, and putting one back
  python3 ops/plugins.py plan               # what plugin.json asks this machine to have (cron lines, hooks; run it
                                            # from the engine that is installed, not a worktree)
                                            # next to what it has, compared by content (ops/plancore.py)

Placements: on, off (not its machine), disabled (turned off there on purpose), draft (an external plugin the
instance does not declare: C-61 E1), unknown (what decides it could not
be read; nothing is ever added or removed for an unknown one). Where a plugin runs is plugin.json's and the
instance's plugins.json (plugins.<name>.on); the machine list's roles only say where the bot runs (dcbot) and which
machines' panes may be attached (dcattach).
Exit status: 0, or 1 when there is a problem or an unknown placement (a machine the list does not have is an
error). Standard library only, Python 3.8.
"""
import json
import re
import subprocess
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from altention import config, plugin, text as alt_text  # noqa: E402
from altention.connectors.claude_code import launch  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import applycore  # noqa: E402
import plancore  # noqa: E402

def placements(machine):
    """(rows, problems, unknown) for `machine` as this engine and instance see it: where each plugin runs, and the
    plugins that cannot be placed (ops/apply.py does nothing on a machine with any of those: manager 2026-10-06)."""
    rows, problems = plugin.on_this_machine(machine)
    unknown = [alt_text.t("plugins.unknown_placement", plugin=n, reason=r) for n, _, _, w, r in rows if w == "unknown"]
    return rows, problems, unknown


def show(machine=None, as_json=False, out=sys.stdout):
    named = []
    machine = machine or plugin.this_machine(named)
    try:
        listed = config.inventory().get("machines") or {}
    except Exception:
        listed = {}
    if listed and machine not in listed:
        out.write(alt_text.t("plugins.show_not_listed", machine=machine, listed=alt_text.items(sorted(listed))))
        return 1
    rows, problems, unknown = placements(machine)
    problems = named + problems
    if as_json:
        json.dump({"machine": machine,
                   "plugins": [{"name": n, "folder": f, "placement": w, "reason": r} for n, f, _, w, r in rows],
                   "problems": problems, "unknown": unknown}, out, ensure_ascii=False, indent=1)
        out.write("\n")
    else:
        out.write("== %s\n" % machine)
        for name, _, _, where, reason in rows:
            place = _place_words()
            words = place["blocked_plugin"] if where == "blocked" and not plugin.blocked_by_engine(reason) \
                else place.get(where, "")
            out.write("%-8s %-9s%s%s\n" % (name, where, words, alt_text.t("plugins.colon_sep") + reason if reason else ""))
        for p in problems:
            out.write(alt_text.t("plugins.problem_line", problem=p))
        for u in unknown:
            out.write("%s\n" % u)
    return 1 if problems or unknown else 0


def _label():
    """plan's word for each status (looked up when said: the installation's language)."""
    t = alt_text.t
    return {"same": t("plugins.label_same"),
            "time differs": t("plugins.label_time_differs"),
            "paused": t("plugins.label_paused"),
            "missing": t("plugins.label_missing"),
            "extra": t("plugins.label_extra"),
            "unclaimed": t("plugins.label_unclaimed"),
            "duplicate": t("plugins.label_duplicate"),
            "short": t("plugins.label_short"),
            "elsewhere": t("plugins.label_elsewhere"),
            "replaced": t("plugins.label_replaced"),
            "moved": t("plugins.label_moved"),
            "gone": t("plugins.label_gone"),
            "turned off": t("plugins.label_turned_off"),
            "held": t("plugins.label_held"),
            "gated": t("plugins.label_gated"),
            "hook off": t("plugins.label_hook_off")}


def _place_words():
    t = alt_text.t
    return {"on": t("plugins.place_on"),
            "off": t("plugins.place_off"),
            "disabled": t("plugins.place_disabled"),
            "draft": t("plugins.place_draft"),
            "blocked": t("plugins.place_blocked"),
            "blocked_plugin": t("plugins.place_blocked_plugin"),
            "unknown": t("plugins.place_unknown")}  # C-85 (f): one word each, as doctor says them


_WORDS = {"LABEL": _label, "PLACE_WORDS": _place_words}  # plugins.LABEL etc.: the words of now (module __getattr__)


def __getattr__(name):
    if name in _WORDS:
        return _WORDS[name]()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def unlisted(machine):
    """Why nothing is compared or written here when this machine's name is not on a machine list that was read (it
    could not work out its own name: hostname changed, host file wrong), or "" (code-review 2026-10-06)."""
    try:
        known = set(config.inventory().get("machines") or {})
    except Exception:
        return ""  # an unreadable list: each plugin is unknown already
    if known and machine not in known:
        return (alt_text.t("plugins.unlisted", machine=machine, listed=alt_text.items(sorted(known))))
    return ""


def gather():
    """What plan and apply both need: (machine, rows, problems, want, unknown, crontab lines or None, cron, paused,
    settings text or None, settings or None, hooks, engine). None marks what could not be read."""
    problems = []
    machine = plugin.this_machine(problems)
    rows, found = plugin.on_this_machine(machine)
    problems += found
    try:
        settings = config.settings()
    except Exception:
        settings = None
    try:
        bot = config.bot_machine()[0]
    except Exception:
        bot = None
    want, unknown = plancore.wanted(rows, machine, settings or {}, bot)
    why = unlisted(machine)
    if why:
        problems.append(why)
        want = []
    engine = os.path.realpath(plugin.ENGINE)
    try:
        raw = plancore.read_crontab_raw()
        lines = [t for t in (plancore.text(l) for l in plancore.raw_lines(raw)) if t is not None]
        cron, paused, unreadable = plancore.installed_cron(lines, engine)
        for line in unreadable:
            problems.append(alt_text.t("plugins.cron_line_unreadable", line=line))
    except plancore.Unknown as e:  # not read is not "no lines": nothing about cron is compared, or ever written
        problems.append(alt_text.t("plugins.cron_not_compared", error=e))
        raw, cron, paused, want = None, [], [], [w for w in want if w["kind"] != "cron"]
    try:
        text, cc = plancore.read_settings_raw()  # one read: parsed and compared from the same bytes
        theirs = plancore.external_hooks(rows, settings or {})  # C-61 E5: the external plugins' own hooks
        hooks = plancore.installed_hooks(cc, engine, theirs)
    except (plancore.Unknown, OSError) as e:  # an unreadable settings.json is not "no hooks"
        problems.append(alt_text.t("plugins.hook_not_compared", error=e))
        cc, text, hooks, want, theirs = None, None, [], [w for w in want if w["kind"] != "hook"], {}
    try:
        known = set(config.inventory().get("machines") or {})
    except Exception:
        known = set()
    away = plancore.elsewhere(rows, machine, settings, bot, known)
    gather.theirs = theirs  # read by compared(): not in the tuple, which every caller unpacks
    return machine, rows, problems, want, unknown, raw, cron, paused, text, cc, hooks, engine, away


def compared(want, cron, hooks, paused, away, engine, cc, rows, moved_from=()):
    """plancore.compare with what gather() worked out: the hooks of an engine moved elsewhere, and (C-61 E5) the
    external plugins' own hooks with the plugins whose hooks go (applycore.removable)."""
    theirs = getattr(gather, "theirs", {})
    return plancore.compare(want, cron, hooks, paused, away, engine, plancore.other_hooks(cc, engine, theirs) if cc else (),
                            moved_from, theirs, applycore.removable(rows))


def plan(out=sys.stdout):
    """This machine (plan reads its own crontab and settings): each cron line and hook, same, time differs, paused,
    missing, extra or unclaimed. Exit 1 when anything differs, or something could not be read or placed."""
    machine, rows, problems, want, unknown, lines, cron, paused, text, cc, hooks, engine, away = gather()
    result = compared(want, cron, hooks, paused, away, engine, cc, rows)
    out.write(alt_text.t("plugins.plan_head", machine=machine))
    counts = {}
    for status, w, text_, note in result:
        counts[status] = counts.get(status, 0) + 1
        what = "%s/%s %s" % (w["plugin"], w["name"], w["kind"]) if w else (
            alt_text.t("plugins.plan_unclaimed") if status == "unclaimed" else
            alt_text.t("plugins.plan_moved") if status == "moved" else
            alt_text.t("plugins.plan_gone") if status == "gone" else
            alt_text.t("plugins.plan_extra"))
        out.write("%-4s %s%s\n" % (_label()[status], what, alt_text.t("plugins.plan_marker", note=note) if note else ""))
        if status == "time differs" and w and w.get("override"):
            out.write(alt_text.t("plugins.plan_time_override", plugin=w["plugin"], name=w["name"]))
        if status == "gated":
            out.write("     %s\n" % alt_text.t("plugin.gated", step=w["step"]))
        if status != "same":
            if w and w["text"]:
                out.write(alt_text.t("plugins.plan_wanted", text=w["text"]))
            if text_:
                out.write(alt_text.t("plugins.plan_now", text=text_))
    items, odd_items = plancore.settings_wanted(rows)
    unknown = unknown + odd_items
    if cc is not None:
        for name, key, least, now in plancore.settings_short(cc, items):
            counts["short"] = counts.get("short", 0) + 1
            out.write("%-4s %s\n" % (_label()["short"], alt_text.t("plugins.plan_setting_short", name=name, item=key, least=least, now=alt_text.t("plugins.none") if now is None else now)))
        unknown = unknown + [("%s/%s" % (n, k), alt_text.t("plugins.setting_not_number_skip")) for n, k in plancore.settings_odd(cc, items)]
    for name, reason in unknown:
        out.write(alt_text.t("plugins.plan_unknown", name=name, reason=reason))
    for p in problems:
        out.write(alt_text.t("plugins.problem_line", problem=p))
    differ = sum(v for k, v in counts.items() if k not in ("same", "paused", "unclaimed", "held", "gated"))  # on purpose / not ours / unknown / waiting
    out.write(alt_text.t("plugins.plan_total", counts=alt_text.items("%s %d" % (_label()[k], v) for k, v in sorted(counts.items()))))
    if unlisted(machine):
        verdict = alt_text.t("plugins.verdict_unlisted")
    elif problems and not differ:
        verdict = alt_text.t("plugins.verdict_problems")
    elif not differ and not unknown:
        verdict = alt_text.t("plugins.verdict_none")
    else:
        verdict = alt_text.t("plugins.verdict_differ", differ=differ, unknown=alt_text.t("plugins.verdict_unknown", count=len(unknown)) if unknown else "")
    out.write(alt_text.t("plugins.plan_verdict", verdict=verdict))
    return 1 if differ or unknown or problems else 0


REMOVALS_MAX = 1  # more would-be removals than this in one report: refused as a mass removal (manager 2026-10-09:
MARKED_SHARE = 3  # two or more, or over a third of this machine's marked lines; rather too often than once too few)


def _head(folder):
    try:
        r = subprocess.run(["git", "-C", folder, "rev-parse", "HEAD"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           universal_newlines=True, timeout=20)
        return r.stdout.strip()[:12] or None if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def report():
    """3a.12, report only: what `apply --write` would change on this machine, as a dict, from what plan reads and
    compares (gather, plancore.compare). Nothing is written here and nothing that writes is called: not a
    crontab, not settings.json, no backup, no cleaning of leftovers (the dry `apply` does that one).
    add / remove / retime: the plugins' own items, as apply would add, remove (counted widely: every line with
    our marker that nothing asks for) and, when named by hand, retime. core: the core's lines and hooks that are
    not as asked: listed, and never changed by any automatic apply (a person's to put right). disabled, unknown,
    unclaimed, paused: said, nothing follows from them. refuse: why this report must never be written out
    automatically, a mass removal (REMOVALS_MAX, MARKED_SHARE), every plugin off or unknown at once, or the
    instance or the machine list not read: most likely this machine not knowing what it is, not a real change."""
    machine, rows, problems, want, unknown, raw, cron, paused, text, cc, hooks, engine, away = gather()
    applycore.MACHINE[0] = machine  # apply's folder of this machine: overrides.json is read from there (nothing written)
    result = compared(want, cron, hooks, paused, away, engine, cc, rows)
    out = {"format": 1, "machine": machine, "engine": _head(engine), "instance": None, "add": [], "remove": [], "retime": [],
           "core": [], "paused": [], "unclaimed": 0, "problems": list(problems), "refuse": None, "gone": [], "kept": []}
    try:
        out["instance"] = _head(config.instance_dir())
    except Exception:
        pass

    off = applycore.removable(rows)
    recorded = applycore.read_overrides()

    def item(status, w, installed):
        d = {"status": status, "plugin": w["plugin"] if w else plancore.marked(installed or "") or None,
             "name": w["name"] if w else None, "kind": w["kind"] if w else "cron"}
        if installed:
            d["installed"] = installed[:300]
        if w and status != "same":
            d["wanted"] = w["text"][:300]
        return d
    lines_here = set(h[1] for h in cron) | set(p[1] for p in paused)
    stopped = [(n, f) for n, f, _d, where, _r in rows if n in off and f]
    out["leftovers"] = []
    for status, w, installed, _note in result:
        if status == "same":
            continue
        if status == "unclaimed":
            out["unclaimed"] += 1
            owner = next((n for n, f in stopped if installed in lines_here and (
                plancore.marked(installed) == n or f.rstrip("/") + "/" in installed)), None)
            if owner:  # C-85 (f): a line of a plugin turned off here that apply leaves (commented out, or the old format)
                out["leftovers"].append({"plugin": owner, "installed": installed[:300]})
        elif status == "gone":  # an old engine folder gone, not named: kept by apply, said by doctor (plugins.old-engine)
            out["gone"].append(item(status, w, installed))
        elif status == "paused":
            out["paused"].append(item(status, w, installed))
        elif (w["plugin"] if w else plancore.marked(installed or "")) == "core":
            out["core"].append(item(status, w, installed))
        elif status in ("missing", "replaced"):  # replaced: the new line in the old one's place
            out["add"].append(item(status, w, installed))
        elif status in ("held", "gated"):  # an override that cannot be used (in unknown already), or waiting for a step
            continue  # (C-77 G5): its line is never touched
        elif status == "time differs":
            d = item(status, w, installed)
            if applycore.auto_time(w, installed, recorded):
                d["auto"] = True  # the instance set this time (C-37): apply changes it without --allow-time
            out["retime"].append(d)
        elif status == "duplicate" or (status == "extra" and plancore.marked(installed or "") not in off):
            out["kept"].append(item(status, w, installed))  # apply leaves these (applycore.new_crontab): said, not removed
        else:  # extra of a plugin plainly off, elsewhere, moved: a line with our marker that apply takes away
            out["remove"].append(item(status, w, installed))
    items, odd_items = plancore.settings_wanted(rows)
    if cc is not None:
        for name, key, least, now in plancore.settings_short(cc, items):
            (out["core"] if name == "core" else out["add"]).append(
                {"status": "short", "plugin": name, "name": key, "kind": "setting", "wanted": alt_text.t("plugins.at_least", least=least),
                 "installed": alt_text.t("plugins.none") if now is None else str(now)})
        odd_items = odd_items + [("%s/%s" % (n, k), alt_text.t("plugins.setting_not_number")) for n, k in plancore.settings_odd(cc, items)]
    out["unknown"] = [[n, r] for n, r in unknown + odd_items]
    bad = [(n, r) for n, r in unknown if isinstance(r, plancore.Unusable)]
    out["unusable"] = [[n, r.code, r.detail] for n, r in bad]  # i18n 2b: what doctor reads (unknown keeps them too, in
    # words, for a doctor of before); three fields each: a doctor of 3df2265d takes no more (#code-review-2)
    out["unusable_words"] = [str(r) for _n, r in bad]  # each one's entry in unknown, in order: doctor leaves out exactly
    # those, not every reason of the same item (#code-review-2 nit)
    out["disabled"] = sorted(n for n, _f, _d, where, _r in rows if where == "disabled")
    out["blocked"] = sorted([n, r] for n, _f, _d, where, r in rows if where == "blocked")  # C-94: [name, why]
    marked = len([h for h in cron if h[3]])
    out["marked_lines"] = marked
    why = []
    # the guard counts widely, as before: kept ones too (manager 2026-10-09); an item the instance turned off is not loose
    loose = len([r for r in out["remove"] if r["status"] != "turned off"]) + len(out["kept"])
    if loose > REMOVALS_MAX or (marked and loose * MARKED_SHARE > marked):
        why.append(alt_text.t("plugins.refuse_loose", loose=loose, removed=len(out["remove"]), kept=len(out["kept"]), marked=marked))
    placed = [where for n, _f, _d, where, _r in rows if n != "core"]
    if placed and all(w in ("off", "unknown") for w in placed):
        why.append(alt_text.t("plugins.refuse_all_off"))
    try:
        config.settings()
    except Exception as e:
        why.append(alt_text.t("plugins.refuse_settings", error=type(e).__name__))
    try:
        inv = config.inventory()
        listed = inv.get("machines") or {}
        if inv and machine not in listed:  # no machines.json at all is the one-machine install (config.machines())
            why.append(alt_text.t("plugins.refuse_not_listed", machine=machine))
    except Exception as e:
        why.append(alt_text.t("plugins.refuse_list", error=type(e).__name__))
    if raw is None or cc is None:
        why.append(alt_text.t("plugins.refuse_unread"))
    if why:
        out["refuse"] = alt_text.t("plugins.refuse_mass_removal") + alt_text.t("plugins.semicolon_sep").join(why)
    return out


PLACED = "placements.json"  # C-85 (c): what each plugin was here at the last apply --write, for its channels' notices
def _turned():
    t = alt_text.t
    return {"disabled": t("plugins.turned_disabled"),
            "off": t("plugins.turned_off"),
            "draft": t("plugins.turned_draft"),
            "blocked": t("plugins.turned_blocked")}


def notify(channel, text):
    """altention dc notify -c CHANNEL TEXT: shown in the channel, never handed to its Claude; the bot keeps one it
    cannot post yet. True when it went out; never raises, never waits more than a minute (apply goes on regardless)."""
    try:
        r = subprocess.run([os.path.join(plugin.ENGINE, "bin", "altention"), "dc", "notify", "-c", str(channel), text],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def announce(rows, machine, settings, out=sys.stdout):
    """C-85 (c): a plugin that this apply finds on here and was not at the last one (or the other way) says so once
    in each channel its plugin.json declares ("channels"[].setting: the channel's ID in the instance), or in the
    notification channel (@notify) when it has none set, naming this machine; with machines "all", the other machines still running it are named too. The first apply here (nothing
    noted yet) notes without saying. A plugin whose notice did not go out keeps its old note, so the next apply says
    it again; nothing here ever fails apply."""
    path = os.path.join(applycore.state_root(machine), PLACED)
    try:
        with open(path, encoding="utf-8") as f:
            before = json.load(f)
        before = before if isinstance(before, dict) else None
    except (OSError, ValueError):
        before = None
    now = {n: w for n, _f, _d, w, _r in rows if w in ("on", "off", "disabled", "draft", "blocked")}
    keep = dict(before or {}, **now)  # one not known this time (unknown) keeps what it was
    if before is not None:
        for name, folder, d, where, _r in rows:
            was = before.get(name)
            if d is None or name not in now or was is None or (was == "on") == (where == "on"):
                continue
            channels = [config.setting(c["setting"]) for c in d.get("channels", []) if isinstance(c, dict) and c.get("setting")]
            channels = list(dict.fromkeys(str(c) for c in channels if c))
            title = plugin.words(d, "title") or name
            own = bool(channels)  # none to say it in (a rewrite of every channel's replies, say): the notification
            channels = channels or ["@notify"]  # channel says it, in words without 「這裡」 (L3 off/on run)
            if where == "on":
                text = alt_text.t("plugins.notify_on_here", title=title, machine=machine) if own else \
                    alt_text.t("plugins.notify_on", title=title, machine=machine)
            else:
                others = []
                if d.get("machines", "all") == "all":
                    try:
                        others = [m for m in sorted(config.machines()) if m != machine and
                                  {n: w for n, _f2, _d2, w, _r2 in plugin.on_this_machine(m)[0]}.get(name) == "on"]
                    except Exception:
                        others = []
                turned = _turned().get(where) or alt_text.t("plugins.turned_stopped")
                if not own:
                    text = alt_text.t("plugins.notify_off_others", title=title, machine=machine, turned=turned,
                                      others=alt_text.items(others)) if others else \
                        alt_text.t("plugins.notify_off", title=title, machine=machine, turned=turned)
                else:
                    text = alt_text.t("plugins.notify_off_here", title=title, machine=machine, turned=turned, then=alt_text.t("plugins.notify_off_part", machine=machine, others=alt_text.items(others)) if others
                                              else alt_text.t("plugins.notify_off_no_more"))
            sent = all([notify(c, text) for c in channels])
            out.write(alt_text.t("plugins.notice_line", said=alt_text.t("plugins.notice_sent") if sent else alt_text.t("plugins.notice_not_sent"), text=text, channels=alt_text.items(channels)))
            if not sent:
                keep[name] = was
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        applycore.private_write(path, json.dumps(keep, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    except Exception as e:
        out.write(alt_text.t("plugins.placed_not_saved", error=e))


def apply(write=False, allow_time=(), out=sys.stdout, hold=(), moved_from=(), codes=False):
    """Without `write`: what would change, nothing written. With it: plan's result written into this machine's crontab
    and settings.json under applycore's rules and guards, each step said on its own (one may be written and the
    other not); nothing is written when anything could not be read."""
    machine, rows, problems, want, unknown, raw, cron, paused, text, cc, hooks, engine, away = gather()
    applycore.MACHINE[0] = machine
    applycore.clean_if_free()
    result = compared(want, cron, hooks, paused, away, engine, cc, rows, moved_from)
    out.write(alt_text.t("plugins.apply_head", machine=machine, dry="" if write else alt_text.t("plugins.apply_dry")))

    def why(words):  # a reason nothing (or not all) was written; --codes: also as a line for a program (ops/install.py)
        out.write(words + "\n")
        if codes:
            out.write("%s %s\n" % (applycore.WHY, " ".join(words.split())))
    # --hold: not a byte of these changes, neither added nor marked nor retimed (#code-review-2 2026-10-06), until
    # ops/apply.py finds no other machine runs it or the installer can place the plugin again
    held = lambda w: w is not None and (w["plugin"] in hold or (  # noqa: E731
        "bot" in hold and "bot" in plugin._names(w.get("on", "all"))))  # bot: only the items whose own on is bot
    held_back = [r for r in result if r[0] in ("missing", "same", "time differs", "replaced", "turned off") and held(r[1])]
    result = [r for r in result if r not in held_back]  # left out: its installed line stays exactly as it is
    for r in held_back:
        if r[0] != "same" or r[3] not in (applycore.MARK + r[1]["plugin"], applycore.MARK + plancore.marker(r[1])):  # what would have changed
            out.write(alt_text.t("plugins.apply_held", plugin=r[1]["plugin"], name=r[1]["name"]))
    for p in problems:
        why(alt_text.t("plugins.problem", problem=p))
    if raw is None or cc is None:
        why(alt_text.t("plugins.apply_unread"))
        return 1
    if unlisted(machine):
        why(alt_text.t("plugins.apply_unlisted"))
        return 1
    lines = plancore.raw_lines(raw)
    new_lines, cron_actions, removed, kept = applycore.new_crontab(lines, result, rows, allow_time, applycore.read_overrides())
    new_cc, hook_actions, added = applycore.new_settings(cc, result)
    items, odd_items = plancore.settings_wanted(rows)
    new_cc, setting_actions, raised = applycore.raise_settings(new_cc, plancore.settings_short(cc, items))
    hook_actions += setting_actions
    unknown = unknown + odd_items + [("%s/%s" % (n, k), alt_text.t("plugins.setting_not_number")) for n, k in plancore.settings_odd(cc, items)]
    try:
        settings = config.settings()
    except Exception:
        settings = None
    files = applycore.schedule_files(rows, settings)
    defaults = applycore.default_schedule_files(rows, settings)
    preview = applycore.create_missing(files, machine, dry_run=True, defaults=defaults)
    for a in cron_actions + hook_actions + preview:
        out.write("- %s\n" % a)
    if codes:  # --codes: what changes, for a program (ops/install.py); the files made: once they are (below)
        for line in applycore.codes(cron_actions + hook_actions + ([] if write else preview)):
            out.write(line + "\n")
    for name, reason in unknown:
        out.write(alt_text.t("plugins.apply_unknown", name=name, reason=reason))
    if new_lines == lines and new_cc == cc and not [p for p in preview if getattr(p, "code", None) == "make-file"]:
        out.write(alt_text.t("plugins.apply_nothing"))
        if write:  # the crontab is as asked: its intervals and overrides noted all the same (#code-review-2 on bcc099a:
            try:   # intervals.json gone or stale was never written back while nothing had to change)
                with applycore.one_at_a_time():
                    applycore.note_overrides(result, lines, engine)
                    applycore.note_intervals(lines, engine)
            except Exception as e:
                out.write(alt_text.t("plugins.intervals_not_saved", error=e))
            announce(rows, machine, settings, out)
        return 0
    if not write:
        return 0
    try:
        with applycore.one_at_a_time():
            backup = applycore.make_backup(raw, text)
            out.write(alt_text.t("plugins.apply_backup", backup=backup))
            try:
                wrote = applycore.write_crontab(raw, new_lines, removed, kept, backup)
                if wrote:
                    applycore.note_added({w["plugin"] for st, w, _t, _n in result if st in ("missing", "replaced") and w["kind"] == "cron"})
                applycore.note_overrides(result, new_lines, engine)  # also when nothing changed: the lines are as asked
                applycore.note_intervals(new_lines, engine)  # what update.py and the sync count rounds by (C-37 C)
                out.write(alt_text.t("plugins.apply_crontab", result=alt_text.t("plugins.written_checked") if wrote else alt_text.t("plugins.nothing_to_change")))
            except applycore.Refused as e:
                why(alt_text.t("plugins.apply_crontab_refused", error=e))
                return 1
            try:
                with applycore.home_lock():
                    wrote_cc = applycore.write_settings(text, cc, new_cc, added, backup, raised)
                out.write(alt_text.t("plugins.apply_settings", result=alt_text.t("plugins.written_checked") if wrote_cc else alt_text.t("plugins.nothing_to_change")))
                if wrote_cc:
                    applycore.note_hooks_removed(result)
            except (applycore.Refused, OSError) as e:
                why(alt_text.t("plugins.apply_settings_refused", error=e))
                if wrote:
                    out.write(alt_text.t("plugins.apply_half_written", backup=os.path.basename(backup)))
                return 1
            made = applycore.create_missing(files, machine, defaults=defaults)
            for line in made:
                out.write("- %s\n" % line)
            for line in applycore.codes(made) if codes else ():
                out.write(line + "\n")
    except applycore.Refused as e:  # the lock, or the backup
        why(alt_text.t("plugins.apply_refused", error=e))
        return 1
    announce(rows, machine, settings, out)  # after the lock: a notice may take a while, apply's writes are done
    return 0


# COMPAT: crontab 還是舊格式的機器（# planner、# usage，或沒有標記的行）；每台的 crontab 都沒有舊格式的行（plugins.py plan 沒有 old、unclaimed）之後
def held(names, out=sys.stdout):
    """Whether this machine's crontab still has lines of the plugins `names` ("bot" for the bot's supervisor lines):
    one JSON object {name: false, "marked" (every such line carries our new marker: plugins.py apply can take them
    out) or "old" (some line is in an old format: apply never removes those)}, or {"unknown": why} when the crontab
    cannot be read. ops/apply.py asks before it adds a single-machine plugin anywhere (manager 2026-10-06). A line is
    the plugin's when it carries its marker, new or old, or runs a file in its folder of this engine (the bot's: its
    supervisor lines, new marker "core"); commented-out lines do not run and do not count."""
    engine = os.path.realpath(plugin.ENGINE)
    try:
        lines = [t for t in (plancore.text(l) for l in plancore.raw_lines(plancore.read_crontab_raw())) if t is not None]
    except plancore.Unknown as e:
        json.dump({"unknown": str(e)}, out, ensure_ascii=False)
        out.write("\n")
        return 2
    forms = plancore.engine_forms(engine) + plancore.engine_forms(os.path.abspath(plugin.ENGINE))
    found = {}
    for n in names:
        folder = "dcbot" if n == "bot" else n + "/"  # the supervisor's lines: cd "<engine>/dcbot" && … supervisor.py
        mark = re.compile(r"#\s*(altention:)?%s(/[A-Za-z0-9_.-]+)?\s*$" % re.escape(n)) if n != "bot" else None
        mine = [l for l in lines if not l.lstrip().startswith("#") and
                ((mark is not None and mark.search(l)) or (any(f + "/" + folder in l for f in forms)
                                                             and (n != "bot" or "supervisor.py" in l)))]
        new = "core" if n == "bot" else n
        found[n] = False if not mine else ("marked" if all(plancore.marked(l) == new for l in mine) else "old")
    json.dump(found, out, ensure_ascii=False)
    out.write("\n")
    return 0


def backups(out=sys.stdout):
    applycore.MACHINE[0] = plugin.this_machine([])
    root = applycore.backup_root()
    try:
        stamps = sorted(os.listdir(root))
    except OSError:
        stamps = []
    for s in stamps:
        out.write(alt_text.t("plugins.backup_line", stamp=s, files=alt_text.items(sorted(os.listdir(os.path.join(root, s))))))
    if not stamps:
        out.write(alt_text.t("plugins.no_backups"))
    return 0


def _ordered(plugins):
    """The core first, then by each plugin.json's "order" (none: last, by name)."""
    return sorted(plugins, key=lambda p: (p[0] != "core", p[2].get("order") is None, p[2].get("order") or 0, p[0]))


def schedule_words(it):
    """How plugins.py list says one schedule item: its time now and where that comes from (C-37)."""
    where = "plugin.json" if it.get("source") != "instance" else alt_text.t("plugins.schedule_from_settings", where=it.get("from") or ("core.schedules" if it.get("core") else
                                                                                     alt_text.t("plugins.schedules_path")))
    if it.get("unknown"):
        return alt_text.t("plugins.schedule_unusable", why=it["unknown"])
    if it.get("enabled") is False:
        return alt_text.t("plugins.schedule_off", where=where)
    w = it.get("when")
    if isinstance(w, dict) and "every" in w:
        text = alt_text.t("plugins.schedule_every", every=w["every"]) + (alt_text.t("plugins.schedule_offset") if w.get("offset") == "machine" else "")
    elif isinstance(w, dict) and "at" in w:
        days = w.get("days", "daily")
        text = "%s %s" % (alt_text.t("plugins.schedule_daily") if days in ("daily", None) else alt_text.t("plugins.schedule_weekly") + ",".join(days), w["at"]) + (
            alt_text.t("plugins.schedule_machine_tz") if it.get("timezone") == "machine" else "")
    else:
        text = str(w)
    return alt_text.t("plugins.schedule_where", when=text, where=where)


def _nothing():
    return alt_text.t("plugins.does_nothing")


def does_here(d):
    """[plain words]: what plugin.json `d` does on this computer once it is on (E3's added(), from nothing), and the
    system tools it needs (never installed)."""
    from altention import plugin_update
    said = plugin_update.added({}, d)
    needs = [n for n in d.get("needs") or [] if isinstance(n, dict) and n.get("name")]
    tools = [n["name"] for n in needs if n.get("optional") is not True]
    if tools:
        said.append(alt_text.t("plugins.needs_tools", tools=alt_text.items(tools)))
    tools = [n["name"] for n in needs if n.get("optional") is True]  # (not said to be needed: v0.8.0 ja review 6)
    if tools:
        said.append(alt_text.t("plugin_update.needs_tools_optional", tools=alt_text.items(tools)))
    return said


def engine_release():
    """This engine's release (vX.Y.Z), None when it cannot be told."""
    try:
        from altention import update
        return update.release_in(update.Round())[0]
    except Exception:
        return None


def _none_yet():
    return alt_text.t("plugins.none_yet")  # the list was read and has none: not a fault


def catalog_part(listed, settings, out, left_out=False):
    """「可以裝的」: the official list's plugins the instance does not name (C-81 K2), each with what it would do here
    and how to put it on; or why there is no list."""
    from altention import plugin_update
    named = set(((settings or {}).get("plugins") or {}).keys()) if isinstance((settings or {}).get("plugins"), dict) else set()
    if listed is None:
        out.write(alt_text.t("plugins.catalog_not_fetched"))
        return
    at = float(listed.get("at") or 0)
    old = int((time.time() - at) // 86400) if at else None
    rows = [(n, e) for n, e in sorted(listed["plugins"].items()) if n not in named]
    out.write(alt_text.t("plugins.catalog_head",
                         fetched=alt_text.t("plugins.fetched_on", date=time.strftime("%m-%d", time.localtime(at)))
                         if at else alt_text.t("plugins.not_fetched_yet"),
                         age=alt_text.t("plugins.catalog_age", days=old) if old and old >= 30 else "",
                         rows="" if rows else alt_text.t("plugins.none") if listed["plugins"] else _none_yet()))
    now = engine_release()
    for n, e in rows:
        d = e.get("plugin") or {}
        out.write("  %-8s %-7s %s\n" % (n, e.get("version"), alt_text.t("plugins.title_pitch", title=(plugin.words(d, "title") or n), pitch=plugin.words(d, "pitch") or plugin.words(d, "description") or "")))
        said = does_here(d)
        out.write(alt_text.t("plugins.catalog_does", does=alt_text.t("plugins.semicolon_sep").join(said) if said else _nothing()))
        if not plugin_update._engine_ok(d.get("engine"), now):
            out.write(alt_text.t("plugins.catalog_engine_old", needs=d.get("engine"), now=now))
        else:
            out.write(alt_text.t("plugins.catalog_how", plugin=n))
    if left_out:
        for x in listed.get("left_out") or []:
            out.write(alt_text.t("plugins.catalog_left_out", repo=x.get("repo"), version=x.get("version", ""), why=x.get("why")))


machines_for = plugin.machines_for  # C-77 G3a: moved to the core, where secret_store needs it too
users_elsewhere = plugin.users_elsewhere


def plugin_json_of(name):
    """An external plugin's plugin.json: its folder's here, else the official list's; None when neither reads."""
    from altention import catalog, plugin_update
    try:
        with open(os.path.join(plugin_update.folder_of(name), "plugin.json"), encoding="utf-8") as f:
            return plugin.check(json.load(f), "%s/plugin.json" % name)
    except (OSError, ValueError, plugin.PluginError):
        pass
    e = ((catalog.load() or {}).get("plugins") or {}).get(name)
    return e.get("plugin") if isinstance(e, dict) else None


def add(name, version=None, yes=False, hooks_ok=False, out=sys.stdout, again=None, apply_cmd=None):
    """C-81 K2: put a plugin from the official list on. Without `yes`, what it would do here and the command that
    puts it on (nothing written); with `yes`, written into the instance as {"source": <its public https address>,
    "version"}, committed and pushed. A plugin with hooks also needs `hooks_ok` (asked on its own: C-61 decision 4).
    Refused (1) when it is not on the list, the instance already names it, the version is not one of its tags, its
    plugin.json there is not usable, or it needs a newer engine. 0 done (or told), 1 refused, 2 a step failed.
    `again`: the command that puts it on, as the one asking runs it (setup.py plugin-add in #setup); `apply_cmd`:
    the one that brings another machine in line for it (setup.py plugin-apply, given the plugin and the machine;
    else ops/apply.py, given the machine). The other machines
    are never done from here (manager 2026-10-21): they are named, with that command."""
    from altention import catalog, plugin_update
    listed = catalog.load()
    if listed is None:
        out.write(alt_text.t("plugins.add_no_catalog"))
        return 1
    e = listed["plugins"].get(name)
    if not e:
        out.write(alt_text.t("plugins.add_not_listed", name=name, listed=alt_text.t("plugins.catalog_has", plugins=alt_text.items(sorted(listed["plugins"]))) if listed["plugins"] else alt_text.t("plugins.in_parens", words=_none_yet())))
        return 1
    try:
        block = config.settings().get("plugins")
    except Exception as ex:
        out.write(alt_text.t("plugins.settings_unreadable_line", error=ex))
        return 2
    if isinstance(block, dict) and name in block:
        out.write(alt_text.t("plugins.add_already", name=name))
        return 1
    tag = version or e["version"]
    if tag != e["version"]:  # another version than the list's newest: it must be one of the tags
        if not plugin_update._tag_key(version):
            out.write(alt_text.t("plugins.add_bad_version", version=version))
            return 1
        try:
            there = catalog.tags(name)
        except catalog.Unreached as ex:
            out.write(alt_text.t("plugins.add_unreached", repo=e["repo"], error=ex))
            return 2
        if version not in there:
            out.write(alt_text.t("plugins.add_no_such_version", name=name, version=version, versions=alt_text.items(there[:8]) or alt_text.t("plugins.none")))
            return 1
    d = e.get("plugin") or {}
    if tag != e["version"]:
        try:
            got, why = catalog.entry(name, tag)
        except catalog.Unreached as ex:
            out.write(alt_text.t("plugins.add_github_unreached", error=ex))
            return 2
        if not got:
            out.write(alt_text.t("plugins.add_unusable", name=name, tag=tag, why=why))
            return 1
        d = got["plugin"]
    now = engine_release()
    if not plugin_update._engine_ok(d.get("engine"), now):
        out.write(alt_text.t("plugins.add_engine_old", name=name, tag=tag, needs=d.get("engine"), now=now))
        return 1
    hooks = plugin_update.watchers({}, d)  # its hooks and a rewrite of replies: they see the conversations
    if not yes:
        said = does_here(d)
        out.write(alt_text.t("plugins.add_head", title=(plugin.words(d, "title") or name), name=name, tag=tag, pitch=plugin.words(d, "pitch") or plugin.words(d, "description") or ""))
        out.write(alt_text.t("plugins.add_will") if said else alt_text.t("plugins.add_will_nothing", nothing=_nothing()))
        for s in said:
            out.write("  - %s\n" % s)
        out.write(alt_text.t("plugins.add_machines", machines=alt_text.t("plugins.machines_all") if d.get("machines", "all") == "all" else alt_text.t("plugins.machines_bot")))
        if hooks:
            out.write(alt_text.t("plugins.add_sees_talk", hooks=alt_text.items(hooks)))
        out.write(alt_text.t("plugins.add_command", command=again or "python3 %s add" % os.path.abspath(__file__), name=name, tag=tag, hooks_ok=" --hooks-ok" if hooks else ""))
        return 0
    if hooks and not hooks_ok:
        out.write(alt_text.t("plugins.add_needs_hooks_ok", name=name, hooks=alt_text.items(hooks)))
        return 1
    source = re.sub(r"\.git$", "", e["repo"]) + ".git"
    ok, why = plugin_update.declare(name, source, tag)
    if not ok:
        out.write(alt_text.t("plugins.add_not_installed", why=why))
        return 1
    from altention import update_go
    unpushed = update_go.push_instance()
    out.write(alt_text.t("plugins.add_written", name=name, source=source, tag=tag, unpushed="" if not unpushed else alt_text.t("plugins.add_unpushed", unpushed=unpushed)))
    if again is None:
        out.write(alt_text.t("plugins.add_next"))
    others = users_elsewhere(d)
    if others:
        out.write(alt_text.t("plugins.add_others", machines=alt_text.items(others), commands=alt_text.t("plugins.semicolon_sep").join(("%s %s %s" % (apply_cmd, name, m)) if apply_cmd else
                                        "python3 %s %s" % (os.path.join(plugin.ENGINE, "ops", "apply.py"), m) for m in others)))
    return 0


def lose(name, out=sys.stdout):
    """C-85 (e): what turning plugin `name` off on a machine loses, in plain words, for Claude to say before asking:
    its plugin.json "lose", the plugins that need it (they go off with it), its schedules, hooks (they stop: the
    conversations are no longer seen) and channels (they stop being updated). Its data stays. 1 when there is no
    such plugin; the core cannot be turned off."""
    plugins, problems = plugin.discover()
    found = {n: (f, d) for n, f, d in plugins}
    if name == "core":
        out.write(alt_text.t("plugins.lose_core"))
        return 1
    if name not in found:
        out.write(alt_text.t("plugins.lose_no_plugin", name=name, plugins=alt_text.items(sorted(n for n in found if n != "core"))))
        return 1
    _f, d = found[name]
    title = plugin.words(d, "title") or name
    out.write(alt_text.t("plugins.lose_head", title=title, name=name, lose=plugin.words(d, "lose") or alt_text.t("plugins.lose_unsaid")))
    users = sorted(plugin.words(found[n][1], "title") or n for n in found if any(
        isinstance(x, dict) and x.get("plugin") == name for x in found[n][1].get("requires", [])))
    if users:
        out.write(alt_text.t("plugins.lose_users", users=alt_text.items(users)))
    try:
        settings = config.settings()
    except Exception:
        settings = {}
    items, _said = plugin.effective_schedules(name, d, settings or {})
    if items and name != "core":
        out.write(alt_text.t("plugins.lose_schedules", schedules=alt_text.items(alt_text.t("plugins.schedule_name_when", name=it.get("name"), when=schedule_words(it)) for it in items)))
    if d.get("hooks"):
        out.write(alt_text.t("plugins.lose_hooks", hooks=alt_text.items(
            "%s%s" % (h.get("event"), alt_text.t("plugins.hook_matcher", matcher=h["matcher"]) if h.get("matcher") else "") for h in d["hooks"])))
    if d.get("channels"):
        out.write(alt_text.t("plugins.lose_channels", channels=alt_text.items("#%s" % c.get("name") for c in d["channels"] if isinstance(c, dict))))
    out.write(alt_text.t("plugins.lose_data_kept"))
    return 0


def list_all(out=sys.stdout, left_out=False, codes=False):
    """One line per plugin, in _ordered's order; under each, its "pitch" (what it does for the user, for the install's
    questions) and the plugins it needs. Drafts (external plugins the instance does not declare, C-61 E1) next, under
    「草稿」, with what to write to turn one on; last the official list's plugins the instance does not name (C-81),
    with `left_out` the list's repositories left out and why."""
    from altention import catalog
    listed = catalog.load()
    drafts = []
    plugins, problems = plugin.discover(drafts=drafts)
    try:
        settings = config.settings()
    except Exception as e:
        settings = None
        problems = problems + [alt_text.t("plugins.list_settings_unreadable", error=e)]
    for name, folder, d in _ordered(plugins):
        out.write("%-8s %-4s %s\n" % (name, d.get("machines", "all"), alt_text.t("plugins.title_folder", title=plugin.words(d, "title"), folder=folder)))
        needs = [x["plugin"] for x in d.get("requires", [])]
        if plugin.words(d, "pitch") or needs:
            out.write("  %s%s\n" % ((plugin.words(d, "pitch") or ""), alt_text.t("plugins.list_needs", needs=alt_text.items(needs)) if needs else ""))
        items, said = plugin.effective_schedules(name, d, settings or {})
        for it in items:
            if name == "core" and it.get("name") not in plugin.CORE_OVERRIDABLE:
                continue  # the core's other lines cannot be changed from the instance
            out.write(alt_text.t("plugins.list_schedule", name=it.get("name"), when=schedule_words(dict(it, core=name == "core"))))
            if it.get("unknown"):
                said = said + [alt_text.t("plugins.list_schedule_unusable", why=it["unknown"], name=name, item=it.get("name"))]
        problems = problems + said
    if drafts:
        out.write(alt_text.t("plugins.list_drafts"))
        for name, folder, d in drafts:
            there = ((listed or {}).get("plugins") or {}).get(name)
            out.write("  %-8s %s\n" % (name, alt_text.t("plugins.draft_line", title=plugin.words(d, "title"), folder=folder, listed=alt_text.t("plugins.draft_listed", version=there["version"]) if there else "")))
        out.write(alt_text.t("plugins.list_draft_how", name=alt_text.t("plugins.placeholder_name"),
                             url=alt_text.t("plugins.placeholder_git_url")))
    try:
        rows = plugin.on_this_machine()[0]
    except Exception:
        rows = []
    for name, words in plugin.external_notes(rows, settings):
        out.write(alt_text.t("plugins.list_note", name=name, words=words))
    for name, words in plugin.optional_lines(rows):  # plugin.format 2: said, not a problem
        out.write(alt_text.t("plugins.name_words", name=name, words=words))
    for name, folder, d, where, why in rows:
        if where == "blocked":  # C-94
            out.write(alt_text.t("plugins.list_blocked", plugin=name, why=why) + "\n")
        elif d is not None and where == "on" and plugin.external(folder) and "uses" not in d:  # on here only (manager)
            out.write(alt_text.t("plugins.list_no_uses", plugin=name) + "\n")
    for name, folder, d in _ordered(plugins) + drafts:
        for where, todo in plugin.retired(d):
            out.write(alt_text.t("plugins.list_retired", name=name, where=where, todo=todo))
    for name, folder, d in plugins:  # an instance entry miswritten (only "version", say): install leaves it as it is
        bad = plugin.source_of(plugin.instance_entry(name, settings))[1] if settings is not None and \
            plugin.external(folder) else None  # and says todo; said here too (#release 11-02)
        if bad:
            problems = problems + [alt_text.t("plugins.list_entry_wrong", name=name, bad=bad)]
    bad = launch.owner_command_problem(((settings or {}).get("core") or {}).get(launch.OWNER_COMMAND.split(".")[1])) \
        if isinstance((settings or {}).get("core"), dict) else None  # (C-201 n1: the bot's moves read it)
    if bad:
        problems = problems + [alt_text.t("plugins.claude_command_" + bad[0], machine=bad[1])]
    catalog_part(listed, settings, out, left_out)
    for p in problems:
        out.write(alt_text.t("plugins.problem_line", problem=p))
        if codes:  # --codes: also for a program (ops/setup.py), in whatever language the words are (C-117 2b)
            out.write("ALT-PROBLEM %s\n" % " ".join(str(p).split()))
    return 1 if problems else 0


_ENDS = ("。", ".", "？", "?", "！", "!")  # i18n: keep (how a plugin.json pitch may end, in any language)
SECRETARY = "planner"  # asked in setup_questions with its times, not among the per-plugin questions (owner 2026-10-16)


def questions(plugins):
    """The install's question for each plugin but the core and the secretary (SECRETARY), in _ordered's order, ready for AskUserQuestion: the install
    skill passes them on word for word (Claude left out progress's need when it wrote them itself, 2026-10-15).
    Words from plugin.json: "title", "pitch", "keep" (what keeping it gives) and "lose" (what is missing without it);
    the sentences on needs are written here, with titles, from "requires"."""
    title = {n: plugin.words(d, "title") or n for n, _, d in plugins}
    needs = {n: [x["plugin"] for x in d.get("requires", [])] for n, _, d in plugins}
    asked = []
    for name, _, d in _ordered(plugins):
        if name in ("core", SECRETARY):
            continue
        mine = alt_text.items(title.get(x, x) for x in needs[name])
        users = alt_text.items(title[n] for n, _, _ in _ordered(plugins) if name in needs[n])
        pitch = (plugin.words(d, "pitch") or "").strip()
        q = alt_text.t("plugins.question_title_pitch", title=title[name], pitch=pitch) if pitch else title[name]
        q += "" if q.endswith(_ENDS) else alt_text.t("plugins.sentence_end")
        if mine:
            q += alt_text.t("plugins.question_needs", needs=mine, title=title[name])
        q += alt_text.t("plugins.question_keep")
        keep = plugin.words(d, "keep") or alt_text.t("plugins.question_keep_default", title=title[name])
        lose = alt_text.t("plugins.question_lose", title=title[name]) + (alt_text.t("plugins.comma_sep") + plugin.words(d, "lose") if plugin.words(d, "lose") else "")
        asked.append({"plugin": name, "header": title[name], "question": q, "multiSelect": False, "options": [
            {"label": alt_text.t("plugins.option_keep"), "description": keep + (alt_text.t("plugins.option_keep_needs", needs=mine) if mine else "")},
            {"label": alt_text.t("plugins.option_off"), "description": lose + (alt_text.t("plugins.option_off_users", users=users) if users else "")}]})
    return asked


def first_question(plugins):
    """The question asked before questions(): keep every optional plugin or turn some off, naming them by title in
    the same order (Claude wrote the list itself once, mixing names and titles, 2026-10-15). Single choice: a
    multi-select left empty counts as not answered."""
    titles = alt_text.items(q["header"] for q in questions(plugins))
    return {"key": "plugins", "values": ["keep", "some"],
            "header": alt_text.t("plugins.first_header"), "question": alt_text.t("plugins.first_question", titles=titles), "multiSelect": False,
            "options": [{"label": alt_text.t("plugins.first_keep"), "description": alt_text.t("plugins.first_keep_desc")},
                        {"label": alt_text.t("plugins.first_some"), "description": alt_text.t("plugins.first_some_desc")}]}


def secretary_question(plugins, again=False, gone=False):
    """Open the secretary or not, from planner's plugin.json; None when planner is not there. Asked with the other
    setup questions, so that once the bot is up its channel is opened without asking again. again: they chose to open
    it before and its channel was never made (setup.py done did not get to it): asked as that, not as new (manager
    2026-10-20, Z trial). gone: its channel was there and is not any more (deleted): asked as that (before again)."""
    d = next((d for n, _, d in plugins if n == SECRETARY), None)
    if d is None:
        return None
    title = plugin.words(d, "title") or SECRETARY
    pitch = (plugin.words(d, "pitch") or "").strip()
    lose = alt_text.t("plugins.secretary_lose", title=title) + (alt_text.t("plugins.comma_sep") + plugin.words(d, "lose") if plugin.words(d, "lose") else "")
    if gone:
        return {"key": "plugins.%s" % SECRETARY, "values": ["on", "off"], "header": alt_text.t("plugins.secretary_header"), "multiSelect": False,
                "question": alt_text.t("plugins.secretary_gone"),
                "options": [{"label": alt_text.t("plugins.secretary_remake"), "description": alt_text.t("plugins.secretary_remake_desc")},
                            {"label": alt_text.t("plugins.secretary_drop"), "description": lose}]}
    if again:
        return {"key": "plugins.%s" % SECRETARY, "values": ["on", "off"], "header": alt_text.t("plugins.secretary_header"), "multiSelect": False,
                "question": alt_text.t("plugins.secretary_again", title=title),
                "options": [{"label": alt_text.t("plugins.secretary_make"), "description": alt_text.t("plugins.secretary_make_desc")},
                            {"label": alt_text.t("plugins.secretary_drop"), "description": alt_text.t("plugins.secretary_lose", title=title) + (alt_text.t("plugins.comma_sep") + plugin.words(d, "lose") if plugin.words(d, "lose") else "")}]}
    return {"key": "plugins.%s" % SECRETARY, "values": ["on", "off"], "header": alt_text.t("plugins.secretary_header"), "multiSelect": False,
            "question": alt_text.t("plugins.secretary_question", title=title, pitch=pitch, end="" if pitch.endswith(_ENDS) or not pitch else alt_text.t("plugins.sentence_end")),
            "options": [{"label": alt_text.t("plugins.secretary_on"), "description": (plugin.words(d, "keep") or title) + alt_text.t("plugins.secretary_on_desc")},
                        {"label": alt_text.t("plugins.secretary_off"), "description": alt_text.t("plugins.secretary_lose", title=title) + (alt_text.t("plugins.comma_sep") + plugin.words(d, "lose") if plugin.words(d, "lose") else "")}]}


def briefing_questions():
    """The secretary's three times, asked once they chose to open it; "values" are planner.briefings.<key> (each a
    schedule's "when", as planner/remind.py BRIEFINGS writes it: the first option is its default)."""
    def ask(key, header, question, options):
        return {"key": "planner.briefings.%s" % key, "values": [w for _, _, w in options], "header": header,
                "question": question, "multiSelect": False,
                "options": [{"label": l, "description": d} for l, d, _ in options]}
    daily = lambda at: {"at": at, "days": "daily"}
    return [
        ask("morning", alt_text.t("plugins.morning_header"), alt_text.t("plugins.morning_question"),
            [(alt_text.t("plugins.morning_0800"), alt_text.t("plugins.daily_8am"), daily("08:00")), ("07:00", alt_text.t("plugins.daily_7am"), daily("07:00")),
             ("09:00", alt_text.t("plugins.daily_9am"), daily("09:00"))]),
        ask("evening", alt_text.t("plugins.evening_header"), alt_text.t("plugins.evening_question"),
            [(alt_text.t("plugins.evening_2200"), alt_text.t("plugins.daily_10pm"), daily("22:00")), ("21:00", alt_text.t("plugins.daily_9pm"), daily("21:00")),
             ("23:00", alt_text.t("plugins.daily_11pm"), daily("23:00"))]),
        ask("weekly", alt_text.t("plugins.weekly_header"), alt_text.t("plugins.weekly_question"),
            [(alt_text.t("plugins.weekly_sun_2100"), alt_text.t("plugins.weekly_sun_9pm"), {"at": "21:00", "days": ["sun"]}),
             (alt_text.t("plugins.weekly_sun_2000"), alt_text.t("plugins.weekly_sun_8pm"), {"at": "20:00", "days": ["sun"]}),
             (alt_text.t("plugins.weekly_fri_1800"), alt_text.t("plugins.weekly_fri_6pm"), {"at": "18:00", "days": ["fri"]})]),
    ]


def setup_questions(plugins, zone, unpacked):
    """The install's first questions (five, and the secretary's when planner is there), in #setup's order (time zone,
    permission, talk limit, update, the optional parts: C-48), word for word as the skill passes them on (Claude wrote them itself once
    and mixed in English and setting names, 2026-10-15). The permission modes keep Claude Code's own names, the ones
    its screen shows, with their meaning in front of each description. "key" and "values" are for the skill: the
    setting each answer goes into and the value of each option, in order; the person sees neither. zone: this machine's time zone
    (None: nothing says); unpacked: the engine has no .git (it never updates itself, nor says a release is out)."""
    def ask(key, header, question, options, values):
        return {"key": key, "values": values, "header": header, "question": question, "multiSelect": False,
                "options": [{"label": l, "description": d} for l, d in options]}
    if zone is None:  # nothing on this machine says
        zones = [("UTC", True, alt_text.t("plugins.zone_utc_unread")), ("Asia/Taipei", False, alt_text.t("plugins.zone_taipei"))]
    elif zone == "UTC":
        zones = [("UTC", True, alt_text.t("plugins.zone_utc_here")), ("Asia/Taipei", False, alt_text.t("plugins.zone_taipei"))]
    else:
        zones = [(zone, True, alt_text.t("plugins.zone_here")), ("UTC", False, alt_text.t("plugins.zone_utc"))]
    return [
        ask("core.timezone", alt_text.t("plugins.zone_header"), alt_text.t("plugins.zone_question"),
            [(alt_text.t("plugins.recommended_option", option=z) if best else z, d) for z, best, d in zones], [z for z, _, _ in zones]),
        ask("dcbot.default_permission", alt_text.t("plugins.permission_header"), alt_text.t("plugins.permission_question"),
            [(alt_text.t("plugins.permission_auto"), alt_text.t("plugins.permission_auto_desc")),
             ("manual", alt_text.t("plugins.permission_manual_desc")),
             ("bypassPermissions", alt_text.t("plugins.permission_bypass_desc"))],
            ["auto", "manual", "bypassPermissions"]),
        ask("dcbot.talk_limit", alt_text.t("plugins.talk_header"), alt_text.t("plugins.talk_question"),
            [(alt_text.t("plugins.talk_10"), alt_text.t("plugins.talk_10_desc")), (alt_text.t("plugins.talk_30"), alt_text.t("plugins.talk_30_desc")),
             (alt_text.t("plugins.talk_unlimited"), alt_text.t("plugins.talk_unlimited_desc"))], [10, 30, 0]),
        ask("core.update", alt_text.t("plugins.update_header"), alt_text.t("plugins.update_question") + (
            alt_text.t("plugins.update_unpacked") if unpacked else ""),
            [(alt_text.t("plugins.update_notify"), alt_text.t("plugins.update_notify_desc")),
             (alt_text.t("plugins.update_auto"), alt_text.t("plugins.update_auto_desc"))], ["notify", "release"]),
        first_question(plugins),
    ] + [q for q in [secretary_question(plugins)] if q]


def times_question():
    """C-48: the secretary's suggested times, or choose each one (briefing_questions); asked once it is opened."""
    return {"key": "planner.times", "values": ["suggested", "custom"], "header": alt_text.t("plugins.times_header"), "multiSelect": False,
            "question": alt_text.t("plugins.times_question"),
            "options": [{"label": alt_text.t("plugins.times_suggested"), "description": alt_text.t("plugins.times_suggested_desc")},
                        {"label": alt_text.t("plugins.times_custom"), "description": alt_text.t("plugins.times_custom_desc")}]}


PLANS = (("Pro", 1, None), ("Max", 5, None), ("Ultra", 10, None))  # usage.plan as
# [name, how many Pro allowances a week, unused: the option's words are _plan_words()], as claude.com/pricing puts it (2026-11: Max "5x Pro usage", Ultra "10x Pro
# usage" a week; Max 20x no longer listed). At most 4 options with "none", so older names are typed (PLANS_TYPED).
PLANS_TYPED = {"Max 5x": ("Max", 5), "Max 20x": ("Max 20x", 20)}  # an old subscriber not moved yet types these
def _plan_words():
    """Each plan's option label and what a week of it is."""
    t = alt_text.t
    return {"Pro": ("Pro", t("plugins.plan_week_pro")),
            "Max": (t("plugins.plan_label_max"), t("plugins.plan_week_max")),
            "Ultra": (t("plugins.plan_label_ultra"), t("plugins.plan_week_ultra"))}


def plan_question():
    """The plan, for the usage board's subscription limits (the install skill's own words until C-48); values are
    the plan's name, "none" for not reading the limits. Another plan typed in: "<name>=<Pro allowances>"."""
    words = _plan_words()
    return {"key": "usage.plan", "values": [n for n, _, _ in PLANS] + ["none"], "header": alt_text.t("plugins.plan_header"), "multiSelect": False,
            "question": alt_text.t("plugins.plan_question"),
            "options": [{"label": words[n][0], "description": alt_text.t("plugins.plan_option_desc", week=words[n][1])}
                        for n, _, _ in PLANS]
            + [{"label": alt_text.t("plugins.plan_none"), "description": alt_text.t("plugins.plan_none_desc")}]}


PROGRESS_EVERY = ("10m", "30m", "1h")  # C-47: until the measurement (10/26), the default first (manager 2026-10-19)


def progress_question():
    """How often progress sums up the projects (C-47): plugins.progress.schedules.run.when.every."""
    words = {"10m": alt_text.t("plugins.every_10m"), "30m": alt_text.t("plugins.every_30m"), "1h": alt_text.t("plugins.every_1h")}
    return {"key": "progress.every", "values": list(PROGRESS_EVERY), "header": alt_text.t("plugins.progress_header"), "multiSelect": False,
            "question": alt_text.t("plugins.progress_question"),
            "options": [{"label": "%s%s" % (words[v], alt_text.t("plugins.recommended") if i == 0 else ""),
                         "description": d} for i, (v, d) in enumerate(zip(PROGRESS_EVERY, (
                             alt_text.t("plugins.progress_10m_desc"), alt_text.t("plugins.progress_30m_desc"), alt_text.t("plugins.progress_1h_desc"))))]}


def language_question():
    """v0.8.0 C-117 4e: #setup's first question, the installation's language (ops/setup.py answer: written by
    altention/language.py set_language, as `altention language set`). Each language is named and described in its
    own words, so the person finds theirs whatever the installation speaks now; that one first, as recommended."""
    current = alt_text.lang()
    if current not in alt_text.LANGUAGES:  # the tests' fake language (xx): `language set` refuses it, so not offered
        current = alt_text.LANGUAGES[0]  # (support-2's v0.8.0 run: #setup stuck on a first option it then refused)
    codes = [current] + [c for c in alt_text.LANGUAGES if c != current]
    return {"key": "core.language", "values": codes, "header": alt_text.t("plugins.language_header"), "multiSelect": False,
            "question": alt_text.t("plugins.language_question"),
            "options": [{"label": alt_text.lookup("plugins.language_name", c) + (alt_text.t("plugins.recommended") if not i else ""),
                         "description": alt_text.lookup("plugins.language_desc", c)} for i, c in enumerate(codes)]}


def install_question():
    """#setup's question right after the language (C-57 S2): a new installation, or back from the backups."""
    return {"key": "install", "values": ["new", "restore"], "header": alt_text.t("plugins.install_header"), "multiSelect": False,
            "question": alt_text.t("plugins.install_question"),
            "options": [{"label": alt_text.t("plugins.install_new"), "description": alt_text.t("plugins.install_new_desc")},
                        {"label": alt_text.t("plugins.install_restore"), "description": alt_text.t("plugins.install_restore_desc")}]}


def machine_question(names, listed=False):
    """Which old machine this one takes the place of, after a restore (the install skill's words; C-45). names:
    [(name, [where])] as instance.names() gives them; the last option keeps this machine's own name, offered only
    when the instance has no machine list (listed): a machine the list does not have installs nothing (C-57 S2;
    adding a machine to a set that is still in use is another thing, not a restore: manager 2026-10-20)."""
    only = ["plugins.json"]  # instance.ONLY_SETTINGS
    shown, rest = (names[:4], names[4:]) if listed else (names[:3], names[3:])  # four options at most: the others typed
    return {"key": "machine", "values": [n for n, _ in shown] + ([] if listed else [""]) + [n for n, _ in rest],
            "header": alt_text.t("plugins.machine_header"), "multiSelect": False,
            "question": alt_text.t("plugins.machine_question")
                        + (alt_text.t("plugins.machine_others", names=alt_text.items(n for n, _ in rest)) if rest else "")
                        + (alt_text.t("plugins.machine_listed") if listed else ""),
            "options": [{"label": n, "description": alt_text.t("plugins.machine_only_settings")
                         if w == only else alt_text.t("plugins.machine_appears", where=alt_text.items(w))} for n, w in shown]
            + ([] if listed else [{"label": alt_text.t("plugins.machine_new"),
                                   "description": alt_text.t("plugins.machine_new_desc")}])}


def tour_question():
    """The last question of #setup, once it is done: the tour (the tour skill's own opening, word for word)."""
    return {"key": "tour", "values": ["start", "later", "no"], "header": alt_text.t("plugins.tour_header"), "multiSelect": False,
            "question": alt_text.t("plugins.tour_question"),
            "options": [{"label": alt_text.t("plugins.tour_start"), "description": alt_text.t("plugins.tour_start_desc")},
                        {"label": alt_text.t("plugins.later"), "description": alt_text.t("plugins.tour_later_desc")},
                        {"label": alt_text.t("plugins.tour_no"), "description": alt_text.t("plugins.tour_no_desc")}]}


BACKUPS = (("instance", None), ("logs", "chatlog"), ("progress", "progress"), ("planner", SECRETARY))  # remote.py's
# names, the plugin each needs; what each holds: _backup_words()


def _backup_words():
    return {"instance": alt_text.t("plugins.backup_instance"),
            "logs": alt_text.t("plugins.backup_logs"),
            "progress": alt_text.t("plugins.backup_progress"),
            "planner": alt_text.t("plugins.backup_planner")}


def backup_questions(off=()):
    """The install's backup questions (C-25, decisions 1a, 2a, 4a): now or later, then which ones, one private repo
    each. A part turned off here (`off`: its plugin's name) is not offered; the instance always is. The chat records
    are offered like the others, with what they hold said plainly (verbatim): "values" are ops/remote.py's names."""
    import remote
    holds = _backup_words()
    items = [(n, holds[n]) for n, p in BACKUPS if p is None or p not in off]
    theirs = [(n, alt_text.t("plugins.backup_plugin_data", plugin=pl, folder=f)) for n, f, _p, pl in remote.plugin_data(private_only=True)]
    # C-61 E4: the private data of the external plugins on here, in questions of their own, MOST_OPTIONS each: in one
    # with the built-ins, a question may hold no more than four, and they were dropped (11-02 real test item 5)
    chunks = [theirs[i:i + MOST_OPTIONS] for i in range(0, len(theirs), MOST_OPTIONS)]
    return [
        {"key": "backup", "values": ["now", "later"], "header": alt_text.t("plugins.backup_header"), "multiSelect": False,
         "question": alt_text.t("plugins.backup_question", more=alt_text.t("plugins.backup_more_plugins") if theirs else alt_text.t("plugins.backup_more")),
         "options": [{"label": alt_text.t("plugins.backup_now"), "description": alt_text.t("plugins.backup_now_desc")},
                     {"label": alt_text.t("plugins.later"), "description": alt_text.t("plugins.backup_later_desc")}]},
        {"key": "backup.items", "values": [n for n, _ in items], "header": alt_text.t("plugins.backup_items_header"), "multiSelect": True,
         "question": alt_text.t("plugins.backup_items_question"),
         "options": [{"label": remote.label(n), "description": d} for n, d in items]},
    ] + [{"key": PLUGIN_BACKUPS + ("" if i == 0 else ".%d" % (i + 1)), "values": [n for n, _ in chunk],
          "header": alt_text.t("plugins.backup_plugins_header"), "multiSelect": True,
          "question": alt_text.t("plugins.backup_plugins_question", group=alt_text.t("plugins.backup_group", group=i + 1, groups=len(chunks)) if len(chunks) > 1 else ""),
          "options": [{"label": remote.label(n), "description": d} for n, d in chunk]} for i, chunk in enumerate(chunks)]


MOST_OPTIONS = 4  # AskUserQuestion's most options in one question: no setup question offers more (test_setup)
PLUGIN_BACKUPS = "backup.plugins"  # the plugins' data questions' keys: this, then backup.plugins.2, ...


def plugin_backup_key(key):
    return key == PLUGIN_BACKUPS or key.startswith(PLUGIN_BACKUPS + ".")


def standby_questions(machines, primary, chosen=None):
    """C-163 d3a: which machine is the bot's standby (only with another machine on the list), then how (#release's
    words, design section 10). `machines`: the candidates (altention.standby.candidates()); `chosen`: the first
    answer, for the second question's words."""
    return [
        {"key": "standby", "values": list(machines) + ["no"], "header": alt_text.t("plugins.standby_header"), "multiSelect": False,
         "question": alt_text.t("plugins.standby_question", primary=primary),
         "options": [{"label": m, "description": alt_text.t("plugins.standby_option", machine=m)} for m in machines] +
                    [{"label": alt_text.t("plugins.standby_not_now"), "description": alt_text.t("plugins.standby_later_desc")}]},
        {"key": "standby.mode", "values": ["auto", "notify"], "header": alt_text.t("plugins.standby_mode_header"), "multiSelect": False,
         "question": alt_text.t("plugins.standby_mode_question", standby=chosen or alt_text.t("plugins.that_machine"), primary=primary),  # (#release 11-08)
         "options": [{"label": alt_text.t("plugins.standby_auto"), "description": alt_text.t("plugins.standby_auto_desc", standby=chosen or alt_text.t("plugins.that_machine"), primary=primary)},
                     {"label": alt_text.t("plugins.standby_notify"), "description": alt_text.t("plugins.standby_notify_desc", primary=primary)}]},
    ]


def health_question():
    """C-163 d3b (design section 6, #release's words): the outside dead man's switch, off unless the owner says yes."""
    return {"key": "healthchecks", "values": ["yes", "no"], "header": alt_text.t("plugins.health_header"), "multiSelect": False,
            "question": alt_text.t("plugins.health_question"),
            "options": [{"label": alt_text.t("plugins.health_yes"), "description": alt_text.t("plugins.health_yes_desc")},
                        {"label": alt_text.t("plugins.health_no"), "description": alt_text.t("plugins.health_no_desc")}]}


def off_here():
    """The plugins plainly turned off (or placed elsewhere, drafts, blocked) on this machine; an unknown one counts as on."""
    try:
        rows, _ = plugin.on_this_machine()
    except Exception:
        return set()
    return {n for n, _, _, w, _ in rows if w in ("off", "disabled", "draft", "blocked")}


def questions_main(as_json, setup=False, out=None, times=False, backup=False):
    out = out or sys.stdout
    plugins, problems = plugin.discover()
    if backup:
        asked = backup_questions(off_here())
    elif times:
        asked = briefing_questions()
    elif setup:
        import instance
        asked = setup_questions(plugins, instance.system_timezone(None), not os.path.exists(os.path.join(plugin.ENGINE, ".git")))
    else:
        asked = questions(plugins)
    if as_json:
        json.dump(asked, out, ensure_ascii=False, indent=1)
        out.write("\n")
    else:
        for a in asked:
            out.write("%s\n%s\n" % (a["question"], "".join(alt_text.t("plugins.option_line", label=o["label"], description=o["description"]) for o in a["options"])))
    for p in problems:
        (sys.stderr if as_json else out).write(alt_text.t("plugins.problem_line", problem=p))
    return 1 if problems else 0


def refresh_report(now=None):
    """After apply --write: this machine's report of what apply would change (3a.12, the minute round writes it every
    15 minutes for doctor) is worked out again at once, so doctor never shows one older than what was just written
    (it said "會補 planner/…" for a quarter hour after install.sh had added them, and a Claude took that for "not
    installed", 2026-10-15). Never stops apply: a report that cannot be made is removed, so it is not shown stale."""
    import time
    path = None
    try:
        from altention import cron_schedule
        if cron_schedule.load():
            raise RuntimeError(cron_schedule.BROKEN)
        machine = plugin.this_machine([])
        if not machine:
            raise RuntimeError(alt_text.t("plugins.no_machine_name"))
        path = cron_schedule.report_paths(machine)[0]
        rep = report()
        rep["at"] = int(now if now is not None else time.time())
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(rep, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, path)
    except Exception as e:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
        print(alt_text.t("plugins.report_not_refreshed", name=type(e).__name__, error=str(e)[:120]))


def setup_one(name, item, out=sys.stdout):
    """plugins.py setup <plugin> <item>: one setup item of an external plugin on here run by hand (C-61 E2): a lazy
    one, or one given up on after failing twice (a run that goes through takes it up again by itself)."""
    from altention import plugin_update
    rows, _ = plugin.on_this_machine()
    row = next((r for r in rows if r[0] == name and r[2] is not None and plugin.external(r[1])), None)
    if row is None:
        out.write(alt_text.t("plugins.setup_no_plugin", name=name))
        return 1
    _, folder, d, where, why = row
    if where != "on":
        out.write(alt_text.t("plugins.setup_not_on", name=name, why=why or where))
        return 1
    if item not in [i.get("name") for i in d.get("setup", [])]:
        out.write(alt_text.t("plugins.setup_no_step", name=name, item=item, steps=alt_text.items(i.get("name") for i in d.get("setup", []))))
        return 1
    version = plugin_update.head(folder) if os.path.isdir(os.path.join(folder, ".git")) else ""
    ran = plugin_update.run_setup(name, folder, d, version, only=item, log=lambda t: out.write(t.rstrip("\n") + "\n"))
    for n, st, words in ran:
        out.write(alt_text.t("plugins.setup_result", step=n, result={"ran": alt_text.t("plugins.step_ran")}.get(st, alt_text.t("plugins.step_failed")), words=words))
    return 0 if ran and ran[0][1] in ("ran", "record") else 1


def uses_main(name, as_json, out=None):
    """altention plugins uses NAME [--json]: which of its uses can be used here now (plugin.format 2). Exit 0;
    1 when there is no such plugin or interfaces.json cannot be read."""
    out = out or sys.stdout
    try:
        got = plugin.uses_now(name)
    except plugin.PluginError as e:
        out.write(alt_text.t("plugin.interfaces_unreadable", error=e) + "\n")
        return 1
    if got is None:
        out.write(alt_text.t("setup.steps_no_plugin", plugin=name) + "\n")
        return 1
    where, uses = got
    if as_json:
        json.dump({"plugin": name, "where": where, "uses": uses}, out, ensure_ascii=False)
        out.write("\n")
        return 0
    for n, u in uses.items():
        out.write("%s %s%s%s\n" % ("✓" if u["ok"] else "✗", n, alt_text.t("plugins.uses_optional") if u["optional"] else "",
                                    alt_text.t("plugins.colon_sep") + u["why"] if u.get("why") else ""))
    return 0


def main(argv, again=None, apply_cmd=None):
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    from altention import engine_id
    if (argv[:1] == ["apply"] and "--write" in argv) or argv[:1] == ["restore"]:
        why = engine_id.refusal(plugin.ENGINE, "plugins.py %s" % argv[0])
        if why:  # a worktree or a second clone would add every line and hook again (code-review 2026-10-06)
            print(why)
            return 1
    elif argv[:1] in (["plan"], ["show"], ["held"], ["apply"], ["list"], ["backups"]):
        said = engine_id.warning(plugin.ENGINE)
        if said:
            print(said)
    if argv == ["report"]:  # 3a.12: read only; the minute round takes the JSON and keeps it (cron_schedule.py)
        json.dump(report(), sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0
    if argv[:1] == ["list"] and set(argv[1:]) <= {"--catalog", "--catalog-now", "--codes"}:
        if "--catalog-now" in argv:
            from altention import catalog
            state, words = catalog.refresh(force=True)
            print(words or (alt_text.t("plugins.catalog_recent") if state == "kept" else alt_text.t("plugins.catalog_state", state=state)))
        return list_all(sys.stdout, left_out="--catalog" in argv, codes="--codes" in argv)
    if argv[:1] == ["add"] and 2 <= len([a for a in argv if not a.startswith("--")]) <= 3 \
            and set(a for a in argv if a.startswith("--")) <= {"--yes", "--hooks-ok"} \
            and ("--hooks-ok" not in argv or "--yes" in argv):
        rest = [a for a in argv[1:] if not a.startswith("--")]
        return add(rest[0], rest[1] if len(rest) > 1 else None, "--yes" in argv, "--hooks-ok" in argv, out=sys.stdout, again=again, apply_cmd=apply_cmd)
    if argv[:1] == ["uses"] and len([a for a in argv if a != "--json"]) == 2:
        return uses_main([a for a in argv[1:] if a != "--json"][0], "--json" in argv)
    if argv[:1] == ["lose"] and len(argv) == 2:
        return lose(argv[1], sys.stdout)
    if argv[:1] == ["setup"] and len(argv) == 3:
        return setup_one(argv[1], argv[2])
    if argv[:1] == ["questions"] and set(argv[1:]) <= {"--json", "--setup", "--times", "--backup"} \
            and len({"--setup", "--times", "--backup"} & set(argv)) <= 1:
        return questions_main("--json" in argv, "--setup" in argv, times="--times" in argv, backup="--backup" in argv)
    if argv[:1] == ["plan"]:
        return plan()
    if argv[:1] == ["apply"]:
        write, codes, allow, hold, moved, rest = False, False, [], [], [], argv[1:]
        while rest:  # nothing unknown is ignored: a mistyped flag must not turn into a write
            a = rest.pop(0)
            if a == "--write":
                write = True
            elif a == "--codes":
                codes = True
            elif a == "--allow-time" and rest and not rest[0].startswith("-"):
                allow.append(rest.pop(0))
            elif a == "--hold" and rest and not rest[0].startswith("-"):
                hold.append(rest.pop(0))
            elif a == "--moved-from" and rest and not rest[0].startswith("-"):
                moved.append(rest.pop(0))  # an old engine folder that is gone: its lines and hooks are ours (C-17)
            else:
                print(alt_text.t("plugins.apply_bad_arg", arg=a))
                return 2
        rc = apply(write, allow, hold=hold, moved_from=moved, codes=codes)
        if write:
            refresh_report()
        if rc == 0 and write:
            print("ALT-STEP-OK plugins-apply")  # ops/apply.py's remote step checks for it (not just the exit status)
        return rc
    if argv[:1] == ["backups"]:
        return backups()
    if argv[:1] == ["held"] and len(argv) > 1:
        return held(argv[1:])
    if argv[:1] == ["restore"] and len(argv) == 2:
        try:
            problems = []
            applycore.MACHINE[0] = plugin.this_machine(problems)
            with applycore.one_at_a_time(), applycore.home_lock():
                try:
                    done = applycore.restore(argv[1], os.path.realpath(plugin.ENGINE))
                except (OSError, ValueError) as e:
                    raise applycore.Refused(alt_text.t("plugins.restore_error", error=e))
            print(alt_text.t("plugins.restored", files=alt_text.items(done)))
            return 0
        except applycore.Refused as e:
            print(alt_text.t("plugins.not_restored", error=e))
            return 1
    if argv[:1] == ["show"]:
        rest = [a for a in argv[1:] if a != "--json"]
        return show(rest[0] if rest else None, "--json" in argv)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
