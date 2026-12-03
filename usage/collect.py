#!/usr/bin/env python3
"""Usage boards in the dashboard channel, the instance's usage.channel (hourly from cron on the machine with the `usage` role).

  python3 usage/collect.py            gather, post the boards
  python3 usage/collect.py --print    gather, print the boards instead

Two kinds of numbers:
- the subscription's limits (this 5-hour window, this week): the whole Claude account, read from the answer to one
  request on the cheapest model each round (read_limits: `claude -p`, its rate_limit_event; no screen is read);
  unless the instance's usage.subscription_limits is false (on when not set: owner 2026-10-16);
- this Linux user's usage on each machine in plugins.usage.sources of the instance's plugins.json (usage/remote.py:
  ccusage, Claude Code and Codex, priced like the API). Not what the subscription costs, but proportional. Not set
  (what an install leaves): this machine alone, the one collecting, where usage/install.sh put ccusage; other
  machines are added by listing them (each needs usage/install-node.sh run there once).
Each run also appends a sample to ~/.local/share/usage/samples.jsonl, so weeks can be compared later, and leaves
every machine's conversations (what each cost in the last 7 and 30 days) in ~/.local/share/usage/spend.json for
usage/spend.py (C-98).
Each round notes in ~/.cache/usage/state.json when it last posted the boards ("last_run"), why the last round that
stopped did ("last_failed": when, why; cleared by a round that ends), and the machines it could not read
("last_errors"): doctor reads them (a round that failed every hour was silent before: owner's re-install 2026-10-15).
Project names: the projects board and the chart name a project by its folder (usage/remote.py). The instance's
usage.project_names, {"folder name": "shown name"}, shows folders under another name; folders given the same name are
one row, their costs added (a project whose folder moved or was renamed: 11-12). Folders not in it are shown as before;
a value that is not such a map is noted ("names_problem", for doctor) and the folder names are shown. spend.json keeps
the folder names.
"""
import datetime
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME_REPO = os.path.dirname(HERE)
SAMPLES = os.path.expanduser("~/.local/share/usage/samples.jsonl")
WORDS = []  # the plugin's own table of words (usage/locale/<language>.json; C-117 1c), read once


def _words():
    if not WORDS:
        if HOME_REPO not in sys.path:  # run by cron as a script: the engine is not on the path before load_settings()
            sys.path.insert(0, HOME_REPO)
        from altention import text as alt_text
        WORDS.append(alt_text.for_plugin("usage", HERE))
    return WORDS[0]


def t(key, **fields):
    """Words of the boards and the cron log in the installation's language."""
    return _words().t(key, **fields)


SWITCH = "usage.subscription_limits"  # true: the subscription's limits are read, by one request an hour (read_limits)


def load_settings():
    """(channel, plan, limits) from the instance's usage.channel, usage.plan and SWITCH; plan is [name, how many Pro
    allowances], or None when not set (the boards then say so and show no Pro multiples: never a guessed plan);
    limits is True when SWITCH is true or not set (on by default, owner 2026-10-16: reading costs one request an
    hour, made with the owner's subscription; false turns it off, any other value is said and taken as off). Unreadable settings or a malformed plan: (None, why), and the round is skipped (never a
    guessed channel)."""
    try:
        sys.path.insert(0, HOME_REPO)
        from altention import config
        channel, plan = config.setting("usage.channel"), config.setting("usage.plan")
        limits = config.setting(SWITCH, True)
        if config.setting("setup.done", True) is False:  # C-48: nothing spent before #setup is done
            limits = "setup"
    except Exception as e:
        return None, t("usage.settings_unreadable", e=e)
    if not channel:
        return None, t("usage.no_channel")
    if plan is not None and not (isinstance(plan, (list, tuple)) and len(plan) == 2 and isinstance(plan[0], str)
            and isinstance(plan[1], (int, float)) and not isinstance(plan[1], bool)):
        return None, t("usage.plan_malformed", plan=plan)
    return (str(channel), None if plan is None else (plan[0], plan[1]), limits), None


def state_path():
    return os.path.expanduser("~/.cache/usage/state.json")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def note(**fields):
    """Merge `fields` into state.json (None removes a key). Never raises: the boards matter more than the note."""
    path = state_path()
    try:
        with open(path) as f:
            st = json.load(f)
        st = st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        st = {}
    for k, v in fields.items():
        if v is None:
            st.pop(k, None)
        else:
            st[k] = v
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w") as f:
            json.dump(st, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def spend_path():
    return os.path.expanduser("~/.local/share/usage/spend.json")


DAILY_KEPT = 35  # days of each machine's spend kept for spend.py --v 2 (it shows 30)


def daily_kept(daily, today):
    """[[date, dollars]] of ccusage's daily rows (one per agent and day) for the last DAILY_KEPT days to `today`."""
    try:
        first = (datetime.date.fromisoformat(today) - datetime.timedelta(days=DAILY_KEPT - 1)).isoformat()
    except (TypeError, ValueError):
        return []
    days = {}
    for d in daily:
        if isinstance(d, dict) and isinstance(d.get("date"), str) and first <= d["date"] <= today \
                and isinstance(d.get("cost"), (int, float)):
            days[d["date"]] = days.get(d["date"], 0.0) + d["cost"]
    return [[k, round(v, 4)] for k, v in sorted(days.items())]


def save_spend(results, today, now=None):
    """spend.json: {"v": 1, "at", "today", "machines": [{"machine", "sessions" (remote.py's), "since" and "daily"
    ([[date, dollars]] of its last DAILY_KEPT days, every agent together: spend.py --v 2's "days"), or "error", or
    "old": true for a remote.py from before C-98}]}, rewritten whole (a temporary file, then a rename) in the samples'
    private folder. Never raises: a round's boards matter more."""
    machines = []
    for r in results:
        m = {"machine": r["machine"]}
        if r.get("error"):
            m["error"] = r["error"]
        elif isinstance(r.get("sessions"), list):
            m["sessions"], m["since"] = r["sessions"], r.get("since")
            m["daily"] = daily_kept(r.get("daily") or [], today)
        else:
            m["old"] = True
        machines.append(m)
    path = spend_path()
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"v": 1, "at": time.time() if now is None else now, "today": today, "machines": machines}, f,
                      ensure_ascii=False)
        os.replace(path + ".tmp", path)
    except OSError as e:
        print(t("usage.spend_unwritable", when=time.strftime("%F %T"), e=e), file=sys.stderr)


def default_sources(config):
    """plugins.usage.sources when it is not set: this machine, the one collecting (the install put ccusage here)."""
    return [config.this_machine()]


def switched_off(value):
    """Why the limits are not read, for the board, when SWITCH is not true."""
    if value == "setup":
        return t("usage.off_setup")
    if value is False:
        return t("usage.off_switched")
    return t("usage.switch_malformed", switch=SWITCH, value=json.dumps(value, ensure_ascii=False))


NAMES = "usage.project_names"  # {folder name: shown name}, for the projects board and the chart


def project_names(value):
    """(names, problem) from NAMES' value: ({}, None) when it is not set; a value that is not {text: text} (neither
    side empty) is not used at all, and problem says so."""
    if value is None:
        return {}, None
    if isinstance(value, dict) and all(isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
                                       for k, v in value.items()):
        return {k: v.strip() for k, v in value.items()}, None
    return {}, t("usage.names_malformed", value=json.dumps(value, ensure_ascii=False)[:150])


def merged(results, names):
    """`results` with each machine's projects shown by `names`: rows that come to share a name and agent are one, cost
    and tokens added, the latest last; sorted by cost again. Other fields and the input are left as they are."""
    if not names:
        return results
    out = []
    for r in results:
        if not isinstance(r.get("projects"), list):
            out.append(r)
            continue
        rows = {}
        for p in r["projects"]:
            name = names.get(p.get("project"), p.get("project"))
            q = rows.get((p.get("agent"), name))
            if q is None:
                rows[(p.get("agent"), name)] = dict(p, project=name)
                continue
            q["cost"] = (q.get("cost") or 0) + (p.get("cost") or 0)
            q["tokens"] = (q.get("tokens") or 0) + (p.get("tokens") or 0)
            q["last"] = max(q.get("last") or "", p.get("last") or "")
        out.append(dict(r, projects=sorted(rows.values(), key=lambda p: -(p.get("cost") or 0))))
    return out


CHANNEL, PLAN = None, None  # set by main() from load_settings(); PLAN None: usage.plan not set
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # date.weekday() 0-6, as keys usage.day_<day>


def plan_unset():
    """What the limits board says when usage.plan is not set (and how to set it)."""
    return t("usage.plan_unset")
CLAUDE = os.path.expanduser("~/.local/bin/claude")


def inventory():
    sys.path.insert(0, HOME_REPO)
    from altention import config  # the instance's machine list, or the old one
    return config.inventory()


def machine_usage(name, m, days=31):
    """usage/remote.py on one machine (here, or over SSH with its aliases), run as it is: never a pull, here or there
    (every hour that would take a release unchecked, past update.py's load check; the engine's own update round
    moves it: C-10). Here: this very engine's, never the engine the list's entry names (it may be another
    checkout); there: that machine's engine (config.engine_on)."""
    here = os.uname().nodename.split(".")[0].lower() == name.lower() or "local" in m.get("ssh", [])
    sys.path.insert(0, HOME_REPO)
    from altention import config  # that machine's engine: its entry's "engine", else the default place
    cmd = "cd %s && python3 usage/remote.py %d" % (config.engine_on(m), days)
    whys = []  # what each try ran into, for the board: not one word for every way it fails
    for alias in (["local"] if here else [a for a in m.get("ssh", []) if a != "local"]):
        argv = [sys.executable, os.path.join(HERE, "remote.py"), str(days)] if alias == "local" else \
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias, cmd]
        via = "" if alias == "local" else t("usage.via", alias=alias)
        try:
            r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=900)
        except subprocess.TimeoutExpired:
            whys.append(t("usage.remote_timeout", via=via))
            continue
        last = ([x.strip() for x in r.stderr.split("\n") if x.strip()] or [""])[-1][:150]
        if r.returncode == 0 and r.stdout.strip():
            try:
                data = json.loads(r.stdout)
            except ValueError:
                whys.append(t("usage.remote_unreadable", via=via))
                continue
            data["machine"] = name
            return data
        if alias != "local" and r.returncode == 255:
            whys.append(t("usage.unreachable", via=via, detail=t("usage.colon") + last if last else ""))
        else:
            if last.startswith("ALT-ERROR "):
                last = _words().lookup("usage." + last[len("ALT-ERROR "):]) or last
            elif last == "沒有 ccusage：先跑 usage/install-node.sh":  # i18n: keep (older remote.py)
                last = t("usage.no_ccusage")
            whys.append(t("usage.remote_failed", via=via, returncode=r.returncode, detail=t("usage.colon") + last if last else ""))
    return {"machine": name, "error": t("usage.whys_sep").join(whys) or t("usage.no_alias")}


# The subscription's limits come with the answer to one request (K-04; measured on 2.1.299): `claude -p` with
# stream-json output gives a rate_limit_event whose rate_limit_info.unifiedWindows has five_hour and seven_day, each
# {utilization: 0..1 (more when over), resetsAt: epoch seconds}; on 2.1.312 and 2.1.316 seven_day alone, so a window
# that is not there is skipped and the board says so. Opening Claude Code alone gives nothing (its statusLine has no
# rate_limits before a request), so each round sends PROMPT on the cheapest model. Nothing of the owner's is loaded
# (no settings, hooks, MCP servers or tools; an empty folder of its own), and nothing is kept (no transcript).
# unifiedWindows is not in Claude Code's documentation: this reads it as measured on 2.1.299 and 2.1.316 (usage/samples/). After
# an update, measure again against that sample (REPAIR). Not measured: the answer when a limit is used up (status
# "rejected"); the request then may fail without the event, and the board says so ("請求失敗…").
PROMPT = "Reply with the single character 1."
PROBE = ["-p", "--model", "haiku", "--no-session-persistence", "--setting-sources", "project", "--strict-mcp-config",
         "--tools", "", "--output-format", "stream-json", "--verbose"]
PROBE_SECS = 120
WINDOWS = (("five_hour", "Current session"), ("seven_day", "Current week (all models)"))  # the titles samples have
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def changed():
    """The start of every "why" of an answer not in the shape measured (the tests look for it)."""
    return t("usage.changed")


def __getattr__(name):  # CHANGED and PLAN_UNSET as before (the tests read CHANGED), looked up when read
    if name == "CHANGED":
        return changed()
    if name == "PLAN_UNSET":
        return plan_unset()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def reset_text(ts, now, with_date, zone=None):
    """Like the /usage panel said it, in the boards' time (usage_zone.zone(); this machine's without one): "7pm",
    "Oct 19, 4:30am" (the week board groups weeks by the part before the comma, so this has to stay the shape the
    old samples have)."""
    t = zone.local(ts) if zone else datetime.datetime.fromtimestamp(ts)
    hm = "%d%s%s" % (t.hour % 12 or 12, ":%02d" % t.minute if t.minute else "", "am" if t.hour < 12 else "pm")
    if with_date or t.date() != now.date():
        return "%s %d, %s" % (MONTHS[t.month - 1], t.day, hm)
    return hm


RESETS = {}  # the last limits_from_stream's {window key: resetsAt, epoch seconds}: the samples keep it (C-98)


def limits_from_stream(text, now=None, zone=None):
    """(limits, why) from `claude -p --output-format stream-json` output: limits [[title, percent, reset text]] as
    the samples keep them, without a window the event does not have, or [] and why not. A window that is there in a
    shape not as measured, or no window at all, is said, never guessed. RESETS is left with the reset time of each
    window read, when the limits were read."""
    RESETS.clear()
    now = now or (zone.local(time.time()) if zone else datetime.datetime.now())
    info, failed = None, None
    for line in text.split("\n"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("type") == "rate_limit_event" and isinstance(d.get("rate_limit_info"), dict):
            if info is None or isinstance(d["rate_limit_info"].get("unifiedWindows"), dict) or \
                    not isinstance(info.get("unifiedWindows"), dict):
                info = d["rate_limit_info"]  # the last one with the windows counts (one without does not hide it)
        elif d.get("type") == "result" and d.get("is_error"):
            failed = str(d.get("result") or d.get("subtype") or "")[:200]
    if info is None:
        if failed is not None:
            return [], t("usage.request_failed", failed=failed)
        return [], t("usage.no_event", changed=changed())
    windows = info.get("unifiedWindows")
    if not isinstance(windows, dict) and info.get("status") == "rejected":
        return [], t("usage.used_up")
    if not isinstance(windows, dict):
        return [], t("usage.no_windows", changed=changed())
    out = []
    for key, title in WINDOWS:
        if key not in windows:
            continue
        w = windows[key]
        u, at = (w.get("utilization"), w.get("resetsAt")) if isinstance(w, dict) else (None, None)
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (u, at)) or u < 0:
            return [], t("usage.window_shape", changed=changed(), window=key, value=json.dumps(w)[:100])
        out.append([title, int(round(u * 100)), reset_text(at, now, key != "five_hour", zone)])
    if not out:
        return [], t("usage.windows_missing", changed=changed(), windows=t("usage.items_sep").join(key for key, _ in WINDOWS))
    RESETS.update((key, windows[key].get("resetsAt")) for key, _ in WINDOWS if key in windows)
    return out, None


def read_limits(zone=None):
    """(limits, why): one request through `claude -p` (PROBE), its rate_limit_event read. No tmux, no screen."""
    if not os.path.exists(CLAUDE):
        return [], t("usage.no_claude", claude=CLAUDE)
    sys.path.insert(0, HOME_REPO)
    from altention import background  # this Claude is a background one, like every one the engine starts for itself
    folder = tempfile.mkdtemp(prefix="usage-probe-")  # its own empty folder: no project's CLAUDE.md or settings
    try:
        r = subprocess.run([CLAUDE] + PROBE + [PROMPT], cwd=folder, env=background.env(), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=PROBE_SECS)
    except subprocess.TimeoutExpired:
        return [], t("usage.probe_timeout", probe_secs=PROBE_SECS)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    limits, why = limits_from_stream(r.stdout, zone=zone)
    if why and r.returncode:
        why += t("usage.probe_exit", returncode=r.returncode, stderr=r.stderr.strip()[-200:])
    return limits, why


def money(x):
    return "$%.0f" % x if x >= 10 else "$%.1f" % x


def tokens(n):
    """A count of tokens, short: in the units of the installation's language (zh-TW 億 and 萬, en M and K), each
    unit's size a word of the table (usage.tokens_big_size, usage.tokens_mid_size)."""
    for size, key in (("usage.tokens_big_size", "usage.tokens_big"), ("usage.tokens_mid_size", "usage.tokens_mid")):
        unit = float(t(size))
        if n >= unit:
            return t(key, amount=n / unit)
    return str(n)


def day_label(iso):
    d = datetime.date.fromisoformat(iso)
    return t("usage.day_label", date=d.strftime("%m-%d"), weekday=t("usage.day_" + DAYS[d.weekday()]))


def limits_board(limits, why=None, off=False):
    if off:
        return t("usage.limits_off", why=why)
    if not limits:
        return t("usage.limits_unread", why=why or t("usage.why_unknown"))
    names = {"Current session": t("usage.window_session"), "Current week (all models)": t("usage.window_week")}
    rows = [t("usage.limits_header", plan=t("usage.plan_now", name=PLAN[0]) if PLAN else plan_unset())]
    for _, title in WINDOWS:
        got = next((x for x in limits if x[0] == title), None)
        if got is None:
            rows.append(t("usage.window_missing", window=names[title]))
        else:
            rows.append(t("usage.window_row", window=names[title], percent=got[1], resets=t("usage.resets_at", at=got[2]) if got[2] else ""))
    week = next((p for t, p, _ in limits if t == "Current week (all models)"), None)
    if week is not None and PLAN:
        rows.append(t("usage.week_in_plans", pro_times=week * PLAN[1] / 100.0, max_times=week * PLAN[1] / 500.0))
    return "\n".join(rows)


def mine_board(results, today):
    rows = [t("usage.mine_header", user=getpass.getuser())]
    total_day = total_week = 0.0
    for r in results:
        if r.get("error"):
            rows.append(t("usage.mine_error", machine=r["machine"], error=r["error"]))
            continue
        agents = sorted(set(d["agent"] for d in r["daily"])) or ["claude"]
        for a in agents:
            day = sum(d["cost"] for d in r["daily"] if d["agent"] == a and d["date"] == today)
            week = sum(d["cost"] for d in r["daily"] if d["agent"] == a and d["date"] > (
                datetime.date.fromisoformat(today) - datetime.timedelta(days=7)).isoformat())
            toks = sum(d["tokens"] for d in r["daily"] if d["agent"] == a and d["date"] == today)
            total_day, total_week = total_day + day, total_week + week
            rows.append(t("usage.mine_row", machine=r["machine"], agent=a.capitalize(), today=money(day), tokens=tokens(toks), week=money(week)))
    rows.append(t("usage.mine_total", today=money(total_day), week=money(total_week)))
    return "\n".join(rows)


def daily_board(results, today):
    days = [(datetime.date.fromisoformat(today) - datetime.timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    rows = []
    for d in days:
        parts = [(r["machine"], sum(x["cost"] for x in r.get("daily", []) if x["date"] == d)) for r in results]
        total = sum(c for _, c in parts)
        detail = t("usage.items_sep").join("%s %s" % (m, money(c)) for m, c in parts if c >= 0.05)
        rows.append("- %s **%s**%s" % (day_label(d), money(total), t("usage.colon") + detail if detail else ""))
    return "\n".join(rows)


def projects_board(results, top=10):
    items = [(p["cost"], p["project"], r["machine"], p["agent"]) for r in results for p in r.get("projects", [])]
    items.sort(reverse=True)
    rows = [t("usage.projects_header")]
    for cost, name, machine, agent in items[:top]:
        if cost < 0.5:
            break
        rows.append(t("usage.project_row", name=name, machine=machine, agent="" if agent == "claude" else " · " + agent, cost=money(cost)))
    return "\n".join(rows)


def weeks_board(samples):
    """The highest weekly percentage each week reached (one week ends when its reset time passes)."""
    weeks = {}
    for s in samples:
        reset = (s.get("week_reset") or "").split(",")[0]  # "Oct 5, 4:59am" and "Oct 5, 5am" are the same week
        if reset and s.get("week") is not None:
            w = weeks.setdefault(reset, {"pct": 0, "cost": 0.0})
            w["pct"] = max(w["pct"], s["week"])
            w["cost"] = max(w["cost"], s.get("cost7", 0.0))
    if not weeks:
        return t("usage.no_samples")
    rows = [t("usage.weeks_header", plan=PLAN[0] if PLAN else t("usage.plan_unset_short"))]  # how: the limits board
    for reset, w in list(weeks.items())[-6:]:
        times = t("usage.week_times", times=w["pct"] * PLAN[1] / 100.0) if PLAN else ""
        rows.append(t("usage.week_row", reset=reset, pct=w["pct"], times=times, cost=money(w["cost"])))
    return "\n".join(rows)


VENV = os.path.expanduser("~/.local/share/usage/venv/bin/python")  # has matplotlib (usage/install.sh)
CHART = os.path.expanduser("~/.local/share/usage/chart.png")


BOARD_IDS = ("limits", "account", "daily", "projects", "weekly")  # the boards' ids, in main()'s order; the chart's:
CHART_ID = "chart"  # the bot keeps each board by its id (i18n 2b; one kept by its title is taken over in place,
# dcbot/bot/posts.py adopt())


def post(board, text, file=None, bid=None):
    """altention dc post's exit status (0: posted). `board`: its title, sent with its id `bid` (the chart, the one
    with a file: CHART_ID)."""
    bid = bid or (CHART_ID if file else None)
    which = ["--board", bid, "--title", board] if bid else ["--board", board]
    return subprocess.run([os.path.join(HOME_REPO, "bin", "altention"), "dc", "post", CHANNEL] + which
                          + (["--file", file] if file else []) + [text], check=False).returncode  # no-timeout: as before (the bot's spool takes it at once)


def chart(today, results, samples, offset=None):
    """The charts as one PNG (None if they could not be drawn)."""
    if not os.path.exists(VENV):
        return None
    data = os.path.join(os.path.dirname(CHART), "chart-data.json")
    with open(data, "w") as f:
        json.dump({"today": today, "results": results, "samples": samples, "plan_pro": PLAN and PLAN[1], "plan_name": PLAN and PLAN[0], "utc_offset": offset}, f,
                  ensure_ascii=False)
    r = subprocess.run([VENV, os.path.join(HERE, "chart.py"), data, CHART], stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=300)
    if r.returncode != 0:
        print(t("usage.chart_failed", stderr=r.stderr[-500:]), file=sys.stderr)
        return None
    return CHART


def main_noted(show_only=False):
    """main(), with a round that stops noted in state.json for doctor ("last_failed": when, and why)."""
    try:
        main(show_only)
    except BaseException as e:
        if isinstance(e, KeyboardInterrupt) or (isinstance(e, SystemExit) and not isinstance(e.code, str) and not e.code):
            raise
        why = str(e.code if isinstance(e, SystemExit) else "%s: %s" % (type(e).__name__, e)).strip()
        note(last_failed={"at": now_iso(), "why": (why.splitlines() or [""])[-1][:300]})
        raise


def main(show_only=False):
    global CHANNEL, PLAN
    got, why = load_settings()
    if got is None:
        print(t("usage.round_skipped", when=time.strftime("%F %T"), why=why), file=sys.stderr)
        return
    CHANNEL, PLAN, limits_on = got
    try:
        inv = inventory()
    except Exception as e:  # a broken machine list: skip this round rather than write a sample of one machine
        sys.exit(t("usage.inventory_unreadable", e=e))
    try:
        from altention import config  # (inventory() above put the engine on the path)
        sources = config.setting("plugins.usage.sources")
        if sources is None:
            sources = default_sources(config)
    except Exception as e:
        sys.exit(t("usage.settings_unreadable_round", e=e))
    if not isinstance(sources, list) or not all(isinstance(n, str) for n in sources):
        sys.exit(t("usage.sources_malformed", sources=sources))
    if not sources:  # nothing to collect from: no sample, rather than an empty one
        sys.exit(t("usage.sources_empty"))
    sys.path.insert(0, HERE)
    import usage_zone
    zone, _, problem = usage_zone.zone()  # the instance's core.timezone, as the schedules (and remote.py's days)
    if problem:
        print(t("usage.zone_unusable", when=time.strftime("%F %T"), problem=problem), file=sys.stderr)
    today = zone.local(time.time()).date().isoformat()
    known = inv.get("machines") or config.machines()  # without a machine list: this machine alone
    results = [machine_usage(n, known[n]) for n in sources if n in known]
    save_spend(results, today)
    names, names_why = project_names(config.setting(NAMES))
    if names_why:
        print(t("usage.names_log", when=time.strftime("%F %T"), names_why=names_why), file=sys.stderr)
    note(names_problem=names_why)
    shown = merged(results, names)
    RESETS.clear()  # only this round's (read_limits fills it)
    if limits_on is not True:
        limits, why = [], switched_off(limits_on)
    else:
        try:
            limits, why = read_limits(zone)
        except Exception as e:
            limits, why = [], repr(e)
    if why and limits_on not in (False, "setup"):  # the cron log (plugin.json do.log): not for a plain "off"
        print(t("usage.limits_unread_log", when=time.strftime("%F %T"), why=why), file=sys.stderr)
    week = next(((p, r) for t, p, r in limits if t == "Current week (all models)"), (None, None))
    cost7 = sum(d["cost"] for r in results for d in r.get("daily", []) if d["date"] > (
        datetime.date.fromisoformat(today) - datetime.timedelta(days=7)).isoformat())
    os.makedirs(os.path.dirname(SAMPLES), mode=0o700, exist_ok=True)
    os.chmod(os.path.dirname(SAMPLES), 0o700)  # private in plugin.json: no other account reads the samples
    with open(SAMPLES, "a") as f:
        f.write(json.dumps(dict({"t": time.time(), "limits": limits, "week": week[0], "week_reset": week[1],
                                 "cost7": round(cost7, 2)}, **({"resets": dict(RESETS)} if limits and RESETS else {})),
                           ensure_ascii=False) + "\n")
    samples = []
    with open(SAMPLES) as f:
        for line in f:
            try:
                samples.append(json.loads(line))
            except ValueError:
                pass
    boards = [(t("usage.board_limits"), limits_board(limits, why, off=limits_on is not True)), (t("usage.board_account"), mine_board(results, today)),
              (t("usage.board_daily"), daily_board(results, today)), (t("usage.board_projects"), projects_board(shown)), (t("usage.board_weekly"), weeks_board(samples))]
    png = chart(today, shown, samples, zone.offset_at(time.time()))
    unposted = []
    for (name, text), bid in zip(boards, BOARD_IDS):
        if show_only:
            print("== %s\n%s\n" % (name, text))
        else:
            if post(name, text, bid=bid) != 0:
                unposted.append(name)
            time.sleep(1)
    if png and show_only:
        print(t("usage.chart_printed", png=png))
    elif png:
        if post(t("usage.board_chart"), t("usage.chart_caption"), png) != 0:
            unposted.append(t("usage.board_chart"))
    if show_only:
        return
    errors = [t("usage.machine_error", machine=r["machine"], error=r["error"]) for r in results if r.get("error")]
    errors += [t("usage.not_in_list", machine=n) for n in sources if n not in known]
    note(last_errors=errors or None)
    if unposted:
        sys.exit(t("usage.unposted", boards=t("usage.items_sep").join(unposted)))
    note(last_run=now_iso(), last_failed=None)


if __name__ == "__main__":
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        sys.exit(0)
    if [a for a in sys.argv[1:] if a != "--print"]:  # cron gives none: a mistake, never a round
        print(t("usage.unknown_args", args=" ".join(a for a in sys.argv[1:] if a != "--print")))
        sys.exit(2)
    main_noted("--print" in sys.argv[1:])
