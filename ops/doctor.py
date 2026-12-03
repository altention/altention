#!/usr/bin/env python3
"""Check every machine against the machine list and report anything that doesn't match.

  python3 ops/doctor.py                  # all machines
  python3 ops/doctor.py host-a host-b    # some machines
  python3 ops/doctor.py --fix            # the same, with how to fix each problem under it
  python3 ops/doctor.py --json           # the records below, as a JSON list (for programs and the install guide)

Every check makes one record: {"id", "machine", "status", "msg", "fix"} and, for some, "value" (core.alerts also "latest", when its newest alert was noted: i18n 2b).
- id: a stable name, `<area>.<check>` (core.global-guide, chatlog.last-sync, dcbot.heartbeat).
- machine: its name in the list; null for a check about all of them together (progress.single, core.privacy-scan).
- status: "ok"; "fail" (a problem: listed, exit status 1); "warn" (shown, not a problem); "off" (turned off on
  purpose; none yet).
- msg: one sentence for people. fix: a command or what to do, "" when ok.
- value: the bare fact behind it (a version, a time), when the table needs one.
What people read (the table, the list of problems) is made from these same records. A check that does not apply to
a machine (that plugin is not placed on it) makes no record. With no machine list there is this machine only: nothing
about versions agreeing or about SSH is checked.
"""
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import common  # noqa: E402  (INSTALL_CRON, START_CRON: looked up when said, in the language of the moment)
from common import engine_raw, inventory, local_head_status, run_on

ENGINE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ENGINE_DIR)
from altention import plugin as altplugin, text as alt_text  # noqa: E402

PROBE = r'''
import json, os, shlex, socket, subprocess, sys, fcntl
H = os.path.expanduser
def sh(c):
    try:
        return subprocess.run(c, shell=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              universal_newlines=True, timeout=60).stdout.strip()
    except Exception:
        return ""
def rj(p):
    try:
        with open(H(p)) as f:
            return json.load(f)
    except Exception:
        return {}
o = {"hostname": socket.gethostname(), "python": sys.version.split()[0]}
ch = H(ENGINE)
sys.path.insert(0, ch)  # C-158: before any `from altention`: ssh starts this in ~, where ~/altention (not a package) would
# be taken for it as a namespace package and kept, and every later `from altention import …` failed
if os.path.lexists(ch + "/.git"):  # a clone (or a worktree): its commit; "" when git cannot read it
    o["code"] = sh("git -C %s rev-parse --short HEAD" % shlex.quote(ch))
elif os.path.isfile(os.path.join(ch, "altention", "config.py")):  # unpacked from an archive: no commit to read
    o["code"] = "archive"
else:
    o["code"] = None
try:  # v0.8.0 C-117 4a: the languages this engine knows (an older engine: none said, None)
    from altention import text as _lt
    o["languages"] = list(_lt.LANGUAGES)
except Exception:
    o["languages"] = None
cron = sh("crontab -l 2>/dev/null").splitlines()
o["crontab_missing"] = __import__("shutil").which("crontab") is None  # then nothing can write a schedule or a hook
o["uptime"] = None  # seconds since this machine booted, when it can be read (doctor: did it sleep?)
try:
    with open("/proc/uptime") as _f:
        o["uptime"] = float(_f.read().split()[0])
except Exception:
    try:  # macOS: kern.boottime "{ sec = 1760000000, usec = 0 } ..."
        o["uptime"] = __import__("time").time() - int(sh("sysctl -n kern.boottime").split("sec = ")[1].split(",")[0])
    except Exception:
        pass
o["slept"] = None  # seconds this machine has been suspended since it booted (Linux: CLOCK_BOOTTIME counts them, monotonic not)
try:
    o["slept"] = max(0.0, __import__("time").clock_gettime(__import__("time").CLOCK_BOOTTIME) - __import__("time").monotonic())
except Exception:  # macOS and the like: cannot be told
    pass
o["cron_running"] = None  # Linux: a cron daemon seen (common.cron_running, the same way); None: cannot be told
if sys.platform.startswith("linux"):
    for _n in ("cron", "crond"):
        try:
            _rc = subprocess.run(["pgrep", "-x", _n], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode
        except Exception:
            _rc = None
        if _rc == 0:
            o["cron_running"] = True
            break
        if _rc != 1:
            o["cron_running"] = None
            break
        o["cron_running"] = False
import re as _re
_seen = {}
for _l in cron:  # our job lines, time fields and trailing marker aside: the same command twice runs twice
    if _l.lstrip().startswith("#") or (H(ENGINE) + "/") not in _l.replace("~/", os.path.expanduser("~") + "/"):
        continue
    _p = _l.split(None, 1 if _l.lstrip().startswith("@") else 5)
    _cmd = " ".join(_p[:-1] + [_re.sub(r"\s+#\s*(altention:)?[A-Za-z0-9_-]+(/[A-Za-z0-9_.-]+)?\s*$", "", _p[-1]).strip()]) if _p else ""
    _seen[_cmd] = _seen.get(_cmd, 0) + 1  # the same time and the same command: @reboot and */5 of one command are two
o["cron_dupes"] = sorted(c for c, n in _seen.items() if n > 1)
_named = {}  # our lines by the item their marker names (# altention:<plugin>/<name>): one item, one line
for _l in cron:
    _mk = None if _l.lstrip().startswith("#") else _re.search(r"#\s*altention:([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+)\s*$", _l)
    if _mk:
        _named[_mk.group(1) + "/" + _mk.group(2)] = _named.get(_mk.group(1) + "/" + _mk.group(2), 0) + 1
o["cron_named_twice"] = sorted(k for k, n in _named.items() if n > 1)
o["cron_chatlog"] = any("chatlog.py" in l and not l.lstrip().startswith("#") for l in cron)
o["cron_progress"] = any("progress/progress.py" in l and not l.lstrip().startswith("#") for l in cron)
o["cron_progress_paused"] = any("progress/progress.py" in l and l.lstrip().startswith("#") for l in cron)
s = rj("~/.claude/settings.json")
hooks = s.get("hooks") or {}
def has(ev):
    return any("chatlog.py" in h.get("command", "") for g in hooks.get(ev, []) for h in g.get("hooks", []))
o["hooks"] = has("Stop") and has("SessionEnd")
o["cleanup_days"] = s.get("cleanupPeriodDays")
c = rj("~/.cache/chatlog/state.json")
o["chatlog_last_sync"], o["chatlog_error"] = c.get("last_sync"), c.get("last_error")
o["chatlog_big"] = []  # this machine's files in the logs repo past 50 MB (GitHub refuses past 100 MB)
try:  # the folder chatlog writes into: its name as chatlog works it out (altention's host file first)
    _name = open(H("~/.config/altention/host")).read().strip()
except Exception:
    _name = ""
o["chatlog_host"] = _name or socket.gethostname().split(".")[0]
_data = os.environ.get("ALT_DATA") or os.path.join(os.environ.get("ALT_ROOT") or "~/altention", "data")  # {data}
_mine = os.path.join(H(os.environ.get("CHATLOG_REPO") or os.path.join(_data, "logs")), o["chatlog_host"])
for _d, _dirs, _files in os.walk(_mine):
    for _f in _files:
        try:
            _n = os.path.getsize(os.path.join(_d, _f))
        except OSError:
            continue
        if _n > 50 * 1024 * 1024:
            o["chatlog_big"].append([os.path.relpath(os.path.join(_d, _f), _mine), _n])
o["chatlog_unsure"] = []  # folders with raw segments that meta.json gives no complete list of: export leaves them alone
_segs = [_d for _d, _dirs, _files in os.walk(_mine) if any(_re.match(r"^.+-\d{4}\.jsonl(\.gz)?", _f) for _f in _files)]
if _segs:
    try:
        sys.path.insert(0, os.path.join(H(ENGINE), "chatlog"))
        import chatlog as _cl
        for _d in sorted(set(os.path.dirname(_d) if os.path.basename(_d) == "subagents" else _d for _d in _segs)):
            if _cl.unsure(_d):
                o["chatlog_unsure"].append(os.path.relpath(_d, _mine))
    except Exception as _e:  # an engine without it (older): not known, not said
        pass
p = rj("~/.cache/progress/state.json")
o["progress_last_run"], o["progress_errors"] = p.get("last_run"), p.get("last_errors")
o["progress_failed"] = p.get("last_failed") if isinstance(p.get("last_failed"), dict) else None
o["progress_log_tail"] = None
try:  # the cron line's output: the last thing a round said, when it stopped before it could note it
    with open(H("~/.cache/progress/cron.out"), "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 4096))
        _tail = [l for l in f.read().decode("utf-8", "replace").splitlines() if l.strip()]
    o["progress_log_tail"] = _tail[-1].strip()[:300] if _tail else None
except OSError:
    pass
def _mt(p):
    try:
        return os.path.getmtime(H(p))
    except OSError:
        return None
# when each output was last written, and when that plugin's code here last changed (an update): an output older than
# the code (or than its schedule line, cron_added) was written by what ran before and says nothing of what runs now
o["progress_log_mtime"], o["progress_code_mtime"] = _mt("~/.cache/progress/cron.out"), _mt(os.path.join(ENGINE, "progress", "progress.py"))
o["usage_log_mtime"], o["usage_code_mtime"] = _mt("~/.cache/usage.out"), _mt(os.path.join(ENGINE, "usage", "collect.py"))
_u = rj("~/.cache/usage/state.json")  # usage/collect.py's notes
o["usage_last_run"] = _u.get("last_run") if isinstance(_u.get("last_run"), str) else None
o["usage_failed"] = _u.get("last_failed") if isinstance(_u.get("last_failed"), dict) else None
o["usage_errors"] = [str(_e)[:200] for _e in _u.get("last_errors")][:5] if isinstance(_u.get("last_errors"), list) else []
o["usage_names"] = _u.get("names_problem") if isinstance(_u.get("names_problem"), str) else None  # usage.project_names miswritten
o["usage_log_tail"] = None
try:  # the schedule's output (plugin.json do.log)
    with open(H("~/.cache/usage.out"), "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 4096))
        _tail = [l for l in f.read().decode("utf-8", "replace").splitlines() if l.strip()]
    o["usage_log_tail"] = _tail[-1].strip()[:300] if _tail else None
except OSError:
    pass
o["progress_running"] = False
lp = H("~/.cache/progress/lock")
if os.path.exists(lp):
    with open(lp, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            o["progress_running"] = True
try:  # a link to the engine's (no instance), or the file the sync composes from the engine's and the instance's
    _g = H("~/.claude/CLAUDE.md")
    if os.path.islink(_g):
        o["global_md_state"] = "link" if os.path.realpath(_g).endswith("/CLAUDE.global.md") else "other link"
    elif not os.path.exists(_g):
        o["global_md_state"] = "missing"
    else:
        _first = open(_g, encoding="utf-8").readline()  # (sync's GLOBAL_MARK, or the one v0.8.0 and older wrote: C-217)
        o["global_md_state"] = "composed" if _first.startswith(("<!-- altention:", "<!-- altention：")) else "own"  # i18n: keep
    o["global_md"] = o["global_md_state"] in ("link", "composed")
except OSError:
    o["global_md"], o["global_md_state"] = False, "missing"
o["bot_env"] = os.path.exists(H("~/.config/altention/secrets/core/discord-token")) or \
    os.path.exists(H("~/.config/dcbot/env"))  # the bot's token, new place (C-110) or old: only whether it is there, never opened
try:  # C-110: the old settings file still here, and why it has not moved (altention/botmove.py's own checks, nothing written)
    from altention import botmove as _botmove
    _old = _botmove.pending()
    if _old:
        o["bot_old"] = list(_old)
except Exception:  # an engine without it
    pass
_bot = globals().get("IS_BOT")  # given by check(): this machine runs the bot (None: not said, nothing asked)
if _bot and o["bot_env"]:  # does Discord take its token now: dcctl asks, the token is read by it alone
    try:
        o["bot_token"] = json.loads(sh("python3 %s/dcbot/tools/dcctl check --json" % shlex.quote(H(ENGINE))).splitlines()[-1])
    except (ValueError, IndexError):
        o["bot_token"] = None
elif _bot is False:  # another machine: can its dcctl hand commands to the bot's machine
    try:
        o["bot_reach"] = json.loads(sh("python3 %s/altention/dc/botside.py --reach" % shlex.quote(H(ENGINE))).splitlines()[-1])
    except (ValueError, IndexError):
        o["bot_reach"] = None
try:  # C-163: the biggest bot epoch this machine has seen (dcremote's fencing); 0 or none: never a standby's bot
    o["fence_owner"] = int(open(H("~/.local/share/altention/dcremote-owner")).read().strip() or 0)
except Exception:
    o["fence_owner"] = None
if globals().get("IS_STANDBY"):  # C-163 section 8: can this machine take over (dclease check, with the bot's Python)
    _py = os.path.join(H(ENGINE), "dcbot/.venv/bin/python")
    if not os.path.exists(_py):
        o["standby"] = {"venv": False}
    else:
        try:
            o["standby_discord"] = subprocess.run([_py, "-c", "import discord"], stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL, timeout=60).returncode == 0
        except Exception:
            o["standby_discord"] = False
        try:
            o["standby"] = json.loads(sh("%s %s check" % (shlex.quote(_py), shlex.quote(os.path.join(H(ENGINE), "dcbot/tools/dclease")))).splitlines()[-1])
        except (ValueError, IndexError):
            o["standby"] = None
if _bot:  # C-163 d3b: the outside dead man's switch (healthchecks): whether set, 600, https; never its value
    try:
        sys.path.insert(0, H(ENGINE))
        from altention import health as _health, secret_store as _ss
        _fp = _ss.fingerprint("core", "healthchecks-url")
        o["health"] = None if _fp is None else {"mode_ok": _fp["mode"] & 0o077 == 0, "https": _health.allowed(_health.address() or "")}
    except Exception:
        pass
if globals().get("LEASE_ON") and _bot:  # the bot's machine: how its pushes to the standbys went (bot/standby.py)
    try:
        with open(os.path.join(H(ENGINE), "dcbot/state/standby-sync.json")) as _f:
            o["standby_sync"] = json.load(_f)
    except Exception:
        o["standby_sync"] = None
o["bot_cron"] = any("supervisor.py" in l and not l.lstrip().startswith("#") for l in cron)
o["bot_supervisor"] = False
sl = os.path.join(H(ENGINE), "dcbot/state/supervisor.lock")
if os.path.exists(sl):
    with open(sl, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            o["bot_supervisor"] = True
try:
    import time
    o["bot_heartbeat_age"] = int(time.time()) - int(open(os.path.join(H(ENGINE), "dcbot/state/heartbeat")).read().strip())
except Exception:
    o["bot_heartbeat_age"] = None
try:  # how the bot's last run ended and whether one is going, from the supervisor's own lines (the token check)
    import time
    _p = os.path.join(H(ENGINE), "dcbot/state/supervisor.out")
    with open(_p, "rb") as _f:
        _f.seek(max(0, os.path.getsize(_p) - 65536))
        _ls = _f.read().decode("utf-8", "replace").splitlines()
    _starts = [i for i, l in enumerate(_ls) if " starting bot " in l]
    _exits = [i for i, l in enumerate(_ls) if " bot exited with " in l]
    _ended = _exits[-1] if _exits else -1
    _began = max([i for i in _starts if i < _ended] or [-1])  # the start of the last run that ended
    _why = [l for l in _ls[_began + 1:_ended] if _began >= 0] if _ended >= 0 else []
    o["bot_last_exit"] = ("login" if any(l.startswith("discord.errors.LoginFailure:") for l in _why)  # the exception's own line
                          else "intents" if any(l.startswith("discord.errors.PrivilegedIntentsRequired:") for l in _why)
                          else "other" if _began >= 0 else None)
    if _starts and _starts[-1] > _ended:  # a run going now: since bot.pid was written for it (no time zone to read)
        o["bot_started_age"] = int(time.time() - os.path.getmtime(os.path.join(H(ENGINE), "dcbot/state/bot.pid")))
except Exception:  # no such file yet, or lines this engine does not write: nothing is said from them
    pass
try:  # this machine's instance, and a stray bot setting
    from altention import config as altconfig
    o["instance"] = altconfig.instance_dir()
    if o["instance"]:  # a local instance (install.sh made it) has none: a hint, not a problem
        o["instance_remote"] = subprocess.run(["git", "-C", o["instance"], "remote"], stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, universal_newlines=True).stdout.strip()
    o["stray_bot"] = altconfig.stray_bot_settings()
    o["this_machine"] = altconfig.this_machine()
except Exception as e:  # an engine too old for altention/, or a broken settings file
    o["config_error"] = "%s: %s" % (type(e).__name__, e)
try:  # the instance's upstream held back by its settings check (sync.instance_held, the one reading of it)
    from altention import sync as altsync
    o["instance_held"] = altsync.instance_held(lambda t: None)
except Exception:  # an engine without it
    pass
try:  # 3a.11: the zone the schedules go by (and where from), and the record-only scheduler's last whole round
    from altention import scheduler as altsched
    _z, _src, _why = altsched.timezone()
    o["timezone"] = {"name": getattr(_z, "name", None), "source": _src, "problem": _why}
    _future = []
    o["schedule_record"] = {"line": any("cron_schedule.py" in l and not l.lstrip().startswith("#") for l in cron),
                            "round": altsched.last_good_round(o.get("this_machine") or altconfig.this_machine(), dry=True,
                                                              future=_future)}
    o["schedule_record"]["future"] = max(_future) if _future else None  # marks not believed: shown, never taken
    try:  # 3a.12: what apply would change on this machine, as its own minute round last worked it out
        with open(os.path.join(altsched.state_dir(), "apply-report.%s.json" % _re.sub(r"[/\\\0]", "_", o.get("this_machine") or altconfig.this_machine())),
                  encoding="utf-8") as _f:
            o["apply_report"] = json.load(_f)
    except (OSError, ValueError):
        o["apply_report"] = {}  # none yet, or not readable: said as "no report", never as "nothing to change"
except Exception:  # an engine without them, or no name for this machine
    pass
o["cron_logs"] = {}  # 3a.10: the last line each core cron line wrote (a skip's reason shows here)
for _n in ("update", "sync", "watch"):
    try:
        with open(H("~/.local/state/altention/cron-%s.log" % _n), encoding="utf-8", errors="replace") as _f:
            _last = [l.strip() for l in _f.readlines()[-20:] if l.strip()]
        o["cron_logs"][_n] = _last[-1] if _last else ""
    except OSError:
        pass
_uo = rj("~/.local/state/altention/last_ok-update")  # update.py on an engine unpacked from an archive: never updated
o["engine_unpacked"] = isinstance(_uo, dict) and _uo.get("checkout") is False
_av = rj("~/.local/state/altention/update-available")  # a newer release notify mode saw (altention/update.py)
o["update_available"] = _av if isinstance(_av, dict) and isinstance(_av.get("tag"), str) else None
_iv = rj("~/.local/state/altention/intervals.json")  # C-37 C: what update.py and the sync count three rounds by
o["intervals"] = _iv if isinstance(_iv, dict) else None
_dp = rj("~/.local/state/altention/deps-pending")  # C-08: HEAD moved, the bot's packages not installed (update.py)
o["deps_pending"] = _dp if isinstance(_dp, dict) else None
_sb = rj(os.path.join(H(ENGINE), "dcbot/state/stepped-back.json"))  # C-44: the supervisor runs the old version while packages install
o["stepped_back"] = _sb if isinstance(_sb, dict) else None
if o["stepped_back"] and isinstance(_sb.get("commit"), str) and os.path.lexists(ch + "/.git"):
    # left behind by the sync (no longer in HEAD's history): a record the supervisor has not cleared yet (C-44)
    _anc = subprocess.run(["git", "-C", ch, "merge-base", "--is-ancestor", _sb["commit"], "HEAD"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=60).returncode if _sb["commit"] else 1
    o["stepped_back"]["stale"] = _anc == 1
_skip = rj("~/.local/state/altention/last_skip-update")
o["update_skipped"] = _skip if isinstance(_skip, dict) else None
_alive = rj("~/.local/state/altention/last_alive-update")
o["update_blocked"] = _alive.get("blocked") if isinstance(_alive, dict) else None
o["update_alive_at"] = _alive.get("at") if isinstance(_alive, dict) else None  # every round that came to its end
o["cron_added"] = {}  # per machine name: when apply last added a cron line of each plugin there (applycore.note_added)
try:
    for _m in os.listdir(H("~/.local/state/altention/apply")):
        _v = rj("~/.local/state/altention/apply/%s/added.json" % _m)
        if isinstance(_v, dict) and _v:
            o["cron_added"][_m] = _v
except OSError:
    pass
o["last_ok"] = {}  # 3a.10: altention/update.py and the sync each write when they last worked
for _n in ("sync", "update"):
    _v = rj("~/.local/state/altention/last_ok-%s" % _n)
    o["last_ok"][_n] = _v.get("at") if isinstance(_v, dict) else None
try:  # what this machine wrote down to tell (dcnotify may have failed exactly then): the last day's, newest last
    with open(H("~/.local/state/altention/alerts"), encoding="utf-8", errors="replace") as _f:
        _all = [l.rstrip("\n").split("\t") for l in _f.readlines()]
    _rows = [r for r in _all if len(r) >= 4]

    def _recent(r):  # the last day's only (manager 2026-10-16): the file stays the record; a time not read counts as recent
        try:
            import datetime as _d
            return __import__("time").time() - _d.datetime.strptime(r[0], "%Y-%m-%dT%H:%M:%S%z").timestamp() <= 86400
        except (ValueError, OverflowError):
            return True
    o["alerts"] = [r for r in _rows[-50:] if _recent(r)][-5:]
    # something pulled in on top of a refused hash while update.py was not checking, and update.py not back since
    # (its first round back writes took-refused): told by --watch (manager 2026-10-07, DESIGN 7.1)
    _took = [i for i, r in enumerate(_rows) if r[2] == "stacked-on-refused"]
    _back = [i for i, r in enumerate(_rows) if r[1] == "update" and r[2] == "took-refused"]
    o["unchecked"] = _rows[_took[-1]][:4] if _took and (not _back or _took[-1] > _back[-1]) else None
    import datetime as _dt
    if o["unchecked"]:
        try:
            o["unchecked"].append(_dt.datetime.strptime(o["unchecked"][0], "%Y-%m-%dT%H:%M:%S%z").timestamp())
        except ValueError:
            o["unchecked"].append(None)
    # a fallback used (a launcher's plain fast-forward; the sync standing in because update.py does not load): the
    # newest of each, with its time, told until that one works again (its last_ok newer)
    o["fallbacks"] = {}
    for r in _rows:
        part = {("cron-update", "fallback"): "update", ("cron-sync", "fallback"): "sync",
                ("sync", "update-broken"): "update"}.get((r[1], r[2]))
        if part:
            try:
                at = _dt.datetime.strptime(r[0], "%Y-%m-%dT%H:%M:%S%z").timestamp()
            except ValueError:
                at = None
            o["fallbacks"][part] = r[:4] + [at]
except OSError:
    o["alerts"], o["unchecked"], o["fallbacks"] = [], None, {}
o["now"] = __import__("time").time()
o["channel_backup"] = rj(os.path.join(ch, "dcbot", "state", "channel-backup.json"))  # C-28: dcctl backup's last run
o["sync"] = rj("~/.local/state/altention/sync.json")  # altention.sync: engine and instance sync, links (stage 2.2)
try:  # /tmp: Claude Code, the bot and the tests all need it; full inodes stop everything (2026-10-06)
    v = os.statvfs("/tmp")
    o["tmp_inodes"] = 100 - int(100 * v.f_favail / v.f_files) if v.f_files else 0
    o["tmp_space"] = 100 - int(100 * v.f_bavail / v.f_blocks) if v.f_blocks else 0
except OSError:
    pass
try:  # C-25: each backup (ops/remote.py status: folder, remote, hook, commits not pushed, last push, last check)
    sys.path.insert(0, os.path.join(ch, "ops"))
    import remote as _remote
    o["backup"] = _remote.status()
    _own = _remote.config.setting("planner.folder")
    for _row in o["backup"]:
        if _row.get("name") == "planner" and isinstance(_own, str) and _own.strip():
            _row["own"] = True  # the owner's own folder (planner.folder): the sync never takes it on (manager 2026-10-16)
        _f = _row.get("folder")
        if isinstance(_f, str) and os.path.isdir(_f):
            _row["mode"] = os.stat(_f).st_mode & 0o777
        if _row.get("origin"):  # the commits on no remote branch, and since when the oldest waits (no upstream too:
            # an attached repo before its first push; a fresh clone has no push on record to go by)
            _t = [int(x) for x in sh("git -C %s log --format=%%ct HEAD --not --remotes" % shlex.quote(_f)).split() if x.isdigit()]
            _row["unpushed"] = len(_t)
            _row["waiting_since"] = min(_t) if _t else None
    _u = H("~/.local/share/usage")  # usage's samples: the fifth private folder
    o["usage_mode"] = os.stat(_u).st_mode & 0o777 if os.path.isdir(_u) else None
except Exception as e:  # an engine without ops/remote.py, or its settings unreadable
    o["backup_error"] = "%s: %s" % (type(e).__name__, e)
o["engine_paths"] = {}
for name in ("knowledge", "memory", "docs/refactor"):  # stage 2.3b: links to the instance once git no longer has them
    if name == "docs/refactor" and not os.path.isdir(os.path.join(o.get("instance") or "", name)):
        continue  # design notes some installs keep in the instance; a new one has none
    path = os.path.join(ch, name)
    tracked = bool(sh("git -C %s ls-files -- %s | head -1" % (shlex.quote(ch), shlex.quote(name))))
    o["engine_paths"][name] = "link" if os.path.islink(path) else ("tracked" if tracked else ("folder" if os.path.isdir(path) else "missing"))
def cron_program(line):
    """The file a cron line really runs, or None: the first .py after an interpreter (python…), else the command's own
    first word; VAR=value words before it are not it (a PROGRESS_CLAUDE= path is no program of the line), a value
    named later as "$VAR" is; a relative path is taken from the folder a leading `cd` went to."""
    try:
        ws = shlex.split(line.split(None, 5)[-1] if not line.lstrip().startswith("@") else line.split(None, 1)[-1], comments=True)
    except ValueError:
        return None
    cmds, cur = [], []
    for w in ws:
        if w in ("&&", "||", ";", "|"):
            cmds.append(cur)
            cur = []
        elif w.endswith(";") and len(w) > 1:
            cur.append(w[:-1])
            cmds.append(cur)
            cur = []
        else:
            cur.append(w)
    cmds.append(cur)
    var, folder = {}, None
    for c in cmds:
        while c and "=" in c[0] and _re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", c[0]):
            k, v = c.pop(0).split("=", 1)
            var[k] = v
        if not c:
            continue
        if c[0] == "cd" and len(c) > 1:
            folder = c[1]
            continue
        if c[0] in ("[", "test", "true", "false", "exec", "flock"):
            continue
        prog = c[0]
        if os.path.basename(prog).startswith("python"):
            prog = next((w for w in c[1:] if w.endswith(".py") or w.startswith("$")), None)
        if not prog:
            return None
        m = _re.match(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$", prog)
        if m:
            prog = var.get(m.group(1))
            if not prog:
                return None
        if folder and not prog.startswith(("/", "~")) and ("/" in prog or prog.endswith(".py")):
            prog = os.path.join(folder, prog)  # a bare command name is found on PATH, not in that folder
        return prog
    return None
_re_mark = _re.compile(r"#\s*altention:[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)?\s*$")
o["cron_dead"] = []  # our lines whose program is not there (an engine moved away): they cannot run, nor run twice
for _l in cron:
    if _l.lstrip().startswith("#") or not _re_mark.search(_l):
        continue
    _prog = cron_program(_l)
    if _prog and (_prog.startswith("/") or _prog.startswith("~/")) and not os.path.exists(H(_prog)):
        o["cron_dead"].append(_l.strip()[:300])
o["entry_links"] = {}  # ~/.local/bin/altention and alt: the command every instruction uses (C-17 S4)
_want = os.path.realpath(os.path.join(ch, "bin", "altention"))
for _n in ("altention", "alt"):
    _p = H("~/.local/bin/" + _n)
    if not os.path.lexists(_p):
        _s = "missing"
    elif not os.path.islink(_p):
        _s = "file"
    elif not os.path.exists(_p):
        _s = "broken"
    elif os.readlink(_p) == _want:
        _s = "ok"
    elif os.path.realpath(_p) == _want:
        _s = "old-name"  # this engine, through a name that is a link now: broken once that name goes
    elif os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(_p))), "altention", "config.py")):
        _s = "elsewhere"  # another engine's bin/altention (its folder has altention/config.py), not a program called so
    else:
        _s = "other"
    o["entry_links"][_n] = _s
try:  # copies kept twice (name.<machine>.ext) in the instance: the sync's status forgets them after one run
    import re as _re
    _inst = altconfig.instance_dir()
    _names = sorted(altconfig.machines()) + [altconfig.this_machine() or ""]
    _rx = _re.compile(r"\.(%s)(\.[^./]+)?$" % "|".join(_re.escape(n) for n in _names if n)) if any(_names) else None
    o["kept_twice"] = []
    for _top, _dirs, _files in os.walk(_inst) if _inst and _rx else ():
        _dirs[:] = [d for d in _dirs if d != ".git"]
        o["kept_twice"] += [os.path.relpath(os.path.join(_top, f), _inst) for f in _files if _rx.search(f)]
except Exception:
    pass
try:  # copies of ~/.claude/CLAUDE.md the sync found edited and would not overwrite (2.4e)
    o["global_edited"] = sorted(os.listdir(os.path.join(altconfig.instance_dir(), "global-notes-edited")))
except Exception:
    o["global_edited"] = []
bad = os.path.join(H(ENGINE), "dcbot/state/events-bad")
o["events_bad"] = len([n for n in os.listdir(bad) if n.endswith(".json")]) if os.path.isdir(bad) else 0
bad = os.path.join(H(ENGINE), "dcbot/state/posts-bad")  # the bot: posts shown whose handing to a Claude broke (C-73)
o["posts_bad"] = len([n for n in os.listdir(bad) if n.endswith(".json")]) if os.path.isdir(bad) else 0
o["bot_permissions"] = rj(os.path.join(H(ENGINE), "dcbot/state/permissions.json"))  # the bot: its own permissions (C-191)
o["ownerless"] = rj(os.path.join(H(ENGINE), "dcbot/state/ownerless-sessions.json"))  # the bot: sessions of deleted channels it did not close
_rt = rj(os.path.join(H(ENGINE), "dcbot/state/routes.json"))  # routes written before a route carried its pane's process
o["routes_without_pid"] = sorted(str((v if isinstance(v, str) else (v or {}).get("channel")) if isinstance(v, (str, dict)) else "?")
                                 for v in (_rt.values() if isinstance(_rt, dict) else []) if not isinstance(v, dict) or not v.get("pid"))
def _pane_gone(sock, pid_now, pane):
    """A pane of this machine's tmux that is plainly not there (C-201 6.1): its server's socket is gone, tmux says it
    has no such pane, or the pane number runs another process than the one recorded. None when that cannot be told
    (no tmux, no answer in time, any other refusal): only listed when it is a fact."""
    if not os.path.exists(sock):
        return True
    try:
        r = subprocess.run(["tmux", "-S", sock, "display-message", "-p", "-t", pane, "#{pane_pid}"], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0:
        return bool(pid_now) and r.stdout.strip() != str(pid_now)
    said = r.stderr.lower()
    return True if ("can't find pane" in said or "no server running" in said) else None
try:  # routes and the bot's channels that point at a pane that is no longer there (C-201 6.1): listed, never removed
    _gone = {"routes": [], "channels": []}
    for _k, _v in (_rt.items() if isinstance(_rt, dict) else []):
        _parts = _k.split("|") if isinstance(_k, str) else []
        if len(_parts) == 2 and isinstance(_v, dict) and _v.get("pid"):  # this machine's, with its process (old ones: above)
            if _pane_gone(_parts[0], _v["pid"], _parts[1]):
                _gone["routes"].append(str(_v.get("channel") or "?"))
    _cs = os.path.join(H(ENGINE), "dcbot/state/channels.json")
    for _cid, _st in (rj(_cs).items() if os.path.exists(_cs) and isinstance(rj(_cs), dict) else []):
        _pn = _st.get("pane") if isinstance(_st, dict) else None
        if isinstance(_pn, dict) and not _pn.get("host") and isinstance(_pn.get("socket"), str) and isinstance(_pn.get("id"), str) \
                and _pn.get("pid") and not _st.get("archived"):  # this machine's panes; another machine's are its own to say
            if _pane_gone(_pn["socket"], _pn["pid"], _pn["id"]):
                _gone["channels"].append(str(_cid))
    o["panes_gone"] = {k: sorted(v) for k, v in _gone.items()}
except Exception:
    pass
try:  # C-201: what the bot's look last found of each channel's pane (dcbot/bot/reconcile.py: where.seen)
    _cs = rj(os.path.join(H(ENGINE), "dcbot/state/channels.json"))
    _w = {"gone": [], "unsure": [], "unknown": [], "at": 0}
    for _cid, _st in (_cs.items() if isinstance(_cs, dict) else []):
        _seen = ((_st.get("where") or {}).get("seen") or {}) if isinstance(_st, dict) and isinstance(_st.get("where"), dict) else {}
        if not isinstance(_seen, dict) or not _seen:
            continue
        if isinstance(_seen.get("at"), (int, float)) and not isinstance(_seen.get("at"), bool):
            _w["at"] = max(_w["at"], _seen["at"])
        if _seen.get("state") == "unsure":
            _w["unsure"].append(str(_cid))
        elif _seen.get("known") == "gone" and _seen.get("state") in ("gone", "unknown"):
            _w["gone"].append(str(_cid))
        elif _seen.get("state") == "unknown":
            _w["unknown"].append(str(_cid))
    if _w["at"]:
        o["where_seen"] = {k: (sorted(v) if isinstance(v, list) else v) for k, v in _w.items()}
except Exception:
    pass
_pf = os.path.join(H(ENGINE), "dcbot/state/posts-failed")  # the bot: notifications it could show nowhere
o["posts_failed"], o["cards_failed"] = 0, 0  # an update card ("card", C-57 D2) is the bot's to retry: said once it kept failing
for _n in (os.listdir(_pf) if os.path.isdir(_pf) else []):
    if _n.endswith(".json") and not _n.startswith("."):
        _p = rj(os.path.join(_pf, _n))
        if isinstance(_p, dict) and isinstance(_p.get("card"), dict):
            import time as _t
            _at = _p.get("failed_at")
            if not isinstance(_at, (int, float)) or isinstance(_at, bool) or _t.time() - _at >= 15 * 60:  # ~3 retries
                o["cards_failed"] += 1
        else:
            o["posts_failed"] += 1
o["typed_as_paste"] = rj(os.path.join(H(ENGINE), "dcbot/state/typed-as-paste.json"))  # the bot: typed text taken for a paste
o["enter_differs"] = rj(os.path.join(H(ENGINE), "dcbot/state/enter-differs.json"))  # the bot: Enter on a box that was not what it typed
o["turn_ends_late"] = rj(os.path.join(H(ENGINE), "dcbot/state/turn-ends-late.json"))  # the bot: turns whose end came without its reply's row
o["channels_unreachable"] = rj(os.path.join(H(ENGINE), "dcbot/state/channels-unreachable.json"))  # the bot: channels Discord does not hand out
o["panes_parked"] = rj(os.path.join(H(ENGINE), "dcbot/state/panes-parked.json"))
try:  # the bot: the secretary's channel (planner.channel) works in the secretary's folder? (planner/remind.py --secretary)
    if os.path.exists(os.path.join(H(ENGINE), "dcbot/state/channels.json")):
        from altention import plugin as _plugin
        _pc = altconfig.setting("planner.channel")
        if isinstance(_pc, (str, int)) and not isinstance(_pc, bool) and str(_pc).strip():
            _st = rj(os.path.join(H(ENGINE), "dcbot/state/channels.json")).get(str(_pc).strip()) or {}
            _cwd = _st.get("cwd") if isinstance(_st, dict) and isinstance(_st.get("cwd"), str) else None
            _named = altconfig.setting("planner.folder")  # an owner's own folder for the secretary, when set
            _folder = os.path.realpath(H(_named.strip() if isinstance(_named, str) and _named.strip() else _plugin.expand("{data}/planner")))
            o["planner_secretary"] = {"cwd": os.path.realpath(H(_cwd)) if _cwd else None, "folder": _folder}
except Exception:  # an engine without it, settings that cannot be read: nothing said
    pass  # the bot: panes whose conversation was moved to the background
try:  # what the bot opens a conversation with, read the way the bot reads it (the engine's settings; the connector's list)
    from altention.connectors.claude_code import launch as _launch
    o["open_settings"] = {"valid": list(_launch.permissions())}
    for _k in ("permission", "model"):
        try:
            o["open_settings"][_k] = altconfig.setting("dcbot.default_" + _k)
        except Exception as _e:
            o["open_settings"][_k + "_error"] = "%s: %s" % (type(_e).__name__, _e)
except Exception as _e:
    o["open_settings"] = {"error": "%s: %s" % (type(_e).__name__, _e)}
PRIVATE = [os.path.join(_data, "logs"), os.path.join(_data, "progress"), os.path.join(_data, "logs-mirror"), os.path.join(ENGINE, "dcbot/state"), "~/.cache",
           "~/.local/share/usage"]  # usage's samples (plugin.json private)
o["open_dirs"] = [d for d in PRIVATE if os.path.isdir(H(d)) and os.stat(H(d)).st_mode & 0o077]
try:  # the skills this machine's engine has (install.sh links every folder under skills/), and which are linked
    _skd = os.path.join(H(ENGINE), "skills")
    o["skills_expected"] = sorted(d for d in os.listdir(_skd) if os.path.isdir(os.path.join(_skd, d))
                                  and not os.path.exists(os.path.join(_skd, d, ".local-only")))  # plugin.LOCAL_ONLY
except OSError:
    o["skills_expected"] = None
o["skills"] = sorted(n for n in (o["skills_expected"] or ()) if os.path.exists(H("~/.claude/skills/" + n)))
print(json.dumps(o))
'''


def age(ts):
    if not ts:
        return None
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(ts)
    except ValueError:
        return None


def fmt_age(d):
    if d is None:
        return "—"
    m = int(d.total_seconds() // 60)
    return alt_text.tn("doctor.mins_ago", int(m)) if m < 120 else alt_text.tn("doctor.hours_ago", int(m // 60))


def record(check_id, machine, status, msg, fix="", value=None):
    r = {"id": check_id, "machine": machine, "status": status, "msg": msg, "fix": "" if status == "ok" else fix}
    if value is not None:
        r["value"] = value
    return r


def listed(found):
    """A list the bot keeps in a state file, as the bot writes it: {"at": when, "channels": [ {…}, … ]} (dcbot/bot/
    tmux_bridge.py note_away(), note_parked(); an empty list once there is none any more). -> (the rows, whether
    the file is not what the bot writes). No such file (None, or {} as the probe says it): nothing, and nothing odd."""
    if found is None or found == {}:  # (the probe's word for a file that is not there)
        return [], False
    rows = found.get("channels") if isinstance(found, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return [], True
    return rows, False


def bot_permissions(name, st):
    """The bot's own permissions as it last saw them (dcbot/bot/perms.py, state/permissions.json; C-191): shown, not
    told. No Administrator: a warn that says why it is wanted and that the bot works without it, with the link that
    grants it (the #update card says it once; this goes on saying it); any of the 14 its features use missing: a warn
    of its own; Administrator: ok, with the link that takes it back. Nothing written yet (a bot not started since):
    no record."""
    if not isinstance(st, dict) or not isinstance(st.get("bits"), int) or isinstance(st.get("bits"), bool):
        return []
    grant, revert = st.get("grant_url") or alt_text.t("doctor.link_later"), st.get("revert_url") or alt_text.t("doctor.link_later")
    out = []
    gone = [m for m in st.get("missing") or [] if isinstance(m, str)]
    if gone and not st.get("admin"):
        out.append(record("dcbot.permissions-missing", name, "warn",
                          alt_text.tn("doctor.perms_missing", len(gone), perms=alt_text.t("text.items_sep").join(gone)),
                          alt_text.t("doctor.perms_grant", grant=grant), len(gone)))
    if st.get("admin"):
        out.append(record("dcbot.administrator", name, "ok",
                          alt_text.t("doctor.admin_on", revert=revert)))
    else:
        out.append(record("dcbot.administrator", name, "warn",
                          alt_text.t("doctor.admin_off"),
                          alt_text.t("doctor.admin_grant", grant=grant)))
    return out


def bot_notes(name, o):
    """The records for what the bot wrote down in its state for somebody to look at, and for the settings it opens
    conversations with (3b 2.6e): `o` is the probe of the bot's machine. Shown, not told, but for the settings."""
    out = []
    out.extend(bot_permissions(name, o.get("bot_permissions")))
    if "turn_ends_late" in o:  # shown for a week after the last time, not told
        late = o.get("turn_ends_late") if isinstance(o.get("turn_ends_late"), dict) else {}
        at = _time(late.get("at"))
        days = (o["now"] - at) / 86400.0 if at is not None and o.get("now") else None
        recent = days is not None and -REPORT_AHEAD / 1440.0 <= days < 7
        odd = bool(o.get("turn_ends_late")) and not recent and (at is None or days is None or days < 0)
        out.append(record("dcbot.turn-ends-late", name, "warn" if recent or odd else "ok",
                          (alt_text.tn("doctor.turn_ends_late", late.get("count", "?"), last=stamp(at), since=stamp(_time(late.get("since")))) if recent else
                           alt_text.t("doctor.turn_ends_odd"))
                          if recent or odd else "",
                          alt_text.t("doctor.turn_ends_fix", name=name) if recent else
                          alt_text.t("doctor.turn_ends_odd_fix", name=name),
                          late.get("count") if recent and isinstance(late.get("count"), int) else None))
    if "channels_unreachable" in o:  # shown, not told: maybe in use, never "may be closed"
        rows, odd = listed(o.get("channels_unreachable"))
        out.append(record("dcbot.channels-unreachable", name, "warn" if rows or odd else "ok",
                          (alt_text.tn("doctor.unreachable", len(rows), rows=alt_text.t("text.clause_sep").join(
                               alt_text.t("doctor.unreachable_row", channel=g.get("channel", "?"), since=stamp(_time(g.get("since"))), events=g.get("events", "?"))
                               for g in rows[:5])) if rows else
                           alt_text.t("doctor.unreachable_odd")) if rows or odd else "",
                          alt_text.t("doctor.unreachable_fix", name=name) if rows else alt_text.t("doctor.unreachable_odd_fix", name=name), len(rows)))
    if "panes_parked" in o:  # shown, not told: wants the owner's eye at the terminal
        rows, odd = listed(o.get("panes_parked"))
        unanswered = [g for g in rows if g.get("unanswered")]
        out.append(record("dcbot.panes-parked", name, "warn" if rows or odd else "ok",
                          (alt_text.tn("doctor.parked", len(rows), rows=alt_text.t("text.clause_sep").join(alt_text.t("doctor.parked_row", channel=g.get("channel", "?"), since=stamp(_time(g.get("since")))) for g in rows[:5]), unanswered=alt_text.tn("doctor.parked_unanswered", len(unanswered), channels=alt_text.t("text.items_sep").join(
                                  str(g.get("channel", "?")) for g in unanswered[:5])) if unanswered else "") if rows else
                           alt_text.t("doctor.parked_odd")) if rows or odd else "",
                          alt_text.t("doctor.parked_fix") if rows else alt_text.t("doctor.parked_odd_fix", name=name), len(rows)))
    if "open_settings" in o:
        why = open_settings_problem(o.get("open_settings"))
        out.append(record("dcbot.open-settings", name, "fail" if why else "ok", alt_text.t("doctor.no_conversations", why=why) if why else "",
                          alt_text.t("doctor.no_conversations_fix")))
    return out


def open_settings_problem(found):
    """Will the bot refuse to open conversations because of this installation's settings, and why (a sentence that
    names the key and the value), or None. `found`: what the probe read on the bot's machine, the way the bot
    reads it (altention.config.setting; the connector's launch.permissions()): {"valid", "permission", "model"} or
    "permission_error" / "model_error" / "error". The same two conditions as the bot's own (dcbot/bot/tmux_bridge.py
    with_(); written once there and once here, a test feeds both the same values; one function for both comes with
    step 2.7): the permission mode must be a word of the list, the model a word; a permission mode that is not set
    is a refusal too (C-121), a model that is not set or cannot be read is the default. A channel that sets its own is not held back
    by the installation's: this says what a channel without its own will meet."""
    if not isinstance(found, dict):
        return None
    if found.get("error"):
        return alt_text.t("doctor.modes_unreadable", error=found["error"])
    if found.get("permission_error"):
        return alt_text.t("doctor.permission_unreadable", permission_error=found["permission_error"])
    valid, value, model = found.get("valid") or [], found.get("permission"), found.get("model")
    if not value:  # C-121: no mode is chosen for the owner (the bot's last resort let everything through)
        return alt_text.t("doctor.no_default_permission")
    if not isinstance(value, str) or value not in valid:
        return alt_text.t("doctor.bad_default_permission", value=value, valid=alt_text.t("text.items_sep").join(valid))
    if model and not isinstance(model, str):
        return alt_text.t("doctor.bad_default_model", model=model)
    return None


def check_safely(name, m, head, instance_repo=None):
    """check(), and whatever goes wrong in it for one machine is that machine's one record: the other machines'
    checks, and what doctor --watch tells from them, go on (one state file of another type than expected took
    the whole doctor down: #code-review 2026-10-09, manager)."""
    try:
        return check(name, m, head, instance_repo)
    except Exception as e:
        import traceback
        where = traceback.extract_tb(e.__traceback__)[-1]
        return [record("core.check-error", name, "fail", alt_text.t("doctor.check_failed", name=type(e).__name__, error=str(e)[:160], file=os.path.basename(where.filename), lineno=int(where.lineno)),
                       alt_text.t("doctor.check_failed_fix", name=name))]


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _time(v):
    """A time read from a file on some machine, when it is one: a finite number of seconds this side of the year
    3000 (1e300, NaN and true are numbers to JSON; turning them into a date raised and took the check, or the
    whole --watch, down: #code-review, #code-review-2 2026-10-09). Else None."""
    v = _num(v)
    return v if v is not None and v == v and 0 < v < 32503680000 else None


def stamp(v, none=None):
    """"10-09 13:24" for a time from a file, or `none` (by default doctor.time_unknown) when it is not a time."""
    none = alt_text.t("doctor.time_unknown") if none is None else none
    v = _time(v)
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(v)) if v is not None else none
    except (OverflowError, ValueError, OSError):
        return none


def tidy(o):
    """The probe's answer with every field of the type check() takes it for; what was of another type is taken
    as not there and named in the list returned with it (one record says so: core.probe-odd). The fields are read
    from files on that machine (state.json, last_ok-*, alerts, sync.json…): a file hand-edited, cut short or
    written by another version must cost that field, not the check. Fields not known here pass as they are."""
    if not isinstance(o, dict):
        raise ValueError(alt_text.t("doctor.probe_not_object"))
    odd = []

    def fix(d, key, good, empty=None, where=""):
        if key in d and d[key] is not None and not good(d[key]):
            odd.append(where + key)
            d[key] = empty() if callable(empty) else empty

    text = lambda v: isinstance(v, str)  # noqa: E731
    texts = lambda v: isinstance(v, list) and all(isinstance(i, str) for i in v)  # noqa: E731
    obj = lambda v: isinstance(v, dict)  # noqa: E731
    num = lambda v: _num(v) is not None  # noqa: E731
    note = lambda v: isinstance(v, list) and len(v) >= 5 and isinstance(v[3], str) and (v[4] is None or num(v[4]))  # noqa: E731
    for key in ("code", "chatlog_last_sync", "chatlog_error", "chatlog_host", "config_error", "instance",
                "instance_remote", "this_machine", "global_md_state", "usage_last_run", "usage_log_tail", "usage_names", "backup_error"):
        fix(o, key, text)
    for key in ("uptime", "slept", "progress_log_mtime", "progress_code_mtime", "usage_log_mtime", "usage_code_mtime"):
        fix(o, key, num)
    fix(o, "usage_mode", num)
    fix(o, "backup", lambda v: isinstance(v, list) and all(isinstance(i, dict) and text(i.get("name")) for i in v), list)
    for row in o.get("backup") or []:
        for key in ("folder", "setting", "origin", "error", "branch"):
            fix(row, key, text, where="backup.")
        fix(row, "remote_branches", texts, list, "backup.")
        for key in ("ahead", "last_push", "mode", "waiting_since", "unpushed"):
            fix(row, key, num, where="backup.")
        fix(row, "check", obj, where="backup.")
        for key in ("repo", "hook", "own"):
            fix(row, key, lambda v: isinstance(v, bool), where="backup.")
    fix(o.get("sync") or {}, "data", obj, dict, "sync.")
    for key in ("bot_token", "bot_reach"):
        fix(o, key, obj)
    for key in ("now", "cleanup_days", "tmp_inodes", "tmp_space", "events_bad", "posts_bad", "posts_failed", "cards_failed", "bot_heartbeat_age", "update_alive_at",
                "bot_started_age"):
        fix(o, key, num)
    for key in ("skills", "cron_dupes", "chatlog_unsure", "open_dirs", "kept_twice", "global_edited", "routes_without_pid", "usage_errors", "cron_named_twice",
                "cron_dead"):
        fix(o, key, texts, list)
    fix(o, "skills_expected", texts)
    fix(o, "languages", texts)
    for key in ("sync", "last_ok", "cron_logs", "update_skipped", "update_blocked", "timezone", "schedule_record", "instance_held",
                "fallbacks", "engine_paths", "typed_as_paste", "enter_differs", "ownerless", "cron_added", "usage_failed", "planner_secretary",
                "entry_links", "bot_permissions", "where_seen"):
        fix(o, key, obj, dict)
    fix(o, "intervals", obj)
    fix(o, "chatlog_big", lambda v: isinstance(v, list) and all(isinstance(i, (list, tuple)) and len(i) == 2 and text(i[0]) and num(i[1])
                                                               for i in v), list)
    fix(o, "alerts", lambda v: isinstance(v, list) and all(isinstance(i, (list, tuple)) and len(i) >= 4 and text(i[3]) for i in v), list)
    fix(o, "unchecked", note)
    fix(o, "update_available", lambda v: isinstance(v, dict) and text(v.get("tag")))
    fix(o, "engine_unpacked", lambda v: isinstance(v, bool), False)
    fix(o, "crontab_missing", lambda v: isinstance(v, bool), False)
    fix(o, "bot_last_exit", lambda v: v in ("login", "intents", "other"))
    fix(o, "cron_running", lambda v: isinstance(v, bool))
    for key, inside in (("last_ok", num), ("cron_logs", text), ("engine_paths", text), ("fallbacks", note), ("entry_links", text)):
        for k in list(o.get(key) or {}):
            fix(o[key], k, inside, where=key + ".")
            if o[key][k] is None and key in ("cron_logs", "engine_paths", "entry_links"):
                del o[key][k]  # read by walking the items: one not there, not one that is None
    for key in ("update_skipped", "update_blocked", "instance_held"):
        fix(o.get(key) or {}, "since", num, where=key + ".")
    fix(o.get("instance_held") or {}, "hash", text, "?", where="instance_held.")
    for key in ("round", "future"):
        fix(o.get("schedule_record") or {}, key, num, where="schedule_record.")
    for key in ("problem", "name", "source"):
        fix(o.get("timezone") or {}, key, text, where="timezone.")
    sy = o.get("sync") or {}
    fix(sy, "links", obj, dict, "sync.")
    fix(sy, "config_error", text, where="sync.")
    fix(sy.get("links") or {}, "twice", texts, list, "sync.links.")
    fix(sy.get("links") or {}, "error", text, where="sync.links.")
    for part in ("engine", "instance"):
        fix(sy, part, obj, dict, "sync.")
        fix(sy.get(part) or {}, "error", text, where="sync.%s." % part)
        fix(sy.get(part) or {}, "rescued", texts, list, "sync.%s." % part)
        fix(sy.get(part) or {}, "ahead", num, where="sync.%s." % part)
    return o, odd


def plugins_on(name):
    """({plugins placed on machine `name`}, {plugins whose place cannot be worked out}), from plugin.json and the
    instance's plugins.json; None when nothing can be worked out (python3 ops/plugins.py show says why). A plugin
    not known is neither on nor off here: none of its checks run and nothing is said of it being somewhere it should
    not (#architecture-review 2026-10-15)."""
    try:
        rows, _ = altplugin.on_this_machine(name)
    except Exception:
        return None
    return {r[0] for r in rows if r[3] == "on"}, {r[0] for r in rows if r[3] == "unknown"}


def unmet_needs(name):
    """[(plugin, needed, its placement)]: plugins on machine `name` whose plugin.json "requires" a plugin turned off there on purpose
    ("disabled": its disabled_on names the machine, or blocked: C-94), e.g. progress on and chatlog off. Only what the
    settings plainly say: a placement that cannot be worked out is not taken for off."""
    try:
        rows, _ = altplugin.on_this_machine(name)
    except Exception:
        return []
    where = {r[0]: r[3] for r in rows}
    return [(n, x.get("plugin"), where[x.get("plugin")]) for n, _, d, w, _ in rows if w == "on" and d
            for x in d.get("requires", []) if isinstance(x, dict) and where.get(x.get("plugin")) in ("disabled", "blocked")]


WITHIN_DEFAULT = 300  # seconds a run may take before its record is written, when its plugin.json says no "within"
FIRST_SLACK = 300     # seconds past a new line's first turn (and its within) before "never ran" is a problem


def schedule_of(plugin_name, item_name, machine):
    """{"item", "zone", "within", "off"} for one schedule as it runs on `machine`: plugin.json with the instance's
    override (altplugin.effective_schedules, C-37), its machine offset worked out for that machine's name as apply
    writes the line. "off": the instance turned it off. None when anything cannot be worked out: the caller keeps its
    old fixed numbers then."""
    try:
        from altention import config as altconfig, scheduler
        plugins, _ = altplugin.discover()
        d = next(d for n, _f, d in plugins if n == plugin_name)
        items, _ = altplugin.effective_schedules(plugin_name, d, altconfig.settings())
        raw = next(i for i in items if i.get("name") == item_name)
        if raw.get("unknown") or not isinstance(raw.get("when"), dict):
            return None
        if raw.get("enabled") is False:
            return {"off": True, "source": raw.get("source")}
        when = dict(raw["when"])
        after = when.pop("after", None)
        item = scheduler.parse({"items": [{"name": item_name, "when": when, "do": {"run": "x"},
                                           "timezone": raw.get("timezone")}]}, host=machine)["items"][0]
        if after and item["kind"] == "every":  # the core's lines: a fixed time after the machine's minute
            item["offset"] = (item["offset"] + scheduler.duration(after)) % item["every"]
        zone = scheduler.zone_for(item, scheduler.timezone()[0])
        if zone is None:
            return None
        trace = (raw.get("do") or {}).get("trace")
        within = WITHIN_DEFAULT
        if isinstance(trace, dict) and trace.get("within") is not None:
            w = trace["within"]
            within = scheduler.duration(w, "smh") if isinstance(w, str) else int(w)
        return {"item": item, "zone": zone, "within": within, "off": False, "source": raw.get("source")}
    except Exception:
        return None


def override_records(name, roles):
    """<plugin>.schedules for each plugin on `name` (and the core) whose schedules the instance overrides (C-37): ok
    with what runs now. An override that cannot be used, or a name that matches nothing, is said by
    plugins.would-apply from the machine's own report (every machine, the only one included); here it only keeps
    its item from being shown as in effect. Nothing when there is no override or the settings cannot be read."""
    try:
        from altention import config as altconfig
        settings = altconfig.settings()
        plugins, _ = altplugin.discover()
    except Exception:
        return []
    out = []
    for n, _f, d in plugins:
        if n != "core" and n not in roles:
            continue
        items, problems = altplugin.effective_schedules(n, d, settings)
        mine = [i for i in items if i.get("source") == "instance" and not i.get("unknown")]
        if mine:
            out.append(record("%s.schedules" % n, name, "ok", "", value=alt_text.t("text.clause_sep").join(
                alt_text.t("doctor.schedule_off", name=i["name"]) if i.get("enabled") is False else "%s %s" % (i["name"], json.dumps(i["when"], ensure_ascii=False))
                for i in mine) + alt_text.t("doctor.instance_set")))
    return out


def core_stale(item, intervals):
    """Seconds without a good round of the sync or the engine update before it is said: three rounds of its line as
    that machine's apply read it from its crontab (intervals.json, from the probe), exactly as update.py and the sync
    there count them (update.stale_of); 45 minutes without it."""
    v = (intervals or {}).get(item) if isinstance(intervals, dict) else None
    return 3 * v if type(v) is int and 60 <= v <= 86400 else 45 * 60


def missed_two(sched, last, now):
    """C-37 (manager 2026-10-16): late only when two scheduled turns in a row went by with no record. The slots are
    those that should have finished by now (each given its within); `last` (seconds) older than the second newest of
    them, or no record at all, is late. None when it cannot be told."""
    from altention import scheduler
    slots = scheduler.recent_slots(sched["item"], now - sched["within"], sched["zone"], 2)
    if len(slots) < 2:
        return None
    return last is None or last < slots[1]


def first_wait(sched, added):
    """Minutes from a line added at `added` until its first turn should have finished (next slot, its within, some
    slack): what first_turn() waits before a line that never ran is a problem. None when it cannot be told."""
    from altention import scheduler
    slot = scheduler.next_slot(sched["item"], added, sched["zone"])
    return None if slot is None else int(-(-(slot + sched["within"] + FIRST_SLACK - added) // 60))


def iso_seconds(ts):
    """A record's ISO time as seconds, or None."""
    try:
        return datetime.fromisoformat(ts).timestamp() if ts else None
    except (TypeError, ValueError):
        return None


def engine_skills():
    """The skill folders under this engine's skills/ (install.sh links each one): what a probe that does not list its
    own engine's is checked against."""
    folder = os.path.join(ENGINE_DIR, "skills")
    try:
        return sorted(d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d))
                      and not os.path.exists(os.path.join(folder, d, altplugin.LOCAL_ONLY)))
    except OSError:
        return []


def skills_off(name):
    """The engine's skills whose plugin is turned off on machine `name` (disabled_on), or whose place there cannot be
    read (install.py does not make those: C-11; core.config says why): not missing there."""
    return altplugin.skills_off(name) | altplugin.skills_unsure(name)


SECRETARY_SETTING = '"planner": {"channel": "<ID>"}'  # written into doctor.secretary_fix as it is
SLEPT_MIN = 5 * 60  # seconds suspended since boot beyond which a machine counts as having slept




def channel_named(name, plugin_name, key):
    """The name of the channel plugin `plugin_name` (placed on machine `name`) keeps in setting `key`; None."""
    try:
        for n, _f, d, _w, _why in altplugin.on_this_machine(name)[0]:
            for c in (d or {}).get("channels", []) if n == plugin_name else []:
                if isinstance(c, dict) and c.get("setting") == key and isinstance(c.get("name"), str):
                    return c["name"]
    except Exception:
        pass
    return None


def unset_channels(name):
    """[(plugin, setting, kind)]: the board channels ("kind": "board") and Claude channels ("kind": "claude", one a
    plugin wakes, e.g. planner's reminders) the plugins placed on machine `name` declare in plugin.json ("channels",
    with the instance setting that holds the channel's ID) whose setting is empty: such a plugin skips its round
    and says nothing (status, usage: the dashboard; owner's install 2026-10-15). [] when that cannot be worked out."""
    try:
        rows, _ = altplugin.on_this_machine(name)
        out = []
        for n, _f, d, where, _why in rows:
            for c in (d or {}).get("channels", []) if where == "on" else []:
                kind = c.get("kind") if isinstance(c, dict) else None
                key = c.get("setting") if kind in ("board", "claude") else None
                if isinstance(key, str) and key:
                    v = altplugin.config.setting(key)
                    if isinstance(v, bool) or not isinstance(v, (str, int)) or not str(v).strip():
                        out.append((n, key, kind))
        return out
    except Exception:
        return []


BACKED = {"instance": None, "logs": "chatlog", "progress": "progress", "planner": "planner"}  # remote.py name -> plugin
STALE_PUSH = 24 * 3600  # a commit waiting to be pushed for longer than a day: said (the rounds push every 15 minutes)


def backup_records(name, o, on):
    """C-25 (data-safety 2.5, 3): each backup on machine `name`, from ops/remote.py status run there: none (warn: the
    computer broken, it is lost), set but not attached (warn, with what to run), readable by anyone (fail: the
    pre-push hook stops every push), whether it is public could not be told (warn: pushed anyway, decision 6a), no
    hook, commits not pushed for a day, the last push; and the five private folders that are not 700. A part not
    on that machine is not said; one never made there yet with no remote set neither (nothing to lose yet)."""
    import remote
    out = []
    if o.get("backup_error"):
        return [record("backup.status", name, "unknown", alt_text.t("doctor.backup_unreadable", backup_error=o["backup_error"]),
                       alt_text.t("doctor.backup_unreadable_fix", name=name))]
    now = o.get("now") or time.time()
    loose = []
    for row in o.get("backup") or []:
        n = row.get("name")
        theirs = bool(remote.PLUGIN_NAME.match(n or ""))  # C-61 E4: an external plugin's data
        plug = n[len("plugin:"):].split("/")[0] if theirs else BACKED.get(n)
        if (n not in BACKED and not theirs) or (plug is not None and plug not in on):
            continue
        rid, label, folder, setting = "backup.%s" % n, remote.label(n), row.get("folder") or "?", row.get("setting") or ""
        if theirs and not row.get("private") and not setting and not row.get("origin"):
            continue  # data the plugin does not call private, never set: not ours to ask a backup of
        set_it = alt_text.t("doctor.remote_set_fix", name=name, n=n, url=setting or alt_text.t("doctor.private_url_placeholder"))
        if isinstance(row.get("mode"), int) and row["mode"] & 0o077:
            loose.append(folder)

        def put(status, msg, fix="", rid=rid, label=label):  # (this round's: bound here, B023)
            out.append(record(rid, name, status, alt_text.t("doctor.labelled", label=label, msg=msg), fix))
        if row.get("error"):
            put("unknown", alt_text.t("doctor.unreadable", error=row["error"]), alt_text.t("doctor.remote_status_fix", name=name))
            continue
        if not row.get("repo"):
            if setting:
                put("warn", alt_text.t("doctor.remote_not_repo", setting=setting, folder=folder),
                    alt_text.t("doctor.remote_install_fix", name=name))
            elif n == "instance" or theirs:
                put("warn", alt_text.t("doctor.no_backup_not_repo", folder=folder), set_it)
            continue
        origin = row.get("origin") or ""
        if not origin:
            if setting:
                put("warn", alt_text.t("doctor.remote_not_attached", setting=setting, folder=folder), set_it)
            elif row.get("own"):
                put("warn", alt_text.t("doctor.own_folder_no_remote", folder=folder),
                    alt_text.t("doctor.own_folder_no_remote_fix"))
            else:
                put("warn", alt_text.t("doctor.no_backup"), set_it + alt_text.t("doctor.no_backup_readme"))
            continue
        if row.get("own"):  # planner.folder: theirs to back up; our hook would have the sync commit and push all of it
            if (row.get("check") or {}).get("verdict") == "public":
                put("fail", alt_text.t("doctor.origin_public", folder=folder, origin=origin),
                    alt_text.t("doctor.make_private"))
            else:
                put("ok", alt_text.t("doctor.own_folder_remote", folder=folder, origin=origin))
            continue
        if setting and not remote.same_repo(origin, setting):
            put("warn", alt_text.t("doctor.origin_differs", folder=folder, origin=origin, setting=setting),
                alt_text.t("doctor.origin_replace_fix", name=name, n=n, setting=setting))
            continue
        verdict = (row.get("check") or {}).get("verdict")
        if verdict == "public":
            put("fail", alt_text.t("doctor.public_blocked", origin=origin),
                alt_text.t("doctor.make_private_next"))
            continue
        if not row.get("hook"):
            put("warn", alt_text.t("doctor.no_hook", folder=folder),
                alt_text.t("doctor.hook_fix", name=name, n=n))
            continue
        data = ((o.get("sync") or {}).get("data") or {}).get("planner/reminders") if n == "planner" else None
        if isinstance(data, dict) and data.get("ok") is False and data.get("error"):
            put("warn", alt_text.t("doctor.sync_failed", error=data["error"]), alt_text.t("doctor.sync_failed_fix"))
            continue
        last = row.get("last_push")
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else alt_text.t("doctor.no_record")
        waiting = row.get("ahead") if row.get("ahead") is not None else row.get("unpushed")
        if waiting and now - (row.get("waiting_since") or now) > STALE_PUSH:
            put("warn", alt_text.tn("doctor.push_stale", int(waiting), when=when, upstream="" if row.get("ahead") is not None else alt_text.t("doctor.no_upstream_branch")),
                alt_text.t("doctor.push_stale_fix"))
            continue
        unsure = alt_text.t("doctor.public_unsure") if verdict == "unknown" else ""
        others = remote.other_branches(row)
        moved = alt_text.t("doctor.branch_moved", branches=alt_text.t("text.items_sep").join(others)) if others else ""
        put("warn" if unsure else "ok", alt_text.t("doctor.backed_up", origin=origin, when=when, moved=moved, unsure=unsure),
            alt_text.t("doctor.check_private") if unsure else "")
    if isinstance(o.get("usage_mode"), int) and o["usage_mode"] & 0o077 and "usage" in on:
        loose.append("~/.local/share/usage")
    out.append(record("backup.private", name, "warn" if loose else "ok",
                      alt_text.t("doctor.readable_by_others", files=alt_text.t("text.items_sep").join(loose)) if loose else "",
                      alt_text.t("doctor.chmod_fix", name=name, files=" ".join(shlex.quote(f) if f[:1] != "~" else f for f in loose))))
    return out


def channel_backup_records(name, o, is_bot):
    """C-28: on the bot's machine, the last `dcctl backup` (dcbot/state/channel-backup.json): none, over a day old, or
    fields it left out unclassified: warn."""
    if not is_bot or "channel_backup" not in o:
        return []
    got = o.get("channel_backup") or {}
    at = _time(got.get("at"))
    if at is None:
        return [record("backup.channels", name, "warn", alt_text.t("doctor.channel_backup_none"),
                       alt_text.t("doctor.channel_backup_none_fix", machine=name))]
    if (o.get("now") or time.time()) - at > STALE_PUSH:
        return [record("backup.channels", name, "warn", alt_text.t("doctor.channel_backup_stale", when=stamp(at)),
                       alt_text.t("doctor.channel_backup_stale_fix", machine=name))]
    left = [k for k in got.get("unclassified") or [] if isinstance(k, str)]
    if left:
        return [record("backup.channels", name, "warn", alt_text.t("doctor.channel_backup_unclassified", keys=alt_text.t("text.items_sep").join(left)),
                       alt_text.t("doctor.channel_backup_unclassified_fix"))]
    return [record("backup.channels", name, "ok", alt_text.tn("doctor.channel_backup_ok", got.get("channels"), when=stamp(at)))]


def standby_ready():
    try:
        from altention import standby
        return standby.ready()
    except Exception:
        return False


def lease_records(name, eng, m, o, is_bot):
    """C-163 section 8: a standby must really be able to take over, said as todos, never failing quietly; and what
    a standby left behind once there is none (the fencing's owner file: a bot without a lease would be refused)."""
    out = []
    lease_on = bool(m.get("_lease_on"))
    others = [n for n, x in (m.get("_all") or {}).items() if n != name and any(a != "local" for a in (x or {}).get("ssh") or [])]
    if not lease_on and is_bot and others and standby_ready():  # C-163 d3a: a note (shown, not a problem), once the
        # drill has passed (manager: not before)
        out.append(record("lease.offer", name, "warn", alt_text.t("doctor.no_standby", name=name),
                          alt_text.t("doctor.no_standby_fix")))
    owner = o.get("fence_owner")
    health = o.get("health")
    if isinstance(health, dict):  # C-163 d3b: set: it must be https and 600 (not set: nothing to say, it is optional)
        if not health.get("https"):
            out.append(record("health.url", name, "fail", alt_text.t("doctor.hc_not_https"),
                              alt_text.t("doctor.hc_not_https_fix")))
        elif not health.get("mode_ok"):
            out.append(record("health.url", name, "fail", alt_text.t("doctor.hc_loose"),
                              alt_text.t("doctor.fix_mode", name=name)))
        else:
            out.append(record("health.url", name, "ok", ""))
    if not lease_on and isinstance(owner, int) and owner > 0:
        out.append(record("lease.owner-left", name, "fail",
                          alt_text.t("doctor.owner_stale", name=name, owner=int(owner)),
                          alt_text.t("doctor.owner_clear_fix", name=name, eng=eng)))
    if lease_on and is_bot and "standby_sync" in o:
        got = o.get("standby_sync")
        for host in sorted(n for n, x in (m.get("_all") or {}).items() if "dcbot-standby" in (x.get("roles") or [])):
            row = (got or {}).get(host) if isinstance(got, dict) else None
            at = _num((row or {}).get("at"))
            late = at is None or not (row or {}).get("ok") or time.time() - at > 3600
            out.append(record("lease.push", name, "fail" if late else "ok",
                              alt_text.t("doctor.lease_push_late", name=name, host=host, why=alt_text.t("doctor.paren_why", why=row.get("why")) if row and row.get("why") else
                                                         alt_text.t("doctor.never_passed") if at is None else alt_text.t("doctor.over_an_hour")) if late else "",
                              alt_text.t("doctor.lease_push_fix", name=name, host=host),
                              host))
    if "dcbot-standby" not in (m.get("roles") or []) or "standby" not in o:
        return out
    got = o.get("standby") or {}
    primary = next((n for n, x in (m.get("_all") or {}).items() if "dcbot" in (x.get("roles") or [])), alt_text.t("doctor.primary"))

    def say(check_id, problem, fix, value=None):
        out.append(record(check_id, name, "fail" if problem else "ok", problem, fix if problem else "", value))
    if got.get("venv") is False or o.get("standby_discord") is False:
        say("lease.venv", alt_text.t("doctor.standby_venv", name=name, why=alt_text.t("doctor.venv_missing") if got.get("venv") is False else alt_text.t("doctor.venv_no_discord")),
            "python3 ops/apply.py %s" % name)
        return out
    say("lease.venv", "", "")
    if not o.get("standby"):
        say("lease.check", alt_text.t("doctor.standby_no_answer", name=name), alt_text.t("doctor.standby_no_answer_fix", name=name, eng=eng))
        return out
    if got.get("timed_out"):
        out.append(record("lease.check", name, "warn", alt_text.tn("doctor.standby_timed_out", int(got["timed_out"]), name=name),
                          alt_text.t("doctor.standby_timed_out_fix", name=name)))
    token = got.get("token")  # (dclease check: {"mode_ok"} or None; never the value)
    retype = alt_text.t("doctor.standby_token_fix", name=name, eng=eng, primary=primary)
    notify = got.get("mode") == "notify"  # the owner chose "only tell, no token" there: never told to put one
    missing = [n for n in got.get("missing") or [] if n in ("guild-id", "owner-id")]
    named = alt_text.t("text.items_sep").join({"guild-id": alt_text.t("doctor.guild_id"), "owner-id": alt_text.t("doctor.owner_id")}[n] for n in missing)
    send_ids = alt_text.t("doctor.send_ids_fix", primary=primary, commands=alt_text.t("doctor.and").join("python3 ops/setup.py secret-send core %s %s" % (n, name) for n in missing))
    # (#code-review-2 on 1917441, manager: doctor never leads anyone to undo that choice)
    if notify:  # only what a notify standby needs: its webhook (there, 600, a Discord one) and ssh to the primary
        hook = got.get("webhook") or {}
        say("lease.webhook", alt_text.t("doctor.notify_not_webhook", name=name) if not hook.get("discord") else
            alt_text.t("doctor.notify_webhook_loose", name=name) if not hook.get("mode_ok") else "",
            alt_text.t("doctor.notify_webhook_fix", name=name) if not hook.get("discord") else
            alt_text.t("doctor.fix_mode", name=name))
        say("lease.ssh", "" if got.get("ssh_primary") is not False else alt_text.t("doctor.standby_no_ssh", name=name, primary=primary),
            alt_text.t("doctor.standby_no_ssh_fix", name=name, primary=primary))
        say("lease.ids", alt_text.t("doctor.notify_no_owner", name=name)
            if "owner-id" in missing else "", send_ids)  # (no token there: not "next to the token"; #release 11-11)
        return out  # (its webhook's @ needs owner-id: #code-review on b6fb3f9)
    if not isinstance(token, dict):  # (neither the token nor a webhook: which kind the owner wanted is not known here;
        # never told to put the token there: #code-review-2 on e01a8c2, manager)
        say("lease.token", alt_text.t("doctor.standby_nothing", name=name),
            alt_text.t("doctor.standby_nothing_fix", name=name))
    elif not token.get("mode_ok"):
        say("lease.token", alt_text.t("doctor.standby_token_loose", name=name),
            alt_text.t("doctor.standby_fix_mode", name=name))
    elif got.get("token_same") is False:
        say("lease.token", alt_text.t("doctor.standby_token_differs", name=name, primary=primary), retype)
    else:
        say("lease.token", "", "")
    say("lease.ids", alt_text.t("doctor.standby_missing", name=name, named=named) if missing else "",
        send_ids)  # (go-live 11-11, manager, #release's words; owner-id alone: the lease is read, its @ and owner checks not)
    if got.get("lease") == "missing" and missing:
        say("lease.read", alt_text.t("doctor.standby_lease_missing", name=name, named=named), send_ids)
    else:
        say("lease.read", "" if got.get("lease") == "ok" else alt_text.t("doctor.standby_lease_unread", name=name, why={
            "no-channel": alt_text.t("doctor.no_channel")}.get(got.get("lease"), got.get("lease"))),
            alt_text.t("doctor.standby_lease_fix", primary=primary, name=name))
    say("lease.ssh", "" if got.get("ssh_primary") is not False else alt_text.t("doctor.standby_no_ssh", name=name, primary=primary),
        alt_text.t("doctor.standby_no_ssh_fix", name=name, primary=primary))
    if got.get("health_same") is False and not notify:  # (the primary's address changed, or never handed over;
        # a notify standby never gets it: it is never the bot)
        say("lease.health-same", alt_text.t("doctor.standby_hc_differs", name=name, primary=primary), alt_text.t("doctor.standby_hc_fix", name=name))
    missing = got.get("primary_missing")
    if isinstance(missing, int) and missing >= 600:  # (manager on 5f1addf: the primary never wrote there for 10 minutes)
        say("lease.primary-missing", alt_text.tn("doctor.lease_silent", int(missing // 60), primary=primary),  # (#release)
            alt_text.t("doctor.lease_silent_fix", primary=primary))
    pushed = got.get("pushed")
    say("lease.pushed", "" if isinstance(pushed, int) and pushed <= 3600 else alt_text.t("doctor.standby_pushed", name=name, state=alt_text.t("doctor.pushed_none", primary=primary) if pushed is None else alt_text.tn("doctor.pushed_late", int(pushed // 60))),
        alt_text.t("doctor.standby_pushed_fix", primary=primary, name=name), pushed)
    bad = [w for k, w in (("protocol", alt_text.t("doctor.engines_apart")), ("requirements", alt_text.t("doctor.requirements"))) if got.get(k) is False]
    if got.get("settings"):
        bad.append(alt_text.t("doctor.bot_settings", settings=alt_text.t("text.items_sep").join(got["settings"])))
    say("lease.same", alt_text.t("doctor.standby_differs", name=name, primary=primary, what=alt_text.t("text.items_sep").join(bad)) if bad else "",
        alt_text.t("doctor.standby_differs_fix", primary=primary))
    if got.get("role_file") not in (None, "standby"):
        say("lease.role-file", alt_text.t("doctor.standby_role", name=name, role=got.get("role_file")),
            alt_text.t("doctor.standby_role_fix", name=name))
    return out


def token_records(name, eng, is_bot, o, standby=False):
    """C-109: the token is kept only where the bot runs. There: does Discord take it now (dcctl check), not first
    found out by a 401 when it is used. Elsewhere: can dcctl hand its commands to that machine; and a bot settings
    file left here is said (whether it is there only, never opened), not as a fault: a standby machine (C-53) keeps
    one. C-110: the old settings file not moved yet is said with why (botmove's last reason), on any machine."""
    out = []
    old = o.get("bot_old")
    if isinstance(old, list) and len(old) == 2 and all(isinstance(x, str) for x in old):  # C-110, manager 2026-11-03
        out.append(record("dcbot.old-settings", name, "warn", alt_text.t("doctor.named", name=name, said=old[0]), old[1]))
    if is_bot and o.get("bot_env") and "bot_token" in o:  # (not there: a probe that was not asked)
        got = o.get("bot_token")
        if not got:
            out.append(record("dcbot.token", name, "warn", alt_text.t("doctor.token_no_answer", name=name),
                              alt_text.t("doctor.token_no_answer_fix", name=name, eng=eng)))
        elif got.get("state") == "unreachable":
            out.append(record("dcbot.token", name, "warn", alt_text.t("doctor.named", name=name, said=got.get("said")), alt_text.t("doctor.again_later")))
        else:
            out.append(record("dcbot.token", name, "ok" if got.get("state") == "ok" else "fail",
                              "" if got.get("state") == "ok" else alt_text.t("doctor.token_invalid")
                              if got.get("state") == "invalid" else alt_text.t("doctor.token_said", said=got.get("said")),
                              alt_text.t("doctor.token_fix", name=name, eng=eng), got.get("state")))
    if is_bot is not False or "bot_reach" not in o:
        return out
    got = o.get("bot_reach")
    bot = (got or {}).get("bot") or alt_text.t("doctor.bot_machine")
    if not got:
        out.append(record("dcbot.forward", name, "warn", alt_text.t("doctor.reach_no_answer", name=name),
                          alt_text.t("doctor.reach_no_answer_fix", name=name, eng=eng)))
    elif got.get("error"):
        out.append(record("dcbot.forward", name, "fail", alt_text.t("doctor.reach_unknown", error=got["error"]), alt_text.t("doctor.see_machine_list")))
    elif got.get("here"):
        out.append(record("dcbot.forward", name, "fail", alt_text.t("doctor.reach_mixed"),
                          alt_text.t("doctor.reach_mixed_fix", name=name)))
    elif not got.get("way"):
        tried = got.get("tried") or []
        out.append(record("dcbot.forward", name, "fail", alt_text.t("doctor.reach_failed", bot=bot, why=alt_text.t("doctor.ssh_failed", aliases=alt_text.t("text.items_sep").join(tried), all=alt_text.t("doctor.all_of") if len(tried) > 1 else "") if tried else alt_text.t("doctor.no_ssh_alias")),
                          alt_text.t("doctor.reach_failed_fix", name=name, alias=tried[0] if tried else alt_text.t("doctor.alias_placeholder"), bot=bot)))
    elif got.get("dcctl") is False:
        out.append(record("dcbot.forward", name, "fail", alt_text.t("doctor.no_dcctl", bot=bot),
                          "python3 ops/apply.py %s" % bot))
    else:
        out.append(record("dcbot.forward", name, "ok", "", value=bot))
    if o.get("bot_env") and not standby:  # (a standby's own token: lease_records says what of it)
        out.append(record("dcbot.standby-token", name, "warn", alt_text.t("doctor.token_standby_only", name=name, bot=bot), alt_text.t("doctor.token_standby_only_fix")))
    return out


def language_records(name, o, eng, said=None):
    """core.language on machine `name` (v0.8.0 C-117 4a): a language this doctor's engine does not know is said
    (it is zh-TW everywhere then); one that machine's engine does not know (its probe's "languages"; an older engine
    says none) means that machine shows zh-TW until it is updated. Not set, or zh-TW: nothing to say."""
    if said is None:
        try:
            said = alt_text.config.setting("core.language")
        except alt_text.config.ConfigError:
            return []
    if said is None or said == alt_text.DEFAULT:
        return []
    if not (isinstance(said, str) and said in alt_text.LANGUAGES):
        return [record("core.language", name, "warn", alt_text.t("doctor.language_unknown", code=str(said)[:40]),
                       alt_text.t("doctor.language_unknown_fix", known=", ".join(alt_text.LANGUAGES)), str(said)[:40])]
    knows = o.get("languages")
    if knows is None or said not in knows:
        return [record("core.language", name, "warn", alt_text.t("doctor.language_old_engine", code=said),
                       alt_text.t("doctor.language_old_engine_fix", machine=name, engine=eng), said)]
    return [record("core.language", name, "ok", "", "", said)]


def check(name, m, head, instance_repo=None):
    """The records of one machine. A problem's sentence is what doctor has always said; its fix is new."""
    out = []

    def say(check_id, problem, fix="", value=None):
        out.append(record(check_id, name, "fail" if problem else "ok", problem or "", fix, value))

    apply_it = "python3 ops/apply.py %s" % name
    eng = engine_raw(m)  # that machine's engine as its entry in the list says, else the default place
    sync_it = alt_text.t("doctor.sync_run_fix", name=name, eng=eng)
    chatlog_it = alt_text.t("doctor.chatlog_run_fix", name=name, eng=eng)
    is_bot = True if "dcbot" in m.get("roles", []) or m.get("_bot_unlisted") else \
        None if m.get("_single") or m.get("_bot_nowhere") else False
    is_standby = "dcbot-standby" in (m.get("roles") or [])  # C-163: the bot's token and its supervisor are meant there
    alias, rc, stdout, err = run_on(m, "ENGINE = %r  # this machine's engine (its entry in the list)\n" % engine_raw(m)
                                    + "IS_BOT = %r  # runs the bot (C-109: its token is checked, others' way to it)\n" % is_bot
                                    + "IS_STANDBY = %r  # C-163: a standby (can it take over: section 8)\n" % (
                                        "dcbot-standby" in (m.get("roles") or []))
                                    + "LEASE_ON = %r  # C-163: the list has a standby\n" % bool(m.get("_lease_on"))
                                    + PROBE, timeout=120)
    # what runs here: the plugins placed on it, and the list's two roles that are not plugins (the bot, attaching)
    placed = plugins_on(name)
    on, unplaced = placed if placed is not None else (set(), {"chatlog", "planner", "progress", "usage"})
    roles, single = on | (set(m.get("roles", [])) & {"dcbot", "dcattach"}), bool(m.get("_single"))
    if rc != 0:
        say("core.reachable", alt_text.t("doctor.unreachable_short", why=str(err or rc)[:80]), alt_text.t("doctor.unreachable_fix_ssh", name=name, aliases=alt_text.t("doctor.or").join(a for a in m.get("ssh", []) if a != "local") or name))
        return out
    o, odd = tidy(json.loads(stdout.strip().splitlines()[-1]))
    if m.get("_bot_unlisted") and o.get("bot_env"):  # one machine, no list: the bot's settings here put it here
        roles.add("dcbot")
    say("core.reachable", "", value=alias)

    def first_turn(plugin, minutes, sched=None):
        """A plugin with no run on record yet, whose cron line apply added here: (minutes since, minutes left of
        `minutes`, its first turn plus some slack; 0 once past it), or None when apply's note does not say when.
        `sched` (schedule_of): the wait worked out from the line's time as it runs here (C-37), `minutes` else."""
        added = (o.get("cron_added") or {}).get(name)
        at, now = _num(added.get(plugin)) if isinstance(added, dict) else None, _num(o.get("now"))
        if at is None or now is None or now < at:
            return None
        if sched and not sched.get("off"):
            minutes = first_wait(sched, at) or minutes
        since = int((now - at) // 60)
        return since, max(0, minutes - since)

    def turn_late(sched, ts, fixed):
        """Whether a run last recorded at `ts` (ISO) is late: two turns in a row missed by the schedule as it runs
        here (missed_two, C-37); the old fixed `fixed` (a timedelta) when the schedule cannot be worked out."""
        told = missed_two(sched, iso_seconds(ts), time.time()) if sched and not sched.get("off") else None
        if told is not None:
            return told
        a = age(ts)
        return a is None or a > fixed

    def just(since):
        return alt_text.t("doctor.just_now") if since < 1 else alt_text.tn("doctor.minutes_ago", int(since))

    def since_change(plugin):
        """When `plugin`'s schedule line was added here or its code last changed, whichever is later (seconds), or None."""
        added = (o.get("cron_added") or {}).get(name)
        marks = [_num(added.get(plugin)) if isinstance(added, dict) else None, _num(o.get("%s_code_mtime" % plugin))]
        marks = [x for x in marks if x is not None]
        return max(marks) if marks else None

    def log_tail(plugin):
        """The output's last line, unless the output is older than since_change(): then it is what ran before
        (an update fixed what it said, and the new code has not had its turn yet: owner's update 2026-10-15)."""
        tail, written, mark = o.get("%s_log_tail" % plugin), _num(o.get("%s_log_mtime" % plugin)), since_change(plugin)
        return None if tail and written is not None and mark is not None and written < mark else tail

    # A machine that may sleep past that slack: shown, not a problem; it runs once it has been on a while. That is
    # always_on false, or the only machine with nothing saying it stays on (most new users' laptops) when a cron
    # daemon is seen running there (Linux; macOS cannot be told): WSL has the crontab command and no daemon, and its
    # lines never run. Past a day with no run at all, a problem whatever the machine (manager 2026-10-15).
    # The only machine with nothing saying it stays on is taken to have been asleep only on evidence, never on a
    # guess (owner's machine, on all along, was called asleep): it booted after the line was added (uptime), or it has
    # been suspended (Linux: CLOCK_BOOTTIME - monotonic, `slept`; a laptop's uptime counts its sleep). Where that
    # cannot be told (macOS), a note until a day has passed (#architecture-review on 1f91147).
    up, slept = _num(o.get("uptime")), _num(o.get("slept"))

    def never_ran(check_id, problem, fix, since):
        alone = bool(m.get("_alone")) and "always_on" not in m and o.get("cron_running") is True
        if since >= 24 * 60:
            say(check_id, problem, fix, "")
        elif m.get("always_on") is False:
            out.append(record(check_id, name, "warn", problem + alt_text.t("doctor.not_often_on"), fix, ""))
        elif alone and up is not None and up < since * 60:
            out.append(record(check_id, name, "warn", problem + alt_text.tn("doctor.just_booted", int(up // 60)), fix, ""))
        elif alone and slept is not None and slept > SLEPT_MIN:
            out.append(record(check_id, name, "warn", problem + alt_text.t("doctor.slept"), fix, ""))
        elif alone and slept is None:
            out.append(record(check_id, name, "warn", problem + alt_text.t("doctor.sleep_unknown"), fix, ""))
        else:
            say(check_id, problem, fix, "")
    cron_first = alt_text.t("doctor.cron_install_fix", name=name, install_cron=common.INSTALL_CRON, eng=eng)
    if o.get("crontab_missing"):  # apply.py writes nothing there without it: the fixes that say it are reworded at the end
        say("core.crontab", alt_text.t("doctor.no_crontab"), cron_first)
    elif o.get("cron_running") is False:  # WSL, containers: the lines are written and never run
        say("core.cron-service", alt_text.t("doctor.cron_not_running"), alt_text.t("doctor.cron_start_fix", name=name, start_cron=common.START_CRON))
    for plugin_name, key, kind in unset_channels(name):  # shown, not a problem: the plugin runs, only its channel waits
        section, _, field = key.partition(".")
        where = alt_text.t("doctor.board_id_fix", section=section, field=field)
        if kind == "board":
            out.append(record("%s.channel" % plugin_name, name, "warn", alt_text.t("doctor.board_not_set", setting=key, plugin_name=plugin_name),
                              alt_text.t("doctor.dashboard_fix")))
        elif plugin_name == "planner":  # the secretary has a channel of its own, working in its folder
            out.append(record("%s.channel" % plugin_name, name, "warn", alt_text.t("doctor.chat_not_set", setting=key, plugin_name=plugin_name),
                              alt_text.t("doctor.secretary_fix", setting=SECRETARY_SETTING)))
        else:  # (plugin.format 5) #setup opens it: 「開 #x」
            channel = channel_named(name, plugin_name, key) or key
            out.append(record("%s.channel" % plugin_name, name, "warn", alt_text.t("doctor.channel_not_open", plugin_name=plugin_name, channel=channel),
                              alt_text.t("doctor.channel_not_open_fix", channel=channel, where=where)))
    for plugin_name, needed, where in unmet_needs(name):  # a choice in the settings, not a fault: shown with how to undo it
        if where == "blocked":  # C-94: not turned off by anyone; this engine cannot run it
            out.append(record("%s.needs" % plugin_name, name, "warn",
                              alt_text.t("doctor.needs_blocked", plugin=plugin_name, needed=needed),
                              alt_text.t("doctor.needs_blocked_fix", plugin=plugin_name, needed=needed)))
            continue
        out.append(record("%s.needs" % plugin_name, name, "warn", alt_text.t("doctor.needs_off", plugin_name=plugin_name, needed=needed),
                          alt_text.t("doctor.needs_off_fix", plugin_name=plugin_name, needed=needed, name=name, apply_it=apply_it)))
    if unplaced:  # shown, not a problem of the machine's: what decides it is what to look at
        out.append(record("core.placements", name, "warn", alt_text.t("doctor.unplaced", plugins=alt_text.t("text.items_sep").join(sorted(unplaced))), alt_text.t("doctor.plugins_show_fix", name=name)))
    out.append(record("core.probe-odd", name, "warn" if odd else "ok",
                      alt_text.tn("doctor.odd_types", len(odd), items=alt_text.t("text.items_sep").join(odd[:8])) if odd else "",
                      alt_text.t("doctor.odd_types_fix", name=name)))
    archive = o["code"] == "archive"
    say("core.engine", alt_text.t("doctor.no_engine", eng=eng) if o["code"] is None else
        alt_text.t("doctor.engine_unreadable", eng=eng) if o["code"] == "" else "",
        apply_it if o["code"] is None else alt_text.t("doctor.engine_unreadable_fix", name=name, eng=eng),
        alt_text.t("doctor.archive") if archive else o["code"])
    if o["code"] and not archive and head and not single:  # an archive has no commit; nor may this engine
        say("core.engine-version", alt_text.t("doctor.code_old", code=o["code"], head=head) if o["code"] != head else "",
            alt_text.t("doctor.code_old_fix", sync_it=sync_it))
    out.extend(language_records(name, o, eng))
    # an item the instance turned off (plugins.<name>.schedules.<item>.enabled false, C-37): no line, no run, on purpose
    sched_off = set(p for p, i in (("chatlog", "sync"), ("progress", "run"), ("usage", "collect"))
                    if p in roles and (schedule_of(p, i, name) or {}).get("off"))
    for p, i in sorted((p, i) for p, i in (("chatlog", "sync"), ("progress", "run"), ("usage", "collect")) if p in sched_off):
        out.append(record("%s.cron" % p, name, "ok", "", value=alt_text.t("doctor.schedule_turned_off", p=p, i=i)))
    out.extend(override_records(name, roles))
    if "chatlog" in roles:
        if "chatlog" not in sched_off:
            say("chatlog.cron", "" if o["cron_chatlog"] else alt_text.t("doctor.chatlog_no_cron"), apply_it)
        say("chatlog.hooks", "" if o["hooks"] else alt_text.t("doctor.chatlog_no_hooks"), apply_it)
        days = o["cleanup_days"] or 30
        say("chatlog.retention", alt_text.tn("doctor.cleanup_days", days) if days < 36500 else "", apply_it, days)
        a = age(o["chatlog_last_sync"])
        sched = schedule_of("chatlog", "sync", name)
        turn = first_turn("chatlog", 20, sched) if not o["chatlog_last_sync"] else None  # 20: its line every 15 minutes
        if "chatlog" in sched_off:
            pass  # no sync on a timer: hooks still save each conversation
        elif turn and turn[1]:  # never yet, the line added a moment ago: a note, not a problem
            out.append(record("chatlog.last-sync", name, "warn", alt_text.tn("doctor.chatlog_first", int(turn[1]), when=just(turn[0])), chatlog_it, ""))
        elif turn:
            never_ran("chatlog.last-sync", alt_text.tn("doctor.chatlog_none_yet", int(turn[0])), chatlog_it, turn[0])
        elif not o["chatlog_last_sync"]:  # when the line came is not known (added before apply noted it): shown only
            out.append(record("chatlog.last-sync", name, "warn", alt_text.t("doctor.chatlog_never"), chatlog_it, ""))
        else:
            is_late = turn_late(sched, o["chatlog_last_sync"], timedelta(minutes=40))
            say("chatlog.last-sync", alt_text.t("doctor.chatlog_last", age=fmt_age(a)) if is_late and m.get("always_on", True) else "", chatlog_it,
                o["chatlog_last_sync"])
        say("chatlog.error", alt_text.t("doctor.chatlog_error", error="…" + o["chatlog_error"][-80:] if len(o["chatlog_error"]) > 80 else o["chatlog_error"])
            if o["chatlog_error"] else "", chatlog_it)
        if o.get("chatlog_host"):  # chatlog's own name for this machine (its folder in the logs repo)
            out.append(record("chatlog.host", name, "ok", "", value=o["chatlog_host"]))
        unsure = o.get("chatlog_unsure") or []
        out.append(record("chatlog.unsure-segments", name, "warn" if unsure else "ok",
                          alt_text.t("doctor.chatlog_unsure", items=alt_text.t("text.items_sep").join(unsure[:3])) if unsure else "",
                          alt_text.t("doctor.chatlog_unsure_fix") if unsure else ""))
        big = o.get("chatlog_big") or []
        out.append(record("chatlog.big-file", name, "warn" if big else "ok",
                          alt_text.t("doctor.chatlog_big", files=alt_text.t("text.items_sep").join(
                              alt_text.t("doctor.file_size", f=f, mb=n / 1048576) for f, n in big[:3])) if big else "",
                          alt_text.t("doctor.chatlog_split_fix", name=name, eng=eng) if big else ""))
    elif (o["cron_chatlog"] or o["hooks"]) and not single and "chatlog" not in unplaced:
        say("chatlog.not-listed", alt_text.t("doctor.chatlog_off_left"),
            alt_text.t("doctor.chatlog_off_left_fix", apply_it=apply_it))
    if "cron_dupes" in o:
        say("core.cron-duplicate", alt_text.t("doctor.cron_twice", lines=alt_text.t("text.items_sep").join(c[-60:] for c in o["cron_dupes"][:3]))
            if o["cron_dupes"] else "", alt_text.t("doctor.cron_twice_fix", name=name))
    say("core.config", alt_text.t("doctor.config_unreadable", error=o["config_error"][:150]) if o.get("config_error") else "",
        alt_text.t("doctor.config_unreadable_fix", name=name))
    if "skills" in o:  # every machine links the engine's skills (install.py), not only those that run chatlog
        # the folders under that machine's engine's skills/ (its probe), this engine's when the probe does not say
        missing = set(o.get("skills_expected") or engine_skills()) - set(o["skills"]) - skills_off(name)  # a plugin turned off: its skill too
        say("core.skills", alt_text.t("doctor.skills_missing", skills=", ".join(sorted(missing))) if missing else "",
            alt_text.t("doctor.skills_missing_fix", name=name))
    if instance_repo:
        say("instance.joined", "" if o.get("instance") else alt_text.t("doctor.no_instance"), apply_it)
    sy = o.get("sync") or {}
    links = sy.get("links") or {}
    if o.get("instance") and sy:  # before the first sync there is nothing to say: it is what makes the links
        say("instance.memory-link", alt_text.t("doctor.memory_not_moved")
            if links.get("memory") != "instance" else "", sync_it)
    if "backup" in o or "backup_error" in o:
        out += backup_records(name, o, on)
    elif o.get("instance") and o.get("instance_remote") == "":  # an engine from before ops/remote.py
        out.append(record("instance.remote", name, "warn", alt_text.t("doctor.instance_no_remote"),
                          alt_text.t("doctor.instance_no_remote_fix", instance=o["instance"])))
    if o.get("this_machine"):
        say("core.machine-name", alt_text.t("doctor.name_differs", this_machine=o["this_machine"], name=name) if o["this_machine"] != name else "",
            alt_text.t("doctor.name_differs_fix", name=name), o["this_machine"])
    if "last_ok" in o:  # 3a.10: three rounds of either, as update.py and the sync count them (C-37 C: at the interval set)
        for part, label in (("sync", alt_text.t("doctor.label_sync")), ("update", alt_text.t("doctor.label_update"))):
            stale = core_stale("sync" if part == "sync" else "engine-update", o.get("intervals"))
            at = o["last_ok"].get(part)
            if at is None:
                if part == "update":
                    out.append(record("core.last-update-ok", name, "off", alt_text.t("doctor.update_not_on"),
                                      alt_text.t("doctor.update_not_on_fix")))
                else:
                    turn = first_turn("core", 20, schedule_of("core", "sync", name))  # 20: its line every 15 minutes
                    if turn and not turn[1]:
                        never_ran("core.last-sync-ok", alt_text.tn("doctor.label_none_yet", int(turn[0]), label=label), sync_it, turn[0])
                    else:
                        out.append(record("core.last-sync-ok", name, "warn", alt_text.tn("doctor.label_first", int(turn[1]), label=label, when=just(turn[0])) if turn else alt_text.t("doctor.label_never", label=label), sync_it))
                continue
            since = (o.get("now") or at) - at
            if since > stale and not m.get("always_on", True):  # a laptop asleep: shown, not a fault, not told
                out.append(record("core.last-%s-ok" % part, name, "warn", alt_text.tn("doctor.label_stale_off", int(since // 60), label=label), alt_text.t("doctor.label_stale_off_fix"), int(at)))
                continue
            say("core.last-%s-ok" % part, alt_text.tn("doctor.label_stale", int(since // 60), label=label) if since > stale else "",
                sync_it if part == "sync" else alt_text.t("doctor.update_run_fix", name=name, eng=eng),
                int(at))
    for part, last in sorted((o.get("cron_logs") or {}).items()):
        code, words = cron_line(last)
        if code in ("not-ours", "fallback"):  # the cron line of this machine's engine said it did not run
            out.append(record("core.cron-%s-log" % part, name, "warn", alt_text.t("doctor.cron_last_words", part=part, words=words[:200]),
                              alt_text.t("doctor.cron_log_fix", part=part)))
    if o.get("engine_unpacked"):  # shown, never told: it is how this engine was installed (manager 2026-10-14)
        out.append(record("core.update-unpacked", name, "warn", alt_text.t("doctor.engine_archive"),
                          alt_text.t("doctor.engine_archive_fix")))
    if o.get("update_available"):  # notify mode (the instance's core.update): shown, never told (manager 2026-10-14)
        tag = o["update_available"]["tag"][:40]
        out.append(record("core.update-available", name, "warn", alt_text.t("doctor.release_new", tag=tag),
                          alt_text.t("doctor.release_new_fix", name=name), tag))
    if "deps_pending" in o:  # C-08: the engine moved on, the bot's packages did not come: the bot runs the old code
        dp = o["deps_pending"] or {}
        say("core.deps-pending", alt_text.t("doctor.deps_missing", head=str(dp.get("head") or "")[:12] or alt_text.t("doctor.new_version"), why=" ".join(str(dp.get("why") or alt_text.t("doctor.no_why_kept")).split())[:160]) if dp else "",
            alt_text.t("doctor.deps_missing_fix", name=name))
    if "stepped_back" in o:  # C-44: shown only once it has lasted a day; the supervisor moves forward by itself
        sb = o["stepped_back"] or {}
        sb = {} if sb.get("stale") is True else sb  # the step back is not in HEAD's history any more: nothing to say
        back_for = (o.get("now") or 0) - sb["since"] if type(sb.get("since")) in (int, float) else 0
        say("dcbot.stepped-back", alt_text.tn("doctor.deps_stuck", int(back_for // 3600), target=str(sb.get("target") or "")[:12] or "?", mixed=alt_text.t("doctor.venv_mixed")
            if sb.get("venv") == "mixed" else "") if back_for > 86400 else "",
            alt_text.t("doctor.deps_stuck_fix", name=name))
    if "update_skipped" in o:  # rounds in a row that never compared with the upstream: the sync takes over, a person needs the why
        sk = o["update_skipped"] or {}
        mins = int(((o.get("now") or 0) - (sk.get("since") or o.get("now") or 0)) // 60) if sk else 0
        if sk and mins > 45 and not m.get("always_on", True):
            out.append(record("core.update-skipped", name, "warn", alt_text.tn("doctor.update_skipped_off", int(mins), why=sk.get("why")), alt_text.t("doctor.update_skipped_off_fix")))
        else:
            say("core.update-skipped", alt_text.tn("doctor.update_skipped", int(mins), why=sk.get("why")) if sk and mins > 45 else "",
                alt_text.t("doctor.update_skipped_fix"))
    if "update_blocked" in o:  # refused upstream: stays refused until a fix is pushed or apply.py is run by hand
        b = o["update_blocked"] or {}
        since = int(((o.get("now") or 0) - (b.get("since") or o.get("now") or 0)) // 60) if b else 0
        say("core.update-blocked", alt_text.t("doctor.upstream_blocked", hash=str(b.get("hash", ""))[:12], why=str(b.get("why", ""))[:160], for_mins=alt_text.tn("doctor.for_minutes", int(since)))
            if b.get("hash") else "",
            alt_text.t("doctor.upstream_blocked_fix", name=name))
    if "timezone" in o:  # 3a.11: shown, and a setting that cannot be used is a fault (the schedules that need it wait)
        tz = o["timezone"] or {}
        if tz.get("problem"):
            out.append(record("core.timezone", name, "fail", alt_text.t("doctor.timezone_bad", problem=tz["problem"][:160]),
                              alt_text.t("doctor.timezone_bad_fix")))
        else:
            out.append(record("core.timezone", name, "ok", "", "", alt_text.t("doctor.timezone", zone=tz.get("name") or alt_text.t("doctor.zone_unknown"), source={"setting": alt_text.t("doctor.zone_setting"),
                              "system-default": alt_text.t("doctor.zone_system")}.get(tz.get("source"), tz.get("source") or alt_text.t("doctor.zone_source_unknown")))))
    if (o.get("schedule_record") or {}).get("line"):  # record-only (3a.11): shown, never told (manager 2026-10-07)
        at = o["schedule_record"].get("round")
        mins = int(((o.get("now") or 0) - at) // 60) if at else None
        late = mins is None or mins > 10
        future = o["schedule_record"].get("future")
        ahead = alt_text.tn("doctor.future_mark", int((future - (o.get("now") or 0)) // 60)) if future else ""
        out.append(record("core.schedule-record", name, "warn" if late and m.get("always_on", True) else "ok",
                          (alt_text.t("doctor.schedule_record", state=alt_text.t("doctor.never_full_round") if mins is None else alt_text.tn("doctor.last_full_round", int(mins)), ahead=ahead)) if late else "", alt_text.t("doctor.schedule_record_fix"),
                          mins))
    twice = [alt_text.t("doctor.twice_lines", k=k) for k in o.get("cron_named_twice") or []]
    later = []  # an old line whose plugin's new lines are not written yet: alone for now (C-16)
    dead = []  # an old line whose program is gone (C-17 S4)
    rep_ = o.get("apply_report") if isinstance(o.get("apply_report"), dict) else {}
    pending = {it.get("plugin") for it in rep_.get("add") or [] if isinstance(it, dict) and it.get("kind") == "cron"}
    gone_items = [it for key in ("gone", "remove", "core") for it in rep_.get(key) or []
                  if isinstance(it, dict) and it.get("status") == "gone"]
    gone_old = [alt_text.t("doctor.gone_item", plugin=it.get("plugin") or "?", kind="hook" if it.get("kind") == "hook" else alt_text.t("doctor.kind_schedule"), line=str(it.get("installed") or "")[:90]) for it in gone_items]
    for it in (rep_.get("remove") or []) + (rep_.get("kept") or []):  # a line of ours a plugin on here no longer asks for
        if not isinstance(it, dict) or it.get("plugin") not in on or it.get("kind") == "hook" or it.get("status") == "gone":
            continue
        line = alt_text.t("doctor.old_line", plugin=it["plugin"], line=str(it.get("installed") or "")[:100])
        if it.get("status") == "moved":  # the engine's old folder: apply takes it away as it writes the new lines
            later.append(line + alt_text.t("doctor.old_path"))
        elif it.get("status") == "extra" and any(str(it.get("installed") or "").strip()[:300] == d for d in o.get("cron_dead") or []):
            dead.append(line)  # its program is not there: it cannot run, so it cannot run twice either
        elif it.get("status") == "extra":
            (later if it["plugin"] in pending else twice).append(line)
    fix_twice = alt_text.t("doctor.old_lines_fix", name=name)
    if not twice and dead:
        out.append(record("plugins.cron-twice", name, "warn", alt_text.t("doctor.old_lines_dead", lines=alt_text.t("text.clause_sep").join((dead + later)[:4])), fix_twice))
    elif twice or not later:
        say("plugins.cron-twice", alt_text.t("doctor.old_lines_twice", lines=alt_text.t("text.clause_sep").join(twice[:4])) if twice else "", fix_twice)
    else:  # C-16: nothing runs twice yet; it would once the new lines are written beside a line apply keeps
        out.append(record("plugins.cron-twice", name, "warn", alt_text.t("doctor.old_lines_later", lines=alt_text.t("text.clause_sep").join(later[:4])), fix_twice))
    gone_cron = sum(1 for it in gone_items if it.get("kind") != "hook")
    out.append(record("plugins.old-engine", name, "warn" if gone_old else "ok",
                      alt_text.t("doctor.gone_old", lines=alt_text.tn("doctor.gone_lines", int(gone_cron)), hooks=alt_text.tn("doctor.gone_hooks", int(len(gone_items) - gone_cron)), items=alt_text.t("text.clause_sep").join(gone_old)) if gone_old else "",
                      alt_text.t("doctor.gone_old_fix", name=name)))
    if "apply_report" in o:  # 3a.12, report only
        try:
            out.append(would_apply_record(name, o.get("apply_report"), o.get("now") or 0, m.get("always_on", True),
                                          m.get("_alone", False)))
            off = (o.get("apply_report") or {}).get("disabled") if isinstance(o.get("apply_report"), dict) else None
            if isinstance(off, list) and off and all(isinstance(x, str) for x in off):  # C-85 (b): said, not only in --json
                out.append(record("plugins.disabled", name, "ok", "", value=sorted(off)))
            blocked = (o.get("apply_report") or {}).get("blocked") if isinstance(o.get("apply_report"), dict) else None
            if isinstance(blocked, list) and not report_odd(o["apply_report"]):  # C-94: that machine's own engine said so
                for plugin_name, why in blocked:
                    out.append(record("plugins.blocked", name, "warn",
                                      alt_text.t("doctor.plugin_blocked", plugin=plugin_name, machine=name, why=why),
                                      alt_text.t("doctor.plugin_blocked_fix", machine=name, plugin=plugin_name, apply=apply_it),
                                      value=plugin_name))
        except Exception as e:  # one machine's report must never stop the checks of the others (#code-review 2026-10-09)
            out.append(record("plugins.would-apply", name, "warn", alt_text.t("doctor.report_unreadable", name=type(e).__name__, error=str(e)[:120]),
                              alt_text.t("doctor.report_unreadable_fix")))
    if "instance_held" in o:  # held until a fix is pushed (taken by the next round) or apply.py takes it
        ih = o["instance_held"] or {}
        since = int(((o.get("now") or 0) - (ih.get("since") or o.get("now") or 0)) // 60) if ih else 0
        say("core.instance-held", alt_text.tn("doctor.instance_upstream_blocked", ih.get("ahead", "?"), hash=str(ih.get("hash") or "?")[:12], why=str(ih.get("why", ""))[:160], for_mins=alt_text.tn("doctor.for_minutes", int(since))) if ih else "",
            alt_text.t("doctor.instance_upstream_blocked_fix", name=name))
    if "unchecked" in o:
        u = o["unchecked"]
        ok = (o.get("last_ok") or {}).get("update")
        if u and len(u) > 4 and u[4] is not None and ok is not None and ok > u[4]:
            u = None  # update.py worked since (its took-refused may not have been written: no record by then)
        say("core.took-unchecked", alt_text.t("doctor.unchecked_pulled", at=u[0], kind=u[1], said=u[3][:200]) if u else "",
            alt_text.t("doctor.unchecked_pulled_fix", name=name))
    for part, label in (("update", alt_text.t("doctor.label_engine_update")), ("sync", alt_text.t("doctor.label_sync_short"))):
        if "fallbacks" not in o:
            break
        # since then, a round that came to its end: for update.py any (a refusing round writes alive, not ok)
        fb, ok = o["fallbacks"].get(part), o.get("update_alive_at") if part == "update" else (o.get("last_ok") or {}).get(part)
        used = fb and (fb[4] is None or ok is None or fb[4] > ok)
        say("core.fallback-%s" % part, alt_text.t("doctor.fallback_used", label=label, at=fb[0], kind=fb[1], said=fb[3][:200]) if used else "",
            alt_text.t("doctor.fallback_used_fix", name=name, part=part))
    if o.get("alerts"):
        last = o["alerts"][-1]
        out.append(dict(record("core.alerts", name, "warn", alt_text.tn("doctor.alerts", len(o["alerts"]), at=last[0], kind=last[1], said=last[3][:160]),
                               alt_text.t("doctor.alerts_fix", name=name),
                               len(o["alerts"])), latest=str(last[0])))  # i18n 2b: the boards read when from here
    if "stray_bot" in o and not is_standby:  # (a standby keeps the token: lease_records says what of it)
        say("dcbot.stray-settings", alt_text.t("doctor.token_elsewhere", this_machine=o.get("this_machine"))
            if o["stray_bot"] else "", alt_text.t("doctor.token_elsewhere_fix"))
    for part, label in (("engine", alt_text.t("doctor.label_engine_sync")), ("instance", alt_text.t("doctor.label_instance_sync"))):
        if part in sy:
            err = (sy.get(part) or {}).get("error")
            say("sync.%s" % part, alt_text.t("doctor.label_failed", label=label, error=err[:150]) if err else "", sync_it)  # (no remote is
            # code 0 with a note, never an error: sync.run_repo appends a note only when update fails, since 2.2)
    ahead = (sy.get("engine") or {}).get("ahead")
    backs = (sy.get("engine") or {}).get("rollbacks")  # on releases (core.update not branch): the supervisor's, kept here
    backs = backs if type(backs) is int and 0 <= backs else 0
    unsure = (sy.get("engine") or {}).get("rollbacks_unsure")  # a rollback's subject, more than a rollback in it
    unsure = unsure if type(unsure) is int and 0 <= unsure else 0
    step_backs = (sy.get("engine") or {}).get("steps")  # C-44: step backs while packages install, any mode, never to push
    step_backs = step_backs if type(step_backs) is int and 0 <= step_backs else 0
    if type(ahead) is int and ahead > 0 and step_backs and step_backs + backs >= ahead:
        out.append(record("sync.engine-ahead", name, "warn", alt_text.tn("doctor.step_back", int(ahead)),
                          alt_text.t("doctor.step_back_fix", eng=eng, name=name), ahead))
    elif type(ahead) is int and ahead > 0 and backs >= ahead:  # C-07: what the rollback notice says, not "push it"
        out.append(record("sync.engine-ahead", name, "ok", "", "", alt_text.t("doctor.rollback_kept", ahead=int(ahead))))
    elif type(ahead) is int and ahead > 0 and (backs or unsure or step_backs):  # rollbacks among them: never "push it" as it is
        out.append(record("sync.engine-ahead", name, "warn", alt_text.tn("doctor.engine_ahead", int(ahead)),
                          alt_text.t("doctor.engine_ahead_look", name=name, eng=eng)
                          + (alt_text.tn("doctor.engine_ahead_backs", int(backs)) if backs else "")
                          + (alt_text.tn("doctor.engine_ahead_steps", int(step_backs)) if step_backs else "")
                          + (alt_text.tn("doctor.engine_ahead_unsure", int(unsure)) if unsure else "")
                          + alt_text.t("doctor.engine_ahead_push", eng=eng),
                          ahead))
    elif type(ahead) is int and ahead > 0:  # C-31: the sync never pushes the engine; shown, not a problem (an int only:
        # 1e300 or NaN from a hand-edited file are numbers to JSON)
        out.append(record("sync.engine-ahead", name, "warn", alt_text.tn("doctor.engine_ahead", int(ahead)),
                          alt_text.t("doctor.engine_ahead_fix", name=name, eng=eng), ahead))
    for part in ("engine", "instance"):
        for line in (sy.get(part) or {}).get("rescued") or []:
            say("sync.rescued", alt_text.t("doctor.saved_edits", line=line[:80], part=part),
                alt_text.t("doctor.saved_edits_fix", name=name, folder=alt_text.t("doctor.folder_engine") if part == "engine" else alt_text.t("doctor.folder_instance")))
    twice = sorted(set(links.get("twice") or []) | set(o.get("kept_twice") or []))
    urgent = [t for t in twice if t.startswith("skills/council/data/")]  # council never reads the extra copy
    others = [t for t in twice if t not in urgent]
    merge = alt_text.t("doctor.machine_copy_fix")
    if o.get("instance") or twice:
        say("instance.council-copies", alt_text.t("doctor.council_copies", files=alt_text.t("text.items_sep").join(urgent[:5])) if urgent else "", merge)
        say("instance.kept-twice", alt_text.t("doctor.move_copies", files=alt_text.t("text.items_sep").join(others[:5])) if others else "", merge)
    if sy:
        say("sync.links", alt_text.t("doctor.links_error", error=links["error"][:150]) if links.get("error") else "", sync_it)
        say("sync.config", alt_text.t("doctor.sync_config_unreadable", error=sy["config_error"][:150]) if sy.get("config_error") else "",
            alt_text.t("doctor.config_unreadable_fix", name=name))
    for key, label in (("tmp_inodes", alt_text.t("doctor.tmp_inodes")), ("tmp_space", alt_text.t("doctor.tmp_space"))):
        if key in o:
            say("core.%s" % key.replace("_", "-"), alt_text.t("doctor.tmp_full", label=label, pct=int(o[key]))
                if (o[key] or 0) >= 80 else "", alt_text.t("doctor.tmp_full_fix", name=name), o[key])
    if "entry_links" in o:  # C-17 S4: the command every instruction uses
        el = o["entry_links"]
        said_ = {"missing": alt_text.t("doctor.link_missing"), "file": alt_text.t("doctor.link_file"), "broken": alt_text.t("doctor.link_broken"), "old-name": alt_text.t("doctor.link_old_name"),
                 "elsewhere": alt_text.t("doctor.link_elsewhere"), "other": alt_text.t("doctor.link_other")}
        a_ = el.get("altention", "ok")
        bad = ["~/.local/bin/altention %s" % said_[a_]] if a_ in said_ else []
        if el.get("alt") in ("broken", "old-name", "elsewhere"):
            bad.append("~/.local/bin/alt %s" % said_[el["alt"]])
        status_ = "fail" if a_ in ("missing", "broken", "elsewhere") else ("warn" if bad else "ok")
        out.append(record("core.entry", name, status_, alt_text.t("text.clause_sep").join(bad) if bad else "",
                          alt_text.t("doctor.link_fix", name=name)))
    if o.get("instance") and sy:  # as instance.memory-link: the first sync makes these links
        for path_name, state in (o.get("engine_paths") or {}).items():  # git no longer has it (after 2.3b) and no link stands there
            say("instance.engine-link.%s" % path_name.replace("/", "-"), alt_text.t("doctor.engine_link", eng=eng, path_name=path_name, state=alt_text.t("doctor.is_plain_folder") if state == "folder" else alt_text.t("doctor.not_there")) if state in ("folder", "missing") else "",
                (alt_text.t("doctor.engine_link_folder_fix", eng=eng, path_name=path_name, instance=o["instance"], sync_it=sync_it)
                 if state == "folder" else alt_text.t("doctor.engine_link_fix", sync_it=sync_it))
                + alt_text.t("doctor.engine_link_still", path_name=path_name), state)
    say("dcbot.events-bad", alt_text.tn("doctor.events_bad", int(o["events_bad"]))
        if o.get("events_bad") else "", alt_text.t("doctor.events_bad_fix", name=name))
    if "routes_without_pid" in o:  # shown, not told: such a pane still reports; nothing is failing
        _old = o.get("routes_without_pid") or []
        out.append(record("dcbot.routes-without-pid", name, "warn" if _old else "ok",
                          alt_text.tn("doctor.routes_old", len(_old), channels=alt_text.t("text.items_sep").join(_old[:5])) if _old else "",
                          alt_text.t("doctor.routes_old_fix", name=name) if _old else ""))
    if isinstance(o.get("panes_gone"), dict):  # shown, not told (C-201 6.1): nothing removes them, nothing is failing
        _r = [c for c in (o["panes_gone"].get("routes") or []) if isinstance(c, str)]
        _c = [c for c in (o["panes_gone"].get("channels") or []) if isinstance(c, str)]
        out.append(record("dcbot.panes-gone", name, "warn" if (_r or _c) else "ok",
                          alt_text.t("doctor.panes_gone", items=alt_text.t("text.clause_sep").join(
                              ([(alt_text.t("doctor.routes_named", n=len(_r), channels=alt_text.t("text.items_sep").join(_r[:5])))] if _r else []) +
                              ([(alt_text.t("doctor.records_named", n=len(_c), channels=alt_text.t("text.items_sep").join(_c[:5])))] if _c else [])))
                          if (_r or _c) else "",
                          alt_text.t("doctor.panes_gone_fix") if (_r or _c) else "",
                          {"routes": len(_r), "channels": len(_c)}))
    if isinstance(o.get("where_seen"), dict) and "dcbot" in roles:  # shown, not told (C-201): the look's last findings
        _ws = o["where_seen"]
        _g, _t = [c for c in _ws.get("gone") or [] if isinstance(c, str)], [c for c in _ws.get("unsure") or [] if isinstance(c, str)]
        _at = _time(_ws.get("at"))
        _late = _at is not None and o.get("now") and o["now"] - _at > WHERE_LATE
        out.append(record("dcbot.where", name, "warn" if (_g or _t or _late) else "ok",
                          alt_text.t("text.clause_sep").join(([(alt_text.tn("doctor.panes_lost", len(_g), channels=alt_text.t("text.items_sep").join(_g[:5])))] if _g else []) +
                                   ([(alt_text.tn("doctor.panes_untold", len(_t), channels=alt_text.t("text.items_sep").join(_t[:5])))] if _t else []) +
                                   ([(alt_text.t("doctor.look_stopped", at=stamp(_at)))] if _late else []))
                          if (_g or _t or _late) else "",
                          alt_text.t("doctor.look_fix", name=name)
                          if (_g or _t or _late) else "", {"gone": len(_g), "unsure": len(_t)}))
    if "ownerless" in o and "dcbot" in roles:  # shown, not told: for the owner to decide, nothing is failing
        kept = (o.get("ownerless") or {}).get("kept")
        kept = [k for k in kept if isinstance(k, dict) and isinstance(k.get("name"), str)] if isinstance(kept, list) else []
        seen = _time((o.get("ownerless") or {}).get("at"))
        old = alt_text.t("doctor.list_old", at=stamp(seen)) \
            if seen is not None and o.get("now") and o["now"] - seen > 3600 else ""
        out.append(record("dcbot.ownerless-sessions", name, "warn" if kept else "ok",
                          alt_text.tn("doctor.ownerless", len(kept), items=alt_text.t("text.clause_sep").join(
                              alt_text.tn("doctor.ownerless_row", k.get("idle_hours", "?"), name=k["name"], channel=k.get("channel", "?"), why=k.get("why", "?"))
                              for k in kept[:5]), old=old) if kept else "",
                          alt_text.t("doctor.ownerless_fix", name=name), len(kept)))
    if "posts_failed" in o and "dcbot" in roles:  # shown, not told: the notification path is what is down
        n = o.get("posts_failed") or 0
        out.append(record("dcbot.posts-failed", name, "warn" if n else "ok",
                          alt_text.tn("doctor.posts_failed", int(n)) if n else "",
                          alt_text.t("doctor.posts_failed_fix", name=name), n))
    if "posts_bad" in o and "dcbot" in roles:  # shown, not told: the sender's channel was told at the time (C-75)
        n = o.get("posts_bad") or 0
        out.append(record("dcbot.posts-bad", name, "warn" if n else "ok",
                          alt_text.tn("doctor.posts_bad", int(n)) if n else "",
                          alt_text.t("doctor.posts_bad_fix", name=name), n))
    if o.get("cards_failed") and "dcbot" in roles:  # update cards: said once the bot's retries kept failing 15 minutes
        n = o["cards_failed"]  # (a card stuck at ⏳ for hours looks like an update still running; #bot-dev 2026-10-19)
        out.append(record("dcbot.cards-failed", name, "warn",
                          alt_text.tn("doctor.update_cards_failed", int(n)),
                          alt_text.t("doctor.update_cards_failed_fix", name=name), n))
    tp = o.get("typed_as_paste") or {}
    if "typed_as_paste" in o and "dcbot" in roles:  # shown for a week after the last time; a warning, not told
        at, days = _time(tp.get("at")), None
        if at is not None and o.get("now"):
            days = (o["now"] - at) / 86400.0
        recent = days is not None and -REPORT_AHEAD / 1440.0 <= days < 7  # dated ahead: not believed, as every mark
        odd = bool(tp) and (at is None or (days is not None and days < -REPORT_AHEAD / 1440.0))
        out.append(record("dcbot.typed-as-paste", name, "warn" if recent or odd else "ok",
                          (alt_text.tn("doctor.typed_as_paste", tp.get("count", "?"), at=stamp(at)) if recent else
                           alt_text.t("doctor.typed_as_paste_odd")) if recent or odd else "",
                          alt_text.t("doctor.typed_as_paste_fix", name=name) if recent else
                          alt_text.t("doctor.typed_as_paste_odd_fix", name=name)))
    if "enter_differs" in o and "dcbot" in roles:  # shown, never told (manager 2026-10-09)
        times = (o.get("enter_differs") or {}).get("times")
        week = [t for t in times if _time(t) is not None and 0 <= (o.get("now") or 0) - t < 7 * 86400] if isinstance(times, list) else []
        out.append(record("dcbot.enter-differs", name, "warn" if len(week) >= ENTER_DIFFERS else "ok",
                          alt_text.tn("doctor.enter_mismatch", len(week), at=stamp(max(week))) if len(week) >= ENTER_DIFFERS else "",
                          alt_text.t("doctor.enter_mismatch_fix", name=name),
                          len(week)))
    if "dcbot" in roles:
        out.extend(bot_notes(name, o))
        sec = o.get("planner_secretary") if isinstance(o.get("planner_secretary"), dict) else None
        if sec and sec.get("folder") and sec.get("cwd") != sec.get("folder"):  # never changed for them: said
            out.append(record("planner.secretary", name, "warn",
                              alt_text.t("doctor.secretary_elsewhere", where=alt_text.t("doctor.where_cwd", cwd=sec["cwd"]) if sec.get("cwd") else alt_text.t("doctor.where_not_bot"), folder=sec["folder"]),
                              alt_text.t("doctor.secretary_fix", setting=SECRETARY_SETTING) + alt_text.t("doctor.secretary_keep")))
    shut = [d for d in o.get("open_dirs") or [] if d != "~/.cache"]
    say("core.private-dirs", alt_text.t("doctor.private_loose", folders=alt_text.t("text.items_sep").join(shut)) if shut else "",
        alt_text.t("doctor.private_loose_fix", name=name, folders=" ".join(shut)))
    if "~/.cache" in (o.get("open_dirs") or []):  # Claude Code's own installer makes it 755: a reminder, not a problem
        out.append(record("core.cache-open", name, "warn", alt_text.t("doctor.cache_loose"), alt_text.t("doctor.cache_loose_fix", name=name)))
    guide = ""
    if not o.get("global_md"):
        guide = alt_text.t("doctor.global_own") \
            if o.get("global_md_state") == "own" else alt_text.t("doctor.global_not_linked", state=o.get("global_md_state", "?"))
    say("core.global-guide", guide, (alt_text.t("doctor.global_fix", name=name, sync_it=sync_it))
        if o.get("instance") else (alt_text.t("doctor.global_fix_no_instance", name=name, apply_it=apply_it)), o.get("global_md_state"))
    edited = o.get("global_edited") or []
    say("core.global-guide-edited", alt_text.t("doctor.global_edited", files=alt_text.t("text.items_sep").join(edited[:3])) if edited else "",
        alt_text.t("doctor.global_edited_short"))
    if "dcbot" in roles:  # each step only means something once the one before it holds
        beat = o["bot_heartbeat_age"]
        steps = (("dcbot.settings", o["bot_env"], alt_text.t("doctor.bot_no_token"),
                  alt_text.t("doctor.bot_no_token_fix", name=name, eng=eng)),
                 ("dcbot.cron", o["bot_cron"], alt_text.t("doctor.bot_no_schedule"), apply_it),
                 ("dcbot.supervisor", o["bot_supervisor"], alt_text.t("doctor.bot_no_supervisor"),
                  alt_text.t("doctor.bot_no_supervisor_fix", name=name)),
                 ("dcbot.heartbeat", beat is not None and beat <= 120, alt_text.t("doctor.bot_no_beat", why=alt_text.t("doctor.never_started") if beat is None else alt_text.tn("doctor.secs_ago", int(beat))), alt_text.t("doctor.bot_no_beat_fix", name=name)))
        for check_id, holds, problem, fix in steps:
            said, how = problem, fix
            if check_id == "dcbot.heartbeat" and not holds:  # why it has none, when the supervisor's lines say it plainly
                started, ended = o.get("bot_started_age"), o.get("bot_last_exit")
                if started is not None and 0 <= started < BOT_CONNECTING:  # a run going, just begun: not yet a problem
                    out.append(record(check_id, name, "warn", alt_text.tn("doctor.bot_starting", int(started)),
                                      alt_text.t("doctor.again_minutes"), ""))
                    break
                if ended in WRONG_LOGIN and started is None:  # a run going past that has its own story: not the last one's
                    said, how = alt_text.t("doctor.wrong_%s" % ended), alt_text.t("doctor.wrong_%s_fix" % ended, machine=name, engine=eng)
            say(check_id, "" if holds else said, how)
            if not holds:
                break
    elif o.get("bot_cron") and not single and not is_standby:  # (a standby's supervisor: core's on [bot, standby])
        say("dcbot.not-listed", alt_text.t("doctor.bot_not_here"), alt_text.t("doctor.bot_not_here_fix", apply_it=apply_it))
    out.extend(token_records(name, eng, is_bot, o, standby="dcbot-standby" in (m.get("roles") or [])))
    out.extend(lease_records(name, eng, m, o, is_bot))
    out.extend(channel_backup_records(name, o, is_bot))
    if "progress" in roles and "progress" not in sched_off:
        problem = ""
        if o["cron_progress_paused"] and not o["cron_progress"]:
            problem = alt_text.t("doctor.progress_paused", running=alt_text.t("doctor.running_paren") if o["progress_running"] else "")
        elif not o["cron_progress"]:
            problem = alt_text.t("doctor.progress_no_schedule")
        say("progress.cron", problem, alt_text.t("doctor.progress_no_schedule_fix", apply_it=apply_it, name=name))
        a = age(o["progress_last_run"])
        sched = schedule_of("progress", "run", name)
        stale = not o["progress_running"] and turn_late(sched, o["progress_last_run"], timedelta(minutes=30)) and o["cron_progress"]
        turn = first_turn("progress", 15, sched) if stale and not o["progress_last_run"] else None  # 15: every 10 minutes
        failed = o.get("progress_failed") or {}
        f_at, f_why = failed.get("at"), failed.get("why")
        if f_at and (not o["progress_last_run"] or (age(f_at) is not None and age(o["progress_last_run"]) is not None
                                                     and age(f_at) < age(o["progress_last_run"]))):
            say("progress.last-run", alt_text.t("doctor.progress_failed", age=fmt_age(age(f_at)), why=f_why or alt_text.t("doctor.no_why_said")),
                alt_text.t("doctor.progress_output_fix", name=name), f_at)
        elif not o["progress_last_run"] and not o["progress_running"] and log_tail("progress"):
            # never finished a round (or stopped before it could note why), and its output says something
            say("progress.last-run", alt_text.t("doctor.progress_never", tail=log_tail("progress")),
                alt_text.t("doctor.progress_output_fix", name=name), "")
        elif turn and turn[1]:  # never yet, the line added a moment ago: a note, not a problem
            out.append(record("progress.last-run", name, "warn", alt_text.tn("doctor.progress_first", int(turn[1]), when=just(turn[0])),
                              alt_text.t("doctor.progress_logs_fix", name=name), ""))
        elif turn:
            never_ran("progress.last-run", alt_text.tn("doctor.progress_none_yet", int(turn[0])),
                      alt_text.t("doctor.progress_logs_fix", name=name), turn[0])
        else:
            say("progress.last-run", alt_text.t("doctor.progress_last", age=fmt_age(a)) if stale else "",
                alt_text.t("doctor.progress_logs_fix", name=name),
                "running" if o["progress_running"] else (o["progress_last_run"] or ""))
        say("progress.errors", alt_text.tn("doctor.progress_errors", o["progress_errors"]) if o["progress_errors"] else "", alt_text.t("doctor.progress_log_fix", name=name))
    elif o["cron_progress"] and not single and "progress" not in unplaced and "progress" not in roles:
        say("progress.not-listed", alt_text.t("doctor.progress_elsewhere"), alt_text.t("doctor.apply_removes", apply_it=apply_it))
    if "usage" in roles and "usage" not in sched_off and not any(p == "usage" for p, _k, _w in unset_channels(name)):  # no channel: said above
        look = alt_text.t("doctor.usage_output", name=name)
        a = age(o.get("usage_last_run"))
        failed = o.get("usage_failed") or {}
        f_at, f_why = (v if isinstance(v, str) else None for v in (failed.get("at"), failed.get("why")))
        # every hour, 7 minutes past: counted from the line added or the code changed, whichever is later (an update
        # long after the install starts the wait again: owner's update 2026-10-15)
        changed, now, turn = since_change("usage"), _num(o.get("now")), None
        sched = schedule_of("usage", "collect", name)
        if not o.get("usage_last_run") and changed is not None and now is not None and now >= changed:
            wait = (first_wait(sched, changed) if sched and not sched.get("off") else None) or 70  # 70: hourly at :07
            turn = (int((now - changed) // 60), max(0, wait - int((now - changed) // 60)))
        if f_at and (not o.get("usage_last_run") or (age(f_at) is not None and a is not None and age(f_at) < a)):
            say("usage.last-run", alt_text.t("doctor.usage_failed", age=fmt_age(age(f_at)), why=f_why or alt_text.t("doctor.no_why_said")),
                alt_text.t("doctor.fix_as_above") + look, o.get("usage_last_run") or "")
        elif not o.get("usage_last_run") and log_tail("usage"):
            say("usage.last-run", alt_text.t("doctor.usage_never", tail=log_tail("usage")), alt_text.t("doctor.fix_as_above") + look, "")
        elif not o.get("usage_last_run") and turn and turn[1]:
            out.append(record("usage.last-run", name, "warn", alt_text.tn("doctor.usage_first", int(turn[1]), when=just(turn[0])), look, ""))
        elif not o.get("usage_last_run") and turn:
            never_ran("usage.last-run", alt_text.tn("doctor.usage_none_yet", int(turn[0])), look, turn[0])
        elif not o.get("usage_last_run"):
            out.append(record("usage.last-run", name, "warn", alt_text.t("doctor.usage_never_hourly"), look, ""))
        else:
            say("usage.last-run", alt_text.t("doctor.usage_last", age=fmt_age(a)) if a is not None and turn_late(sched, o["usage_last_run"], timedelta(hours=3)) else "",
                look, o["usage_last_run"])
        if o.get("usage_errors"):
            out.append(record("usage.errors", name, "warn", alt_text.tn("doctor.usage_errors", len(o["usage_errors"]), errors=alt_text.t("text.clause_sep").join(o["usage_errors"][:3])),
                              alt_text.t("doctor.usage_errors_fix"), ""))
        if o.get("usage_names"):
            out.append(record("usage.project-names", name, "warn", o["usage_names"][:300],
                              alt_text.t("doctor.project_names_fix"), ""))
    if o.get("crontab_missing"):  # a whole fix of its own, never apply.py's command put inside another sentence
        for rec in out:
            if rec["id"] != "core.crontab" and rec["status"] == "fail" and apply_it in (rec.get("fix") or ""):
                rec["fix"] = alt_text.t("doctor.cron_first", cron_first=cron_first)
    return out


def privacy_record():
    """Personal information in the engine's committed tree (DESIGN.md 4.4): shown, never a problem. None when clean,
    when the scan cannot run, or when the instance has no privacy.json: only someone who publishes the engine keeps
    one, and without it the scan takes common words (a GitHub owner, an author's name) for personal ones."""
    try:
        from altention import config as altconfig
        if not os.path.isfile(os.path.join(altconfig.instance_dir() or "", "privacy.json")):
            return None
    except Exception:
        return None
    try:
        r = subprocess.run([os.path.join(ENGINE_DIR, "tools", "privacy-scan"), "HEAD", "--json"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, universal_newlines=True, timeout=120)
        found = ((json.loads(r.stdout).get("summary") or {}).get("personal") or {}) if r.stdout.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not found.get("total"):
        return None
    return record("core.privacy-scan", None, "warn", alt_text.tn("doctor.privacy", int(found["total"]), files=alt_text.tn("doctor.n_files", int(found.get("files", 0)))), alt_text.t("doctor.privacy_fix"), found["total"])


def collect(names, watch=False):
    """Every record: about the list, one machine after another, then about all of them together. watch (--watch's
    rounds): the external plugins' needs checks are not run (manager 2026-10-20: only a whole doctor and install)."""
    out = []
    try:
        inv = inventory()
        out.append(record("core.machine-list", None, "ok", "", value="single" if inv.get("single") else "list"))
    except Exception as e:  # a broken list: say so, and still look at this machine
        inv = {"machines": {"local": {"ssh": ["local"], "roles": []}}, "single": True}
        out.append(record("core.machine-list", None, "warn", alt_text.t("doctor.list_unreadable", e=e),
                          alt_text.t("doctor.list_unreadable_fix"), "single"))
    machines = inv["machines"]
    if inv.get("single"):
        for m in machines.values():
            m["_single"] = True
    for m in machines.values():  # no list, or a list of one: nothing to place elsewhere
        m["_alone"] = len(machines) == 1
    nobody = not any("dcbot" in (m.get("roles") or []) for m in machines.values())
    lease_on = any("dcbot-standby" in (m.get("roles") or []) for m in machines.values())
    for m in machines.values():  # C-163: whether the list has a standby, and the list (lease_records)
        m["_lease_on"], m["_all"] = lease_on, machines
    for m in machines.values():  # no machine given the bot: it runs where its settings are (config.bot_machine)
        m["_bot_unlisted"] = nobody and "local" in (m.get("ssh") or [])
        m["_bot_nowhere"] = nobody
    unknown = [n for n in names if n not in machines]
    if unknown:
        sys.exit(alt_text.t("doctor.not_in_list", names=", ".join(unknown)))
    names = names or list(machines)
    (head, head_why), repo = local_head_status(), (inv.get("instance") or {}).get("repo")
    if head_why:  # a .git git cannot read: the versions are not compared (an archive has none, and that is no fault)
        out.append(record("core.local-engine", None, "warn", alt_text.t("doctor.head_unknown", head_why=head_why),
                          alt_text.t("doctor.head_unknown_fix", engine_dir=ENGINE_DIR)))
    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        for records in ex.map(lambda n: check_safely(n, machines[n], head, repo), names):
            out += records
    if not inv.get("single"):
        running = [n for n in names if any(r["machine"] == n and (r["id"] == "progress.not-listed" or (r["id"] == "progress.cron" and r["status"] == "ok"))
                                           for r in out)]
        out.append(record("progress.single", None, "fail" if len(running) > 1 else "ok",
                          alt_text.t("doctor.progress_twice", machines=", ".join(running)) if len(running) > 1 else "",
                          alt_text.t("doctor.progress_twice_fix")))
    scan = privacy_record()
    setup = setup_record()
    asks = asks_record()
    return [r for r in (setup, asks) if r] + external_records(needs=not watch) + joined_records() + out + ([scan] if scan else [])


def draft_leftovers(name, folder, d):
    """What a draft plugin (C-61 E1) still has on this machine: its marked cron lines, hooks naming its folder, and
    its data folders that are there, in words; [] when none (or they cannot be read: then nothing is claimed)."""
    import plancore
    left = []
    try:
        lines = plancore.read_crontab()
        n = len([l for l in lines if plancore.marked(l) == name])
        if n:
            left.append(alt_text.tn("doctor.n_schedule_lines", int(n)))
    except Exception:
        pass
    try:  # only hooks exactly as it declares them (C-61 E5): a person's own pointing into its folder is not its
        _raw, cc = plancore.read_settings_raw()
        theirs = plancore.external_hooks([(name, folder, d, "draft", "")], {})
        n = len(plancore.installed_hooks(cc, "\0no engine\0", theirs)) if theirs else 0
        if n:
            left.append(alt_text.tn("doctor.n_hooks", int(n)))
    except Exception:
        pass
    for item in (d or {}).get("data") or []:
        try:
            path = altplugin.expand(item["path"], folder)
        except Exception:
            continue
        if os.path.isdir(path):
            left.append(alt_text.t("doctor.folder", path=path))
    return left


def _inside(path, top):
    return path == top or path.startswith(top + os.sep)


def external_records(needs=True):
    """C-61 E1, this machine's external plugins: the drafts (said, not a problem: one being written stays a draft
    until the instance declares it), a declared one whose source is unusable, and the notes of
    altplugin.external_notes (no folder here, a folder not named as the plugin). [] when it cannot be told."""
    try:
        from altention import config as altconfig, plugin_update
        rows, _ = altplugin.on_this_machine()
        settings = altconfig.settings()
    except Exception:
        return []
    me = altplugin.this_machine([])
    out = []
    drafts = [n for n, _f, _d, where, _ in rows if where == "draft"]
    if drafts:
        out.append(record("plugins.drafts", me, "ok", alt_text.t("doctor.drafts", names=alt_text.t("text.items_sep").join(drafts)), value=drafts))
    for n, f, d, where, _ in rows:  # a draft that ran here before (its lines, hooks or data still here): it stopped
        if where != "draft":
            continue
        left = draft_leftovers(n, f, d)
        if left:
            out.append(record("plugin.%s.draft" % n, me, "warn", alt_text.t("doctor.draft_leftovers", n=n, left=alt_text.t("text.items_sep").join(left)), alt_text.t("doctor.draft_leftovers_fix", n=n), left))
        elif os.path.isfile(plugin_update.state_path(n)):  # installed here before: said as 刻意停用 is (L3 off/on run)
            out.append(record("plugins.draft-left", me, "ok", alt_text.t(
                "doctor.draft_left", plugin=n, folder=f, state=plugin_update.state_path(n)), value=n))
    for n, f, _d, where, why in rows:
        if where == "unknown" and getattr(why, "code", None) == "source-unusable":  # (plugin.on_this_machine)
            out.append(record("plugin.%s.source" % n, me, "fail", why, alt_text.t("doctor.source_fix", n=n)))
    for n, words in altplugin.external_notes(rows, settings):
        out.append(record("plugin.%s.external" % n, me, "warn", words))
    engine_skills = os.path.join(altplugin.ENGINE, "skills")
    for n, f, d, where, _ in rows:  # C-61 E2: a skill named as one of the engine's, or out of its folder: not linked
        if where not in ("on", "off") or d is None or not altplugin.external(f):
            continue
        for sk in d.get("skills", []):
            name = sk.get("name") if isinstance(sk, dict) else None
            if isinstance(name, str) and os.path.isdir(os.path.join(engine_skills, name)):
                out.append(record("core.skills-clash", me, "warn", alt_text.t("doctor.skill_shadowed", n=n, name=name),
                                  alt_text.t("doctor.skill_shadowed_fix")))
            elif isinstance(name, str) and not _inside(os.path.realpath(os.path.join(f, sk.get("path", ""))), os.path.realpath(f)):
                out.append(record("core.skills-outside", me, "warn", alt_text.t("doctor.skill_outside", n=n, name=name),
                                  alt_text.t("doctor.skill_outside_fix")))
    try:  # C-61 E5: the external plugins' hooks the last apply here took out (a twin, or its plugin not in use)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import applycore
        with open(os.path.join(applycore.state_root(me), applycore.HOOKS_REMOVED), encoding="utf-8") as f:
            gone = json.load(f)
        place = {n: where for n, _f, _d, where, _ in rows}
        # a plugin on here again got its hook back: what was taken out for it is no longer news (manager 2026-10-24)
        hooks = [h for h in (gone.get("hooks") or []) if isinstance(h, list) and len(h) == 3 and
                 (h[2] == "twin" or place.get(h[0]) != "on")] if isinstance(gone, dict) else []
        if hooks and time.time() - float(gone.get("at") or 0) < 7 * 86400:
            out.append(record("plugins.hooks-removed", me, "warn", alt_text.t("doctor.hooks_removed", at=time.strftime("%m-%d %H:%M", time.localtime(gone["at"])), hooks=alt_text.t("text.items_sep").join(alt_text.t("doctor.hook_row", p=p, n=n, why=alt_text.t("doctor.hook_twin") if why == "twin" else alt_text.t("doctor.hook_plugin_off")) for p, n, why in hooks))))
    except (OSError, ValueError, TypeError, ImportError):
        pass
    for n, since, fails, nxt in plugin_update.unreachable_now():  # C-61 E3: a source that did not answer
        out.append(record("plugin.%s.source-unreachable" % n, me, "warn",
                          alt_text.tn("doctor.source_unreachable", fails, plugin=n, since=plugin_update._hm(since or 0)),
                          alt_text.t("doctor.source_unreachable_fix", n=n, next=plugin_update._hm(nxt or 0))))
    for n, f, d, where, _ in rows:  # C-61 E2: setup items given up on (failed twice in a row)
        if where != "on" or d is None or not altplugin.external(f):
            continue
        for item, words in plugin_update.stuck(n, f, d, plugin_update.head(f) if os.path.isdir(os.path.join(f, ".git")) else "", settings):
            out.append(record("plugin.%s.setup" % n, me, "warn", words, alt_text.t("doctor.run_by_hand_fix")))
    out += catalog_records(me, settings)
    said = {}
    for n, words in altplugin.optional_lines(rows):  # plugin.format 2: an optional use that cannot be used is no fault
        said.setdefault(n, []).append(words)
    for n, words in sorted(said.items()):
        out.append(record("plugin.%s.optional" % n, me, "ok", alt_text.t("doctor.named_n", n=n, words=alt_text.t("text.clause_sep").join(words)), ""))
    from altention import plugin_steps, text
    for n, f, d, where, _ in rows:  # C-61 E2, C-77: the system tools it looks for and its guide steps, on this machine only
        if not needs or where != "on" or d is None or not (d.get("needs") or d.get("guide")) or not altplugin.external(f):
            continue
        p = plugin_steps.plan(n, f, d, settings, time.time() + plugin_steps.DOCTOR_LIMIT)
        missing = [(x["name"], plugin_steps.how_short(x)) for x in p["needs"] if x["state"] == "todo" and not x["optional"]]
        extras = [x for x in p["needs"] if x["state"] == "todo" and x["optional"]]  # said as install says them: no warn
        if d.get("needs"):
            out.append(record("plugin.%s.needs" % n, me, "warn" if missing else "ok",
                              alt_text.t("doctor.tools_missing", n=n, tools=alt_text.t("text.items_sep").join(m for m, _ in missing)) if missing else
                              text.t("install.optional_tools", plugin=n, names=alt_text.t("text.items_sep").join(x["name"] for x in extras),
                                     what=alt_text.t("text.items_sep").join(f for x in extras for f in x["for"]) or alt_text.t("text.items_sep").join(x["name"] for x in extras))
                              if extras else "",
                              alt_text.t("text.clause_sep").join(alt_text.t("doctor.tool_how", m=m, h=h) for m, h in missing if h) or alt_text.t("doctor.tools_readme")))
        todo = [s for s in p["guide"] if s["id"] in p["failing"]]
        if todo:  # only what a check said; steps asked about are #setup's (plugin-steps), never a warning here
            out.append(record("plugin.%s.guide" % n, me, "warn", text.tn("doctor.steps_left", len(todo), plugin=n, title=todo[0]["title"]), text.t("doctor.steps_fix", plugin=n), value=todo[0]["id"]))
        elif p["guide"] and not p["left"]:
            out.append(record("plugin.%s.guide" % n, me, "ok", text.t("doctor.steps_done", plugin=n)))
        waiting = plugin_steps.gated(n, d)  # C-77 G5: the plan just written; what still waits for a step
        if waiting:
            out.append(record("plugin.%s.gated" % n, me, "warn", text.t("install.steps_gated", plugin=n,
                              items=alt_text.t("text.items_sep").join(sorted(waiting)), steps=alt_text.t("doctor.steps_sep").join(sorted(set(waiting.values())))),
                              text.t("doctor.steps_fix", plugin=n), value=sorted(waiting)))
    return out


CATALOG_STALE = 7 * 86400  # the official list not fetched for this long: said (it is a convenience, not a fault)


def catalog_records(me, settings):
    """C-81 K4: the official plugin list here: fetched lately (else warn after CATALOG_STALE), what it left out (ok,
    in the value), and a plugin the instance takes from the organisation's public repository that the list (fetched
    within a day) no longer has (renamed or gone)."""
    import re
    from altention import catalog
    d = catalog.load()
    if d is None:
        return []
    out = []
    at = float(d.get("at") or 0)
    if time.time() - at > CATALOG_STALE:
        out.append(record("plugins.catalog", me, "warn", alt_text.t("doctor.catalog_stale", since=alt_text.t("doctor.since_day", day=time.strftime("%m-%d", time.localtime(at))) if at else alt_text.t("doctor.ever"), tried=alt_text.t("doctor.last_tried", at=time.strftime("%m-%d %H:%M", time.localtime(float(d["tried"])))) if d.get("tried") else ""),
            alt_text.t("doctor.catalog_stale_fix")))
    else:
        out.append(record("plugins.catalog", me, "ok", alt_text.t("doctor.catalog", n=len(d["plugins"]), n2=len(d.get("left_out") or [])), value=[x.get("repo") for x in d.get("left_out") or []]))
    if time.time() - at > 86400:
        return out
    gone = set(r.get("repo", "")[len("plugin-"):] for r in d.get("left_out") or [])
    for n, entry in sorted(((settings or {}).get("plugins") or {}).items()):
        src = entry.get("source") if isinstance(entry, dict) else None
        m = re.search(r"github\.com[:/]%s/plugin-([a-z0-9-]+?)(?:\.git)?/?$" % re.escape(catalog.ORG), src or "")
        if m and m.group(1) == n and n not in d["plugins"] and n not in gone:
            out.append(record("plugin.%s.catalog" % n, me, "warn", alt_text.t("doctor.catalog_gone", n=n),
                              alt_text.t("doctor.catalog_gone_fix", n=n)))
    return out


def joined_records(now=None):
    """C-84: the machines apply joined to the instance by itself in the last 7 days (from this instance's origin when
    the list names no instance.repo), each said once a run (warn: a line people read; nothing to fix)."""
    path = os.path.join(os.path.expanduser("~/.local/state/altention"), "apply", "joined.json")
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    now = time.time() if now is None else now
    out = []
    for m, j in sorted(d.items() if isinstance(d, dict) else []):
        if isinstance(j, dict) and isinstance(j.get("at"), (int, float)) and now - j["at"] < 7 * 86400:
            out.append(record("instance.joined-by-apply", m, "warn", alt_text.t("doctor.attached_instance", at=time.strftime("%m-%d %H:%M", time.localtime(j["at"])), m=m, url=j.get("url"))))
    return out


def asks_record():
    """C-57 S3: settings this version declares (plugin.json "asks") that the instance has not got, for the plugins
    in use; the reconcile asks them in #setup. None when there is none, or it cannot be told."""
    try:
        from altention import config as altconfig
        rows, _ = altplugin.on_this_machine()
        left = []
        for n, _f, d, where, _why in rows:
            if n != "core" and where not in ("on", "off"):
                continue
            for a in (d or {}).get("asks", []):
                if not isinstance(a, dict) or altconfig.setting(a.get("key", "")) is not None:
                    continue
                if any(altconfig.setting(k) == v for k, v in (a.get("unless") or {}).items()):
                    continue
                left.append(a["key"])
    except Exception:
        return None
    if not left:
        return None
    return record("core.asks", None, "warn", alt_text.t("doctor.settings_left", left=alt_text.t("text.items_sep").join(left)),
                  alt_text.t("doctor.settings_left_fix"), len(left))


def setup_record():
    """C-48: a new installation whose settings #setup has not finished (setup.done false), or None. Nothing that
    spends the subscription runs until then (install.py holds it), so it is said until it is done."""
    try:
        from altention import config as altconfig
        left = altconfig.setting("setup.done", True) is False
    except Exception:
        left = False
    if not left:
        return None
    return record("core.setup", None, "warn", alt_text.t("doctor.setup_not_done"),
                  alt_text.t("doctor.setup_not_done_fix"))


BOT_CONNECTING = 180  # seconds: a bot run just begun that has no heartbeat yet is still logging in (the supervisor's trial)
CRON_LEGACY = (("不是這台的正式引擎", "not-ours"), ("保底", "fallback"))  # i18n: keep (lines an engine before
# i18n 2b wrote, with no ALT-CRON code: another machine may still run one)


def cron_line(line):
    """(code, the line without its code) of a cron log line: "ALT-CRON <code>" as cron_update/cron_sync write it
    (i18n 2b), or an older engine's words (CRON_LEGACY); code None when it says neither."""
    line = line or ""
    m = re.match(r"^(\S+ )?ALT-CRON (\S+) (.*)$", line)
    if m:
        return m.group(2), (m.group(1) or "") + m.group(3)
    return next((code for words, code in CRON_LEGACY if words in line), None), line


WRONG_LOGIN = ("login", "intents")  # how the bot's last run ended, as discord.py names it in supervisor.out:
# said as doctor.wrong_<code> and doctor.wrong_<code>_fix (machine, engine)
ENTER_DIFFERS = 3  # times in a week the bot's own box differed from what it typed before doctor warns
WHERE_LATE = 600  # seconds since the bot's last look (C-201: every 2 minutes) before doctor says it stopped
REPORT_STALE = 45  # minutes: an apply report older than this is no report (one is worked out every 15)
REPORT_AHEAD = 5   # minutes: one dated further ahead than this is not believed (clocks differ by seconds, not minutes)


UNUSABLE_LEGACY = (("實例的設定不能用", "instance", "；這一項現在的行不動"), ("這一筆不用", "problem", ""))  # i18n: keep
# (a report of an engine before i18n 2b has no "unusable": its unknown says them in these words)


def unusable_of(rep):
    """[(name, code, detail, its words in unknown)] of the instance's schedule settings that cannot be used (C-37):
    the report's "unusable" (i18n 2b), or, in a report of before (no such list), read from the words of its unknown
    (UNUSABLE_LEGACY)."""
    if "unusable" in rep:
        words = rep.get("unusable_words")
        words = words if isinstance(words, list) and len(words) == len(rep["unusable"]) else [None] * len(rep["unusable"])
        return [tuple(u[:3]) + (w,) for u, w in zip(rep["unusable"], words)]  # (words None: a report with none, every
        # entry of that item is taken for it, as before the nit)
    out = []
    for u in rep.get("unknown") or []:
        for words, code, tail in UNUSABLE_LEGACY:
            if str(u[1]).startswith(words):
                detail = str(u[1]).split("：", 1)[-1]  # i18n: keep (an old report's words, read back)
                out.append((u[0], code, detail.split(tail)[0] if tail else detail, str(u[1])))
                break
    return out


def report_odd(rep):
    """Why this apply report cannot be read as one of format 1, or "": every list it must have is there and holds
    what it should (a report with fields missing said "nothing to change"; a field of another type raised and
    took every machine's checks down with it: #code-review 2026-10-09)."""
    if rep.get("format") != 1:
        return alt_text.t("doctor.report_format", format=rep.get("format"))
    for key in ("add", "remove", "retime", "core"):
        if not isinstance(rep.get(key), list) or not all(isinstance(i, dict) for i in rep[key]):
            return alt_text.t("doctor.report_not_list", item=key)
    for key in ("gone", "kept"):  # newer reports: kept apart from the lists above
        if key in rep and (not isinstance(rep[key], list) or not all(isinstance(i, dict) for i in rep[key])):
            return alt_text.t("doctor.report_not_list", item=key)
    for key, inside in (("unknown", (list, tuple)), ("problems", str), ("disabled", str)):
        if not isinstance(rep.get(key), list) or not all(isinstance(i, inside) and i for i in rep[key]):
            return alt_text.t("doctor.report_bad_key", item=key)
    if "unusable" in rep and (not isinstance(rep["unusable"], list) or not all(  # i18n 2b; older reports lack it
            isinstance(i, list) and len(i) >= 3 and all(isinstance(x, str) and x for x in i[:3]) for i in rep["unusable"])):
        # (3 or more: a field added later does not make a report unreadable to this doctor)
        return alt_text.t("doctor.report_bad_unusable")
    if "unusable_words" in rep and (not isinstance(rep["unusable_words"], list) or not all(
            isinstance(w, str) for w in rep["unusable_words"])):
        return alt_text.t("doctor.report_bad_unusable_words")
    if "blocked" in rep and (not isinstance(rep["blocked"], list) or not all(  # C-94; older reports lack it
            isinstance(i, list) and len(i) == 2 and all(isinstance(x, str) and x for x in i) for i in rep["blocked"])):
        return alt_text.t("doctor.report_bad_blocked")
    if rep.get("refuse") is not None and not isinstance(rep["refuse"], str):
        return alt_text.t("doctor.report_bad_refuse")
    return ""


def would_apply_record(name, rep, now, always_on=True, alone=False):
    """plugins.would-apply (3a.12): what the machine's own report says `apply --write` would change there. Nothing
    is applied automatically yet; this is what to look at before that is ever turned on. No report, or one too
    old, is said as that, never as "nothing to change" (a machine not always on: "not here", no warning). fail: a
    report that must not be written out (refuse), or something of the core's not as asked (never changed
    automatically: a person's to put right). warn: anything apply would add, remove or retime, a placement not
    known. A plugin turned off there on purpose is said as that, not as a fault. alone (the only machine): where a
    plugin runs not known yet is not said here (before the bot's token nothing places the bot's plugins; doctor's
    core.placements says it once)."""
    rep = rep if isinstance(rep, dict) else {}
    fix = alt_text.t("doctor.plan_fix")
    at = _time(rep.get("at"))
    mins = int((now - at) // 60) if at is not None and now else None
    when = stamp(at, alt_text.t("doctor.none"))
    if mins is not None and mins < -REPORT_AHEAD:  # a mark in the future is not believed (as the record-only round's)
        return record("plugins.would-apply", name, "warn", alt_text.tn("doctor.report_future", int(-mins)),
                      alt_text.t("doctor.report_future_fix"), mins)
    if mins is None or mins > REPORT_STALE:
        if not always_on:
            return record("plugins.would-apply", name, "ok", "", "", alt_text.t("doctor.offline", when=when))
        return record("plugins.would-apply", name, "warn", alt_text.t("doctor.no_report", when=when),
                      alt_text.t("doctor.no_report_fix"), mins)
    if rep.get("failed"):
        return record("plugins.would-apply", name, "warn", alt_text.t("doctor.report_failed", failed=str(rep["failed"])[:200]), fix, mins)
    odd = report_odd(rep)
    if odd:  # not ours to read: never "nothing to change"
        return record("plugins.would-apply", name, "warn", alt_text.t("doctor.report_odd", odd=odd), alt_text.t("doctor.report_odd_fix"), mins)

    def names(items):
        return alt_text.t("text.items_sep").join("%s/%s" % (i.get("plugin") or "?", i.get("name") or (i.get("installed") or "?")[:40]) for i in items[:6]) + (
            alt_text.t("doctor.more_items", n=len(items)) if len(items) > 6 else "")
    said = []
    for key, word in (("add", alt_text.t("doctor.will_add")), ("remove", alt_text.t("doctor.will_remove")), ("retime", alt_text.t("doctor.retime")), ("kept", alt_text.t("doctor.kept"))):
        if rep.get(key):
            said.append(alt_text.t("doctor.word_items", word=word, n=len(rep[key]), items=names(rep[key])))
    # the instance's schedule overrides that cannot be used (C-37): said on every machine, the only one included
    # (#code-review on c45394d: a typo there otherwise went unsaid on a one-machine install)
    bad = unusable_of(rep)
    if bad:
        said.append(alt_text.tn("doctor.overrides_bad", len(bad), items=alt_text.t("text.clause_sep").join(
            detail if code == "instance" else alt_text.t("doctor.name_detail", name=name, detail=detail) for name, code, detail, _w in bad[:3])))
    whole = {(b[0], b[3]) for b in bad if b[3] is not None}
    named = {b[0] for b in bad if b[3] is None}
    other = [u for u in rep.get("unknown") or [] if (u[0], str(u[1])) not in whole and u[0] not in named]
    if other and not alone:
        said.append(alt_text.t("doctor.unknown_items", n=len(other), items=alt_text.t("text.items_sep").join(str(u[0]) for u in other[:6])))
    if rep.get("problems"):
        said.append(alt_text.t("doctor.problems", problems=alt_text.t("text.clause_sep").join(str(p)[:120] for p in rep["problems"][:3])))
    if rep.get("gone"):  # kept by apply: nothing removed or added for them; plugins.old-engine says what to do
        said.append(alt_text.tn("doctor.gone_items", len(rep["gone"])))
    left = [x for x in rep.get("leftovers") or [] if isinstance(x, dict) and x.get("plugin") and x.get("installed")]
    if left:  # C-85 (f): apply never touches these (commented out by hand, or the old format): a person's to clear
        said.append(alt_text.t("doctor.off_old_lines", lines=alt_text.t("text.clause_sep").join(
            alt_text.t("doctor.plugin_line", plugin=x["plugin"], line=x["installed"][:80]) for x in left[:3])))
    off = alt_text.t("doctor.disabled", names=alt_text.t("text.items_sep").join(rep["disabled"])) if rep.get("disabled") else ""
    if rep.get("refuse") or rep.get("core"):
        bad = ([str(rep["refuse"])] if rep.get("refuse") else []) + (
            [alt_text.tn("doctor.core_differs", len(rep["core"]), items=names(rep["core"]))] if rep.get("core") else [])
        return record("plugins.would-apply", name, "fail", alt_text.t("doctor.report_only", said=alt_text.t("text.clause_sep").join(bad + said)[:600]), fix, mins)
    if said:
        if rep.get("add") and not rep.get("remove") and not rep.get("retime"):  # only to add (a plugin's new version: 6b)
            fix = alt_text.t("doctor.needs_install", name=name)
        return record("plugins.would-apply", name, "warn", alt_text.t("doctor.report_only_off", said=alt_text.t("text.clause_sep").join(said)[:600], off=alt_text.t("text.clause_sep") + off if off else ""),
                      fix, mins)
    return record("plugins.would-apply", name, "ok", "", "", alt_text.t("doctor.nothing_to_change", off=alt_text.t("doctor.paren_off", off=off) if off else ""))


TABLE_WIDTHS = (9, 10, 10, 11, 11, 11)  # the machine table's least column widths (the last column is not padded)


def render(records, fixes=False):
    """What people read, from the records alone."""
    lines, names = [], []
    for r in records:
        if r["machine"] is not None and r["machine"] not in names:
            names.append(r["machine"])
    listed = next((r for r in records if r["id"] == "core.machine-list"), None)
    if listed and listed["status"] == "warn":
        lines.append(alt_text.t("doctor.only_here", msg=listed["msg"]))
    if listed and listed.get("value") == "single":
        lines.append(alt_text.t("doctor.no_list"))
    table = [[alt_text.t("doctor.col_machine"), alt_text.t("doctor.col_reach"), alt_text.t("doctor.col_code"), "chatlog", alt_text.t("doctor.col_progress"), alt_text.t("doctor.col_usage"), alt_text.t("doctor.col_state")]]
    for name in names:
        mine = {}
        for r in records:
            if r["machine"] == name:
                mine.setdefault(r["id"], r)
        value = lambda check_id: (mine.get(check_id) or {}).get("value")  # noqa: E731
        code = value("core.engine") or "—"
        cl = fmt_age(age(value("chatlog.last-sync"))) if "chatlog.last-sync" in mine else "—"
        prog = "—"
        if "progress.last-run" in mine:
            prog = alt_text.t("doctor.running") if value("progress.last-run") == "running" else fmt_age(age(value("progress.last-run")))
        use = fmt_age(age(value("usage.last-run"))) if value("usage.last-run") else "—"  # 上次收集
        bad = len([r for r in records if r["machine"] == name and r["status"] == "fail"])
        table.append([name, value("core.reachable") or "×", code, cl, prog, use,
                      alt_text.t("doctor.ok") if not bad else alt_text.tn("doctor.n_problems", int(bad))])
    # columns as shown, not characters: a Chinese or Japanese word takes two columns a character (and a column is
    # never narrower than before, so a short table looks as it did)
    widths = [max([least] + [alt_text.shown_width(row[i]) for row in table]) for i, least in enumerate(TABLE_WIDTHS)]
    lines += [" ".join(alt_text.pad(cell, w) for cell, w in zip(row, widths)) + " " + row[-1] for row in table]
    off = [alt_text.t("doctor.value_on", value=alt_text.t("text.items_sep").join(r["value"]), machine=r["machine"]) for r in records
           if r["id"] == "plugins.disabled" and r.get("value")]
    if off:  # C-85 (b): turned off on purpose is said in the plain output too, as that and not as a fault
        lines.append(alt_text.t("doctor.disabled", names=alt_text.t("text.clause_sep").join(off)))
    lines += [r["msg"] for r in records if r["id"] == "plugins.draft-left"]  # a draft installed here before, likewise
    for r in records:
        if r["status"] == "warn" and r["id"] != "core.machine-list":
            lines.append("\n%s" % r["msg"])
    problems = [r for r in records if r["status"] == "fail" and r["machine"] is not None] + \
        [r for r in records if r["status"] == "fail" and r["machine"] is None]
    if problems:
        lines.append(alt_text.t("doctor.problems_head"))
        for r in problems:
            lines.append(alt_text.t("doctor.problem_row", machine=r["machine"] or alt_text.t("doctor.all_machines"), msg=r["msg"]))
            if fixes and r["fix"]:
                lines.append(alt_text.t("doctor.fix_row", fix=r["fix"]))
    else:
        lines.append(alt_text.t("doctor.all_ok"))
    return "\n".join(lines)


def watch(records, whole=True):
    path = os.path.expanduser("~/.local/state/altention/cron-watch.log")
    try:  # the cron line appends this run's output there: kept to its last 500 lines
        with open(path) as f:
            rows = f.readlines()
        if len(rows) > 500:
            with open(path, "w") as f:
                f.writelines(rows[-500:])
    except OSError:
        pass
    return _watch(records, whole)


RECORDS = "doctor-records.json"  # in the state folder: the last whole round of --watch, for programs that show it


def keep_records(state_dir, records, now=None):
    """Leave a whole round's records (what --json prints) where a program on this machine can read them without
    asking every machine again: {"at": when, "records": [...]}, written whole or not at all (a reader never sees
    half a file). That it cannot be written is said and stops nothing: telling comes first."""
    path = os.path.join(state_dir, RECORDS)
    try:
        os.makedirs(state_dir, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"at": time.time() if now is None else now, "records": records}, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
        return True
    except (OSError, TypeError, ValueError) as e:
        print(alt_text.t("doctor.watch_unwritten", name=type(e).__name__, e=e))
        return False


# What --watch tells (fail records only; DESIGN 7.1 lists why each is told and what stays a warn). A machine that is
# not always on is not told about for the ones that only mean it was asleep.
WATCHED = ("core.check-error", "core.last-sync-ok", "core.last-update-ok", "core.update-blocked", "core.update-skipped", "core.reachable",
           "core.took-unchecked", "core.fallback-update", "core.fallback-sync", "core.instance-held")
# warnings that are told all the same: a conversation export leaves alone has no backup from then on, someone has
# to look (manager 2026-10-08)
WATCHED_WARN = ("chatlog.unsure-segments",)
WATCHED_ASLEEP_OK = ("core.last-sync-ok", "core.last-update-ok", "core.update-skipped", "core.reachable")


def check_errors_told(altupdate, errors, looked_at, unreachable=()):
    """A machine that cannot be checked (core.check-error) is told when that begins, once, and once more when it
    can be checked again (not when it only cannot be reached now); not again while it lasts (manager 2026-10-09: not the once-in-six-hours of the others,
    and its end is said). Which machines are in that state is kept beside the alerts. A machine not looked at
    this round (--watch of some machines only) keeps its state."""
    path = os.path.join(altupdate.state_dir(), "watch-check-error.json")
    try:
        with open(path, encoding="utf-8") as f:
            was = json.load(f)
        was = {str(k): v for k, v in was.items() if _time(v) is not None} if isinstance(was, dict) else {}
    except (OSError, ValueError):
        was = {}
    now = dict(was)
    for machine, msg in errors.items():
        if machine not in was:  # a kind of its own each time it begins: alert()'s once-in-six-hours never holds it back
            now[machine] = int(time.time())
            altupdate.alert("watch", "%s/core.check-error@%d" % (machine, now[machine]), alt_text.t("doctor.machine_msg", machine=machine, msg=msg))
    for machine in sorted(was):
        if machine in looked_at and machine not in errors:
            del now[machine]
            if machine in unreachable:
                continue  # not checked again, only not reached now: "can be checked again" would say the opposite
                # (it went to the owner so, #code-review 2026-10-09); core.reachable tells what there is to tell
            altupdate.alert("watch", "%s/core.check-error-over@%d" % (machine, int(was[machine])),
                            alt_text.t("doctor.checkable_again", machine=machine, since=stamp(was[machine])))
    if now != was:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(now, f)
            os.replace(path + ".tmp", path)
        except OSError:
            pass  # cannot be kept: told again next round (better twice than never)


def _watch(records, whole=True):
    """--watch (the machine that is the bot now, its own core cron line from 3a.10 on, never the scheduler; with a
    standby the line is there too and runs only while it is the bot: watch_elsewhere(), C-185): every machine whose
    sync or engine updater has not worked for three rounds (the updater not yet enabled does not count), or that
    cannot be reached, is told from here, once in 6 hours each, so
    someone hears of it even when every machine's own telling is down (manager 2026-10-06)."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from altention import update as altupdate
    kind, why = altupdate.verdict()
    if kind == "other":  # from another checkout nothing is told and nothing written
        print(alt_text.t("doctor.watch_not_engine", why=why))
        return 0
    if whole:  # a round of some machines only would pass for all of them: not kept
        keep_records(altupdate.state_dir(), records)
    try:
        machines = inventory().get("machines") or {}
    except Exception:
        machines = {}
    asleep_ok = {n for n, m in machines.items() if isinstance(m, dict) and m.get("always_on") is False}
    bad = [r for r in records if ((r["status"] == "fail" and r["id"] in WATCHED) or (r["status"] == "warn" and r["id"] in WATCHED_WARN))
           and not (r["id"] in WATCHED_ASLEEP_OK and r["machine"] in asleep_ok)]  # sleeping is no news; what came in is
    errors = {r["machine"]: r["msg"] for r in bad if r["id"] == "core.check-error"}
    for r in bad:
        if r["id"] != "core.check-error":
            altupdate.alert("watch", "%s/%s" % (r["machine"], r["id"]), alt_text.t("doctor.machine_msg", machine=r["machine"], msg=r["msg"]))
    check_errors_told(altupdate, errors, {r["machine"] for r in records if r["machine"]},
                      {r["machine"] for r in records if r["id"] == "core.reachable" and r["status"] != "ok"})
    # one line every round, so the log's last line is never old news (#code-review-2 2026-10-06)
    print(alt_text.tn("doctor.watch_log", len({r["machine"] for r in records if r["machine"]}), at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), items=alt_text.t("text.items_sep").join("%s %s" % (r["machine"], r["id"]) for r in bad) or alt_text.t("doctor.nothing_to_tell")), flush=True)
    return 1 if bad else 0


WATCH_LOCK = "cron-watch.log"  # C-221: the file --watch locks (the cron line's log: there already, and the tests' RUNTIME)
WATCH_WAIT = 300  # seconds a --watch waits for a round already running (language.RECORDS_RUN_SECS: one round at most)
WATCH_POLL = 1


def watch_lock():
    """C-221: one --watch round at a time on this machine. `altention language set` runs a round by hand, which
    could meet the cron line's (:08 :23 :38 :53): both would write doctor-records.json.tmp and could tell the same
    thing twice. A round waits for the one running (up to WATCH_WAIT) rather than skip it, so a round asked for
    by hand still runs after the change it was asked for; past that it gives up (a round stuck elsewhere must not
    pile up the cron's). Returns the file holding the lock (kept open for the round), True when the lock cannot be
    made (run as before), or None when it gave up."""
    path = os.path.join(os.path.expanduser("~/.local/state/altention"), WATCH_LOCK)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        f = open(path, "a")
    except OSError:
        return True
    end = time.monotonic() + WATCH_WAIT
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= end:
                f.close()
                return None
            time.sleep(WATCH_POLL)


def watch_elsewhere():
    """C-185: the core's watch line is on the bot's machine and on standbys, and a round runs only on the machine that
    is the bot now (config.bot_machine(): bot-host, which the bot writes on every machine at each takeover and
    failback, else the list's dcbot machine), so one machine tells, never two. Returns None to run here, else that
    machine's name. Without a standby nothing changes (the line is on the bot's machine only, which is the bot's).
    The machine list not readable: run (as before C-185; doctor says what is wrong with the list)."""
    try:
        from altention import config as altconfig
        name, _entry, here = altconfig.bot_machine()
    except Exception:
        return None
    return None if here or not name else name


def main(argv):
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    flags = [a for a in argv if a.startswith("--")]
    unknown = [f for f in flags if f not in ("--json", "--fix", "--watch")]
    if unknown:
        sys.exit(alt_text.t("doctor.unknown_args", args=" ".join(unknown)))
    if "--watch" in flags and not [a for a in argv if not a.startswith("--")]:
        other = watch_elsewhere()
        if other:  # (before asking any machine: the bot's machine does this round)
            print(alt_text.t("doctor.not_bot_now", at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), other=other),
                  flush=True)
            return 0
    if "--watch" in flags:
        held = watch_lock()
        if held is None:
            print(alt_text.t("doctor.watch_busy", at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), secs=WATCH_WAIT), flush=True)
            return 0
        try:
            return watch(collect([a for a in argv if not a.startswith("--")], watch=True),
                         whole=not [a for a in argv if not a.startswith("--")])
        finally:
            if held is not True:
                held.close()  # the lock goes with it
    records = collect([a for a in argv if not a.startswith("--")], watch="--watch" in flags)
    print(json.dumps(records, ensure_ascii=False, indent=1) if "--json" in flags else render(records, "--fix" in flags))
    return 1 if any(r["status"] == "fail" for r in records) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
