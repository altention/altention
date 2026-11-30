#!/usr/bin/env python3
"""The cron entry of the engine updater (3a.10): runs one round of altention/update.py; when that cannot run to its
end (it does not load, it throws, it takes too long), fast-forwards the engine by plain git and writes why into the
alerts file itself. Standard library only, nothing of the engine imported, as short as it can be: the one thing
here a broken update.py cannot take down (manager 2026-10-06). altention/cron_sync.py is its twin for the sync."""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time

ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DONE = "ALT-UPDATE-DONE"  # update.py prints it when a round came to its end (told or not)


REPEAT = " ×%d"  # an alert's count, after its words: no words of any language (i18n 2b; the launchers import nothing)

# The words people read (i18n 3e'; manager 11-21): from locale/<language>/cron.json (one table for cron_update.py
# and cron_sync.py), read here by a copy of altention/engine_id.py's reader (itself a copy of altention/update.py's
# and of altention/text.py's lookup() and fill()), because this file must not depend on the engine loading. Every
# copy is the same word for word between the "words reader" marks, its own name in _NAME, and reads as text.py does:
# altention/tests/test_words_reader.py finds them all and checks both, so changing one is changing all of them. It
# never raises: a table that cannot be read is passed over (the next language, at last the key itself). The language
# is read without words of its own, so no guard against asking for it while it is asked for. A round's tables are read before it moves anything (_read_words()).
_NAME = "cron_update"  # what the reader's stderr line starts with


def _language():
    """The instance's core.language, found the way altention/config.py finds the instance; _DEFAULT when there is
    none or it cannot be read (never raises, says nothing)."""
    try:
        named = os.environ.get("ALT_INSTANCE")
        pointer = os.path.expanduser("~/.config/altention/instance")
        if not named and os.path.exists(pointer):
            with open(pointer) as f:
                named = f.readline().strip()
        if named == "-":
            return _DEFAULT
        inst = os.path.expanduser(named) if named else os.path.join(
            os.path.expanduser(os.environ.get("ALT_ROOT") or "~/altention"), "instance")
        with open(os.path.join(inst, "plugins.json"), encoding="utf-8") as f:
            lang = json.load(f).get("core", {}).get("language")
        return lang.strip() if isinstance(lang, str) and lang.strip() else _DEFAULT
    except Exception:  # the words must not stop the round
        return _DEFAULT


def _locale_dir():
    return os.path.join(ENGINE, "altention", "locale")


# --- words reader v1: the same in every copy, word for word (altention/tests/test_words_reader.py) ---
_LANGUAGES, _FALLBACK, _DEFAULT = ("zh-TW", "en", "ja"), "en", "zh-TW"  # text.LANGUAGES, FALLBACK, DEFAULT
_FAKE, _FAKE_ON = "xx", "ALTENTION_FAKE_LANGUAGE"  # text.FAKE, FAKE_ON (tests only)
_tables = {}


def _table(language, area):
    """text.table()."""
    got = _tables.get((language, area))
    if got is None:
        path = os.path.join(_locale_dir(), language, area + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                got = json.load(f)
            if not isinstance(got, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            got = {}
        except (OSError, ValueError) as e:
            print("%s: %s cannot be read (%s); the words of other languages are used" % (_NAME, path, e), file=sys.stderr)
            got = {}
        _tables[(language, area)] = got
    return got


def _lookup(key, language):
    """text.lookup(key, language) with a language given."""
    if language == _FAKE and os.environ.get(_FAKE_ON) == "1":
        said = _lookup(key, _DEFAULT)
        return None if said is None else "\u27e6%s\u27e7" % said
    language = language if language in _LANGUAGES else _DEFAULT
    area = key.split(".", 1)[0]
    for one in dict.fromkeys((language, _FALLBACK, _DEFAULT)):
        said = _table(one, area).get(key)
        if isinstance(said, str) and said:
            return said
    return None


def _fill(words, fields):
    """text.fill()."""
    try:
        return words.format(**fields) if fields else words
    except (KeyError, IndexError, ValueError):
        return words
# --- end words reader ---


def _t(key, **fields):
    """text.t(), in the installation's language (_language())."""
    try:
        language = _language()
    except Exception:  # the words must not stop the round
        language = _DEFAULT
    return _fill(_lookup(key, language) or key, fields)


def _read_words():
    """A round's tables read before it moves anything (as update.py's, #code-review-2 on 35af8545): the fallback's
    fast-forward puts the new version's locale files on the disk under the running old code; a table first read after
    it would say a key renamed or gone as the key itself. The tables of an earlier round are let go."""
    _tables.clear()
    language = _language()
    for one in dict.fromkeys((language if language in _LANGUAGES else _DEFAULT, _FALLBACK, _DEFAULT)):
        _table(one, "cron")


class alt_text(object):  # noqa: N801 (read as everywhere else: alt_text.t(…))
    t = staticmethod(_t)



def repeats(said):
    """How many times an alert row's text says it came: its " ×N", or the "（共 N 次）" of rows written before; 1."""
    head, mark, count = said.rpartition(" ×")
    if mark and count.isdigit():
        return int(count)
    head, mark, count = said.rpartition("（共 ")  # i18n: keep (rows an engine before i18n 2b-d wrote)
    return int(count[:-3]) if mark and count.endswith(" 次）") and count[:-3].isdigit() else 1  # i18n: keep (same)


def add_alert(rows, stamp, source, kind, text, keep=200):
    """The alerts file's rows with this one added: one source and kind keeps one row, the newest, counted (an
    earlier one is taken out), so kinds repeating, even in turn, never push the others out; then the last `keep`. The same in update.py,
    sync.py and both cron launchers (manager 2026-10-07)."""
    text = " ".join(str(text).split())
    for i in range(len(rows) - 1, -1, -1):  # an earlier row of the same source and kind: this one takes its place
        row = rows[i].rstrip("\n").split("\t", 3)
        if len(row) == 4 and row[1] == source and row[2] == kind:
            n = repeats(row[3]) + 1
            text, rows = text + REPEAT % n, rows[:i] + rows[i + 1:]
            break
    return (rows + ["%s\t%s\t%s\t%s\n" % (stamp, source, kind, text)])[-keep:]


def write_alert(source, kind, text):
    """add_alert() into ~/.local/state/altention/alerts under its lock; never raises."""
    try:
        folder = os.path.expanduser("~/.local/state/altention")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "alerts"), "a+", errors="replace") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            rows = add_alert(f.readlines(), time.strftime("%Y-%m-%dT%H:%M:%S%z"), source, kind, text)
            f.seek(0)
            f.truncate()
            f.writelines(rows)
    except OSError:
        pass


def note(text, kind="fallback"):
    """One line in the alerts file (write_alert)."""
    write_alert("cron-update", kind, text)


def elsewhere():
    """Why this checkout is not this machine's engine, or "" when it is (a worktree; or the installer's pointer, else
    ~/altention/engine when it is there, names another): then nothing is run or written. The rules of
    altention/engine_id.py, short (the agreement test holds them together)."""
    import pwd
    if os.environ.get("ALT_TEST_ANY_ENGINE") == "1":  # the tests' switch: only outside the real home
        try:
            if os.path.realpath(os.path.expanduser("~")) != os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir):
                return ""
        except KeyError:
            pass
    here = os.path.realpath(ENGINE)
    if os.path.isfile(os.path.join(here, ".git")):
        return alt_text.t("cron.elsewhere.worktree", here=here)
    try:
        with open(os.path.expanduser("~/.config/altention/engine")) as f:
            named = os.path.expanduser(f.readline().strip())
    except (OSError, UnicodeDecodeError):
        named = ""
    root = os.path.expanduser(os.environ.get("ALT_ROOT") or "~/altention")
    for place, source in ([(named, alt_text.t("cron.elsewhere.by_pointer"))] if named and os.path.isdir(named) else []) + [
            (os.path.join(root, "engine"), alt_text.t("cron.elsewhere.by_default"))]:
        if os.path.isdir(place):
            return "" if os.path.realpath(place) == here else alt_text.t("cron.elsewhere.other", engine=os.path.realpath(place), source=source, here=here)
    return ""


def refused():
    """The upstream hash update.py is refusing (its last_alive-update, plain JSON), or "": the same reading as
    sync.refused_hash() and update.blocked_hash(). No file: no record; unreadable: no record, and written down."""
    import json
    path = os.path.expanduser("~/.local/state/altention/last_alive-update")
    try:
        with open(path) as f:
            got = json.load(f)
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as e:
        note(alt_text.t("cron.blocked.unreadable", path=path, e=e), "alive-unreadable")
        return ""
    if not isinstance(got, dict):  # [] or a bare value: no record either, and said like an unreadable one
        note(alt_text.t("cron.blocked.not_object", path=path), "alive-unreadable")
        return ""
    b = got.get("blocked")
    return b.get("hash", "") if isinstance(b, dict) and isinstance(b.get("hash"), str) else ""


def stacked(h):
    """Is `h` in the upstream's history, below it, and not yet in HEAD? (sync.stacked_on, by plain git.)"""
    def under(a, b):
        return subprocess.run(["git", "-C", ENGINE, "merge-base", "--is-ancestor", a, b], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=60).returncode == 0
    return under(h, "@{u}") and not under(h, "HEAD")


def rev(spec):
    return subprocess.run(["git", "-C", ENGINE, "rev-parse", "-q", "--verify", spec], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, universal_newlines=True, timeout=60).stdout.strip()


def after_ff(before):
    """C-09: the plain fast-forward moved HEAD from `before`. update.py's after_move, short and without pip (this
    runs when update.py is what broke): dcbot/requirements.txt changed and the bot's venv here → no restart,
    deps-pending written (doctor says it; update.py, once back, installs and restarts), and so too when packages of an
    earlier move are still pending (its record kept, now for this HEAD; #code-review of 5c3ee2f); else, the bot's version
    (dcbot/ and altention/) changed and its supervisor runs here → deploy.sh's restart flag. "" or what it did."""
    after = rev("HEAD")
    if not before or before == after:
        return ""
    folder = os.path.expanduser("~/.local/state/altention")
    try:  # packages an earlier move still waits for (update.py's deps-pending): no restart into this one either
        with open(os.path.join(folder, "deps-pending")) as f:
            pending = json.load(f)
        pending = pending if isinstance(pending, dict) else None
    except (OSError, ValueError):
        pending = None
    if os.path.exists(os.path.join(ENGINE, "dcbot", ".venv", "bin", "python")) and (
            pending or rev("%s:dcbot/requirements.txt" % before) != rev("%s:dcbot/requirements.txt" % after)):
        why = str((pending or {}).get("why") or alt_text.t("cron.deps.why"))
        record = dict(pending or {}, head=after, why=why, at=time.time())  # as update.py's after_move: kept, for HEAD
        try:
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "deps-pending.tmp"), "w") as f:
                json.dump(record, f)
            os.replace(os.path.join(folder, "deps-pending.tmp"), os.path.join(folder, "deps-pending"))
        except OSError:
            pass
        note(alt_text.t("cron.deps.note", head=after[:12], why=why), "deps")
        return alt_text.t("cron.deps.done")
    if all(rev("%s:%s" % (before, p)) == rev("%s:%s" % (after, p)) for p in ("dcbot", "altention")):
        return ""
    try:  # this engine's supervisor runs here (update.py bot_running)
        with open(os.path.join(ENGINE, "dcbot", "state", "supervisor.pid")) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        if os.path.isdir("/proc"):
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                if b"supervisor" not in f.read():
                    return ""
        flag = os.path.join(ENGINE, "dcbot", "state", "restart-requested")
        with open(flag + ".tmp", "w") as f:
            f.write('{"channel": ""}\n')  # as deploy.sh writes it: #audit only
        os.replace(flag + ".tmp", flag)
        return alt_text.t("cron.restart.flagged")
    except (OSError, ValueError):
        return ""


UPDATE_MODES = ("notify", "release", "branch")  # update.py's: the plain fast-forward runs only for "branch"


def update_mode():
    """(mode, problem): the instance's core.update, read the way altention/config.py finds the instance (the same
    reading is copied into cron_update.py, cron_sync.py, sync.py and dcbot/supervisor.py; the agreement test holds
    them together).
    plugins.json read and the key not set: "notify". No instance or no plugins.json to be seen (a share not mounted
    yet, a machine that left its instance): the mode last read. The settings cannot be read, or the value is none of
    UPDATE_MODES: the mode last read too, and `problem` says why: a comma too many in plugins.json must not stop a
    machine that follows its branch from getting fixes. The mode last read is update-mode (written by update.py),
    "notify" when there is none, and then `problem` says that too (C-04)."""
    def last(problem="", unseen=""):
        """The mode last read, with `problem`; none (or not one of UPDATE_MODES): notify, and why, `unseen` being
        what was not seen (C-04: a machine that never read its settings is told it does not update by itself)."""
        try:
            with open(os.path.expanduser("~/.local/state/altention/update-mode")) as f:
                m = json.load(f).get("mode")
        except (OSError, ValueError, AttributeError):
            m = None
        if m in UPDATE_MODES:
            return m, problem
        return "notify", problem or alt_text.t("cron.mode.unknown", why=unseen or alt_text.t("cron.mode.last_unusable"))
    named = os.environ.get("ALT_INSTANCE")
    pointer = os.path.expanduser("~/.config/altention/instance")
    if not named and os.path.exists(pointer):
        try:
            with open(pointer) as f:
                named = f.readline().strip()
        except (OSError, UnicodeDecodeError) as e:
            return last(alt_text.t("cron.mode.pointer_unreadable", pointer=pointer, e=e))
    if named == "-":  # this machine has left its instance
        return last(unseen=alt_text.t("cron.mode.left"))
    if named:
        inst = os.path.expanduser(named)
        if not os.path.isdir(inst):
            return last(alt_text.t("cron.mode.no_folder", inst=inst))
    else:
        inst = os.path.join(os.path.expanduser(os.environ.get("ALT_ROOT") or "~/altention"), "instance")
        if not os.path.isdir(inst):
            return last(unseen=alt_text.t("cron.mode.unseen", inst=inst))
    path = os.path.join(inst, "plugins.json")
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except FileNotFoundError:
        return last(unseen=alt_text.t("cron.mode.no_file", path=path))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return last(alt_text.t("cron.mode.unreadable", path=path, e=e))
    core = got.get("core", {}) if isinstance(got, dict) else None
    if not isinstance(core, dict):
        return last(alt_text.t("cron.mode.core_not_object" if isinstance(got, dict) else "cron.mode.not_object", path=path))
    mode = core.get("update", "notify")
    if mode not in UPDATE_MODES:
        return last(alt_text.t("cron.mode.bad", path=path, mode=json.dumps(mode, ensure_ascii=False)[:40]))
    return mode, ""


def plain_ff():
    """git fetch and merge --ff-only under the repo's lock; nothing when it is taken or a rebase is underway, nor when
    the instance's core.update is not "branch" (notify and release never take the branch: manager 2026-10-14)."""
    mode, _ = update_mode()
    if mode != "branch":
        return alt_text.t("cron.ff.not_branch", mode=mode)
    gd = os.path.join(ENGINE, ".git")
    if not os.path.isdir(gd) or any(os.path.exists(os.path.join(gd, n)) for n in ("rebase-merge", "rebase-apply", "index.lock")):
        return alt_text.t("cron.ff.not_checkout")
    try:
        lock = open(os.path.join(gd, "altention-git.lock"), "a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return alt_text.t("cron.ff.locked")
    with lock:
        before = rev("HEAD")
        for args in (["fetch", "-q"], ["merge", "--ff-only", "-q", "@{u}"]):
            if args[0] == "merge" and refused() and refused() == subprocess.run(
                    ["git", "-C", ENGINE, "rev-parse", "@{u}"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    universal_newlines=True, timeout=60).stdout.strip():
                return alt_text.t("cron.ff.refused", upstream=refused()[:12])
            if args[0] == "merge" and refused() and stacked(refused()):  # nobody checking: pulled, never quietly
                note(alt_text.t("cron.ff.stacked", refused=refused()[:12], upstream=subprocess.run(
                    ["git", "-C", ENGINE, "rev-parse", "--short=12", "@{u}"], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, universal_newlines=True, timeout=60).stdout.strip()), "stacked-on-refused")
            try:
                r = subprocess.run(["git", "-C", ENGINE] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   universal_newlines=True, timeout=300, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as e:
                return alt_text.t("cron.ff.git_error", command=args[0], e=e)
            if r.returncode != 0:
                return alt_text.t("cron.ff.git_failed", command=args[0], output=r.stdout.strip()[:200])
        done = after_ff(before)
    return alt_text.t("cron.ff.done") + (alt_text.t("cron.ff.done_then", done=done) if done else "")


LOG_KEPT = 500  # the cron line appends this file's output to ~/.local/state/altention/cron-update.log


def trim_log():
    """The cron line's log, cut to its last LOG_KEPT lines before this round adds to it (never fails the round)."""
    path = os.path.expanduser("~/.local/state/altention/cron-update.log")
    try:
        with open(path, "r+", errors="replace") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            rows = f.readlines()
            if len(rows) > LOG_KEPT:
                f.seek(0)
                f.truncate()
                f.writelines(rows[-LOG_KEPT:])
    except OSError:
        pass


CRON = "ALT-CRON"  # i18n 2b: the code of a line doctor reads (not-ours, fallback), before its words


def say(text, code=None):
    """One line for the cron line's log: when, and what happened; with `code`, "ALT-CRON <code>" before the words
    (doctor goes by it, never by the words: they may be any language)."""
    print("%s %s%s" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), "%s %s " % (CRON, code) if code else "",
                        " ".join(str(text).split())), flush=True)


def main(argv=()):
    argv = list(argv)
    if "-h" in argv or "--help" in argv:  # spec §11.1 (C-150): says how, does nothing
        print(__doc__)
        return 0
    if argv:  # cron gives none: anything else is a mistake, never a reason to run a round
        print(alt_text.t("cron.args", args=" ".join(argv)))
        return 2
    why = elsewhere()
    if why:  # another checkout: nothing run, nothing written but this line on stdout (the cron line keeps it)
        say(alt_text.t("cron.not_ours", why=why), code="not-ours")
        return 0
    trim_log()
    try:  # (never stops the round nor the fallback: its words then read as they come; #code-review on 6500b2e0)
        _read_words()
    except Exception:
        pass
    try:
        return round_or_fallback()
    except BaseException as e:  # the one thing this file must never miss: the fallback (manager 2026-10-06)
        if isinstance(e, KeyboardInterrupt):
            raise
        note(alt_text.t("cron.crashed", name=type(e).__name__, e=e, result=plain_ff()))
        return 1


def round_or_fallback():
    try:
        p = subprocess.Popen([sys.executable, os.path.join(ENGINE, "altention", "update.py")], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, universal_newlines=True, errors="replace",
                             stdin=subprocess.DEVNULL, start_new_session=True)
        out, _ = p.communicate(timeout=900)
        if DONE in out.splitlines():
            say(alt_text.t("cron.round_done_with", returncode=p.returncode, line=out.strip().splitlines()[-2][:200])
                if len(out.strip().splitlines()) > 1 else alt_text.t("cron.round_done", returncode=p.returncode))
            return p.returncode
        why = alt_text.t("cron.update.unfinished", returncode=p.returncode, output=out.strip()[-200:])
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        why = alt_text.t("cron.update.timeout")
    except OSError as e:
        why = alt_text.t("cron.update.no_start", e=e)
    result = plain_ff()
    note(alt_text.t("cron.fallback.note", why=why, result=result))
    say(alt_text.t("cron.fallback.said", result=result, why=why), code="fallback")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
