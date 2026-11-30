#!/usr/bin/env python3
"""The instance: the owner's private settings and data, in its own repo (DESIGN.md 4.1, stage 2.3a).

  python3 ops/instance.py init            a new instance on this machine (<root>/instance), local only until it is
                                          given a remote (install.sh runs it when there is none)
  python3 ops/instance.py init --permission auto|manual [--language zh-TW|en|ja]
                                          the same for a new installation (install.sh): its settings are asked in
                                          Discord's #setup (setup.done false) and the bot's permission mode is set;
                                          core.language as given (zh-TW when not)
  python3 ops/instance.py seed REPO_URL   once, on one machine: fill the empty instance repo from what the engine
                                          holds today (memory/, the machine list, ssh_config) and push it
  python3 ops/instance.py join REPO_URL   on every machine (apply.py runs it): clone the instance, point
                                          ~/.config/altention/instance at it, link the root folder; the next sync
                                          (altention/sync.py, chatlog's cron) then moves this machine's links over
  python3 ops/instance.py leave           undo `join` on this machine (the way back): memory written in the
                                          instance is merged into the engine's memory/ first, then the memory link
                                          and the SSH Include point at the engine again and the pointer is removed
  python3 ops/instance.py pull [--take-refused]  update this machine's instance now, its settings checked first
                                          like the sync's (altention/sync.py update_instance); --take-refused
                                          (apply.py runs it) also takes an upstream that check holds back
  python3 ops/instance.py status          where this machine stands (for doctor and people)
  python3 ops/instance.py names [--json]  the machine names the joined instance knows (plugins.json's on and
                                          disabled_on, machines.json, the records' folders): who a new machine
                                          may stand in for when it restores from the backups (C-45); read only
  python3 ops/instance.py take-name NAME [--only-in-settings]  this machine takes NAME (~/.config/altention/host),
                                          so the settings kept by machine name (the plugins turned off there, its
                                          records' folder) are its own; refused when it has another name already,
                                          when NAME is not one of `names`, when the machine of that name still
                                          answers over SSH, or when NAME is only in plugins.json (a typo, or a
                                          machine not on the list: --only-in-settings when it is meant)

Both are safe to run again. Nothing is deleted: a real memory folder that the link replaces is renamed, not
removed (altention/sync.py). Standard library, Python 3.8.
"""
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
sys.path.insert(0, ENGINE)
from altention import config, text as alt_text  # noqa: E402


def system_timezone(fallback="UTC"):
    """This machine's IANA time zone ($TZ, else what /etc/localtime points at, else /etc/timezone), or fallback when
    none of them says."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if "/" in tz and not tz.startswith("/"):
        return tz
    try:
        path = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in path:
            return path.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        with open("/etc/timezone") as f:
            name = f.readline().strip()
        if "/" in name:
            return name
    except OSError:
        pass
    return fallback


def plugins_skeleton(permission=None, language=None):
    """A new instance's plugins.json: this machine's time zone; zh-TW, the only language the texts are in yet; the
    usage board's subscription limits on, as when not set, written out so that it can be seen and turned off.
    permission (init, for install.sh: C-48): a new installation, whose settings are asked in Discord's #setup:
    setup.done false until then, and the bot's permission mode set (auto, or manual where Claude Code has no auto),
    never left unset (the bot opens no conversation without one: C-121). language (init, for install.sh: v0.8.0
    C-117 4e): the language the install guessed for this person, zh-TW when it guessed none."""
    d = {"format": 1, "core": {"language": language or alt_text.DEFAULT, "timezone": system_timezone()},
         "sync": {"interval": "15m", "dirs": {}, "owns": ["knowledge"]},
         "usage": {"subscription_limits": True}}
    if permission:
        d["dcbot"] = {"default_permission": permission}
        d["setup"] = {"done": False}
    return d


GITATTRIBUTES = "# appended to from several machines: merged, never a conflict\nmemory/MEMORY.md merge=union\n"
def readme():
    """The instance's README.md, in the installation's language (looked up when written, not at import)."""
    return alt_text.t("instance.readme")


def knowledge_readme():
    """The instance's knowledge/README.md, the same way."""
    return alt_text.t("instance.knowledge_readme")


def git(path, *args, timeout=300):
    return subprocess.run(["git", "-C", path] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)


def place():
    return os.path.join(config.root(), "instance")


def settle(dest):
    """A clone whose HEAD names no branch (the remote's default is not set, or it was empty when cloned): fetch
    and take main, so a clone made before the seed, or one cut short, is not stuck "empty" for ever."""
    if git(dest, "rev-parse", "-q", "--verify", "HEAD").returncode == 0:
        return
    git(dest, "fetch", "-q", "origin")
    if git(dest, "rev-parse", "-q", "--verify", "origin/main").returncode == 0:
        git(dest, "checkout", "-q", "-B", "main", "--track", "origin/main")


def clone(url, dest=None, need_content=False):
    """Cloned into <dest>.cloning and moved into place only when complete: a clone cut short (sleep, a dropped
    SSH) leaves nothing at the place that counts as this machine's instance."""
    dest = dest or place()
    if os.path.isdir(os.path.join(dest, ".git")):
        private(dest)
        settle(dest)
        return dest
    if os.path.exists(dest) and os.listdir(dest):
        sys.exit(alt_text.t("instance.not_a_repo", dest=dest))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    work = dest + ".cloning"
    shutil.rmtree(work, ignore_errors=True)  # an earlier attempt cut short: start again
    private(work)  # made 700 before anything is cloned into it (git clones into an empty folder)
    r = subprocess.run(["git", "clone", "-q", url, work], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=600)
    if r.returncode != 0:
        shutil.rmtree(work, ignore_errors=True)
        sys.exit(alt_text.t("instance.clone_failed", url=url, error=r.stderr.strip()[:300]))
    settle(work)
    if need_content and git(work, "rev-parse", "-q", "--verify", "HEAD").returncode != 0:
        shutil.rmtree(work, ignore_errors=True)  # nothing at the place that counts as an instance
        sys.exit(alt_text.t("instance.remote_empty", url=url))
    if os.path.isdir(dest):
        os.rmdir(dest)  # an empty folder only (checked above)
    os.rename(work, dest)
    return dest


def private(path):
    """`path` made if missing and kept 700: the instance holds the owner's memory and settings (C-26)."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)  # a reader never sees half a file


def write_new(path, text):
    """Write a file only if it is not there yet (never overwrite what the owner has)."""
    if not os.path.exists(path):
        write_atomic(path, text)
        return True
    return False


def seed(url):
    """Filled in a folder of its own and moved into place only once pushed: the instance's place counts as "this
    machine has an instance" the moment it exists, and a sync must not walk into it half made. C-41: the URL passes
    ops/remote.py's checks first (never a public repo, the engine's or another kind of data; nothing is cloned or
    pushed otherwise), and the seeded repo gets the pre-push hook before its first push."""
    final = place()
    if os.path.isdir(os.path.join(final, ".git")):
        print(alt_text.t("instance.seed_already", final=final))
        return 0
    sys.path.insert(0, HERE)
    import remote
    results = remote.check(url, "instance")
    for _item, st, text in results:
        if st != "ok":
            print(alt_text.t("instance.check_line", mark={"no": "✗", "unsure": "?"}[st], text=text))
    if not remote.passed(results):
        sys.exit(alt_text.t("instance.seed_refused", url=url))
    dest = final + ".seeding"
    if os.path.exists(dest):
        shutil.rmtree(dest)  # what an earlier, interrupted seed left: never pushed, made again from the engine
    clone(url, dest)
    if git(dest, "rev-parse", "-q", "--verify", "HEAD").returncode == 0:
        shutil.rmtree(dest)
        sys.exit(alt_text.t("instance.seed_has_content", url=url))
    git(dest, "checkout", "-q", "-b", "main")
    if os.path.isdir(os.path.join(ENGINE, "memory")):  # an engine from before the instance kept memory in it
        shutil.copytree(os.path.join(ENGINE, "memory"), os.path.join(dest, "memory"))
    else:  # the public engine has none (#code-review-2 of c0d45eb: a traceback): an empty one, as init makes
        os.makedirs(os.path.join(dest, "memory"))
        write_new(os.path.join(dest, "memory", "MEMORY.md"), "")
    for src, name in (("ops/machines.json", "machines.json"), ("ops/ssh_config", "ssh_config")):
        if os.path.exists(os.path.join(ENGINE, src)):
            shutil.copy2(os.path.join(ENGINE, src), os.path.join(dest, name))
    machines = config.read_json(os.path.join(dest, "machines.json"))
    if isinstance(machines, dict) and "format" not in machines:
        machines = dict([("format", 1)] + list(machines.items()))
        write_atomic(os.path.join(dest, "machines.json"), json.dumps(machines, ensure_ascii=False, indent=2) + "\n")
    plugins = plugins_skeleton()
    write_new(os.path.join(dest, "plugins.json"), json.dumps(plugins, ensure_ascii=False, indent=2) + "\n")
    write_new(os.path.join(dest, ".gitattributes"), GITATTRIBUTES)
    write_new(os.path.join(dest, "README.md"), readme())
    write_new(os.path.join(dest, ".gitignore"), "__pycache__/\n*.tmp\n")
    git(dest, "add", "-A")
    r = git(dest, "commit", "-q", "-m", "instance: seeded from the engine (memory, machine list, ssh aliases)")
    if r.returncode != 0:
        sys.exit(alt_text.t("instance.commit_failed", error=r.stderr.strip()[:300]))
    hook(dest, final)  # its first push goes through it too
    r = git(dest, "push", "-q", "-u", "origin", "main")
    if r.returncode != 0:
        sys.exit(alt_text.t("instance.push_failed", error=r.stderr.strip()[:300], dest=dest))
    os.rename(dest, final)  # only now is it this machine's instance
    print(alt_text.t("instance.seeded", url=url))
    return 0


def init(permission=None, language=None):
    """A local instance for a machine that has none (3a.9, install.sh): memory/, the settings skeleton, a git repo
    with no remote, and the pointer. Made in a folder of its own and moved into place only when whole (an install
    cut short and run again starts that folder over). 0 made or already there; 1 refused (said why)."""
    final = place()
    if os.path.isdir(os.path.join(final, ".git")):
        private(final)
        print(alt_text.t("instance.init_already", final=final))
        return 0
    if os.path.lexists(final):  # something else is there: the owner's, never taken over
        print(alt_text.t("instance.init_not_instance", final=final))
        return 1
    dest = final + ".initializing"
    if os.path.lexists(dest):
        shutil.rmtree(dest)  # what an earlier, interrupted init left: never used, made again
    private(dest)
    os.makedirs(os.path.join(dest, "memory"))
    write_new(os.path.join(dest, "memory", "MEMORY.md"), "")
    os.makedirs(os.path.join(dest, "knowledge"))  # the engine's knowledge/ links here (sync.owns)
    write_new(os.path.join(dest, "knowledge", "README.md"), knowledge_readme())
    write_new(os.path.join(dest, "plugins.json"),
              json.dumps(plugins_skeleton(permission, language), ensure_ascii=False, indent=2) + "\n")
    write_new(os.path.join(dest, ".gitattributes"), GITATTRIBUTES)
    write_new(os.path.join(dest, "README.md"), readme())
    write_new(os.path.join(dest, ".gitignore"), "__pycache__/\n*.tmp\n")
    for args in (["init", "-q"], ["checkout", "-q", "-b", "main"], ["add", "-A"]):
        r = git(dest, *args)
        if r.returncode != 0:
            print(alt_text.t("instance.git_failed", command=args[0], error=r.stderr.strip()[:200]))
            return 1
    who = [] if git(dest, "config", "user.email").stdout.strip() else ["-c", "user.name=altention", "-c", "user.email=altention@localhost"]
    r = git(dest, *(who + ["commit", "-q", "-m", "instance: made on this machine (no remote yet)"]))
    if r.returncode != 0:
        print(alt_text.t("instance.commit_failed", error=r.stderr.strip()[:200]))
        return 1
    os.rename(dest, final)  # only now is it this machine's instance
    os.makedirs(config.config_dir(), exist_ok=True)
    pointer = os.path.join(config.config_dir(), "instance")
    write_atomic(pointer, final + "\n")
    print(alt_text.t("instance.init_local", final=final))
    return 0


JOINED_NOW = "ALT-INSTANCE-JOINED"  # join's line when it cloned the instance just now (ops/apply.py reads it)


def join(url, rejoin=False):
    pointer = os.path.join(config.config_dir(), "instance")
    left = os.path.join(config.config_dir(), "left")
    current = open(pointer).read().strip() if os.path.exists(pointer) else ""
    if (os.path.exists(left) or current == "-") and not rejoin:  # left on purpose: apply must not quietly undo that
        print(alt_text.t("instance.left_before", url=url))
        return 0
    if os.path.exists(left):
        os.remove(left)
    fresh = not os.path.isdir(os.path.join(place(), ".git"))  # C-84: apply says when a machine was joined just now
    dest = clone(url, need_content=True)
    if git(dest, "rev-parse", "-q", "--verify", "HEAD").returncode != 0:
        sys.exit(alt_text.t("instance.remote_empty", url=url))
    hook(dest)
    os.makedirs(config.config_dir(), exist_ok=True)
    if current in ("", "-"):  # none yet, or rejoining: point at it (a pointer to somewhere else is kept)
        with open(pointer, "w") as f:
            f.write(dest + "\n")
    links = {"engine": ENGINE}
    for rel, target in links.items():
        link = os.path.join(config.root(), rel)
        if not os.path.lexists(link):
            os.makedirs(os.path.dirname(link), exist_ok=True)
            os.symlink(target, link)
    print(alt_text.t("instance.joined", dest=dest))
    if fresh:
        print("%s %s" % (JOINED_NOW, url))
    return 0


def hook(dest, shown=None):
    """The joined instance given ops/remote.py's pre-push hook (C-25, manager 2026-10-17: a machine set up again
    pushed its instance every 15 minutes with no check that the repo had not been made public). put_hook's own
    rules: another pre-push hook, or core.hooksPath, is left as it is and said; doctor says so too. shown: the
    folder to name instead of dest (seed works in instance.seeding, renamed to the instance once pushed)."""
    try:
        sys.path.insert(0, HERE)
        import remote
        ok, text = remote.put_hook(dest)
    except Exception as e:
        ok, text = False, alt_text.t("instance.hook_failed", kind=type(e).__name__, error=e)
    if shown:
        text = text.replace(dest, shown)  # #code-review-2 of c0d45eb: the .seeding folder is gone when they look
    if ok:
        print(alt_text.t("instance.said", text=text))
    else:  # put_hook's words already say the pushes go unchecked (#code-review of bc09467: said twice)
        print(alt_text.t("instance.hook_warn", text=text))


def names(look_remote=True):
    """[(name, [where it is named])] the joined instance knows: plugins.json's plugins.<x>.on and disabled_on (the
    words plugin.ON_WORDS left out), machines.json's machines, and the records' top folders (one per machine) as
    their remote holds them (ops/remote.py tree_of: names only; skipped when look_remote is False or not set)."""
    from altention import plugin
    found = {}

    def add(name, where):
        if isinstance(name, str) and name.strip() and name not in plugin.ON_WORDS:
            found.setdefault(name.strip(), [])
            if where not in found[name.strip()]:
                found[name.strip()].append(where)
    settings = config.read_json(os.path.join(config.instance_dir() or "", "plugins.json"))
    for entry in ((settings or {}).get("plugins") or {}).values() if isinstance(settings, dict) else ():
        if isinstance(entry, dict):
            for key in ("on", "disabled_on"):
                value = entry.get(key)
                for n in ([value] if isinstance(value, str) else value if isinstance(value, list) else []):
                    add(n, "plugins.json")
    for n in (config.inventory().get("machines") or {}):
        add(n, "machines.json")
    url = config.setting("sync.dirs.chatlog.remote") if look_remote else None
    if isinstance(url, str) and url.strip():
        sys.path.insert(0, HERE)
        import remote
        tree, _why = remote.tree_of(url.strip())
        for f in tree or []:
            if "/" in f:
                add(f.split("/", 1)[0], alt_text.t("instance.where_records"))
    return sorted(found.items())


def answers(machine):
    """The SSH aliases of `machine` in the list that answer now (BatchMode, 10 seconds each)."""
    out = []
    for alias in config.ssh_aliases(machine):
        try:
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias, "true"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            out.append(alias)
    return out


ONLY_SETTINGS = ["plugins.json"]  # a name found nowhere else: no list entry to ask over SSH, no records' folder


def take_name(name, only_in_settings=False):
    """C-45: a machine restored from the backups takes the name of the one it replaces, so that what the instance
    keeps by machine name is its own: the plugins turned off there (disabled_on), where plugins run (on), its entry
    in the list, its records' folder. Only plain facts: refused (1) when this machine has another name already
    (never changed under it), when the name is not one the instance knows (a typo), or when the machine of that name
    still answers over SSH (two machines of one name write into one records' folder). Not answering does not mean
    gone (a laptop switched off): the install skill asks the person first (manager 2026-10-17)."""
    path = os.path.join(config.config_dir(), "host")
    now = config.stated_name()
    if now == name:
        print(alt_text.t("instance.name_same", name=name))
        return 0
    if now:
        print(alt_text.t("instance.name_other", now=now, path=path, name=name))
        return 1
    known = dict(names())
    if name not in known:
        print(alt_text.t("instance.name_unknown", name=name, known=alt_text.items(known) or alt_text.t("instance.none")))
        return 1
    if known[name] == ONLY_SETTINGS and not only_in_settings:  # #code-review-2 of b8b5387 (manager 2026-10-17)
        print(alt_text.t("instance.name_only_settings", name=name))
        return 1
    machine = (config.inventory().get("machines") or {}).get(name)
    alive = answers(machine) if isinstance(machine, dict) else []
    if alive:
        print(alt_text.t("instance.name_alive", name=name, aliases=alt_text.items(alive)))
        return 1
    os.makedirs(config.config_dir(), exist_ok=True)
    write_atomic(path, name + "\n")
    print(alt_text.t("instance.name_taken", name=name, path=path, where=alt_text.items(known[name])))
    return 0


def leave():
    from altention import sync
    try:
        inst = config.instance_dir()
    except config.ConfigError:
        inst = None
    engine_mem = os.path.join(ENGINE, "memory")
    if inst and os.path.isdir(os.path.join(inst, "memory")) and os.path.isdir(engine_mem) and not os.path.islink(engine_mem):
        twice = sync.merge_into(os.path.join(inst, "memory"), engine_mem, config.this_machine(), print)
        if twice:
            print(alt_text.t("instance.memory_twice", files=alt_text.items(twice)))
    for link in sync.memory_links():
        if os.path.islink(link):
            os.remove(link)
            os.symlink(engine_mem, link)
            print(alt_text.t("instance.memory_back", link=link))
    cfg = os.path.realpath(os.path.expanduser("~/.ssh/config"))
    if inst and os.path.isfile(cfg):
        with open(cfg) as f:
            text = f.read()
        line = "Include %s" % os.path.join(inst, "ssh_config")
        if line in text:
            tmp = cfg + ".tmp"
            with open(tmp, "w") as f:
                f.write(text.replace(line, "Include %s" % os.path.join(ENGINE, "ops", "ssh_config")))
            os.chmod(tmp, 0o600)
            os.replace(tmp, cfg)
            print(alt_text.t("instance.ssh_back"))
    # Gone in a way an older engine understands too (a rollback of the engine may follow): no pointer, and the
    # folder moved out of the place an engine looks by default. A separate mark keeps apply from joining again.
    os.makedirs(config.config_dir(), exist_ok=True)
    pointer = os.path.join(config.config_dir(), "instance")
    if os.path.exists(pointer):
        os.remove(pointer)
    kept = None
    if inst and os.path.realpath(inst) == os.path.realpath(place()):
        kept = "%s.left-%d" % (place(), time.time())
        os.rename(place(), kept)
    with open(os.path.join(config.config_dir(), "left"), "w") as f:
        f.write("left the instance at %s; `ops/instance.py join --rejoin URL` to join again\n" % time.strftime("%F %T"))
    print(alt_text.t("instance.left", kept=kept or inst or "?"))
    return 0


def pull(take):
    """This machine's instance up to its upstream now, under its lock, the way the sync does it (update_instance:
    the upstream's settings checked first); take: also an upstream that check holds back, the way out a person takes
    when the check is wrong (apply.py). What waited here is pushed by the next sync round."""
    from altention import sync
    try:
        inst = config.instance_dir()
    except config.ConfigError as e:
        print(alt_text.t("instance.said", text=e))
        return 1
    if not inst or not os.path.isdir(os.path.join(inst, ".git")):
        print(alt_text.t("instance.pull_no_repo"))
        return 0
    repo = sync.Repo(inst)
    try:
        with sync.locked(repo):
            code, note, held = sync.update_instance(repo, take=take)
    except sync.Busy as e:
        print(alt_text.t("instance.pull_busy", error=e))
        return 1
    if code:
        print(alt_text.t("instance.pull_failed", note=note))
        return 1
    if held:
        print(alt_text.t("instance.pull_held", held=held))
        return 1
    if note:  # took an upstream the settings check held back: said, so a run of apply for something else knows
        print(alt_text.t("instance.said", text=note))
    print(alt_text.t("instance.pull_at", commit=git(inst, "rev-parse", "--short", "HEAD").stdout.strip()))
    return 0


def status():
    try:
        inst = config.instance_dir()
        src = config.load("machines.json")[1]
    except config.ConfigError as e:
        print(alt_text.t("instance.status_unreadable", error=e))
        return 1
    print(alt_text.t("instance.status_instance", path=inst or alt_text.t("instance.status_none")))
    print(alt_text.t("instance.status_machines_from", src=src))
    from altention import sync
    st = config.read_json(sync.status_path()) or {}
    print(alt_text.t("instance.status_links", links=json.dumps(st.get("links") or {}, ensure_ascii=False)))
    return 0


def main(argv):
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    if argv[:1] not in (["status"], ["names"]) and argv:  # every other command writes this machine's instance, pointer or links
        from altention import engine_id
        why = engine_id.refusal(ENGINE, "instance.py %s" % argv[0])
        if why:
            print(why)
            return 1
    rejoin = "--rejoin" in argv
    argv = [a for a in argv if a != "--rejoin"]
    if argv[:1] == ["init"]:
        given, rest = {}, argv[1:]
        while len(rest) >= 2 and rest[0] in ("--permission", "--language") and rest[0] not in given:
            given[rest[0]], rest = rest[1], rest[2:]
        if not rest and given.get("--permission", "auto") in ("auto", "manual") and (
                "--language" not in given or alt_text.known(given["--language"]) and given["--language"] != alt_text.FAKE):
            return init(given.get("--permission"), given.get("--language"))
    if len(argv) >= 2 and argv[0] == "seed":
        return seed(argv[1])
    if len(argv) >= 2 and argv[0] == "join":
        rc = join(argv[1], rejoin)
        if not rc:
            print("ALT-STEP-OK instance-join")  # ops/apply.py's remote step checks for it (not just the exit status)
        return rc
    if argv[:1] == ["pull"]:
        rc = pull("--take-refused" in argv)
        if not rc:
            print("ALT-STEP-OK instance-pull")  # ops/apply.py's remote step checks for it
        return rc
    if argv[:1] == ["status"]:
        return status()
    if argv[:1] == ["leave"]:
        return leave()
    if argv[:1] == ["names"]:
        rows = names()
        if "--json" in argv:
            print(json.dumps([{"name": n, "where": w, "only_in_settings": w == ONLY_SETTINGS} for n, w in rows],
                             ensure_ascii=False))
        else:
            for n, w in rows:
                print(alt_text.t("instance.names_line", n=n, where=alt_text.items(w), note=alt_text.t("instance.names_only_settings") if w == ONLY_SETTINGS else ""))
        return 0
    if argv[:1] == ["take-name"] and len([a for a in argv[1:] if a != "--only-in-settings"]) == 1:
        return take_name([a for a in argv[1:] if a != "--only-in-settings"][0], "--only-in-settings" in argv)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
