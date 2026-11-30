#!/usr/bin/env python3
"""progress: the agent that keeps each project's progress.

Reads every session that chatlog mirrored into the logs repo, files its progress under the right
project in the progress repo (append-only logs), and regenerates STATUS.md files with the latest state.

  progress.py run [--dry-run] [--max N]   # cron runs this every 10 minutes
  progress.py status                      # last run, cost, pending sessions

Only this process writes to the progress repo. Sessions never write there directly; an explicit report
(/report) is just a marked message in the conversation, which reaches us through the logs repo.
Compatible with Python 3.8+.
"""
import argparse
import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "chatlog"))
sys.path.insert(0, os.path.join(HERE, ".."))
import chatlog as cl  # noqa: E402  (reuses transcript parsing helpers)
from altention import background, config  # noqa: E402  (the instance, the machines)
from altention import text as alt_text  # noqa: E402  (the reply language Claude is told; the plugin's words)

DATA = os.environ.get("ALT_DATA") or os.path.join(os.environ.get("ALT_ROOT") or "~/altention", "data")  # {data} in plugin.json
WORK = os.path.expanduser(os.environ.get("PROGRESS_WORK") or DATA)
LOGS = os.path.join(WORK, "logs-mirror")         # read-only mirror, reset to origin every run
PROGRESS = os.path.join(WORK, "progress")
CLAUDE = os.environ.get("PROGRESS_CLAUDE") or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
MODEL = os.environ.get("PROGRESS_MODEL", "sonnet")
STATUS_MODEL = os.environ.get("PROGRESS_STATUS_MODEL", "sonnet")
IDLE_MIN = int(os.environ.get("PROGRESS_IDLE_MIN", "20"))
BOOTSTRAP_DAYS = int(os.environ.get("PROGRESS_BOOTSTRAP_DAYS", "14"))
MAX_PER_RUN = int(os.environ.get("PROGRESS_MAX_PER_RUN", "20"))  # LLM calls per run
STATE_DIR = os.path.expanduser("~/.cache/progress")
DIGEST_MAX = 60000
CHECKPOINT = int(os.environ.get("PROGRESS_CHECKPOINT", "20"))  # commit + push every N LLM calls
SEG_MAX = int(os.environ.get("PROGRESS_SEG_MAX", "40000"))  # digest chars per LLM call
MARKER = "<!-- progress-report -->"
MISC = "_misc"
# sessions started by programs (claude -p / Agent SDK), not by the user at a terminal
SKIP_ENTRYPOINTS = set(os.environ.get("PROGRESS_SKIP_ENTRYPOINTS", "sdk-cli,sdk-py,sdk-ts").split(","))
TZ = cl.TZ
WORDS = []  # the plugin's own table of words (progress/locale/<language>.json; C-117 1c), read once


def words(key, **fields):
    """Words for people (README, STATUS.md, the log, errors) in the installation's language."""
    if not WORDS:
        WORDS.append(alt_text.for_plugin("progress", HERE))
    return WORDS[0].t(key, **fields)


def for_claude(said):
    """What Claude is told (in English, i18n 4d), its {language} the language it writes in: the installation's.
    A plain replace, not format(): a prompt the owner edited in the progress repo may hold other braces."""
    return said.replace("{language}", alt_text.for_claude())


# ---------------------------------------------------------------- where the repos are

# name in the instance's sync.dirs
REPOS = {"logs": "chatlog", "progress": "progress"}
_origins = {}


def origin_of(repo):
    """A checkout's origin URL, or None."""
    if repo not in _origins:
        try:
            r = subprocess.run(["git", "-C", repo, "remote", "get-url", "origin"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, universal_newlines=True, timeout=30)
            _origins[repo] = r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
        except (OSError, subprocess.SubprocessError):
            _origins[repo] = None
    return _origins[repo]


def sync_setting(which, field):
    return config.setting("sync.dirs.%s.%s" % (REPOS[which], field)) or None


def remote_of(which):
    """Where the logs ("logs") or the progress repo ("progress") live: $PROGRESS_LOGS_REMOTE / $PROGRESS_REMOTE, else the
    instance's sync.dirs.<name>.remote. None: nowhere (local only)."""
    env = os.environ.get("PROGRESS_LOGS_REMOTE" if which == "logs" else "PROGRESS_REMOTE")
    if env:
        return env
    if config.instance_dir():
        return sync_setting(which, "remote")
    return None


def logs_web():
    """The address a log's path is appended to for a link ($PROGRESS_LOGS_WEB, else sync.dirs.<name>.web, else
    worked out for a host whose addresses are known), or "" for no links."""
    web = os.environ.get("PROGRESS_LOGS_WEB") or sync_setting("logs", "web")
    if not web:
        remote = norm_remote(remote_of("logs") or (origin_of(LOGS) if os.path.isdir(LOGS) else None))
        web = "https://%s/tree/main/" % remote if remote.startswith("github.com/") else ""
    return web if not web or web.endswith("/") else web + "/"


# ---------------------------------------------------------------- utilities

def log(msg):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, "progress.log"), "a") as f:
        f.write("%s %s\n" % (datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"), msg))


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=kw.get("timeout", 300))


def read(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def append(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(text)


def write_json(path, obj):
    write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def now_utc():
    return datetime.now(timezone.utc)


def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:40] or "project"


CUT = " …(cut)"  # where Claude's digest was cut (words for Claude: English, i18n 4d)


def clip(text, n, cut=CUT):
    text = text or ""
    return text if len(text) <= n else text[:n] + cut


def bullets(items):
    return "\n".join("- " + str(x) for x in items if str(x).strip())


# ---------------------------------------------------------------- repos

# What the two Claudes are told (v0.8.0 C-117 4d: in English whatever the installation's language, {language} the
# language they write in; each line says what the zh-TW line it replaces said). Seeded into the progress repo's
# prompts/ once and read from there (the owner may edit it): for_claude() fills {language} at each call.
SUMMARIZE_PROMPT = """You are the user's "Progress" agent. The user works with Claude Code on several machines and several projects at the same time; you keep track of each project's progress.

You receive:
1. The list of known projects (id, name, description, latest state)
2. A session's basic facts (machine, working directory, git remote) and the "project the rules gave" (if any)
3. What is new in this session since it was last processed (a digest of user messages, Claude replies and tool calls)

What you do:
- Decide which project this content belongs to. When the rules gave a project, use it unless the content is clearly work on another project. One piece of content can be split across several projects.
- A "project" is something long-lived: a codebase (usually one git repo or the top-level folder of the working directory), a course, a line of research.
  **Do not name a project after the task at hand**; use the name of the repo, folder or course (for example, when the working directory is `.../game-solver`, the project is `game-solver`, not "architecture preview page").
- Learning, asking questions and reading code in a project's folder also count as that project's progress (for example "understood the design of X"); do not file it under `_misc` just because nothing was produced.
- When no project fits: if it is work that will go on, make a new project (a short English id, for example `project-web`); only one-off questions, chat and lookups done in a home folder or a temporary folder go under `_misc`.
- Write one progress entry for each project: only **what actually happened** (what was finished, what is in progress, where it is stuck, what was decided, the next step). No filler; do not write "discussed X" as "finished X".
- If the content holds a "progress report" the user wrote with /report (marked `<!-- progress-report -->`), go by it: it is the session's formal report on its own work.
- Always write in {language}, concisely. At most 5 items in each list, one sentence each. An empty array when there are none.
"""

STATUS_PROMPT = """You are the user's "Progress" agent, keeping one project's "latest progress".

You receive: the project's description, its previous state, and its recent progress log (newest first). Produce this project's state **now**:
- state: active (worked on recently), blocked (stuck, waiting for something), paused (not touched for a while), done (finished)
- headline: one sentence on what is being done now and how far it has got
- current / recent_done / blockers / decisions / next: at most 5 items each, one sentence each
- Go by the newest log entries; remove blockers and to-dos that are done or no longer hold, do not let them pile up
- Always write in {language}, concisely, no filler
"""

class NoLogsYet(Exception):
    """chatlog's folder here has no conversation in it yet (a new install): nothing to do this round."""


def logs_source():
    """Where the mirror of chatlog's records comes from: the logs remote when one is set, else chatlog's own folder on
    this machine (one machine, no remote: what a new install has; the owner's re-install, 2026-10-15). SystemExit,
    in plain words, when there is neither; NoLogsYet when that folder has no commit yet."""
    remote = remote_of("logs")
    if remote:
        return remote
    here = cl.REPO
    if not os.path.isdir(os.path.join(here, ".git")):
        raise SystemExit(words("progress.no_records_here", here=here))
    if git(here, "rev-parse", "-q", "--verify", "main^{commit}").returncode != 0:
        raise NoLogsYet()
    return here


def private_dir(path):
    """Make path (if missing) and keep it 700: what was said in every conversation, and what was made of it. Made
    before anything is cloned or written into it, so no other account can read it even for a moment (a first round
    left both 755 once: the chmod ran only on folders already there, 2026-10-15)."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def altremote():
    sys.path.insert(0, os.path.join(HERE, "..", "ops"))
    import remote
    return remote


def clone_progress(remote):
    """True when the progress repo came back from its remote: cloned only when ops/remote.py checks it (never a
    public repo, the engine's or some other data's); a refusal goes into the log and the alerts, and the repo is
    made new here instead."""
    try:
        ok, text = altremote().clone("progress", remote, PROGRESS)
    except Exception as e:
        ok, text = False, "%s: %s" % (type(e).__name__, e)
    if not ok:
        log("remote: %s" % text)
    return ok


def attach_progress(remote):
    """The progress repo given its remote when it has none (checked first: never a public repo, the engine's or
    some other data's) and the pre-push hook (ops/remote.py attach, C-25); what it did goes into the log. A
    problem there stops nothing here: the repo is kept locally until it is fixed."""
    try:
        what, text = altremote().attach("progress", remote, PROGRESS)
    except Exception as e:
        what, text = "error", "%s: %s" % (type(e).__name__, e)
    _origins.pop(PROGRESS, None)
    if what != "same" and what != "none":
        log("remote: %s %s" % (what, text))


def ensure_repos():
    os.makedirs(WORK, exist_ok=True)
    source = logs_source()
    for private in (LOGS, PROGRESS):
        private_dir(private)
    if not os.path.isdir(os.path.join(LOGS, ".git")):
        subprocess.run(["git", "clone", "-q", source, LOGS], check=True, timeout=1800)  # into the empty 700 folder
    else:
        if origin_of(LOGS) != source:  # a remote set (or dropped) since the mirror was made
            git(LOGS, "remote", "set-url", "origin", source)
            _origins.pop(LOGS, None)
        git(LOGS, "fetch", "-q", "origin", timeout=900)
        git(LOGS, "reset", "-q", "--hard", "origin/main")
    if not os.path.isdir(os.path.join(PROGRESS, ".git")):
        remote = remote_of("progress")
        if not (remote and clone_progress(remote)):
            private_dir(PROGRESS)
            git(PROGRESS, "init", "-q")
        git(PROGRESS, "checkout", "-q", "-B", "main")
    attach_progress(remote_of("progress") or "")
    if origin_of(PROGRESS) and git(PROGRESS, "rev-parse", "-q", "--verify", "@{u}").returncode == 0:
        git(PROGRESS, "pull", "-q", "--rebase", "--autostash")
    web = logs_web()
    records = words("progress.records_link", url=web.split("/tree/")[0].rstrip("/")) if web else words("progress.records")
    seeds = [("README.md", words("progress.readme", records=records)), ("prompts/summarize.md", SUMMARIZE_PROMPT),
             ("prompts/status.md", STATUS_PROMPT), ("prompts/lessons.md", words("progress.lessons_seed"))]
    for rel, text in seeds:
        if not os.path.exists(os.path.join(PROGRESS, rel)):
            write(os.path.join(PROGRESS, rel), text)
    if not os.path.exists(os.path.join(PROGRESS, "STATUS.md")):
        write_root_status({}, words("progress.sorting_all"))
    misc = os.path.join(PROGRESS, "projects", MISC, "project.json")
    if not os.path.exists(misc):
        write_json(misc, {"id": MISC, "name": words("progress.misc_name"), "description": words("progress.misc_description"),
                          "remotes": [], "paths": [], "created": now_utc().isoformat(timespec="seconds")})


# ---------------------------------------------------------------- projects

def norm_remote(url):
    url = (url or "").strip()
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+?)(?:\.git)?/?$", url) or \
        re.match(r"^https?://(?:[^@/]+@)?([^/]+)/(.+?)(?:\.git)?/?$", url)
    return ("%s/%s" % (m.group(1).lower(), m.group(2))) if m else url


def home_dirs():
    """Home folders, here and on every machine of the list (sessions come from all of them), plus the
    instance's progress.home_dirs."""
    homes = [os.path.expanduser("~")] + [m.get("home") for m in config.machines().values()]
    homes += config.setting("progress.home_dirs") or []
    return set(h.rstrip("/") for h in homes if h and h.rstrip("/"))


def is_generic_dir(cwd):
    """A folder that says nothing about the project: a home folder, a temporary one."""
    if not cwd or cwd == "/":
        return True
    return bool(cwd.rstrip("/") in home_dirs()
                or re.match(r"^/(Users|home)/[^/]+/?$|^/(private/)?tmp(/|$)|^/var/folders/", cwd)
                or "scratch" in cwd or "Application Support/Claude" in cwd)


def instance_paths():
    """Where the instance is: here, at the usual place under every machine's home, and progress.instance_paths."""
    paths = [config.instance_dir()] + [os.path.join(h, "altention", "instance") for h in home_dirs()]
    paths += config.setting("progress.instance_paths") or []
    return set(p.rstrip("/") for p in paths if p)


def in_instance(meta):
    """Was this session working in the instance (the owner's settings of this very system)?"""
    inst = config.instance_dir()
    remote = norm_remote((meta.get("git") or {}).get("remote"))
    if inst and remote and remote == norm_remote(origin_of(inst)):
        return True
    cwd = (meta.get("cwd") or "").rstrip("/")
    return any(cwd == p or cwd.startswith(p + "/") for p in instance_paths())


def engine_project(projects):
    """The project the engine itself is filed under: the instance's progress.instance_project; else the one
    named like the engine's repo or folder; else the only one that knows the engine's remote or folder.
    (Several can know the remote: sessions started in the engine's folder work on anything.)"""
    pid = config.setting("progress.instance_project")
    if pid in projects:
        return pid
    remote = norm_remote(origin_of(config.ENGINE))
    engine = os.path.realpath(config.ENGINE)
    for name in (remote.rsplit("/", 1)[-1], os.path.basename(engine)):
        if name in projects:
            return name
    known = [pid for pid, p in projects.items()
             if (remote and remote in [norm_remote(r) for r in p.get("remotes", [])])
             or engine in [os.path.realpath(x) for x in p.get("paths", []) if x]]
    return known[0] if len(known) == 1 else None


def load_projects():
    projects = {}
    for p in glob.glob(os.path.join(PROGRESS, "projects", "*", "project.json")):
        d = read_json(p, None)
        if d and d.get("id"):
            projects[d["id"]] = d
    return projects


def match_project(meta, projects):
    """The project the rules give a session: by its remote, else the longest known path holding its folder, else the
    engine's project for work in the instance. Several projects knowing one remote (a session once filed wrongly
    taught it) give the instance's progress.instance_project when it is one of them, else the first by id, the same
    every round whatever order the folders are listed in."""
    remote = norm_remote((meta.get("git") or {}).get("remote"))
    if remote:
        hits = sorted(pid for pid, p in projects.items() if remote in [norm_remote(r) for r in p.get("remotes", [])])
        if hits:
            chosen = config.setting("progress.instance_project")
            return (chosen if chosen in hits else hits[0]), "remote"
    cwd = (meta.get("cwd") or "").rstrip("/")
    best, best_len = None, 0
    for pid, p in sorted(projects.items()):
        for path in p.get("paths", []):
            path = path.rstrip("/")
            if path and (cwd == path or cwd.startswith(path + "/")) and len(path) > best_len:
                best, best_len = pid, len(path)
    if best:
        return best, "path"
    if in_instance(meta):  # settings of this system are work on this system
        pid = engine_project(projects)
        if pid:
            return pid, "instance"
    return None, None


def resolve_project(name, projects):
    """The project an answer names: that id; else the project listing the name among its aliases, or the one the
    instance's progress.aliases ({old name: id}) sends it to; else the name, slugged, as a new project. A renamed
    project keeps its old name as an alias, so work still given the old name joins it instead of making the old
    project again (agent-home → altention, 2026-10-20)."""
    name = name or MISC
    if name in projects:
        return name
    key = slug(name)
    if key in projects:
        return key
    table = config.setting("progress.aliases")
    if isinstance(table, dict):
        for old, pid in sorted(table.items()):
            if pid in projects and slug(old) == key:
                return pid
    for pid, p in sorted(projects.items()):
        if any(isinstance(a, str) and slug(a) == key for a in p.get("aliases") or []):
            return pid
    return key


def learn_identity(project, meta):
    """Remember this session's remote/path so the next session matches by rule."""
    changed = False
    remote = (meta.get("git") or {}).get("remote")
    if remote and norm_remote(remote) not in [norm_remote(r) for r in project.setdefault("remotes", [])]:
        project["remotes"].append(remote)
        changed = True
    cwd = (meta.get("cwd") or "").rstrip("/")
    if not remote and cwd and not is_generic_dir(cwd) and cwd not in project.setdefault("paths", []):
        project["paths"].append(cwd)
        changed = True
    return changed


def project_brief(projects):
    out = []
    for pid, p in sorted(projects.items()):
        st = read_json(os.path.join(PROGRESS, "projects", pid, "status.json"), {})
        out.append({"id": pid, "name": p.get("name"), "description": p.get("description"),
                    "aliases": p.get("aliases", []), "headline": st.get("headline")})
    return out


# ---------------------------------------------------------------- sessions

def session_dirs():
    for mp in glob.glob(os.path.join(LOGS, "*", "*", "*", "meta.json")):
        yield os.path.dirname(mp)


def load_raw(d):
    """A session's records, its raw file in segments or not (chatlog.load_raw); a missing or wrong segment is said."""
    recs, problems = cl.load_raw(d)
    if problems:
        log("raw of %s not whole: %s" % (os.path.relpath(d, LOGS), words("progress.problems_sep").join(problems)))
    return recs


def assistant_texts(r):
    out = []
    for b in (r.get("message") or {}).get("content") or []:
        if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip():
            out.append(b["text"])
    return out


def record_lines(r):
    """Digest lines for one record, plus (user msgs, claude msgs, has report)."""
    lines, n_user, n_ai, report = [], 0, 0, False
    t = r.get("type")
    ts = cl.fmt_local(cl.parse_ts(r.get("timestamp")))[5:16]
    if t == "user":
        u = cl.user_text_of(r)
        if u:
            n_user += 1
            lines.append("[user %s] %s" % (ts, clip(u, 2000)))
    elif t == "assistant":
        for text in assistant_texts(r):
            n_ai += 1
            report = report or MARKER in text
            lines.append("[Claude] %s" % (text if MARKER in text else clip(text, 1500)))
        for blk in (r.get("message") or {}).get("content") or []:
            if isinstance(blk, dict) and blk.get("type") == "tool_use":
                lines.append("[tool] %s" % cl.tool_hint(blk.get("name", "?"), blk.get("input") or {}))
    return lines, n_user, n_ai, report


def build_digest(recs, a, b):
    lines, n_user, n_ai, report = [], 0, 0, False
    for r in recs[a:b]:
        l, u, ai, rep = record_lines(r)
        lines += l
        n_user += u
        n_ai += ai
        report = report or rep
    text = "\n".join(lines)
    if len(text) > DIGEST_MAX:  # only when a single turn is enormous; segments are normally far smaller
        head, tail = text[:8000], text[-(DIGEST_MAX - 8000):]
        text = "%s\n…(%d characters left out)…\n%s" % (head, len(text) - DIGEST_MAX, tail)
    return text, n_user, n_ai, report


def split_segments(recs, start):
    """Cut the new records into chunks at turn boundaries: a new chunk per local day, or when it grows past SEG_MAX.
    Long sessions spanning days then become one dated log entry per day instead of one blurred entry."""
    segs, seg_start, day, size = [], start, None, 0
    for i in range(start, len(recs)):
        r = recs[i]
        if r.get("type") == "user" and cl.user_text_of(r):
            ts = cl.parse_ts(r.get("timestamp"))
            d = ts.astimezone(TZ).date() if ts else day
            if i > seg_start and (d != day or size > SEG_MAX):
                segs.append((seg_start, i))
                seg_start, size = i, 0
            day = d
        size += sum(len(x) for x in record_lines(r)[0])
    if seg_start < len(recs):
        segs.append((seg_start, len(recs)))
    return segs


def seg_end_time(recs, a, b):
    for r in reversed(recs[a:b]):
        t = cl.parse_ts(r.get("timestamp"))
        if t:
            return t
    return None


def ask(system, prompt, schema, model):
    cmd = [CLAUDE, "-p", "--model", model, "--output-format", "json", "--no-session-persistence",
           "--tools", "", "--setting-sources", "", "--system-prompt", system, "--json-schema", json.dumps(schema)]
    env = background.env()  # a background Claude: the hooks every Claude runs leave it alone
    r = subprocess.run(cmd, input=prompt, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=900, env=env, cwd=WORK)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("claude failed (%d): %s" % (r.returncode, (r.stderr or r.stdout)[:300]))
    if d.get("is_error") or not isinstance(d.get("structured_output"), dict):
        raise RuntimeError("claude error: %s" % str(d.get("result"))[:300])
    return d["structured_output"], float(d.get("total_cost_usd") or 0)


LIST = {"type": "array", "items": {"type": "string"}}
SUMMARY_SCHEMA = {
    "type": "object", "required": ["entries"],
    "properties": {"entries": {"type": "array", "items": {
        "type": "object",
        "required": ["project", "summary", "done", "in_progress", "blockers", "decisions", "next", "why_project", "confidence"],
        "properties": {
            "project": {"type": "string"},
            "new_project": {"type": ["object", "null"], "properties": {
                "name": {"type": "string"}, "description": {"type": "string"}}},
            "summary": {"type": "string"}, "done": LIST, "in_progress": LIST, "blockers": LIST,
            "decisions": LIST, "next": LIST, "why_project": {"type": "string"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]}}}}}}
STATUS_SCHEMA = {
    "type": "object", "required": ["state", "headline", "current", "recent_done", "blockers", "decisions", "next"],
    "properties": {"state": {"type": "string", "enum": ["active", "blocked", "paused", "done"]},
                   "headline": {"type": "string"}, "current": LIST, "recent_done": LIST, "blockers": LIST,
                   "decisions": LIST, "next": LIST}}


RECON_HINT = ("This content was rebuilt from what was left before deletion: only what the user typed, pasted content, "
              "fragments of background tasks and git commits from the same time, **no AI replies**. Infer what was done "
              "from the user's questions and the commits, write what is uncertain as \"possibly\", and do not make up results.")
LANGUAGE_LINE = "\n## Language\nWrite every text field in {language}.\n"  # also when prompts/ holds an older prompt
# that names another language (one seeded before the installation's language changed)


def summarize_session(meta, rel, digest, report, rule_pid, rule_how, projects, recon=False):
    lessons = read(os.path.join(PROGRESS, "prompts", "lessons.md"))
    info = {"host": meta.get("host"), "cwd": meta.get("cwd"), "git_remote": (meta.get("git") or {}).get("remote"),
            "branches": (meta.get("git") or {}).get("branches"), "title": meta.get("title"),
            "rule_project": rule_pid, "rule_method": rule_how, "contains_explicit_report": report}
    if recon:
        info["note"] = RECON_HINT
    prompt = "## Rules and lessons\n%s\n\n## Known projects\n%s\n\n## Session facts\n%s\n\n## New content\n%s\n" % (
        lessons, json.dumps(project_brief(projects), ensure_ascii=False, indent=1),
        json.dumps(info, ensure_ascii=False, indent=1), digest)
    system = read(os.path.join(PROGRESS, "prompts", "summarize.md")) or SUMMARIZE_PROMPT
    return ask(for_claude(system), prompt + for_claude(LANGUAGE_LINE), SUMMARY_SCHEMA, MODEL)


def write_entry(pid, meta, rels, e, tag, when):
    loc = when.astimezone(TZ)
    web = logs_web()
    links = " ".join(("[%s](%s%s)" % (os.path.basename(r)[-8:], web, r)) if web else "`%s`" % r for r in rels)
    head = "### %s · %s · %s%s" % (loc.strftime("%Y-%m-%d %H:%M"), meta.get("host"), links, (" · " + tag) if tag else "")
    parts = [head, "", e.get("summary", "").strip(), ""]
    for label, key in ((words("progress.log_done"), "done"), (words("progress.log_in_progress"), "in_progress"), (words("progress.log_blockers"), "blockers"),
                       (words("progress.log_decisions"), "decisions"), (words("progress.next"), "next")):
        if e.get(key):
            parts.append("**%s**\n%s\n" % (label, bullets(e[key])))
    append(os.path.join(PROGRESS, "projects", pid, "log", loc.strftime("%Y-%m") + ".md"), "\n".join(parts) + "\n")


# ---------------------------------------------------------------- status

STATES = ("active", "blocked", "paused", "done")  # STATUS_SCHEMA's; each one's words: progress.state_<state>


def state_label(state, default):
    return words("progress.state_" + state) if state in STATES else default


def recent_log(pid, limit=15000):
    files = sorted(glob.glob(os.path.join(PROGRESS, "projects", pid, "log", "*.md")), reverse=True)
    out = ""
    for f in files:
        out = read(f) + "\n" + out
        if len(out) > limit:
            break
    return out[-limit:]


def update_status(pid, project):
    prev = read_json(os.path.join(PROGRESS, "projects", pid, "status.json"), {})
    prompt = ("Today is %s; this project's last activity was %s (more than two weeks without any usually counts as paused)."
              "\n\n## Project\n%s\n\n## Previous state\n%s\n\n## Recent progress log\n%s\n") % (
        datetime.now(TZ).strftime("%Y-%m-%d"), (prev.get("meta") or {}).get("last_activity_local", "?"),
        json.dumps({k: project.get(k) for k in ("id", "name", "description")}, ensure_ascii=False),
        json.dumps({k: v for k, v in prev.items() if k != "meta"}, ensure_ascii=False, indent=1) if prev else "(none)",
        recent_log(pid))
    system = read(os.path.join(PROGRESS, "prompts", "status.md")) or STATUS_PROMPT
    st, cost = ask(for_claude(system), prompt + for_claude(LANGUAGE_LINE), STATUS_SCHEMA, STATUS_MODEL)
    st["meta"] = dict(prev.get("meta", {}), updated=now_utc().isoformat(timespec="seconds"))
    write_json(os.path.join(PROGRESS, "projects", pid, "status.json"), st)
    m = st["meta"]
    md = [words("progress.status_title", name=project.get("name", pid)), "",
          words("progress.status_line", state=state_label(st["state"], st["state"]), last=m.get("last_activity_local", "?"), hosts=", ".join(m.get("hosts", []))),
          "", "> %s" % st["headline"], ""]
    for label, key in ((words("progress.status_current"), "current"), (words("progress.status_recent_done"), "recent_done"), (words("progress.status_blockers"), "blockers"),
                       (words("progress.status_decisions"), "decisions"), (words("progress.next"), "next")):
        if st.get(key):
            md += ["## %s" % label, bullets(st[key]), ""]
    md += ["---", words("progress.status_footer", updated=cl.fmt_local(cl.parse_ts(m["updated"])))]
    write(os.path.join(PROGRESS, "projects", pid, "STATUS.md"), "\n".join(md) + "\n")
    return cost


def project_activity(pid):
    """(entry count, last entry time text) from the append-only log, no LLM needed."""
    n, last = 0, ""
    for f in glob.glob(os.path.join(PROGRESS, "projects", pid, "log", "*.md")):
        for line in read(f).splitlines():
            if line.startswith("### "):
                n += 1
                last = max(last, line[4:20])
    return n, last


def write_root_status(projects, note=""):
    rows = []
    for pid, p in projects.items():
        st = read_json(os.path.join(PROGRESS, "projects", pid, "status.json"), {})
        n, last = project_activity(pid)
        if not n and not st:
            continue
        rows.append((st.get("meta", {}).get("last_activity_local") or last, pid, p, st, n))
    rows.sort(key=lambda r: (r[1] == MISC, "" if r[1] == MISC else r[0]), reverse=False)
    rows = sorted([r for r in rows if r[1] != MISC], key=lambda r: r[0], reverse=True) + [r for r in rows if r[1] == MISC]
    md = [words("progress.root_title"), "", words("progress.root_made", updated=datetime.now(TZ).strftime("%Y-%m-%d %H:%M")), ""]
    if note:
        md += ["> " + note, ""]
    md += [words("progress.root_header"), "|---|---|---|---|---|---|"]
    for last, pid, p, st, n in rows:
        m = st.get("meta", {})
        status_link = "projects/%s/STATUS.md" % pid if os.path.exists(os.path.join(PROGRESS, "projects", pid, "STATUS.md")) \
            else "projects/%s/log/" % pid
        md.append("| [%s](%s) | %s | %s | %s | %d | %s |" % (
            p.get("name", pid), status_link, state_label(st.get("state"), words("progress.state_sorting")) if st.get("state") else words("progress.state_sorting"),
            (st.get("headline") or "").replace("|", "\\|"), (last or "")[:16], n, ", ".join(m.get("hosts", []))))
    if not rows:
        md.append(words("progress.root_empty"))
    write(os.path.join(PROGRESS, "STATUS.md"), "\n".join(md) + "\n")


# ---------------------------------------------------------------- run

def checkpoint(touched, projects, cursors, cursors_path, done_n, refresh=True, note=""):
    """Refresh STATUS for touched projects, save cursors, commit and push. Returns (cost, errors).
    refresh=False only records activity (used mid-backfill; STATUS is written once at the end)."""
    cost, errors = 0.0, 0
    for pid, t in touched.items():
        sp = os.path.join(PROGRESS, "projects", pid, "status.json")
        prev = read_json(sp, {})
        m = prev.setdefault("meta", {})
        hosts = set(m.get("hosts", [])) | t["hosts"]
        m.update(hosts=sorted(hosts), last_activity_utc=t["last"].isoformat(timespec="seconds"),
                 last_activity_local=cl.fmt_local(t["last"]))
        write_json(sp, prev)
        if not refresh:
            continue
        try:
            cost += update_status(pid, projects[pid])
        except Exception as e:
            errors += 1
            log("status failed %s: %s" % (pid, e))
    write_json(cursors_path, cursors)
    write_root_status(projects, note)

    git(PROGRESS, "add", "-A")
    if git(PROGRESS, "diff", "--cached", "--quiet").returncode != 0:
        msg = "progress: %d session(s) → %s" % (done_n, ", ".join(sorted(touched)) or "state")
        git(PROGRESS, "commit", "-q", "-m", msg)
        r = None
        if origin_of(PROGRESS):  # none: the record stays on this machine
            r = git(PROGRESS, "push", "-q", "-u", "origin", "HEAD", timeout=600)
            if r.returncode != 0:
                git(PROGRESS, "pull", "-q", "--rebase")
                r = git(PROGRESS, "push", "-q", "-u", "origin", "HEAD", timeout=600)
        if r is not None and r.returncode != 0:
            log("push failed: %s" % r.stderr.strip()[:300])
            errors += 1
    if refresh:
        touched.clear()
    return cost, errors


def recon_digest(d):
    """Body of a reconstructed session page, without the boilerplate note (its "> " lines) and the metadata table
    (the page's first table: a "|" line, then "|---"), told by their shape, never their words (i18n 2b: chatlog's
    field names in any language, pages of before included); later tables (the commits) stay."""
    lines, out, table_seen, i = read(os.path.join(d, "README.md")).splitlines(), [], False, 0
    while i < len(lines):
        if lines[i].startswith("> "):
            i += 1
            continue
        if not table_seen and lines[i].startswith("|") and i + 1 < len(lines) and lines[i + 1].startswith("|---"):
            table_seen, i = True, i + 2
            while i < len(lines) and lines[i].startswith("|"):
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def build_work(cursors, projects, now, backfill):
    """Everything to process, as (time, kind, payload), oldest first."""
    cut = None if backfill else now - timedelta(days=BOOTSTRAP_DAYS)
    work, groups, waiting = [], {}, 0
    for d in session_dirs():
        meta = read_json(os.path.join(d, "meta.json"), {})
        if not meta.get("session_id"):
            continue
        eps = set(meta.get("entrypoints") or [])
        if eps and eps <= SKIP_ENTRYPOINTS:
            continue
        key = "%s/%s" % (meta.get("host"), meta["session_id"])
        cur = cursors.get(key)
        end = cl.parse_ts(meta.get("end_utc"))
        rel = os.path.relpath(d, LOGS)
        if meta.get("reconstructed"):
            if cur is None and backfill:
                gk = (meta.get("host"), meta.get("cwd") or "", (meta.get("start_local") or "")[:10])
                groups.setdefault(gk, []).append((d, meta, key, rel, end))
            continue
        if cur and cur.get("end") == meta.get("end_utc") and not cur.get("skipped"):
            continue
        if cur and cur.get("skipped") and not backfill:
            continue
        if cur is None and cut and end and end < cut:
            cursors[key] = {"n": 0, "end": None, "skipped": "older than %d days" % BOOTSTRAP_DAYS}
            continue
        start = 0 if (cur or {}).get("skipped") else (cur or {}).get("n", 0)
        recs = load_raw(d)
        pending = []
        for sa, sb in split_segments(recs, start):
            digest, n_user, n_ai, rep = build_digest(recs, sa, sb)
            if n_user + n_ai:
                pending.append((sa, sb, digest, rep))
        if not pending:
            cursors[key] = {"n": len(recs), "end": meta.get("end_utc")}
            continue
        if not any(p[3] for p in pending) and end and now - end < timedelta(minutes=IDLE_MIN):
            waiting += 1
            continue  # still being worked on; wait until it settles
        for i, (sa, sb, digest, rep) in enumerate(pending):
            when = seg_end_time(recs, sa, sb) or end or now
            work.append((when, "chunk", {"meta": meta, "key": key, "rels": [rel], "sa": sa, "sb": sb,
                                         "digest": digest, "report": rep, "final": i == len(pending) - 1,
                                         "end_utc": meta.get("end_utc")}))
    for (host, cwd, day), items in groups.items():
        items.sort(key=lambda x: x[4] or now)
        batch, size = [], 0
        for it in items + [None]:
            text = None if it is None else "#### session %s: %s\n%s" % (
                it[1]["session_id"][:8], it[1].get("title", ""), recon_digest(it[0]))
            if batch and (it is None or size + len(text) > SEG_MAX):
                when = batch[-1][4] or now
                work.append((when, "recon", {"meta": batch[0][1], "keys": [b[2] for b in batch],
                                             "rels": [b[3] for b in batch], "ends": [b[1].get("end_utc") for b in batch],
                                             "digest": "\n\n".join(b[5] for b in batch)}))
                batch, size = [], 0
            if it is not None:
                batch.append(it + (clip(text, SEG_MAX),))
                size += len(text)
    work.sort(key=lambda w: w[0])
    return work, waiting


def run(dry=False, max_n=MAX_PER_RUN, backfill=False):
    try:
        ensure_repos()
    except NoLogsYet:
        if not dry:
            local = read_json(os.path.join(STATE_DIR, "state.json"), {})
            local.update(last_run=datetime.now(TZ).isoformat(timespec="seconds"), last_errors=0)
            write_json(os.path.join(STATE_DIR, "state.json"), local)
        return 0
    cursors_path = os.path.join(PROGRESS, "state", "cursors.json")
    cursors = read_json(cursors_path, {})
    projects = load_projects()
    now = now_utc()
    local = read_json(os.path.join(STATE_DIR, "state.json"), {})
    logs_head = git(LOGS, "rev-parse", "HEAD").stdout.strip()
    if not backfill and not dry and logs_head == local.get("logs_head") and not local.get("waiting"):
        # rule: no new commit in the logs repo (so no new work or /report) and nobody waiting to go idle -> do nothing
        local["last_run"] = datetime.now(TZ).isoformat(timespec="seconds")
        local["last_errors"] = 0
        write_json(os.path.join(STATE_DIR, "state.json"), local)
        return 0
    work, waiting = build_work(cursors, projects, now, backfill)
    total = len(work)
    if dry:
        kinds = {}
        for _, k, _w in work:
            kinds[k] = kinds.get(k, 0) + 1
        print("%d LLM call(s) would be made: %s" % (total, kinds))
        return 0

    calls, cost, touched, errors, blocked = 0, 0.0, {}, 0, set()
    all_touched = set()  # checkpoint() clears `touched`; keep a run-wide count for the log
    for when, kind, w in work:
        if calls >= max_n:
            break
        meta = w["meta"]
        key = w.get("key")
        if key in blocked:
            continue  # an earlier chunk of this session failed; keep order, retry next run
        rule_pid, rule_how = match_project(meta, projects)
        try:
            out, c = summarize_session(meta, w["rels"][0], w["digest"], w.get("report", False),
                                       rule_pid, rule_how, projects, recon=(kind == "recon"))
        except Exception as e:
            errors += 1
            log("summarize failed %s: %s" % (w["rels"][0], e))
            if key:
                blocked.add(key)
            continue
        calls += 1
        cost += c
        tag = words("progress.tag_guessed") if kind == "recon" else (words("progress.tag_report") if w.get("report") else "")
        entries = out.get("entries", [])
        pids = [resolve_project(e.get("project"), projects) for e in entries]
        solo = len(set(p for p in pids if p != MISC)) == 1
        for e, pid in zip(entries, pids):
            if pid not in projects:
                np = e.get("new_project") or {}
                projects[pid] = {"id": pid, "name": np.get("name") or pid, "description": np.get("description", ""),
                                 "remotes": [], "paths": [], "aliases": [], "created": now.isoformat(timespec="seconds")}
            if pid != MISC and solo:
                learn_identity(projects[pid], meta)
            write_json(os.path.join(PROGRESS, "projects", pid, "project.json"), projects[pid])
            write_entry(pid, meta, w["rels"], e, tag, when)
            append(os.path.join(PROGRESS, "sessions", when.astimezone(TZ).strftime("%Y-%m") + ".jsonl"),
                   json.dumps({"time": when.isoformat(timespec="seconds"), "host": meta.get("host"),
                               "sessions": [os.path.basename(r)[-8:] for r in w["rels"]], "project": pid,
                               "method": rule_how if rule_pid == pid else "llm", "confidence": e.get("confidence"),
                               "why": e.get("why_project"), "kind": kind,
                               "records": [w.get("sa"), w.get("sb")] if kind == "chunk" else None,
                               "logs": w["rels"]}, ensure_ascii=False) + "\n")
            all_touched.add(pid)
            t = touched.setdefault(pid, {"hosts": set(), "last": when})
            t["hosts"].add(meta.get("host"))
            t["last"] = max(t["last"], when)
        if kind == "chunk":
            cursors[key] = {"n": w["sb"], "end": w["end_utc"] if w["final"] else None}
        else:
            for k2, end2 in zip(w["keys"], w["ends"]):
                cursors[k2] = {"n": 0, "end": end2, "recon": True}
        if calls % CHECKPOINT == 0:  # publish progress as we go
            note = words("progress.sorting_past", calls=calls, total=total) if backfill else ""
            c2, e2 = checkpoint(touched, projects, cursors, cursors_path, calls, refresh=not backfill, note=note)
            cost += c2
            errors += e2

    if calls:
        c2, e2 = checkpoint(touched, projects, cursors, cursors_path, calls)
        cost += c2
        errors += e2
    else:
        # nothing filed: keep cursor bookkeeping locally, it rides along with the next real commit
        write_json(cursors_path, cursors)
    st = read_json(os.path.join(STATE_DIR, "state.json"), {})
    st.update(logs_head=logs_head, waiting=waiting + max(0, total - calls),
              last_run=datetime.now(TZ).isoformat(timespec="seconds"), last_processed=calls,
              total_cost_usd=round(st.get("total_cost_usd", 0) + cost, 4), last_errors=errors)
    write_json(os.path.join(STATE_DIR, "state.json"), st)
    if calls or errors:
        log("run: %d call(s), %d project(s), $%.3f, %d error(s)%s" % (calls, len(all_touched), cost, errors,
                                                                    " [backfill]" if backfill else ""))
    return 1 if errors else 0


def run_noted(dry=False, max_n=MAX_PER_RUN, backfill=False):
    """run(), with a round that stops on an error noted in state.json ("last_failed": when, and its last line) for
    doctor, which otherwise saw only "not run yet" while every round failed (2026-10-15). A round that ends clears it."""
    path = os.path.join(STATE_DIR, "state.json")
    try:
        rc = run(dry, max_n, backfill)
    except BaseException as e:
        if isinstance(e, KeyboardInterrupt) or (isinstance(e, SystemExit) and not isinstance(e.code, str) and not e.code):
            raise
        why = str(e.code if isinstance(e, SystemExit) else e) or type(e).__name__
        st = read_json(path, {})
        st["last_failed"] = {"at": datetime.now(TZ).isoformat(timespec="seconds"),
                             "why": clip(why.strip().splitlines()[-1] if why.strip() else why, 300, words("progress.cut"))}
        write_json(path, st)
        raise
    st = read_json(path, {})
    if not dry and "last_failed" in st:
        del st["last_failed"]
        write_json(path, st)
    return rc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--max", type=int, default=MAX_PER_RUN)
    r.add_argument("--backfill", action="store_true", help="also process everything older than %d days and reconstructed history" % BOOTSTRAP_DAYS)
    sub.add_parser("status")
    a = ap.parse_args()
    if a.cmd == "run":
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(os.path.join(STATE_DIR, "lock"), "w") as lf:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return 0  # previous run still going
            return run_noted(a.dry_run, a.max, a.backfill)
    if a.cmd == "status":
        print(json.dumps(read_json(os.path.join(STATE_DIR, "state.json"), {}), ensure_ascii=False, indent=1))
        print("".join(read(os.path.join(STATE_DIR, "progress.log")).splitlines(True)[-8:]))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
