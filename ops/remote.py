#!/usr/bin/env python3
"""Where this installation's private data is backed up, and that it never goes anywhere public (C-25).

  python3 ops/remote.py check URL [--for NAME]   the checks below, nothing written; exit 0 when they all pass
  python3 ops/remote.py set NAME URL [--replace] check, then write it down, give the repo its origin, put the
                                                 pre-push hook in and push once; --replace: an origin or setting
                                                 that says another URL is changed (else it is left and said)
  python3 ops/remote.py status [--json]          each one: its folder, its remote, the hook, commits not pushed, the
                                                 last push seen, what the last check said
  python3 ops/remote.py hook NAME                put in (or refresh) the pre-push hook of that repo
  python3 ops/remote.py pre-push REMOTE URL      what the hook runs: exit 10 (no push) when anyone can read URL
                                                 or it is the engine's; any other failure lets the push go

NAME: instance (the instance repo itself), logs (chatlog's, sync.dirs.chatlog.remote), progress
(sync.dirs.progress.remote), planner (the secretary's folder, sync.dirs.planner.remote), or plugin:<plugin>/<data>
(C-61 E4: a data folder an external plugin on here declares in its plugin.json, sync.dirs.<plugin>/<data>.remote;
a folder that is not a git repo yet is made one, 700, when it is set).

The checks (all must pass before anything is written):
- no user, password or token in an https (or any but ssh://) URL: GitHub takes a token as the user alone, and
  the URL is written into the settings and goes into git;
- not the engine: not the URL of any of the engine's remotes (the engine is public);
- nobody reads it anonymously: `git ls-remote` with no credentials at all (an empty HOME, no helper, no prompt),
  the URL turned into https first (git@host:o/r and ssh:// too); on github.com also the API without a token. Read
  that way: public, refused. Asked for a login or not found: private. Not reachable that way (offline, a host
  only reached over SSH): cannot tell, which is no refusal (owner 2026-10-16: only what is known to be public is
  stopped; doctor says it could not be told);
- empty, or holding this kind of data already (an instance has plugins.json or machines.json at its top ...), and
  never an engine's tree: data is not pushed into some other repo;
- reachable the way cron reaches it (a bare environment, ssh in BatchMode), so the 15-minute pushes go through.
The pre-push hook checks the second one again before every push, whoever pushes (the sync, chatlog, progress, the
secretary, a person); its answer is kept an hour, except "public", which is asked again every time. A push it
stops is written to the alerts (doctor shows it). Known limit (manager 2026-10-16): a repo made public after a
"private" or "cannot tell" answer is still pushed to for up to that hour.

  python3 ops/remote.py attach NAME [URL FOLDER]   what the plugins run on a repo already there (chatlog's install, progress, the
                                      secretary's folder): its setting given as origin when it has none (checked
                                      first), the hook put in; an origin that says another URL is left and said
  python3 ops/remote.py clone NAME URL FOLDER     what they run on a new machine before that: URL cloned into FOLDER
                                      only when it passes the checks (else nothing cloned, said in the alerts);
                                      a remote whose HEAD names no branch: its main, or its only branch, checked
                                      out (C-43); several and no main, or none: said, nothing guessed
Standard library, Python 3.8.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
sys.path.insert(0, ENGINE)
from altention import config, text as alt_text  # noqa: E402

NAMES = {"instance": None, "logs": "chatlog", "progress": "progress", "planner": "planner"}  # -> sync.dirs.<key>
LABEL_KEYS = {"instance": "remote.label_instance", "logs": "remote.label_logs", "progress": "remote.label_progress",
              "planner": "remote.label_planner"}


def __getattr__(name):
    """LABELS ({name: words}, read by ops/install.py, ops/setup.py): looked up when read, in the language of then."""
    if name == "LABELS":
        return {n: alt_text.t(k) for n, k in LABEL_KEYS.items()}
    raise AttributeError(name)


PLUGIN_NAME = re.compile(r"^plugin:([a-z][a-z0-9-]*)/([A-Za-z0-9_-]+)$")  # C-61 E4: an external plugin's data


def plugin_data(private_only=False):
    """[(name, folder, private, plugin)]: the data folders the external plugins on here declare (plugin.json "data"),
    named plugin:<plugin>/<data>; a data name that cannot be one is left out. [] when the plugins cannot be read."""
    from altention import plugin
    try:
        rows, _ = plugin.on_this_machine()
    except Exception:
        return []
    out = []
    for n, f, d, where, _ in rows:
        if where != "on" or d is None or not plugin.external(f):
            continue
        for item in d.get("data") or []:
            name = "plugin:%s/%s" % (n, item.get("name"))
            if not PLUGIN_NAME.match(name) or (private_only and not item.get("private")):
                continue
            try:
                out.append((name, plugin.expand(item["path"], f), bool(item.get("private")), n))
            except Exception:  # a setting it names is not there: not this machine's
                continue
    return out


def known(name):
    return name in NAMES or bool(PLUGIN_NAME.match(name or ""))


def key_for(name):
    """sync.dirs.<this>: the setting's key of `name` (None for the instance)."""
    m = PLUGIN_NAME.match(name or "")
    return "%s/%s" % m.groups() if m else NAMES.get(name)


def label(name):
    m = PLUGIN_NAME.match(name or "")
    return alt_text.t("remote.label_plugin_data", plugin=m.group(1), data=m.group(2)) if m else alt_text.t(LABEL_KEYS[name])
ON_MAIN = ("logs", "progress")  # their plugins put the clone on main (`checkout -B main`) and push it there
HOOK_MARK = "# altention pre-push (ops/remote.py)"
KEEP = 3600            # seconds a check's answer is kept for the hook (never "public": asked again every time)
NET_TIMEOUT = 30
GITHUB_API = "https://api.github.com"
# git's words (LC_ALL=C) for "this needs a login" or "no such repo for you": private as far as anyone can tell
PRIVATE_WORDS = re.compile(r"could not read Username|could not read Password|terminal prompts disabled|Authentication "
                           r"failed|Repository not found|repository '.*' not found|not found|HTTP 40[134]|returned error: "
                           r"40[134]|Permission denied|access denied|denied to", re.I)


def state_dir():
    return os.path.expanduser("~/.local/state/altention")


def checks_path():
    return os.path.join(state_dir(), "remote-checks.json")


# what git sets for the repo at hand (`git rev-parse --local-env-vars`): a hook gets GIT_DIR from a push made in a
# linked worktree or with --git-dir, and every git command here would read that repo instead of the one named
# (the data repo taken for the engine, its push stopped: review of cbc6d25)
GIT_LOCAL_ENV = ("GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                 "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
                 "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE",
                 "GIT_COMMON_DIR")
STOP = 10  # pre-push's exit status for a push it stops; any other failure of this file lets the push go (the hook)


def run(cmd, env=None, timeout=NET_TIMEOUT, cwd=None):
    env = dict(os.environ if env is None else env)
    for name in GIT_LOCAL_ENV:
        env.pop(name, None)
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                              env=env, timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timeout after %ds" % timeout)
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", str(e))


BOILERPLATE = ("Please make sure you have the correct access rights", "and the repository exists.")


def said(r):
    """What git said, in one line that names the cause: every line but git's two of boilerplate after an SSH
    failure (once only the last one was kept: "and the repository exists."), or the exit status."""
    lines = [l.strip() for l in (r.stderr or "").splitlines() if l.strip() and l.strip() not in BOILERPLATE]
    return " / ".join(lines)[:240] if lines else "rc=%d" % r.returncode


def git(path, *args, timeout=NET_TIMEOUT):
    return run(["git", "-C", path] + list(args), timeout=timeout)


# ---------------------------------------------------------------- what a URL is

def is_local(url):
    return url.startswith(("/", "~", "./", "../", "file://")) or (os.sep in url and ":" not in url)


def parts(url):
    """(host, path) of a URL, lower case, without user, port, ".git" or slashes at the ends; a local path: ("",
    its real path). Two spellings of one repo come out the same."""
    url = url.strip()
    if is_local(url):
        path = url[len("file://"):] if url.startswith("file://") else url
        return "", os.path.realpath(os.path.expanduser(path)).rstrip("/")
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d*)?(/.*)?$", url, re.I)
    if not m:
        m = re.match(r"^(?:[^@/]+@)?([^/:]+):(.*)$", url)  # scp-like: git@host:owner/repo
    if not m:
        return "", url
    host, path = m.group(1).lower(), (m.group(2) or "").strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return host, path.strip("/").lower()


def same_repo(a, b):
    return parts(a) == parts(b)


def anonymous_form(url):
    """(the URL as anyone would read it, how it was made): https for ssh and scp-like ones, no user or password
    in it; ("", "local") for a path on this machine."""
    if is_local(url):
        return "", "local"
    m = re.match(r"^(https?|git)://(?:[^@/]*@)?(.*)$", url, re.I)
    if m:
        return "%s://%s" % (m.group(1).lower(), m.group(2)), "as-is"
    host, path = parts(url)
    m = re.match(r"^(?:[^@/]+@)?([^/:]+):(.*)$", url) if "://" not in url else None
    raw = (m.group(2) if m else re.sub(r"^[a-z+]+://(?:[^@/]*@)?[^/]+/", "", url, flags=re.I)).strip("/")
    return "https://%s/%s" % (host, raw), "from-ssh"


# ---------------------------------------------------------------- the checks

def anonymous(url):
    """("public" | "private" | "unknown", why): can anyone at all read this repo?"""
    target, how = anonymous_form(url)
    if how == "local":
        return "private", alt_text.t("remote.local_path")
    home = tempfile.mkdtemp(prefix="alt-anon-")
    try:
        env = {"PATH": os.environ.get("PATH") or "/usr/bin:/bin", "HOME": home, "GIT_TERMINAL_PROMPT": "0",
               "GIT_ASKPASS": "/bin/false", "SSH_ASKPASS": "/bin/false", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C", "LANG": "C",
               "GIT_CEILING_DIRECTORIES": os.path.dirname(home)}
        # run in the empty HOME, never in the repo at hand: its own .git/config (url.*.insteadOf, http.extraheader)
        # would lend this read a login (the hook runs inside the data repo)
        r = run(["git", "-c", "credential.helper=", "ls-remote", "--", target], env=env, cwd=home)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    if r.returncode == 0:
        verdict, why = "public", alt_text.t("remote.public_read", target=target)
    elif PRIVATE_WORDS.search(r.stderr or ""):
        verdict, why = "private", alt_text.t("remote.private_read", said=said(r))
    else:
        verdict, why = "unknown", alt_text.t("remote.cannot_tell", target=target, said=said(r))
        if how == "from-ssh":
            why += alt_text.t("remote.ssh_only")
    host, path = parts(url)
    if host == "github.com" and path.count("/") == 1:
        api = github_public(path)
        if api == "public":
            return "public", alt_text.t("remote.github_public", path=path)
        if api == "private" and verdict == "unknown":
            return "private", alt_text.t("remote.github_private", path=path)
    return verdict, why


def github_public(owner_repo):
    """"public" (200), "private" (404: not there or not for everyone), "" when GitHub could not be asked."""
    try:
        req = urllib.request.Request("%s/repos/%s" % (GITHUB_API, owner_repo), headers={"Accept": "application/vnd.github+json",
                                                                       "User-Agent": "altention-remote-check"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return "public" if r.status == 200 else ""
    except urllib.error.HTTPError as e:
        return "private" if e.code == 404 else ""
    except (OSError, ValueError):
        return ""


def engine_urls():
    r = git(ENGINE, "remote", "-v", timeout=20)
    # "<name>\t<url> (fetch)": cut at the tab and the last " (", a folder with a space in its name kept whole
    return sorted(set(line.split("\t", 1)[1].rsplit(" (", 1)[0] for line in r.stdout.splitlines() if "\t" in line))


def cron_env():
    return {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": os.path.expanduser("~"), "LANG": "C", "LC_ALL": "C",
            "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=10"}


KINDS = {  # what a repo of each kind holds (any one of these paths): checked when it is not empty; the key of its words
    "instance": (re.compile(r"^(plugins\.json|machines\.json)$"), "remote.kind_instance"),
    "logs": (re.compile(r"(^|/)(meta\.json|raw\.jsonl|raw\.part-\d+\.jsonl)$"), "remote.kind_logs"),
    "progress": (re.compile(r"^(STATUS\.md|projects/)"), "remote.kind_progress"),
    "planner": (re.compile(r"^(plan\.md|reminders\.json|CLAUDE\.md)$"), "remote.kind_planner"),
}
ENGINE_TREE = re.compile(r"^(altention/sync\.py|ops/doctor\.py)$")


def tree_of(url):
    """(file names at the tip of the remote's default branch, problem): [] for an empty repo; read with this
    user's own credentials, only the trees fetched (no file contents)."""
    r = run(["git", "ls-remote", "--symref", "--", url, "HEAD"], timeout=60)
    if r.returncode != 0:
        return None, alt_text.t("remote.unreadable", said=said(r))
    heads = run(["git", "ls-remote", "--heads", "--", url], timeout=60)
    if not r.stdout.strip() and not heads.stdout.strip():
        return [], None
    work = tempfile.mkdtemp(prefix="alt-tree-")
    try:
        run(["git", "init", "-q", "--bare", work])
        run(["git", "-C", work, "remote", "add", "src", url])  # named: a partial fetch needs a remote's name
        ref = "HEAD" if r.stdout.strip() else heads.stdout.split()[1]
        f = run(["git", "-C", work, "fetch", "-q", "--depth", "1", "--filter=blob:none", "src", ref], timeout=600)
        if f.returncode != 0:
            return None, alt_text.t("remote.unfetchable", said=said(f))
        t = run(["git", "-C", work, "ls-tree", "-r", "--name-only", "FETCH_HEAD"], timeout=120)
        return t.stdout.splitlines(), None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check(url, name=None):
    """[(item, "ok" | "no" | "unsure", text)], in the order they are asked; a "no" stops the ones after it that
    need the network."""
    if re.match(r"^(?!ssh://)[a-z][a-z0-9+.-]*://[^/@]+@", url.strip(), re.I):  # https://<token>@host works too
        return [("secret", "no", alt_text.t("remote.url_has_secret"))]
    out = []
    eng = [u for u in engine_urls() if same_repo(u, url)]
    out.append(("engine", "no" if eng else "ok", alt_text.t("remote.is_engine_repo", url=eng[0]) if eng
                else alt_text.t("remote.not_engine_repo")))
    if eng:
        return out
    verdict, why = anonymous(url)
    out.append(("anonymous", {"public": "no", "private": "ok", "unknown": "unsure"}[verdict],
                (alt_text.t("remote.repo_public", why=why)) if verdict == "public" else why))
    remember(url, verdict, why)
    if verdict == "public":
        return out
    files, problem = tree_of(url)
    if files is None:
        out.append(("content", "no", alt_text.t("remote.no_access", problem=problem)))
        return out
    if any(ENGINE_TREE.match(f) for f in files):
        out.append(("content", "no", alt_text.t("remote.holds_engine")))
    elif not files:
        out.append(("content", "ok", alt_text.t("remote.empty")))
    elif name in KINDS:
        pattern, words = KINDS[name][0], alt_text.t(KINDS[name][1])
        out.append(("content", "ok", alt_text.t("remote.has_data", label=label(name))) if any(pattern.search(f) for f in files) else
                   ("content", "no", alt_text.t("remote.not_this_kind", label=label(name), words=words)))
    else:
        out.append(("content", "unsure", alt_text.t("remote.not_empty_unchecked")))
    if out[-1][1] == "no":
        return out
    r = run(["git", "ls-remote", "--", url], env=cron_env(), timeout=60)
    out.append(("cron", "ok", alt_text.t("remote.cron_ok")) if r.returncode == 0 else
               ("cron", "no", alt_text.t("remote.cron_unreachable", said=said(r))))
    return out


def passed(results):
    return all(s != "no" for _, s, _ in results)


# ---------------------------------------------------------------- the hook's memory

def read_checks():
    try:
        with open(checks_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def key_of(url):
    host, path = parts(url)
    return "%s/%s" % (host, path)


def remember(url, verdict, why):
    d = read_checks()
    d[key_of(url)] = {"at": time.time(), "verdict": verdict, "why": why, "url": url}
    try:
        os.makedirs(state_dir(), exist_ok=True)
        tmp = checks_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, checks_path())
    except OSError:
        pass


def recent(url):
    """The last answer for this URL when it is under KEEP old and not "public", else None."""
    e = read_checks().get(key_of(url))
    if not isinstance(e, dict) or e.get("verdict") not in ("private", "unknown"):
        return None
    at = e.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool) or not 0 <= time.time() - at < KEEP:
        return None
    return e["verdict"], e.get("why") or ""


def alert(kind, text):
    try:
        from altention import update
        update.alert("remote", kind, text)
    except Exception:
        pass


def pre_push(remote, url):
    """0: let the push go; STOP: stopped (anyone can read it, or it is the engine's repo)."""
    eng = [u for u in engine_urls() if same_repo(u, url)]
    if eng:  # the hook lives only in the data repos: one of them pointed at the engine's repo
        say = alt_text.t("remote.push_stopped_engine", remote=remote, url=url)
        print("altention：" + say, file=sys.stderr)  # i18n: keep (altention/sync.py strips this prefix off the hook's stderr)
        alert("engine-url", alt_text.t("remote.alert_line", repo=pushing_repo(), say=say))
        return STOP
    kept = recent(url)
    verdict, why = kept if kept else anonymous(url)
    if not kept:
        remember(url, verdict, why)
    if verdict == "public":
        say = alt_text.t("remote.push_stopped_public", remote=remote, url=url)
        print("altention：" + say, file=sys.stderr)  # i18n: keep (altention/sync.py strips this prefix off the hook's stderr)
        alert("public", alt_text.t("remote.alert_line", repo=pushing_repo(), say=say))
        return STOP
    return 0


def pushing_repo():
    """The repo being pushed, for the alerts: read with the variables git gave the hook (GIT_DIR=<abs> git push
    from /tmp: its work tree, not the folder the push was typed in; review of d1d71c8)."""
    try:
        r = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           universal_newlines=True, timeout=20, stdin=subprocess.DEVNULL)
        d = r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        d = ""
    return repo_of_git_dir(d, os.environ.get("GIT_WORK_TREE")) or os.getcwd()


def repo_of_git_dir(d, work_tree=None):
    """<repo>/.git -> <repo>; <repo>/.git/worktrees/<name> -> that worktree (its gitdir file); else the git dir."""
    if work_tree:
        return os.path.abspath(work_tree)
    if not d:
        return ""
    if os.path.basename(d) == ".git":
        return os.path.dirname(d)
    try:
        with open(os.path.join(d, "gitdir"), encoding="utf-8") as f:
            linked = f.read().strip()
        if os.path.basename(linked) == ".git":
            return os.path.dirname(linked)
    except OSError:
        pass
    return d


# ---------------------------------------------------------------- the four folders

def folder_of(name):
    """Where that one lives on this machine (it may not be there yet); None for the instance when there is none, and
    for a plugin's data when that plugin is not on here."""
    if name == "instance":
        return config.instance_dir()
    if PLUGIN_NAME.match(name or ""):
        return next((f for n, f, _p, _pl in plugin_data() if n == name), None)
    data = os.environ.get("ALT_DATA") or os.path.join(config.root(), "data")
    if name == "logs":
        return os.path.expanduser(os.environ.get("CHATLOG_REPO") or os.path.join(data, "logs"))
    if name == "progress":
        return os.path.join(os.path.expanduser(os.environ.get("PROGRESS_WORK") or data), "progress")
    value = config.setting("planner.folder")
    if isinstance(value, str) and value.strip():
        return os.path.expanduser(value.strip())
    return os.path.join(os.path.expanduser(data), "planner")


def own_repo(path):
    """A git repo of its own at `path` (not a folder inside another one: a plugin's data under some repo)."""
    if not is_repo(path):
        return False
    top = git(path, "rev-parse", "--show-toplevel", timeout=20).stdout.strip()
    return bool(top) and os.path.realpath(top) == os.path.realpath(path)


def is_repo(path):
    return bool(path) and os.path.isdir(path) and git(path, "rev-parse", "--git-dir", timeout=20).returncode == 0


def origin(path):
    r = git(path, "remote", "get-url", "origin", timeout=20)
    return r.stdout.strip() if r.returncode == 0 else ""


def hook_path(path):
    r = git(path, "rev-parse", "--git-path", "hooks", timeout=20)
    hooks = r.stdout.strip()
    return os.path.join(hooks if os.path.isabs(hooks) else os.path.join(path, hooks), "pre-push")


def hook_text():
    """The hook: stops a push only when remote.py says so (STOP); remote.py gone or failing (it cannot be
    imported, it raised) lets the push go, said on stderr and in the alerts (manager 2026-10-16: a fault here never
    stops the owner's backups)."""
    return ("#!/bin/sh\n%s: never push to a repo anyone can read (C-25)\n"
            "r=%s\n"
            "told() {\n"
            "  echo \"altention pre-push: $1, this push was not checked\" >&2\n"
            "  a=\"$HOME/.local/state/altention\"\n"
            "  d=$(git rev-parse --absolute-git-dir 2>/dev/null)\n"
            "  if [ -n \"$GIT_WORK_TREE\" ]; then d=\"$GIT_WORK_TREE\"\n"
            "  elif [ \"${d##*/}\" = .git ]; then d=\"${d%%/.git}\"\n"
            "  elif [ -f \"$d/gitdir\" ]; then d=$(dirname \"$(cat \"$d/gitdir\")\")\n"
            "  fi\n"
            "  mkdir -p \"$a\" 2>/dev/null && printf '%%s\\tremote\\thook-broken\\t%%s\\n' \"$(date +%%Y-%%m-%%dT%%H:%%M:%%S%%z)\" \\\n"
            "    \"${d:-$(pwd)}：pre-push 沒有檢查就放行（$1）\" >> \"$a/alerts\" 2>/dev/null\n"  # i18n: keep (manager on 3i, 2B: put_hook knows the hook by its exact text, so words in the installation's language would rewrite every repo's hook on a language change; the kind hook-broken already says what happened)
            "  exit 0\n"
            "}\n"
            "[ -f \"$r\" ] || told \"$r is gone\"\n"
            "python3 \"$r\" pre-push \"$1\" \"$2\"\n"
            "rc=$?\n"
            "[ \"$rc\" = 0 ] && exit 0\n"
            "[ \"$rc\" = %d ] && exit 1\n"
            "told \"$r failed (exit $rc)\"\n" % (HOOK_MARK, shlex.quote(os.path.join(ENGINE, "ops", "remote.py")), STOP))


def own_hooks(path):
    """This repo's own hooks folder (<common git dir>/hooks), whatever core.hooksPath says."""
    r = git(path, "rev-parse", "--git-common-dir", timeout=20)
    d = r.stdout.strip()
    return os.path.realpath(os.path.join(d if os.path.isabs(d) else os.path.join(path, d), "hooks"))


def put_hook(path):
    """(ok, text): our pre-push hook in this repo; another one already there is left as it is and said. Hooks
    taken from elsewhere (core.hooksPath: often a folder every repo of this user shares, where ours would check
    every push of every repo, the engine's own among them; or the repo's own, such as husky's) get nothing."""
    hp = hook_path(path)
    if os.path.realpath(os.path.dirname(hp)) != own_hooks(path):
        return False, (alt_text.t("remote.hook_elsewhere", path=path, hooks=os.path.dirname(hp)))
    try:
        with open(hp, encoding="utf-8", errors="replace") as f:
            there = f.read()
    except OSError:
        there = None
    if there is not None and HOOK_MARK not in there:
        return False, alt_text.t("remote.hook_other", path=path, hp=hp)
    if there == hook_text():
        return True, alt_text.t("remote.hook_there")
    os.makedirs(os.path.dirname(hp), exist_ok=True)
    tmp = hp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(hook_text())
    os.chmod(tmp, 0o755)
    os.replace(tmp, hp)
    return True, alt_text.t("remote.hook_put")


def has_hook(path):
    try:
        with open(hook_path(path), encoding="utf-8", errors="replace") as f:
            return HOOK_MARK in f.read()
    except OSError:
        return False


def write_setting(key, url):
    """sync.dirs.<key>.remote = url in the instance's plugins.json, every other byte of meaning kept."""
    path = os.path.join(config.instance_dir(), "plugins.json")
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict):
        raise ValueError(alt_text.t("remote.settings_not_object"))
    node = d.setdefault("sync", {})
    node = node.setdefault("dirs", {}) if isinstance(node, dict) else None
    node = node.setdefault(key, {}) if isinstance(node, dict) else None
    if not isinstance(node, dict):
        raise ValueError(alt_text.t("remote.dir_not_object", dir=key))
    node["remote"] = url
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)


def set_remote(name, url, replace=False, say=print):
    """0 when it is set (and pushed, if there was anything to push); 1 when a check or a step stopped it."""
    results = check(url, name)
    for item, status, text in results:
        say("  %s %s" % ({"ok": "✓", "no": "✗", "unsure": "?"}[status], text))
    if not passed(results):
        say(alt_text.t("remote.not_set", label=label(name)))
        return 1
    if PLUGIN_NAME.match(name) and folder_of(name) is None:
        say(alt_text.t("remote.no_plugin_data", data=name[len("plugin:"):]))
        return 1
    if name != "instance":
        if not config.instance_dir():
            say(alt_text.t("remote.no_instance", label=label(name)))
            return 1
        before = config.setting("sync.dirs.%s.remote" % key_for(name))
        if before and not same_repo(before, url) and not replace:
            say(alt_text.t("remote.setting_differs", dir=key_for(name), before=before, url=url))
            return 1
        if before != url:
            write_setting(key_for(name), url)
            say(alt_text.t("remote.setting_written", dir=key_for(name)))
    path = folder_of(name)
    if PLUGIN_NAME.match(name) and path and not own_repo(path):  # C-61 E4: the plugin made a folder, not a repo
        os.makedirs(path, mode=0o700, exist_ok=True)
        os.chmod(path, 0o700)
        r = git(path, "init", "-q", "-b", "main", timeout=20)
        if r.returncode != 0:
            say(alt_text.t("remote.init_failed", path=path, said=said(r)))
            return 1
        say(alt_text.t("remote.init_done", path=path))
    if not is_repo(path):
        say(alt_text.t("remote.not_repo_yet", path=path, next=alt_text.t("remote.attached_on_install") if name != "instance" else alt_text.t("remote.make_instance_first")))
        return 0 if name != "instance" else 1
    from altention import sync
    try:
        with sync.locked(sync.Repo(path)):
            now = origin(path)
            if now and not same_repo(now, url) and not replace:
                say(alt_text.t("remote.origin_differs", path=path, now=now, url=url))
                return 1
            if not now:
                git(path, "remote", "add", "origin", url, timeout=20)
            elif now != url:
                git(path, "remote", "set-url", "origin", url, timeout=20)
            ok, text = put_hook(path)
            say(("✓ " if ok else "⚠ ") + text)
            if git(path, "rev-parse", "-q", "--verify", "HEAD", timeout=20).returncode != 0:
                say(alt_text.t("remote.no_commit"))
                return 0
            branch = git(path, "symbolic-ref", "--short", "HEAD", timeout=20).stdout.strip() or "main"
            r = git(path, "push", "-q", "-u", "origin", "HEAD:%s" % branch, timeout=600)
            if r.returncode != 0:
                say(alt_text.t("remote.first_push_failed", said=said(r)))
                return 1
            git(path, "branch", "--set-upstream-to=origin/%s" % branch, branch, timeout=20)
            say(alt_text.t("remote.pushed", branch=branch, url=url))
    except sync.Busy as e:
        say(alt_text.t("remote.sync_busy", e=e))
        return 1
    return 0


def attach(name, url=None, path=None):
    """(what, text) for a repo of `name` already on this machine, as the plugins find it (`url`, `path`: what the
    plugin itself worked out, its own environment overrides included; else the setting and folder_of):
    "set"      it had no origin; its setting (sync.dirs.<key>.remote) passed check() and is its origin now;
    "same"     its origin is the setting already (or, without a setting, whatever it has: left);
    "none"     no repo there, or neither an origin nor a setting: nothing to do;
    "differs"  its origin says another URL than the setting: left as it is, written to the alerts;
    "refused"  the setting did not pass check(): no origin added, written to the alerts.
    The pre-push hook is put in whenever the repo has an origin. No lock taken: a plugin may hold its own."""
    path = path or folder_of(name)
    if not is_repo(path):
        return "none", alt_text.t("remote.not_repo", path=path)
    if url is None:
        url = (config.setting("sync.dirs.%s.remote" % key_for(name)) or "") if key_for(name) else ""
    now = origin(path)
    if not url and not now:
        return "none", alt_text.t("remote.no_remote", path=path)
    if url and now and not same_repo(now, url):
        text = alt_text.t("remote.origin_not_setting", path=path, now=now, dir=key_for(name), url=url, name=name)
        alert("origin-differs", text)
        return "differs", text
    what = "same"
    if url and not now:
        results = check(url, name)
        if not passed(results):
            text = alt_text.t("remote.attach_refused", path=path, url=url, why=alt_text.t("text.clause_sep").join(t for _i, st, t in results if st == "no"))
            alert("attach-refused", text)
            return "refused", text
        r = git(path, "remote", "add", "origin", url, timeout=20)
        if r.returncode != 0:
            return "refused", alt_text.t("remote.origin_add_failed", path=path, said=said(r))
        what = "set"
    ok, hook = put_hook(path)
    return what, (alt_text.t("remote.attached", url=url) if what == "set" else "") + hook


def clone(name, url, path):
    """(ok, text): url cloned into path (missing or empty) only when check() passes it, the way attach() gives an
    origin (review of d1d71c8: a setting pointing at another data repo was cloned and given as origin unchecked);
    refused: nothing cloned, written to the alerts. No lock taken (attach)."""
    results = check(url, name)
    if not passed(results):
        text = alt_text.t("remote.clone_refused", path=path, url=url, why=alt_text.t("text.clause_sep").join(t for _i, st, t in results if st == "no"))
        alert("clone-refused", text)
        return False, text
    r = run(["git", "clone", "-q", "--", url, path], timeout=1800)
    if r.returncode != 0:
        return False, alt_text.t("remote.clone_failed", path=path, url=url, said=said(r))
    branch, have = checkout_backup(path)
    if branch and branch != "main" and name in ON_MAIN:
        return True, alt_text.t("remote.cloned_other_branch", url=url, branch=branch)
    if branch:
        return True, alt_text.t("remote.cloned", url=url, branch=branch)
    if have:
        return True, alt_text.t("remote.cloned_no_branch", url=url, branches=alt_text.items(have))
    return True, alt_text.t("remote.cloned_empty", url=url)
def checkout_backup(path):
    """(the branch a fresh clone is on with the backup's commits, or None; the remote's branches). A remote whose
    HEAD names a branch it does not have (a bare repo made by `git init --bare` says master; the data is on main:
    #code-review of bc09467, C-43) leaves the clone on an empty branch: then its main, or its only branch, is checked
    out tracking origin; several and no main: None (said, not guessed). Run again on that clone: the same answer."""
    def git_(*args):
        return git(path, *args, timeout=60)
    if git_("rev-parse", "-q", "--verify", "HEAD").returncode == 0:
        return git_("symbolic-ref", "--short", "-q", "HEAD").stdout.strip() or "HEAD", []
    have = remote_branches(path)
    pick = "main" if "main" in have else (have[0] if len(have) == 1 else None)
    if pick is None or git_("checkout", "-q", "-B", pick, "--track", "origin/%s" % pick).returncode != 0:
        return None, have
    return pick, have


def last_push(path):
    """When the upstream's ref here last moved (a push or a fetch that saw ours), or None."""
    r = git(path, "log", "-g", "-1", "--format=%ct", "@{u}", timeout=20)
    s = r.stdout.strip()
    return int(s) if r.returncode == 0 and s.isdigit() else None


def status():
    rows = []
    private = dict((n, p) for n, _f, p, _pl in plugin_data())
    for name in list(NAMES) + sorted(private):
        try:
            path = folder_of(name)
        except Exception as e:
            rows.append({"name": name, "error": "%s: %s" % (type(e).__name__, e)})
            continue
        row = {"name": name, "folder": path, "repo": is_repo(path)}
        if name in private:
            row["private"] = private[name]
        if name != "instance":
            try:
                row["setting"] = config.setting("sync.dirs.%s.remote" % key_for(name)) or ""
            except Exception:
                row["setting"] = ""
        if row["repo"]:
            row["origin"] = origin(path)
            row["hook"] = has_hook(path)
            ahead = git(path, "rev-list", "--count", "@{u}..HEAD", timeout=20)
            row["ahead"] = int(ahead.stdout.strip()) if ahead.returncode == 0 and ahead.stdout.strip().isdigit() else None
            row["last_push"] = last_push(path)
            row["branch"] = git(path, "symbolic-ref", "--short", "-q", "HEAD", timeout=20).stdout.strip()
            row["remote_branches"] = remote_branches(path)
            e = read_checks().get(key_of(row["origin"])) if row["origin"] else None
            row["check"] = {k: e.get(k) for k in ("verdict", "why", "at")} if isinstance(e, dict) else None
        rows.append(row)
    return rows


def remote_branches(path):
    """The origin's branches as this clone last saw them (refs/remotes/origin, its HEAD left out)."""
    out = git(path, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin", timeout=20).stdout.split()
    return [b[len("origin/"):] for b in out if b.startswith("origin/") and b != "origin/HEAD"]


def other_branches(row):
    """C-43: a backup cloned from a remote whose only branch was not main, by a plugin that keeps it on main: the
    branches it had, said beside the main pushed since, so that the second branch there is not a riddle."""
    if row.get("name") not in ON_MAIN or row.get("branch") != "main":
        return []
    return [b for b in row.get("remote_branches") or [] if b != "main"]


def show(rows):
    for row in rows:
        name_ = label(row["name"])
        if row.get("error"):
            print(alt_text.t("remote.status_error", name=name_, error=row["error"]))
            continue
        if not row["repo"]:
            print(alt_text.t("remote.status_not_repo", name=name_, folder=row["folder"], setting=alt_text.t("remote.status_setting", setting=row["setting"]) if row.get("setting") else ""))
            continue
        if not row["origin"]:
            print(alt_text.t("remote.status_no_remote", name=name_, folder=row["folder"]))
            continue
        bits = [alt_text.t("remote.status_origin", origin=row["origin"]), "hook %s" % (alt_text.t("remote.status_hook_in") if row["hook"] else alt_text.t("remote.status_hook_out"))]
        if row["ahead"] is not None:
            bits.append(alt_text.t("remote.status_ahead", ahead=row["ahead"]))
        if row["last_push"]:
            bits.append(alt_text.t("remote.status_last_push", at=time.strftime("%Y-%m-%d %H:%M", time.localtime(row["last_push"]))))
        if other_branches(row):
            bits.append(alt_text.t("remote.status_other_branches", branches=alt_text.items(other_branches(row))))
        if row["check"]:
            bits.append({"public": alt_text.t("remote.status_public"), "private": "private", "unknown": alt_text.t("remote.status_unknown")}.get(
                row["check"].get("verdict"), "?"))
        print(alt_text.t("remote.status_line", name=name_, bits=alt_text.t("text.clause_sep").join(bits)))


def main(argv):
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    if argv[:1] in (["set"], ["hook"], ["attach"], ["clone"]):  # these write this machine's repos and the instance's settings
        from altention import engine_id
        why = engine_id.refusal(ENGINE, "remote.py %s" % argv[0])
        if why:
            print(why)
            return 1
    if len(argv) >= 2 and argv[0] == "check":
        name = argv[argv.index("--for") + 1] if "--for" in argv[:-1] else None
        if name is not None and not known(name):
            print(alt_text.t("remote.unknown_name", name=name, names=alt_text.items(NAMES)))
            return 2
        results = check(argv[1], name)
        for _item, s, text in results:
            print("%s %s" % ({"ok": "✓", "no": "✗", "unsure": "?"}[s], text))
        return 0 if passed(results) else 1
    if len(argv) >= 3 and argv[0] == "set" and known(argv[1]):
        return set_remote(argv[1], argv[2], replace="--replace" in argv[3:])
    if argv[:1] == ["status"]:
        rows = status()
        if "--json" in argv:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            show(rows)
        return 0
    if len(argv) == 2 and argv[0] == "hook" and known(argv[1]):
        path = folder_of(argv[1])
        if not is_repo(path):
            print(alt_text.t("remote.not_a_repo", path=path))
            return 1
        ok, text = put_hook(path)
        print(text)
        return 0 if ok else 1
    if len(argv) in (2, 4) and argv[0] == "attach" and known(argv[1]):  # attach NAME [URL PATH]
        what, text = attach(argv[1], *(argv[2:4] or [None, None]))
        print(("✓ " if what in ("set", "same", "none") else "⚠ ") + text)
        return 0 if what in ("set", "same", "none") else 1
    if len(argv) == 4 and argv[0] == "clone" and known(argv[1]):  # clone NAME URL PATH
        ok, text = clone(*argv[1:4])
        print(("✓ " if ok else "⚠ ") + text)
        return 0 if ok else 1
    if len(argv) == 3 and argv[0] == "pre-push":
        return pre_push(argv[1], argv[2])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
