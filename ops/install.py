#!/usr/bin/env python3
"""The one installer (stage 3a.9), run by install.sh once it has found a python3 of 3.8 or later and git.

  ./install.sh                         # everything this machine needs, from the instance's settings
  ./install.sh --links                 # only the light part: skills, the altention command, global notes, memory
  ./install.sh --hold progress --allow-time chatlog/sync   # passed on by ops/apply.py (see plugins.py apply)
  ./install.sh --moved-from ~/old-engine   # the engine moved and its old folder is gone: its lines and hooks go too
  ./install.sh discord                 # Discord: the bot's token typed on this keyboard (never via Claude), the rest asked
                                       # of Discord; once written, the whole install as ./install.sh
  ./install.sh discord --language en   # the same; a new instance made in this language (zh-TW, en or ja: the install
                                       # skill passes the one the person writes in), else guessed from the locale; on a
                                       # new machine asked to confirm first. ./install.sh --language en: written as it is

Never asks anything: every answer comes from the instance's settings. Every step can be run again and comes to the
same place, an install cut short included. One line per step on stdout, `<status> <id> <text>`:
  ok        already as it should be
  changed   made so now
  skip      not for this machine
  todo      the user has to do something: the text says what, with the command or the file
  fail      went wrong
  unknown   could not be read or told
Exit status: 1 when anything failed or was unknown, else 2 when anything is left to the user, else 0. The last line
is `ok core.done …` whenever it ran to the end (ops/apply.py checks for it). What the
scripts behind the steps printed goes to ~/.local/state/altention/install/last.log (600), never the environment;
the step lines go there too.

ALT_NO_START=1: nothing that keeps running is started (the supervisor). ops/apply.py does not set it.
ALT_NO_PATH_CHECK=1: core.path does not start the user's shell (ops/apply.py sets it: every apply would run their rc
files again).
"""
import fcntl
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

GO_LOCK_HELD = "ALT_UPDATE_GO_LOCK"  # update_go.GO_LOCK_HELD: this install.sh was run by go or undo, under its lock
PARENT_HOLDS = os.environ.pop(GO_LOCK_HELD, None) == "1"  # read and taken out before anything starts: nothing this
# install starts (core.entry's altention --link, the supervisor and all it starts, a plugin's setup) carries it on
# and later passes for the holder (#code-review of e73418a, manager 2026-10-20)
HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
sys.path.insert(0, ENGINE)
from altention import config, plugin, plugin_steps, plugin_update, sync, text  # noqa: E402

MARK = "ALT-STEP-OK"
FIRST = ("chatlog", "dcbot")  # installed first, in this order: the others may use the logs repo or the bot's tools
CHANGE, WHY = "ALT-CHANGE", "ALT-WHY"  # ops/applycore.py CHANGE, WHY
ITEM_CODES = ("add", "remove", "mark", "retime", "set", "add-hook", "remove-hook", "make-file")
SAID_MOST = 6  # changes named one by one in the summary line; the rest are counted (all of them are in the log)


def changes_of(lines):
    """[(code, item)] from plugins.py apply --codes: its "ALT-CHANGE <code> <item>" lines (C-117 2b: the change lines
    themselves are words for people, in the installation's language)."""
    out = []
    for x in lines:
        parts = x.split(" ", 2)
        if len(parts) == 3 and parts[0] == CHANGE and parts[1] in ITEM_CODES:
            out.append((parts[1], parts[2]))
    return out


def changes_said(changes):
    """C-85 (d): apply's changes in a few words each (「拿掉 usage/collect」「加上 chatlog/Stop 的 hook」「設定
    cleanupPeriodDays」), the first SAID_MOST of them, then how many more (the log has every line)."""
    words = [text.t("install.change_" + code.replace("-", "_"), item=item) for code, item in changes]
    more = len(words) - SAID_MOST
    return text.t("install.changes_sep").join(words[:SAID_MOST]) + (text.t("install.changes_more", n=more) if more > 0 else "")
STATUSES = ("ok", "changed", "skip", "todo", "fail", "unknown")


class Run:
    """The lines said so far and the log the scripts' output goes to."""

    def __init__(self):
        self.seen, self.said = [], []
        folder = os.path.join(os.path.expanduser("~/.local/state/altention"), "install")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        self.folder = folder
        self.log_path = os.path.join(folder, "last.log")
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.chmod(self.log_path, 0o600)
        self.log = os.fdopen(fd, "w", encoding="utf-8")

    def say(self, status, ident, text):
        assert status in STATUSES
        self.seen.append(status)
        self.said.append((status, ident))
        said = "%s %s %s" % (status, ident, " ".join(str(text).split()))
        print(said)
        sys.stdout.flush()
        self.note(said)  # the lines too: after install.sh discord, Claude reads them here, not on the user's screen

    def note(self, words):
        self.log.write(words.rstrip("\n") + "\n")
        self.log.flush()

    def script(self, label, argv, env=None):
        """Run one script, its output into the log (what it printed, never the environment). (exit status, output)."""
        self.note("== %s: %s" % (label, " ".join(argv)))
        try:
            p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               universal_newlines=True, env=env, timeout=1800)
            out, rc = p.stdout, p.returncode
        except subprocess.TimeoutExpired as e:
            out, rc = (e.stdout or "") + text.t("install.timeout_note"), 124
        except OSError as e:
            out, rc = str(e), 127
        self.note(out)
        self.note("== %s: exit %s" % (label, rc))
        return rc, out

    def code(self):
        if "fail" in self.seen or "unknown" in self.seen:
            return 1
        return 2 if "todo" in self.seen else 0


def guessed_language(said=None, environ=None):
    """A new instance's language (v0.8.0 C-117 4e) and where it came from: (the one given, "--language"), else the
    system's locale, the first of LC_ALL, LC_MESSAGES, LANG that is set (as POSIX reads them for messages), and that
    variable's name: ja → ja, zh → zh-TW (zh_CN and zh_HK too: only Traditional Chinese is there for now), any other
    → en; none set → (en, ""). C and POSIX are en (manager 11-23: many servers and ssh shells say so, and a new user
    of the public engine may not read Chinese; zh-TW when core.language is not written is for old installations
    only). Only a default: install.sh discord asks to confirm it, ./install.sh says it (a new instance's step line),
    and it is always written into the instance; #setup asks it first again."""
    if said:
        return said, "--language"
    environ = os.environ if environ is None else environ
    var = next((v for v in ("LC_ALL", "LC_MESSAGES", "LANG") if environ.get(v)), "")
    code = re.split(r"[._@-]", environ[var], 1)[0].lower() if var else ""
    return {"ja": "ja", "zh": "zh-TW"}.get(code, "en"), var


def _in(language, key, **fields):
    """A sentence in `language` (the one guessed or chosen, before any instance says one)."""
    return text.fill(text.lookup(key, language) or key, fields)


def how_said(code, how):
    return _in(code, "install.language_how_given" if how == "--language" else "install.language_how_chosen"
               if how == "chosen" else "install.language_how_locale" if how else "install.language_how_none", var=how)


def confirm_language(said=None, line=None, environ=None):
    """install.sh discord, on a machine with no instance yet: the language guessed (or given) shown, Enter keeps it,
    a code typed changes it (asked again when not known). (code, how) for the install; None when stopped there
    (Ctrl-D, Ctrl-C: said in one line, as ask_discord says it; the token is kept, so install.sh discord again)."""
    line = line or input
    code, how = guessed_language(said, environ)
    while True:
        try:
            got = line(_in(code, "install.language_ask", code=code, how=how_said(code, how),
                           known=", ".join(text.LANGUAGES))).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nfail core.language %s" % _in(code, "install.language_stopped"))
            return None
        if not got:
            return code, how
        if text.known(got) and got != text.FAKE:
            return got, "chosen"
        print(_in(code, "install.language_again", code=got))


def find_instance(r, light, language=None, how=None):
    """The instance folder, made when this machine has none (not in --links); None when it cannot be had."""
    try:
        inst = config.instance_dir()
    except config.ConfigError as e:  # named (ALT_INSTANCE or the pointer) and not there: never made elsewhere instead
        r.say("fail", "core.instance", text.t("install.instance_error", e=e, v1=os.path.join(config.config_dir(), "instance")))
        return None
    place = os.path.join(config.root(), "instance")
    if inst and not (os.path.isdir(os.path.join(inst, ".git")) or os.path.isfile(os.path.join(inst, "plugins.json"))):
        r.say("todo", "core.instance", text.t("install.instance_place_taken_env", inst=inst))
        return None
    if inst:
        r.say("ok", "core.instance", text.t("install.instance_found", inst=inst))
        return inst
    if os.path.lexists(place):
        r.say("todo", "core.instance", text.t("install.instance_place_taken", place=place))
        return None
    if light:
        r.say("skip", "core.instance", text.t("install.instance_none_light"))
        return None
    if how is None:
        language, how = guessed_language(language)
    rc, out = r.script("instance init", [sys.executable, os.path.join(HERE, "instance.py"), "init",
                                         "--language", language, "--permission", new_permission()])
    inst = config.instance_dir() if rc == 0 else None
    if not inst:
        r.say("fail", "core.instance", text.t("install.instance_make_failed", v1=(out.strip().splitlines() or [text.t("install.no_explanation")])[-1]))
        return None
    r.say("changed", "core.instance", text.t("install.instance_made_local", inst=inst))
    r.say("changed", "core.language", _in(language, "install.language_set", code=language, how=how_said(language, how)))
    return inst


def setup_cmd():
    """ops/setup.py as a module (its name is no package's: loaded by its path)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("altention_setup_cmd", os.path.join(HERE, "setup.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def new_permission():
    """A new installation's permission mode (C-48): auto, or manual when this Claude Code lists modes without it.
    Not asked of Claude Code (not installed yet): auto, which core.needs then says to install."""
    modes = setup_cmd().claude_modes()
    return "manual" if modes is not None and "auto" not in modes else "auto"


def setup_pending():
    """The instance's setup.done is false: a new installation whose settings #setup has not finished (C-48)."""
    try:
        return config.setting("setup.done", True) is False
    except Exception:
        return False


def hold_until_setup(r, holds):
    """C-48: while #setup is not done, progress (it spends the subscription every round) is held like apply's
    --hold: not installed, no schedule; `setup.py done` runs install.sh again and it starts. (The usage board's
    limits wait in usage/collect.py itself.)"""
    if setup_pending() and "progress" not in holds:
        holds.append("progress")
        r.say("skip", "core.setup", text.t("install.progress_held"))


def needs(r):
    """What the bot and the install need besides python3 and git (install.sh checks those): said, never installed."""
    missing = []
    if not shutil.which("tmux"):
        missing.append(text.t("install.need_tmux"))
    if not setup_cmd().claude_binary():
        missing.append(text.t("install.need_claude"))
    p = subprocess.run([sys.executable, "-c", "import ensurepip, venv"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if p.returncode != 0:
        missing.append(text.t("install.need_venv"))
    if missing:
        r.say("todo", "core.needs", text.t("install.needs_missing", v1=text.t("text.clause_sep").join(missing)))
    else:
        r.say("ok", "core.needs", text.t("install.needs_ok"))


def setup_folder(r, bot_here):
    """#setup's working folder on the bot's machine (setup.py's write_setup_folder: the allow rule, the skill)."""
    if not bot_here:
        r.say("skip", "core.setup-folder", text.t("install.setup_folder_elsewhere"))
        return
    folder, changed, problem = setup_cmd().write_setup_folder(ENGINE)
    if problem:
        r.say("todo", "core.setup-folder", problem)
    elif changed:
        r.say("changed", "core.setup-folder", text.t("install.setup_folder_said", folder=folder, v1=text.items(changed)))
    else:
        r.say("ok", "core.setup-folder", text.t("install.setup_folder", folder=folder))


def plugin_channels(r, bot_here):
    """A plugin put on after #setup (setup.py plugin-add, ops/plugins.py add --yes) whose own Claude channel was
    never asked: asked in #setup now (setup.py ask_new_channels), not after the next engine update."""
    if not bot_here:
        r.say("skip", "core.plugin-channels", text.t("install.plugin_channels_elsewhere"))
        return
    out = io.StringIO()
    new = setup_cmd().ask_new_channels(out)
    if new:
        heads, note = text.items("#" + k.rsplit(".", 1)[1] for k in new), out.getvalue().strip()
        r.say("changed", "core.plugin-channels", text.t("install.plugin_channels_asked_note", channels=heads, note=note)
              if note else text.t("install.plugin_channels_asked", channels=heads))
    else:
        r.say("ok", "core.plugin-channels", text.t("install.plugin_channels_none"))


def catalog_look(r, bot_here):
    """while #setup has not asked its questions yet, the official plugin list looked at once, so its install
    offers are among them (else the first engine-update round brings the list, after #setup has asked). Not reached
    or too slow: #setup goes on without them, as before; the reconcile after the next update asks them."""
    if not bot_here or not setup_pending():
        return
    from altention import catalog
    state, words = catalog.look_before_asking()
    if state in ("fresh", "same", "partial", "kept"):
        r.say("ok", "core.catalog", words or text.t("install.catalog_recent"))
    else:
        r.say("skip", "core.catalog", text.t("install.catalog_skipped", words=words))


def skills(r):
    """~/.claude/skills/<name> linked to each skill of the engine, except those whose plugin is turned off here
    (disabled_on): their link is taken away, only when it is a link to this engine's own folder; anything else under
    that name (a folder, a link elsewhere) is left alone and said (plugin.link_skills; the sync makes the missing ones
    after an update). A plugin's skill whose place here cannot be read is neither made nor taken away, and said
    (C-11)."""
    got = plugin.link_skills(ENGINE)
    names, off, made, removed = got["names"], got["off"], got["made"], got["removed"]
    for link in got["taken"]:
        r.say("todo", "core.skills", text.t("install.skill_link_taken", link=link))
    for link in got["kept"]:
        r.say("skip", "core.skills-off", text.t("install.skill_link_foreign", link=link))
    if got["waiting"]:  # C-11: its plugin may be turned off here; not made, and nothing taken away
        r.say("skip", "core.skills-unknown", text.t("install.skills_unknown", v1=text.t("text.clause_sep").join(
            text.t("install.skill_waiting_why", n=n, v1=got["why"].get(n, text.t("install.reason_unknown"))) for n in got["waiting"])))
    for sk, owner in got["clash"]:
        r.say("skip", "core.skills-clash", text.t("install.skill_same_name", owner=owner, sk=sk))
    for sk, owner in got["outside"]:
        r.say("skip", "core.skills-outside", text.t("install.skill_outside", owner=owner, sk=sk))
    if not got["taken"]:
        on = [n for n in names if n not in off and n not in got["waiting"]] + got["external"]
        r.say("changed" if made or removed else "ok", "core.skills", text.t("install.skill_links", v1=text.items(on) or text.t("install.none_paren"), v2=text.t("install.skills_off", v1=text.items(sorted(off & set(names))), v2=text.t("install.skills_removed_paren", v1=text.items(removed))
                                                         if removed else "") if off & set(names) else ""))


def entry(r):
    paths = [os.path.expanduser("~/.local/bin/%s" % n) for n in ("altention", "alt")]
    look = lambda: [os.readlink(p) if os.path.islink(p) else os.path.lexists(p) for p in paths]
    before = look()
    rc, out = r.script("altention --link", [sys.executable, os.path.join(ENGINE, "bin", "altention"), "--link"])
    taken = [p for p in paths if os.path.lexists(p) and not os.path.islink(p)]
    if os.path.islink(paths[0]) and os.path.basename(os.readlink(paths[0])) != "altention":
        taken.insert(0, paths[0])  # a link of another program's under the name altention
    for p in taken:
        r.say("todo", "core.entry", text.t("install.entry_taken", p=p))
    if taken:
        return
    if rc != 0 or not os.path.islink(paths[0]):
        r.say("skip", "core.entry", text.t("install.entry_failed", v1=(out.strip().splitlines() or [""])[-1][:120]))
    else:
        r.say("changed" if look() != before else "ok", "core.entry", "~/.local/bin/altention")


PATH_MARK = "__altention_path__"


def path_check(r, timeout=10):
    """Whether ~/.local/bin (the altention command, and Claude Code's own) is on the PATH of the user's shell as a
    new terminal starts it (C-13: a zsh with no .zshrc did not have it, and `claude`, `altention` were not found).
    Only said, never written: the rc file is the user's own (manager 2026-10-17). The shell is $SHELL, run as a login,
    interactive one (its rc files read), stdin from /dev/null, for at most `timeout` seconds; what it prints before
    the mark is ignored, and env gives the PATH the same way whatever the shell (fish too). What appears in HOME
    meanwhile (zsh's ~/.zcompdump) is named in the line."""
    if os.environ.get("ALT_NO_PATH_CHECK") == "1":  # apply's run: no rc file of the user's run every time
        r.say("skip", "core.path", text.t("install.path_apply"))
        return
    bindir = os.path.expanduser("~/.local/bin")
    shell = os.environ.get("SHELL") or ""
    name = os.path.basename(shell)
    if name == "fish":
        rc, line = "~/.config/fish/config.fish", "fish_add_path $HOME/.local/bin"
    else:
        rc = {"zsh": "~/.zshrc", "bash": "~/.bash_profile" if sys.platform == "darwin" else "~/.bashrc"}.get(name, "~/.profile")
        line = 'export PATH="$HOME/.local/bin:$PATH"'
    fix = text.t("install.path_fix", rc=rc, line=line)
    why = None
    home = os.path.expanduser("~")

    def names():
        try:
            return set(os.listdir(home))
        except OSError:
            return None
    before = names()
    if not shell:
        why = text.t("install.path_no_shell")
    else:
        try:  # into a file, not a pipe: what an rc file starts in the background keeps a pipe open after the shell ends
            with tempfile.TemporaryFile() as out:
                p = subprocess.run([shell, "-l", "-i", "-c", "echo %s; env" % PATH_MARK], stdin=subprocess.DEVNULL,
                                   stdout=out, stderr=subprocess.DEVNULL, timeout=timeout)
                out.seek(0)
                shell_out = out.read().decode("utf-8", "replace")
            after = shell_out.split(PATH_MARK + "\n", 1)
            found = [x[5:] for x in after[1].splitlines() if x.startswith("PATH=")] if len(after) == 2 else []
            if not found:
                why = text.t("install.path_shell_rc", shell=shell, returncode=p.returncode)
        except subprocess.TimeoutExpired:
            why = text.t("install.path_shell_timeout", shell=shell, timeout=timeout)
        except OSError as e:
            why = text.t("install.path_shell_failed", shell=shell, e=e)
    after = names()
    # what the shell's own rc files made in HOME (zsh's compinit: ~/.zcompdump) is said, never left without a word
    # (manager 2026-10-17); a new terminal makes it too, so it stays
    made = sorted(after - before) if before is not None and after is not None else []
    also = text.t("install.path_shell_made", name=name, v1=text.items("~/" + x for x in made)) if made else ""
    if why:
        r.say("skip", "core.path", text.t("install.path_unreadable", why=why, fix=fix, also=also))
        return
    dirs = [os.path.normpath(os.path.expanduser(d)) for d in found[-1].split(":") if d]
    if os.path.normpath(bindir) in dirs:
        r.say("ok", "core.path", text.t("install.path_ok", bindir=bindir, name=name, also=also))
    else:
        r.say("todo", "core.path", text.t("install.path_missing", bindir=bindir, name=name, fix=fix, also=also))


def links(r, inst):
    """Global notes and memory, through the sync's own code (so the first install has them, not the next round)."""
    target = os.path.expanduser("~/.claude/CLAUDE.md")
    before = _read(target)
    said = []
    out = sync.repair_links(inst, said.append, ssh=False)
    for line in said:
        r.note("links: %s" % line)
    g = out.get("global_md")
    if g == "own":
        r.say("todo", "core.global", text.t("install.global_own_file", target=target, v1=os.path.join(inst, "CLAUDE.global.md")))
    elif isinstance(g, str) and g.startswith("error"):
        r.say("fail", "core.global", text.t("install.global_failed", v1=g[6:].strip()))
    elif g is None:
        r.say("skip", "core.global", text.t("install.global_none"))
    else:
        r.say("changed" if _read(target) != before else "ok", "core.global", text.t("install.global_made", target=target, g=g))
    r.say("changed" if out.get("memory_moved") else "ok", "core.memory", text.t("install.memory_link", v1=os.path.join(inst, "memory")))
    try:  # the engine's knowledge/ and memory/ too, as the sync makes them, so doctor finds them on the first run
        moved = []
        states, _twice = sync.adopt_engine_paths(inst, moved.append)
    except Exception as e:
        r.say("unknown", "core.engine-links", text.t("install.links_failed", name=type(e).__name__, e=e))
        return
    for line in moved:
        r.note("links: %s" % line)
    linked = sorted(k for k, v in states.items() if v == "link")
    r.say("changed" if moved else "ok", "core.engine-links",
          text.t("install.links_ok", v1=text.items(linked) or text.t("install.none")))


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def ssh(r, inst):
    """~/.ssh/config Includes the instance's ssh_config: only with more than one machine and an ssh_config. A backup
    first (read back), the file's mode kept, every line but the Include byte for byte as it was (else put back)."""
    try:
        machines = config.inventory().get("machines") or {}
    except Exception as e:
        r.say("unknown", "core.ssh", text.t("install.ssh_list_unreadable", e=e))
        return
    sshc = os.path.join(inst, "ssh_config")
    if len(machines) <= 1:
        r.say("skip", "core.ssh", text.t("install.ssh_single"))
        return
    if not (os.path.isfile(sshc) and os.path.getsize(sshc) > 0):
        r.say("skip", "core.ssh", text.t("install.ssh_no_config"))
        return
    cfg = os.path.realpath(os.path.expanduser("~/.ssh/config"))  # a link stays a link: written where it points
    line = "Include %s" % sshc
    before = _read(cfg)
    if before is not None:
        try:
            was = before.decode("utf-8")
        except UnicodeDecodeError:
            r.say("todo", "core.ssh", text.t("install.ssh_not_utf8", cfg=cfg, line=line))
            return
        rows = was.split("\n")
        if line in rows:
            r.say("ok", "core.ssh", text.t("install.ssh_included", sshc=sshc))
            return
        new = "%s\n\n%s" % (line, was)
        if not new.endswith("\n"):
            new += "\n"
        mode = os.stat(cfg).st_mode & 0o777
    else:
        new, mode = line + "\n", 0o600
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(r.folder, "backup", stamp)
    if before is not None:  # backed up and read back before anything is written
        os.makedirs(backup, mode=0o700, exist_ok=True)
        saved = os.path.join(backup, "ssh_config")
        fd = os.open(saved, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(before)
        if _read(saved) != before:
            r.say("fail", "core.ssh", text.t("install.ssh_backup_differs"))
            return
    if _read(cfg) != before:
        r.say("fail", "core.ssh", text.t("install.ssh_changed_meanwhile"))
        return
    os.makedirs(os.path.dirname(cfg), mode=0o700, exist_ok=True)
    tmp = cfg + ".altention-tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
    os.chmod(tmp, mode)
    os.replace(tmp, cfg)
    after = _read(cfg)
    keep = lambda b: [x for x in (b or b"").decode("utf-8").split("\n") if x != line and not re.match(
        r"^Include[ \t]+\S*/ops/ssh_config[ \t]*$", x)]
    ok = after == new.encode("utf-8") and (os.stat(cfg).st_mode & 0o777) == mode
    if before is not None:
        ok = ok and [x for x in keep(after) if x] == [x for x in keep(before) if x]
    if not ok:
        if before is None:
            os.remove(cfg)
        else:
            tmp2 = cfg + ".altention-tmp"
            fd = os.open(tmp2, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "wb") as f:
                f.write(before)
            os.replace(tmp2, cfg)
        r.say("fail", "core.ssh", text.t("install.ssh_reread_bad", v1=text.t("install.ssh_reread_same") if _read(cfg) == before else text.t("install.ssh_see_backup", backup=backup)))
        return
    r.say("changed", "core.ssh", text.t("install.ssh_include_added", sshc=sshc, v1=text.t("install.ssh_backup_at", backup=backup) if before is not None else text.t("install.ssh_new_600")))


def external_plugins(r):
    """C-61 E2: each external plugin the instance declares (plugins.<name>: source and version, or local: true) put
    in <root>/plugins/<name> at that version where it is wanted (plugin_update.ensure: cloned beside it first, a
    folder not ours to change only said), then, for the ones on here, its setup[] items (once per version; lazy ones
    left for first use; an optional one failing is a todo) and the system tools its "needs" look for (said, never
    installed). One plugin's trouble is said for it; the others go on."""
    try:
        settings = config.settings()
    except Exception as e:
        r.say("unknown", "core.plugins-external", text.t("install.external_unreadable", e=e))
        return
    items = plugin_update.declared(settings)
    if not items:
        r.say("skip", "core.plugins-external", text.t("install.external_none"))
        return
    from altention import update_go
    with update_go.go_lock(parent=PARENT_HOLDS) as held:  # C-61 E3: an update moving plugins meanwhile must not be crossed (#code-review)
        if not held:
            r.say("todo", "core.plugins-external", text.t("install.external_busy", busy=update_go.BUSY))
            return
        _external_plugins(r, settings, items)


def _external_plugins(r, settings, items):
    machine = plugin.this_machine([])
    deadline = time.time() + plugin_update.STEP_LIMIT  # no new setup item past it (manager 2026-10-20)
    where = {}
    for name, entry in items:
        ident = "plugin.%s" % name
        if not plugin_update.wanted_here(name, entry, machine):
            r.say("skip", ident, text.t("install.external_not_here", name=name))
            continue
        st, words, version = plugin_update.ensure(name, entry, log=r.note)
        r.note("%s: %s %s" % (ident, st, words))
        if st in ("failed", "kept"):
            r.say("fail" if st == "failed" else "todo", ident, text.t("install.external_said", name=name, words=words))
            continue
        if st == "away":
            r.say("skip", ident, words)
            continue
        where[name] = (st, words, version)
    rows, _ = plugin.on_this_machine(machine)
    seen = set()
    for n, folder, d, w, why in rows:
        if n not in where or not plugin.external(folder):
            continue
        seen.add(n)
        st, words, version = where[n]
        ident = "plugin.%s" % n
        if d is None:
            r.say("fail", ident, text.t("install.plugin_json_unreadable", n=n, words=words))
            continue
        if w != "on":
            r.say("changed" if st in ("made", "moved") else "ok", ident, text.t("install.plugin_not_run_here", n=n, words=words, v1={"off": text.t("install.plugin_not_here"), "disabled": text.t("install.plugin_turned_off")}.get(w, why if w == "blocked" else text.t("install.plugin_run_unknown", why=why))))
            continue
        plugin_data_back(r, n, folder, d, settings)
        steps = plugin_steps.plan(n, folder, d, settings) if d.get("needs") or d.get("guide") else None  # C-77: before
        ran = plugin_update.run_setup(n, folder, d, version, settings, r.note, deadline)  # its setup, for the gates
        failed = [text.t("install.step_with_why", i=i, t=t) for i, s_, t in ran if s_ == "failed"]
        optional = [text.t("install.step_with_why", i=i, t=t) for i, s_, t in ran if s_ == "optional-failed"]
        lazy = [i for i, s_, _ in ran if s_ == "lazy"]
        later = [i for i, s_, _ in ran if s_ == "later"]
        stuck = [text.t("install.step_with_why", i=i, t=t) for i, s_, t in ran if s_ == "stuck"]
        blocked = [i for i, s_, _ in ran if s_ == "blocked"]
        missing = [(x["name"], plugin_steps.how_short(x)) for x in steps["needs"]
                   if x["state"] == "todo" and not x["optional"]] if steps else []  # a check said so (never one it cannot tell)
        extras = [x for x in steps["needs"] if x["state"] == "todo" and x["optional"]] if steps else []  # said apart, no command
        if failed:
            r.say("fail", ident, text.t("install.steps_failed", n=n, v1=text.t("text.clause_sep").join(failed), log_path=r.log_path))
        if stuck:
            r.say("todo", ident, text.t("install.steps_stuck", n=n, v1=text.t("text.clause_sep").join(stuck)))
        if blocked:
            r.say("todo" if not failed else "skip", ident, text.t("install.steps_blocked", n=n, v1=text.items(blocked)))
        if optional:
            r.say("todo", ident, text.t("install.steps_optional_failed", n=n, v1=text.t("text.clause_sep").join(optional)))
        if later:
            r.say("todo", ident, text.t("install.steps_later", n=n, n2=len(later), v1=plugin_update.STEP_LIMIT // 60, v2=text.items(later)))
        if missing:
            r.say("todo", ident, text.t("install.system_tools_missing", n=n, v1=text.t("text.clause_sep").join("%s%s" % (m, text.t("install.tool_hint", h=h) if h else "") for m, h in missing)))
        if extras:  # C-77 acceptance: optional tools on a line of their own, without the whole install command; an
            # "ok" line: nothing the person must do, so no exit status 2 and not in the summary (L3's plug test)
            r.say("ok", ident, text.t("install.optional_tools", plugin=n, names=text.t("install.list_sep").join(x["name"] for x in extras),
                                        what=text.t("install.list_sep").join(f for x in extras for f in x["for"]) or text.t("install.list_sep").join(x["name"] for x in extras)))
        gated = [i for i, s_, _ in ran if s_ == "gated"]
        if gated:  # C-77 G5: what its steps' gates held back, with the steps' titles
            waits = plugin_steps.gated(n, d)
            r.say("todo", ident, text.t("install.steps_gated", plugin=n, items=text.t("install.list_sep").join(gated),
                                        steps=text.t("install.quote_sep").join(sorted(set(waits.get(i, "?") for i in gated)))))
        if steps and steps["failing"]:
            r.say("todo", ident, text.t("install.steps_left", plugin=n, n=len(steps["failing"])))
        if not failed:
            changed = st in ("made", "moved") or any(s_ == "ran" for _, s_, _ in ran)
            r.say("changed" if changed else "ok", ident, text.t("install.plugin_done", n=n, words=words, v1=text.t("install.plugin_steps_said", v1=text.items("%s %s" % (i, {"ran": text.t("install.step_ran"), "same": text.t("install.step_same")}.get(s_, ""))
                                                    for i, s_, _ in ran if s_ in ("ran", "same")))
                if any(s_ in ("ran", "same") for _, s_, _ in ran) else "", v2=text.t("install.plugin_lazy", v1=text.items(lazy)) if lazy else ""))
    for n in sorted(set(where) - seen):
        r.say("fail", "plugin.%s" % n, text.t("install.plugin_folder_mismatch", n=n, v1=where[n][1], v2=plugin_update.folder_of(n)))
    # core.skills ran before the plugins moved: a skill of a plugin cloned just now is made here, and one of a plugin
    # this move put out of use here (a version blocked, say) is taken away now, not at the next install (L3 off/on run)
    got = plugin.link_skills(ENGINE)
    new = [n for n in got["made"] if n in got["external"]]
    if new:
        r.say("changed", "core.skills", text.t("install.external_skill_links", v1=text.items(new)))
    if got["removed"]:
        r.say("changed", "core.skills", text.t("install.skills_removed", names=text.t("install.list_sep").join(got["removed"])))
    fresh = set(n for n, (st, _, _) in where.items() if st in ("made", "moved"))  # core.skills did not see these yet
    for sk, owner in got["clash"]:
        if owner in fresh:
            r.say("skip", "core.skills-clash", text.t("install.skill_same_name", owner=owner, sk=sk))
    for sk, owner in got["outside"]:
        if owner in fresh:
            r.say("skip", "core.skills-outside", text.t("install.skill_outside", owner=owner, sk=sk))


def plugin_data_back(r, n, folder, d, settings):
    """C-61 E4: plugin `n`'s data folders (plugin.json "data") with a backup set in the instance
    (sync.dirs.<plugin>/<data>.remote) cloned back where they are not at all, before its setup steps run (they may
    make the folder, which would then never come back), the way backups() does the core's: checked first, 700, the
    pre-push hook; a clone refused leaves nothing."""
    sys.path.insert(0, HERE)
    import remote
    for item in d.get("data") or []:
        name = "plugin:%s/%s" % (n, item.get("name"))
        if not remote.PLUGIN_NAME.match(name):
            continue
        url = config.setting("sync.dirs.%s.remote" % remote.key_for(name))
        url = url.strip() if isinstance(url, str) else ""
        if not url:
            continue
        try:
            path = plugin.expand(item["path"], folder, settings)
        except plugin.PluginError:
            continue
        label = remote.label(name)
        if os.path.lexists(path):
            r.say("ok", "core.backup", text.t("install.backup_already_there", label=label, path=path))
            continue
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)
        ok, why = remote.clone(name, url, path)
        if not ok:
            shutil.rmtree(path, ignore_errors=True)  # made just now, by this step
            r.say("todo", "core.backup", text.t("install.backup_clone_failed", label=label, text=why, v1=remote.key_for(name), name=name))
            continue
        hooked, hook = remote.put_hook(path)
        r.say("changed" if hooked else "todo", "core.backup", text.t("install.backup_cloned_label", label=label, url=url, path=path, v1="" if hooked else text.t("install.backup_hook_todo", hook=hook, name=name)))


def plugins_here(r, holds):
    """[(name, folder under the engine)] whose install.sh runs here, and whether the bot runs here; None if unknown."""
    try:  # the settings or the machine list themselves unreadable: nothing is known, nothing installed or written
        settings, listed = config.settings(), config.inventory()
    except Exception as e:
        r.say("unknown", "core.plugins", text.t("install.plugins_unreadable", e=e))
        return None
    rows, problems = plugin.on_this_machine()
    for p in problems:
        r.note("plugins: %s" % p)
    try:
        bot_known = config.bot_machine()[0]
    except Exception:
        bot_known = None
    left_out = set()
    for n, f, d, w, why in rows:
        if w != "unknown":
            continue
        entry = plugin.instance_entry(n, settings)
        bad = plugin.source_of(entry)[1] if d is not None and plugin.external(f) else None
        if bad:  # the instance entry miswritten by hand (only "version", say): the owner's to fix, not a failure of
            # the install (11-02 real test item 7, #release): left untouched, the others go on, exit 2
            r.say("todo", "plugin.%s" % n, text.t("install.plugin_settings_bad", n=n, bad=bad))
        elif (d is not None and d.get("machines") == "one" and not bot_known
                and isinstance(entry, dict) and not entry.get("on")):  # read, and plainly placed nowhere
            r.say("skip", "plugin.%s" % n, text.t("install.plugin_no_machine", n=n))
        else:  # only this one is left out; the others go on (manager 2026-10-06)
            r.say("unknown", "plugin.%s" % n, text.t("install.plugin_here_unknown", n=n, why=why))
        left_out.add(n)
    grew = True
    while grew:  # a plugin that needs one left out waits with it, however far down (progress reads chatlog's records)
        grew = False
        for n, _, d, w, _ in rows:
            needs = [x.get("plugin") for x in (d or {}).get("requires", []) if isinstance(x, dict)]
            gone = [x for x in needs if x in left_out]
            if w == "on" and gone and n not in left_out:
                r.say("unknown", "plugin.%s" % n, text.t("install.plugin_needs_unknown", n=n, v1=text.items(gone)))
                left_out.add(n)
                grew = True
    holds = list(holds) + sorted(left_out)
    try:
        bot, _, _ = config.bot_machine()
        bot_here = bool(bot) and bot == config.this_machine()
    except Exception:
        bot_here = config.bot_here()
    found = []
    for name, folder, d, where, _ in rows:
        if where != "on" or name in holds:
            continue
        rel = os.path.relpath(os.path.realpath(folder), os.path.realpath(ENGINE))
        if not rel.startswith("..") and os.path.isfile(os.path.join(folder, "install.sh")):
            found.append((name, rel))
    standby_here = config.this_machine() in plugin.standby_machines()  # C-163: the bot's program and venv there too
    if (bot_here or standby_here) and "bot" not in holds:
        found.append(("dcbot", "dcbot"))
    plugins_here.standby = standby_here and not bot_here
    plugins_here.held = holds  # what plugins.py apply is told to leave alone too
    plugins_here.on = [n for n, _, _, w, _ in rows if w == "on" and n not in holds]  # core.backup's
    found.sort(key=lambda x: (FIRST.index(x[0]) if x[0] in FIRST else len(FIRST), x[0]))
    return found, bot_here


BACK = (("progress", "progress"), ("planner", "planner"))  # (ops/remote.py's name, its plugin): cloned here
# chatlog's install.sh clones the records itself (it runs in core.install, before this)


def backups(r, on):
    """C-25: on a new machine, the progress repo and the secretary's folder back from the remotes the instance names
    (sync.dirs.<plugin>.remote), so a machine set up again has them at once, not at the first round. Only a folder
    not there at all is made: 700, then cloned into through ops/remote.py clone (checked first: never a public repo,
    the engine's or another kind of data), and given the pre-push hook. A folder already there, even empty, is never touched (manager
    2026-10-17): its plugin attaches it. A clone refused or failed leaves nothing: the folder it made is removed."""
    sys.path.insert(0, HERE)
    import remote
    for name, plug in BACK:
        if plug not in on:
            continue
        url = config.setting("sync.dirs.%s.remote" % plug)
        url = url.strip() if isinstance(url, str) else ""
        if not url:
            continue
        label = remote.LABELS[name]
        if name == "planner" and isinstance(config.setting("planner.folder"), str) and config.setting("planner.folder").strip():
            r.say("ok", "core.backup", text.t("install.backup_planner_folder", label=label))
            continue
        folder = remote.folder_of(name)
        if os.path.lexists(folder):
            r.say("ok", "core.backup", text.t("install.backup_folder_there", label=label, folder=folder))
            continue
        os.makedirs(os.path.dirname(folder), mode=0o700, exist_ok=True)
        os.mkdir(folder, 0o700)
        os.chmod(folder, 0o700)  # before anything is cloned into it (the umask may take bits off, never adds them)
        ok, why = remote.clone(name, url, folder)
        if not ok:
            shutil.rmtree(folder, ignore_errors=True)  # made just now, by this step: whatever a failed clone left
            r.say("todo", "core.backup", text.t("install.backup_clone_failed_fresh", label=label, text=why, plug=plug, name=name))
            continue
        branch, have = remote.checkout_backup(folder)  # clone() checked it out already: what it found, for the line
        if name == "planner":  # as remind --secretary makes one it cloned: the .gitignore, main, what is not tracked
            import importlib.util
            spec = importlib.util.spec_from_file_location("remind_install", os.path.join(ENGINE, "planner", "remind.py"))
            remind = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(remind)
            remind.make_repo(folder, cloned=True)
        elif branch != "main":  # on main, as progress makes the repo it clones (`checkout -B main`) and pushes there
            subprocess.run(["git", "-C", folder, "checkout", "-q", "-B", "main"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hooked, hook = remote.put_hook(folder)  # before anything pushes from it (the sync takes on only a repo with it)
        if branch and branch != "main" and name in remote.ON_MAIN:
            said = text.t("install.backup_cloned_branch", url=url, folder=folder, branch=branch)
        elif branch:
            said = text.t("install.backup_cloned", url=url, folder=folder)
        elif have:
            said = text.t("install.backup_branch_unknown", url=url, v1=text.items(have), folder=folder)
        else:
            said = text.t("install.backup_empty_repo", url=url, folder=folder)
        r.say("changed" if hooked else "todo", "core.backup", "%s%s%s" % (
            label, said, "" if hooked else text.t("install.backup_hook", hook=hook, name=name)))



def install_plugins(r, found):
    env = dict(os.environ, CHATLOG="0")
    for name, rel in found:
        rc, out = r.script("%s/install.sh" % rel, [os.path.join(ENGINE, rel, "install.sh")], env)
        mark = "%s %s" % (MARK, rel)
        ident = "plugin.%s" % re.sub(r"[^a-z0-9.-]", "-", name.lower())
        if rc != 0:
            tail = [x.strip() for x in out.splitlines() if x.strip()][-3:]  # a pipe's last word alone hides the cause
            r.say("fail", ident, text.t("install.plugin_install_failed", rel=rel, rc=rc, v1=" / ".join(x[:120] for x in tail) or text.t("install.no_output"), log_path=r.log_path))
            return False
        if mark not in out.splitlines():
            r.say("fail", ident, text.t("install.plugin_install_no_mark", rel=rel))
            return False
        r.say("ok", ident, text.t("install.plugin_code_installed", name=name))
        if name == "dcbot" and "ALT-DCBOT-STOPPED" in out.splitlines():  # (dcbot/install.sh of this same engine)
            r.say("todo", "dcbot.stopped", text.t("install.supervisor_stopped", v1=os.path.join(ENGINE, "dcbot", "state", "stop")))
    return True


def write_schedules(r, holds, allow, moved=()):
    if shutil.which("crontab") is None:  # minimal systems and containers: said as the user's to do, not a log to read
        from common import INSTALL_CRON
        r.say("todo", "core.apply", text.t("install.no_crontab", install_cron=INSTALL_CRON))
        return
    argv = [sys.executable, os.path.join(HERE, "plugins.py"), "apply", "--write", "--codes"]
    for h in holds:
        argv += ["--hold", h]
    for a in allow:
        argv += ["--allow-time", a]
    for m in moved:
        argv += ["--moved-from", m]
    rc, out = r.script("plugins.py apply --write", argv)
    lines = out.splitlines()
    if rc != 0:
        why = [x[len(WHY) + 1:] for x in lines if x.startswith(WHY + " ")] or lines[-1:] or [""]
        r.say("fail", "core.apply", text.t("install.apply_failed", rc=rc, v1=why[-1][:160]))
        return
    if "%s plugins-apply" % MARK not in lines:
        r.say("fail", "core.apply", text.t("install.apply_no_mark"))
        return
    changes = changes_of(lines)
    r.say("changed" if changes else "ok", "core.apply", text.t("install.apply_done", v1=text.t("install.apply_changed", n=len(changes), v1=changes_said(changes)) if changes else text.t("install.apply_nothing")))
    from common import START_CRON, cron_running
    if cron_running() is False:  # WSL, containers: the lines are in, nothing will run them (manager 2026-10-15)
        r.say("todo", "core.cron-service", text.t("install.cron_not_running", start_cron=START_CRON))


def token(r, bot_here):
    """dcbot.token: the bot's settings moved out of the old file first (C-110: altention/botmove.py, this machine's
    own file only, a standby's too), then whether the bot has its token here."""
    from altention import botmove
    code, said, _done = botmove.move(tell=True)
    if said:  # nothing new written (the old file only waits): ok, by its code (never its words)
        r.say("todo" if code else "ok" if getattr(said, "code", None) == "waiting" else "changed", "dcbot.move", said)
    if not bot_here and getattr(plugins_here, "standby", False):  # C-163: a standby's token is its owner's choice
        try:
            primary = config.bot_machine()[0] or text.t("install.main_machine")
        except Exception:
            primary = text.t("install.main_machine")
        r.say("ok", "dcbot.token", (text.t("install.standby_with_token") if config.bot_token_there() else
                                    text.t("install.standby_no_token"))
              % primary)  # (#release)
        return
    if not bot_here:
        try:
            anywhere = config.bot_machine()[0]
        except Exception:
            anywhere = "?"  # the list cannot be read: core.plugins has said so
        if anywhere is None:  # no bot on any machine yet: the install is not done until the user gives it one
            r.say("todo", "dcbot.token", text.t("install.discord_not_connected", v1=os.path.join(ENGINE, "install.sh")))
        return
    if config.bot_token_there():  # (the supervisor's answer too: #code-review-2 on f47de47)
        r.say("ok", "dcbot.token", text.t("install.token_present"))
    else:
        r.say("todo", "dcbot.token", text.t("install.token_missing", token_file=TOKEN_FILE, v1=os.path.join(ENGINE, "install.sh")))


TOKEN_FILE = config.BOT_TOKEN  # the bot's token (C-110: the core's secrets, as config.bot_here() looks for it)
TOKEN_KEYS = ("DISCORD_TOKEN", "OWNER_ID", "GUILD_ID")
TOKEN_SECRETS = (("discord-token", 0), ("owner-id", 1), ("guild-id", 2))  # the core's secrets: token, owner, server
DISCORD_ID = re.compile(r"^[0-9]{17,20}$")


def token_key(line):
    """The key a line of the settings file sets, "export " in front or not ("" for a comment or no key): a key being
    replaced goes in every spelling, so no old token stays behind in the file (#code-review 2026-10-14)."""
    key = line.split("=", 1)[0].strip() if "=" in line else ""
    return key[len("export"):].strip() if key.startswith("export") and key[len("export"):][:1].isspace() else key




def ask_discord(secret=None, line=None, interactive=None, base=None, sleep=time.sleep, clock=time.monotonic):
    """install.sh discord: the bot's token typed on this machine's keyboard (never shown, never passed through
    Claude: from anything but a terminal it refuses, and Claude's Bash has none); the rest asked of Discord with
    it: the application, its owner, the server the bot was added to by the link printed here. Written to the bot's
    settings file (600) only once all three are known; the file's other lines are kept. 0 written or left as it
    was, 1 refused or stopped. `base` is for the tests (a fake Discord on this machine); there is no other way to
    point it elsewhere, so the token cannot be sent anywhere but Discord. Written into the core's secrets (C-110,
    altention/secret_store.py: one file each, 600); an old settings file still here is then moved (botmove)."""
    import getpass
    import discordapp as dapp
    secret = secret or (lambda prompt: getpass.getpass(prompt))
    line = line or input
    interactive = sys.stdin.isatty() if interactive is None else interactive
    base = base or dapp.API
    path = os.path.expanduser(TOKEN_FILE)
    again = text.t("install.token_again", v1=os.path.join(ENGINE, "install.sh"))
    if not interactive:
        print(text.t("install.token_not_tty"))
        return 1
    there = os.path.lexists(path) or os.path.lexists(os.path.expanduser(config.BOT_OLD_SETTINGS))  # never opened

    def ask_app(tok):
        app = dapp.get(tok, "/oauth2/applications/@me", base, sleep)
        while dapp.problems(app):
            print(text.t("install.app_settings_left", v1=app.get("id", "")))
            for x in dapp.problems(app):
                print("  - %s" % x)
            if line(text.t("install.app_settings_recheck")).strip().lower() == "q":
                return None
            app = dapp.get(tok, "/oauth2/applications/@me", base, sleep)
        return app

    try:
        if there and line(text.t("install.token_replace_ask")).strip().lower() not in ("y", "yes"):
            print(text.t("install.token_unchanged"))
            return 0
        print(text.t("install.discord_intro"))
        print(text.t("install.discord_step0"))
        print(text.t("install.discord_step1"))
        print(text.t("install.discord_step2"))
        print(text.t("install.discord_step3"))
        for tries in range(3):
            tok = secret(text.t("install.token_prompt")).strip()  # getpass prints it only after it has turned the echo off
            if not tok:
                print(text.t("install.token_empty"))
                continue
            if any(c.isspace() for c in tok) or tok.count(".") != 2:
                # The input is not shown, so say what was read without showing it: its length, dots and spaces only.
                spaces = text.t("install.token_has_spaces") if any(c.isspace() for c in tok) else ""
                print(text.t("install.token_bad_shape", n=len(tok), v1=tok.count("."), spaces=spaces))
                continue
            try:
                app = ask_app(tok)
            except dapp.BadToken:
                print(text.t("install.token_rejected"))
                continue
            break
        else:
            print(text.t("install.token_three_tries", again=again))
            return 1
        if app is None:
            print(text.t("install.token_stopped_settings", again=again))
            return 1
        print(text.t("install.app_found", v1=app.get("name", ""), v2=app.get("id", "")))
        people = [p for p in dapp.owner_choices(app) if DISCORD_ID.match(p[0])]
        if not people:
            print(text.t("install.app_no_owner"))
            return 1
        owner = people[0]
        if app.get("team") and len(people) > 1:  # the app's owner is then the team itself: ask who is the user
            print(text.t("install.team_ask"))
            for i, (uid, name, top) in enumerate(people, 1):
                print("  %d. %s%s" % (i, name or uid, text.t("install.team_owner") if top else ""))
            while True:
                pick = line(text.t("install.number_default_one")).strip() or "1"
                if pick.isdigit() and 1 <= int(pick) <= len(people):
                    owner = people[int(pick) - 1]
                    break
                print(text.t("install.number_range", n=len(people)))
        print(text.t("install.bot_owner", v1=owner[1] or owner[0]))
        last = [""]  # the temporary trouble said last, so a long one is said once, not every 3 seconds

        def look():
            """The bot's servers; while waiting, a network error, a 5xx or a timeout is said and waited out (only
            401, 403, a redirect and q end it: manager 2026-10-16)."""
            try:
                got = dapp.guilds(tok, base, sleep)
            except dapp.Unreachable as e:
                if str(e) != last[0]:
                    print(text.t("install.discord_unreachable_wait", e=e))
                    last[0] = str(e)
                return []
            if last[0]:
                print(text.t("install.discord_back"))
                last[0] = ""
            return got
        found = look()
        if not found:
            print(text.t("install.invite_intro"))
            print(dapp.invite_url(app["id"]))
            while not found:
                print(text.t("install.invite_wait", v1=dapp.WAIT // 60))
                end = clock() + dapp.WAIT
                while clock() < end:
                    sleep(dapp.POLL)
                    found = look()
                    if found:
                        break
                if not found and line(text.t("install.invite_still_waiting", v1=dapp.WAIT // 60)).strip().lower() == "q":
                    print(text.t("install.token_stopped", again=again))
                    return 1
        guild = found[0]
        if len(found) > 1:
            print(text.t("install.server_ask"))
            for i, (gid, name) in enumerate(found, 1):
                print("  %d. %s" % (i, name or gid))
            while True:
                pick = line(text.t("install.number_ask")).strip()
                if pick.isdigit() and 1 <= int(pick) <= len(found):
                    guild = found[int(pick) - 1]
                    break
                print(text.t("install.number_range_server", n=len(found)))
        if not DISCORD_ID.match(guild[0]):
            print(text.t("install.server_id_bad"))
            return 1
        print(text.t("install.server_chosen", v1=guild[1] or guild[0]))
        if not enough_permissions(tok, app["id"], guild, line, base, sleep):
            print(text.t("install.token_stopped_perms", again=again))
            return 1
    except dapp.BadToken:
        print(text.t("install.token_went_bad", again=again))
        return 1
    except dapp.Unreachable as e:
        print(text.t("install.token_unreachable", e=e, again=again))
        return 1
    except dapp.Refused as e:
        print(text.t("install.token_error", e=e, again=again))
        return 1
    except (EOFError, KeyboardInterrupt):
        print(text.t("install.token_interrupted"))
        return 1
    from altention import botmove, secret_store
    values = (tok, owner[0], guild[0])
    try:
        for name, i in TOKEN_SECRETS:  # each one 600 before anything is in it, then moved over the old one
            secret_store.write("core", name, values[i])
    except (OSError, secret_store.Refused) as e:  # its kind only: never a value
        print(text.t("install.token_write_failed", name=type(e).__name__, again=again))
        return 1
    print(text.t("install.token_written", v1=os.path.dirname(TOKEN_FILE)))
    old = os.path.expanduser(config.BOT_OLD_SETTINGS)
    if os.path.lexists(old):  # C-110: still there (the move waits, or stopped): the same token and IDs there too, so
        # a version that reads it alone (a rollback during the trial) gets the new ones (manager 2026-11-03); then the
        # rest moves, the values now the same in both places
        why = rewrite_old(old, values)
        if why:
            print(text.t("install.token_old_settings", bot_old_settings=config.BOT_OLD_SETTINGS, why=why))
        code, said, _done = botmove.move(tell=True)
        if said:
            print("%s dcbot.move %s" % ("todo" if code else "ok" if getattr(said, "code", None) == "waiting" else "changed",
                                        said))
    return 0


def enough_permissions(tok, app_id, guild, line, base, sleep):
    """The bot's permissions on the server it is to use, checked (6f: a server it was already in, added earlier with
    fewer, is used as it is otherwise): the 14 its features use (altention/dc/invite.py), or Administrator. Short:
    which ones, the link that changes them on that server, and Enter to look again, s to go on without them, q to
    stop. Not told by Discord: said, and on (doctor and the #update card look again later). False: stopped (q)."""
    import discordapp as dapp
    from altention.dc import invite
    while True:
        try:
            bits = dapp.permissions_in(tok, guild[0], base, sleep)
        except dapp.Unreachable as e:
            print(text.t("install.perms_unknown_error", e=e))
            return True
        if bits is None:
            print(text.t("install.perms_unknown"))
            return True
        lack = invite.missing(bits)
        if not lack:
            print(text.t("install.perms_ok", n=len(invite.PERMISSIONS)))
            return True
        print(text.t("install.perms_missing", v1=guild[1] or guild[0], n=len(lack), v2=text.items(lack)))
        print(text.t("install.perms_link"))
        print(invite.url(app_id, guild[0]))
        pick = line(text.t("install.perms_recheck"))
        pick = pick.strip().lower()
        if pick == "q":
            return False
        if pick == "s":
            print(text.t("install.perms_go_on", v1=text.items(lack)))
            return True


def rewrite_old(path, values):
    """The old settings file's token and IDs replaced by `values` (token, owner, guild), every spelling of those keys
    taken out (export, spaces, a second line: no old token left), its other lines kept, 600, written whole. "" done,
    else why not (its kind only). Only a regular file is opened."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return "not a file"
        with open(path, encoding="utf-8") as f:
            kept = [x for x in f.read().splitlines() if token_key(x) not in TOKEN_KEYS]
    except (OSError, UnicodeDecodeError) as e:
        return type(e).__name__
    tmp = "%s.tmp-%d" % (path, os.getpid())
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(["DISCORD_TOKEN=%s" % values[0], "OWNER_ID=%s" % values[1], "GUILD_ID=%s" % values[2]]
                              + kept) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        return type(e).__name__
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)
    return ""


LOG_SHOWN = "~/.local/state/altention/install/last.log"  # as the user is told it (Run makes it from HOME at call time)


def git_user(r):
    p = subprocess.run(["git", "config", "user.email"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       universal_newlines=True)
    if p.stdout.strip():
        r.say("ok", "core.git-user", text.t("install.git_user_ok"))
    else:
        r.say("todo", "core.git-user", text.t("install.git_user_missing"))


class Steps:
    """Each step run once, in order: one that cannot run because a step it needs did not go through is said as skip
    with the reason (never left out without a word); a step that throws is a fail of its own, in words a person can
    act on (a folder that cannot be written to), never the exception's text alone (#code-review-2 2026-10-06)."""

    def __init__(self, r):
        self.r, self.failed = r, []

    def run(self, ident, fn, *args, needs=()):
        missing = [n for n in needs if n in self.failed]
        if missing:
            self.r.say("skip", ident, text.t("install.step_needs_failed", v1=text.items(missing)))
            self.failed.append(ident)
            return None
        before = len(self.r.seen)
        try:
            out = fn(*args)
        except OSError as e:
            where = e.filename or text.t("install.unknown_place")
            self.r.say("fail", ident, text.t("install.write_failed", where=where, v1=e.strerror or e))
            self.r.note("%s: %r" % (ident, e))
            self.failed.append(ident)
            return None
        except Exception as e:  # a bug of ours: one line here, the traceback in the log
            import traceback
            self.r.note(traceback.format_exc())
            self.r.say("fail", ident, text.t("install.program_error", name=type(e).__name__))
            self.failed.append(ident)
            return None
        # a plugin that cannot be placed is said (unknown plugin.x) and left out; the step itself went through
        if any(st == "fail" or (st == "unknown" and not i.startswith("plugin.")) for st, i in self.r.said[before:]):
            self.failed.append(ident)
        return out


def main(argv):
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    if argv[:1] == ["discord"]:  # the bot's token typed in, the rest asked of Discord (and --language, passed on)
        if argv[1:] and (argv[1] != "--language" or len(argv) != 3):
            print("fail core.args %s" % text.t("install.discord_args", got=" ".join(argv[1:])))
            return 1
        if argv[1:] and not given_language(argv[2]):
            return 1
        try:
            return discord(argv)
        finally:  # (main() is called in-process by the tests: the language said ends with it)
            text.speak(None)
    return install(argv)


def discord(argv):
    """main()'s install.sh discord, its arguments checked: the token, then (a new machine) the language, then the
    whole install."""
    new = not instance_there()
    if new:  # no instance to say a language yet: the token step in the one given or guessed (ja review A1)
        text.speak(guessed_language(argv[2] if argv[1:] else None)[0])
    rc = ask_discord()
    if rc:  # stopped or refused: said why, nothing written, no install
        return rc
    if new:  # a new installation: its language shown and confirmed here (manager 11-23)
        got = confirm_language(argv[2] if argv[1:] else None)
        if got is None:  # stopped at the question: said, no install
            return 1
        code, how = got
        text.speak(code)  # what follows until the instance says it, in the one confirmed
        argv = ["discord", "--language", code, "--how", how]
    # then the whole install at once (owner 2026-10-16: one command, Claude waits for it to finish)
    print(text.t("install.install_all_next"))
    sys.stdout.flush()
    return install(argv[1:], after_discord=True)


def instance_there():
    try:
        return bool(config.instance_dir())
    except config.ConfigError:  # (named and not there: install() says so)
        return True


def given_language(code):
    """--language's code is one the engine speaks (not the tests' fake one); else said, and False."""
    if text.known(code) and code != text.FAKE:
        return True
    print("fail core.args %s" % text.t("install.language_unknown", code=code, known=", ".join(text.LANGUAGES)))
    return False


def install(argv, after_discord=False):
    def stopped(line):  # before the log is made: after install.sh discord, a last line as done() would say it too
        print(line)
        if after_discord:  # the user waits for 安裝跑完了/安裝沒跑完 (#code-review of 93e8008)
            print(text.t("install.done_failed_log", v1=line.split()[1], log_shown=LOG_SHOWN))
        return 1
    light, holds, allow, moved, language, how = False, [], [], [], None, None
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--links":
            light = True
        elif a == "--hold" and args and not args[0].startswith("-"):
            holds.append(args.pop(0))
        elif a == "--allow-time" and args and not args[0].startswith("-"):
            allow.append(args.pop(0))
        elif a == "--how" and args and after_discord:  # (main's, from confirm_language: never typed)
            how = args.pop(0)
        elif a == "--language" and args and not args[0].startswith("-"):
            language = args.pop(0)  # a new instance's language (v0.8.0 C-117 4e); an instance there keeps its own
            if not given_language(language):
                return 1
        elif a == "--moved-from" and args and not args[0].startswith("-"):
            moved.append(args.pop(0))  # an old engine folder that is gone (C-17): passed on to plugins.py apply
        else:
            print("fail core.args %s" % text.t("install.args_unknown", arg=a))
            return 1
    try:  # a named instance that is not there is said as such, before the engine check talks of machine lists
        config.instance_dir()
    except config.ConfigError as e:
        return stopped(text.t("install.core_instance_error", e=e, v1=os.path.join(config.config_dir(), "instance")))
    from altention import engine_id
    kind, why = engine_id.refusal(ENGINE, text.t("install.what_install"), with_kind=True)
    if why:  # before anything is made, the log included (code-review 2026-10-06: a worktree or a second clone); the
        return stopped("fail core.engine.%s %s" % (kind, why))  # code carries the kind, the words the language (3h)
    folder = os.path.join(os.path.expanduser("~/.local/state/altention"), "install")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lock = open(os.path.join(folder, "lock"), "w")
    try:  # the lock before the log: a second run must not empty the log of the one running
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return stopped(text.t("install.lock_busy"))
    r = Run()
    st = Steps(r)
    st.run("core.pointer", lambda: engine_id.write_pointer(ENGINE))  # where this machine's engine is, for the supervisor
    inst = st.run("core.instance", find_instance, r, light, language, how)
    if not inst and "core.instance" not in st.failed:
        st.failed.append("core.instance")  # a todo or a skip: nothing that needs the instance can run
    st.run("core.skills", skills, r)
    st.run("core.entry", entry, r)
    st.run("core.path", path_check, r)
    st.run("core.links", links, r, inst, needs=["core.instance"])
    if light:
        done(r, st, text.t("install.what_light"))
        return r.code()
    st.run("core.needs", needs, r)
    st.run("core.ssh", ssh, r, inst, needs=["core.instance"])
    st.run("core.plugins-external", external_plugins, r, needs=["core.instance"])
    if inst:
        hold_until_setup(r, holds)
    here = st.run("core.plugins", plugins_here, r, holds, needs=["core.instance"])
    found, bot_here = here if here else ([], False)
    ok = st.run("core.install", install_plugins, r, found, needs=["core.instance", "core.plugins"])
    if ok is False:
        st.failed.append("core.install")
    st.run("core.backup", backups, r, getattr(plugins_here, "on", ()), needs=["core.instance", "core.plugins", "core.install"])
    st.run("core.apply", write_schedules, r, getattr(plugins_here, "held", holds), allow, moved,
           needs=["core.instance", "core.plugins", "core.install"])
    st.run("dcbot.token", token, r, bot_here, needs=["core.instance", "core.plugins"])
    st.run("core.setup-folder", setup_folder, r, bot_here, needs=["core.instance", "core.plugins"])
    st.run("core.catalog", catalog_look, r, bot_here, needs=["core.instance", "core.plugins"])
    st.run("core.plugin-channels", plugin_channels, r, bot_here, needs=["core.instance", "core.plugins", "core.install"])
    st.run("core.git-user", git_user, r)
    r.say("ok", "core.log", text.t("install.log_path", log_path=r.log_path))
    done(r, st, text.t("install.what_install"))
    return r.code()


def done(r, st, what):
    """The last line: ok core.done only when everything went through or was left to the user (ops/apply.py looks
    for it); else which steps it stopped at (#code-review-2 2026-10-06)."""
    stopped = [i for st_, i in r.said if st_ in ("fail", "unknown")]
    if r.code() == 1:
        r.say("fail", "core.done", text.t("install.done_not_finished", what=what, v1=text.items(dict.fromkeys(stopped)) or text.t("install.a_step")))
    else:  # "ok core.done " stays the start of the line: ops/apply.py waits for it
        left = [i for st_, i in r.said if st_ == "todo"]
        r.say("ok", "core.done", text.t("install.done_finished", what=what, v1=text.t("install.done_left", v1=text.items(dict.fromkeys(left)))
                                                if left else "", v2=text.t("install.done_setup_pending") if setup_pending() else ""))


def run_main(argv):
    """main(), with Ctrl-C said in one line, exit status 130 (manager 2026-10-20: a traceback was all it showed; the
    running setup item stops with it, plugin_update._run)."""
    try:
        return main(argv)
    except KeyboardInterrupt:
        print("\n" + text.t("install.stopped"), flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(run_main(sys.argv[1:]))
