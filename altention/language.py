"""v0.8.0 C-117 stage 4a: this installation's language changed (altention language set <code>).

It writes "core.language" in the instance's plugins.json (temp + rename) and commits it under the instance's git
lock (the sync's own: standby.instance_lock), then pushes when there is a remote. Not pushed (no remote, or the push
failed) is said and is no failure: the sync pushes it next round (manager 11-23). The file not written or not
committed is a failure, and the file is put back.

Then what shows the language now is shown in it at once (manager 11-23): this machine's schedules of every plugin
on here that are marked "redraws_board" in its plugin.json are run once, as their crontab lines say (the core
names no plugin); a board no marked schedule draws changes at its next run, and when is said. The bot reads the
setting within a minute (dcbot/bot/messages.py load()); the other machines on their next sync. Messages already posted stay in the language they were written in.
"""
import json
import os
import re
import signal
import subprocess

from . import config, standby, text

BOARD_RUN_SECS = 180  # one board schedule run at most this long
RECORDS_RUN_SECS = 300  # the system check's round (doctor.py --watch asks every machine) at most this long
ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARK = re.compile(r"#\s*altention:([A-Za-z0-9_-]+)(?:/([A-Za-z0-9_.-]+))?\s*$")  # ops/plancore.py NEW_MARK


class Failed(Exception):
    pass


def settings_path(inst):
    return os.path.join(inst, "plugins.json")


def git_said(out):
    """git's one line worth saying: its first fatal:/error: line, else its last line (200 characters at most)."""
    lines = [x.strip() for x in (out or "").splitlines() if x.strip()]
    said = next((x for x in lines if x.startswith(("fatal:", "error:", "!"))), lines[-1] if lines else "")
    return said[:200]


def edited(before, d, code):
    """The file's new text: only the language's value changed (or one line added at the top of "core") when that
    reads back as exactly `d`, so the rest keeps the way it was written by hand; else the whole of `d` written out."""
    for pattern, put in ((r'("language"\s*:\s*)"[^"\\]*"', lambda m: m.group(1) + json.dumps(code)),
                         (r'("core"\s*:\s*\{)([ \t]*\n?)([ \t]*)',
                          lambda m: '%s%s%s"language": %s,%s%s' % (m.group(1), m.group(2) or "\n", m.group(3) or "    ",
                                                                  json.dumps(code), m.group(2) or "\n", m.group(3) or "    "))):
        if before and len(re.findall(pattern, before)) == 1:
            new = re.sub(pattern, put, before)
            try:
                if json.loads(new) == d:
                    return new
            except ValueError:
                pass
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def write(inst, code):
    """core.language set to `code` in the instance's plugins.json and committed, under the instance's lock.
    True when it changed, False when it said so already; Failed (file put back) when not written or committed."""
    path = settings_path(inst)
    git = ["git", "-C", inst]
    if subprocess.run(git + ["rev-parse", "--absolute-git-dir"], capture_output=True, timeout=60).returncode != 0:
        raise Failed(text.t("language.not_repo", path=inst))
    try:
        lock = standby.instance_lock(inst)
    except standby.Failed:  # (its words are not in the table yet: ours, #code-review-2 on b803f8ef)
        raise Failed(text.t("language.locked"))
    try:
        try:
            with open(path, encoding="utf-8") as f:
                before = f.read()
            d = json.loads(before) if before.strip() else {}
        except FileNotFoundError:
            before, d = None, {}
        except (OSError, ValueError) as e:
            raise Failed(text.t("language.unreadable", path=path, why="%s: %s" % (type(e).__name__, e)))
        if not isinstance(d, dict) or not isinstance(d.get("core", {}), dict):
            raise Failed(text.t("language.not_object", path=path))
        if d.get("core", {}).get("language") == code:
            return False
        d.setdefault("core", {})["language"] = code
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(edited(before, d, code))
            os.replace(path + ".tmp", path)
        except OSError as e:
            raise Failed(text.t("language.not_written", path=path, why="%s: %s" % (type(e).__name__, e)))
        r = subprocess.run(git + ["add", "plugins.json"], capture_output=True, text=True, timeout=60)
        who = [] if subprocess.run(git + ["config", "user.email"], capture_output=True, timeout=60).stdout.strip() else \
            ["-c", "user.name=altention", "-c", "user.email=altention@localhost"]
        if r.returncode == 0:
            r = subprocess.run(git[:1] + who + git[1:] + ["commit", "-q", "-m", "language: core.language set to %s" % code,
                                                           "--", "plugins.json"], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            if before is None:
                os.remove(path)
            else:
                with open(path, "w", encoding="utf-8") as f:  # (put back: a language said not set must not be set)
                    f.write(before)
            subprocess.run(git + ["reset", "-q", "--", "plugins.json"], capture_output=True, timeout=60)
            raise Failed(text.t("language.not_committed", why=git_said(r.stderr or r.stdout) or r.returncode))
        return True
    finally:
        lock.close()


def push(inst):
    """None when pushed; else what to say (no remote, or why the push failed): never a failure."""
    git = ["git", "-C", inst]
    try:
        if not subprocess.run(git + ["remote"], capture_output=True, text=True, timeout=60).stdout.strip():
            return text.t("language.no_remote")
        r = subprocess.run(git + ["push", "-q"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return text.t("language.not_pushed", why="%s: %s" % (type(e).__name__, e))
    if r.returncode != 0:
        return text.t("language.not_pushed", why=git_said(r.stderr or r.stdout) or r.returncode)
    return None


def board_plugins():
    """{name: (folder, [names of its schedules marked "redraws_board"])} of the plugins on this machine that have
    a board channel (external ones too)."""
    from . import plugin
    rows, _problems = plugin.on_this_machine()
    return dict((r[0], (r[1], [x.get("name") for x in r[2].get("schedules") or []
                               if isinstance(x, dict) and x.get("redraws_board") is True]))
                for r in rows if r[3] == "on" and isinstance(r[2], dict) and isinstance(r[1], str)
                and any(isinstance(c, dict) and c.get("kind") == "board" for c in r[2].get("channels") or []))


def cron_command(field):
    """What cron runs of a line's command field (crontab(5)): "\\%" is a "%"; the first other "%" ends the command
    (the rest is its input, not run here). apply writes a "%" of a command as "\\%" (ops/plancore.py)."""
    out, i = [], 0
    while i < len(field):
        if field.startswith("\\%", i):
            out.append("%")
            i += 2
        elif field[i] == "%":
            break
        else:
            out.append(field[i])
            i += 1
    return "".join(out)


def crontab_text():
    try:
        return subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def records_line(crontab):
    """The command of this engine's core/watch crontab line (doctor.py --watch, on the bot's machine and a standby),
    None when there is none here. Its round writes the records the boards' list of problems shows, each worded in
    the language of when it ran (ops/doctor.py keep_records): run before the boards, they show the new language at
    once, not up to 15 minutes later (v0.8.0 ja review A7). Its telling is once in 6 hours a problem, as always."""
    homes = set(os.path.join(f, "ops", "doctor.py") for f in (ENGINE, os.path.realpath(ENGINE)))
    for line in crontab.splitlines():
        m = MARK.search(line)
        if line.lstrip().startswith("#") or not m or (m.group(1), m.group(2)) != ("core", "watch"):
            continue
        if not any(h in line for h in homes):
            continue  # (another engine's line, with the same marker)
        parts = line[:m.start()].strip().split(None, 5)
        if len(parts) == 6 and cron_command(parts[-1]).strip():
            return cron_command(parts[-1])
    return None


def board_lines(plugins, crontab=None):
    """([(plugin/schedule, command)] to run, [(plugin, when)] whose board changes at its next run) from the crontab
    lines of `plugins` (board_plugins()): a line is a plugin's when its command is in that plugin's own folder (an
    external plugin's too; another engine's line with the same marker is not this machine's plugin); it is run when
    its schedule is marked "redraws_board" (manager 11-23: an unmarked one may cost usage or write data: not run)."""
    if crontab is None:
        crontab = crontab_text()
    home = os.path.expanduser("~")
    run, later = [], {}
    for line in crontab.splitlines():
        m = MARK.search(line)
        if line.lstrip().startswith("#") or not m or m.group(1) not in plugins:
            continue
        folder, marked = plugins[m.group(1)]
        homes = set(os.path.join(f, "") for f in (os.path.abspath(folder), os.path.realpath(folder)))
        if not any(h in line.replace("~/", home + "/") for h in homes):
            continue  # (another engine's line, with the same marker)
        body = line[:m.start()].strip()
        parts = body.split(None, 1 if body.startswith("@") else 5)
        if len(parts) not in (2, 6) or not cron_command(parts[-1]).strip():
            continue
        if m.group(2) and m.group(2) in marked:
            run.append(("%s/%s" % (m.group(1), m.group(2)), cron_command(parts[-1])))
        else:
            later.setdefault(m.group(1), " ".join(parts[:-1]))
    ran = set(r[0].split("/")[0] for r in run)
    return run, sorted((p, when_words(w)) for p, w in later.items() if p not in ran)


def when_words(field):
    """A crontab time field said plainly when it is a simple one ("7 * * * *": every hour at :07), else as it is."""
    f = field.split()
    if len(f) == 5 and f[1:] == ["*", "*", "*", "*"]:
        if f[0].isdigit():
            return text.t("language.hourly_at", minute="%02d" % int(f[0]))
        if f[0].startswith("*/") and f[0][2:].isdigit():
            return text.t("language.every_minutes", n=int(f[0][2:]))
    return field


def run_once(command, secs):
    """True when `command` (sh) ended well within `secs`; past that its whole process group is killed."""
    try:
        p = subprocess.Popen(["/bin/sh", "-c", command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    try:
        return p.wait(timeout=secs) == 0
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.wait()
        return False


def refresh_boards(say=print):
    """The system check's round first when it runs here (records_line()), then each board schedule here run once
    (BOARD_RUN_SECS at most); what it did said, nothing raised."""
    tab = crontab_text()
    watch = records_line(tab)
    if watch:
        say(text.t("language.records_ran" if run_once(watch, RECORDS_RUN_SECS) else "language.records_failed"))
    try:
        lines, later = board_lines(board_plugins(), tab)
    except Exception as e:  # (showing the boards is a courtesy: the language is set already)
        say(text.t("language.boards_unknown", why="%s: %s" % (type(e).__name__, e)))
        return
    if not lines and not later:
        say(text.t("language.boards_none"))
    for name, command in lines:
        say(text.t("language.board_ran" if run_once(command, BOARD_RUN_SECS) else "language.board_failed", name=name))
    for name, when in later:
        say(text.t("language.board_later", name=name, when=when))


def set_language(code, say=print, boards=True):
    """altention language set: 0 done (or already so), 1 refused (a code not known), 2 not done."""
    if not text.known(code) or code == text.FAKE:
        say(text.t("language.unknown", code=code, known=", ".join(text.LANGUAGES)))
        return 1
    inst = config.instance_dir()
    if not inst or not os.path.isdir(inst):
        say(text.t("language.no_instance"))
        return 2
    try:
        changed = write(inst, code)
    except Failed as e:
        say(text.t("language.failed", why=str(e)))
        return 2
    if not changed:
        say(text.t("language.same", code=code))
        return 0
    say(text.t("language.done", code=code))
    note = push(inst)
    if note:
        say(note)
    if boards:
        refresh_boards(say)
    try:  # (v0.8.0 C-117 4d: this machine's ~/.claude/CLAUDE.md says the new language now; the others at their sync)
        from . import sync
        sync.compose_global(inst, lambda words: None)
    except Exception as e:
        say(text.t("language.global_failed", why=str(e)))
    say(text.t("language.next"))
    return 0
