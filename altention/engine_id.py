#!/usr/bin/env python3
"""Is this checkout this machine's engine? Asked by everything that writes the machine's state: plugins.py apply
--write and restore, the install and uninstall scripts, instance.py's writing commands (the supervisor has its own
copy of the same rules, so that it never depends on code it may have to roll back).

  check(engine) -> ("official", here, "") | ("other", where this machine's engine is, why) | ("unknown", "", why)

"other": a worktree of another checkout (.git is a file), or this machine has its engine somewhere else (the machine
list's engine for it, ~/altention/engine, or where the altention command points). "unknown": it cannot be told (the machine list cannot be read; the checkout's .git, or one of those places, is
a link to somewhere not there: a share not mounted yet; a folder without .git that holds no engine). An engine
unpacked from an archive (no .git at all, its files there) is decided by the same places as a clone. Anything but "official" means: write nothing. A new machine
(none of those there yet) is "official". Without that, running a write from a worktree or a second clone added
every cron line and hook again and started a second bot on the same token (code-review 2026-10-06).

Tests: ALT_TEST_ANY_ENGINE=1 counts only while HOME is not the user's real home (altention/testing.py sets it with
the throwaway home), so no switch works in the real home.

  python3 altention/engine_id.py     # prints ALT-ENGINE-OK <path>, or why not (exit 1): for the shell scripts
Standard library only, Python 3.8.
"""
import json
import os
import pwd
import sys

OK = "ALT-ENGINE-OK"
ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The words people read (i18n; manager 11-23): from locale/<language>/engine_id.json, read here by a copy of
# altention/update.py's reader (itself a copy of altention/text.py's lookup() and fill()), because this file is
# run before the engine can be imported and must not depend on it. Every copy is the same word for word
# between the "words reader" marks, its own name in _NAME, and reads as text.py does: altention/tests/
# test_words_reader.py finds them all and checks both, so changing one is changing all of them. It never
# raises: a table that cannot be read is passed over (the next language, at last the key itself). The language is
# read without words of its own (unlike update.py's), so no guard against asking for it while it is asked for.
_NAME = "engine_id"  # what the reader's stderr line starts with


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
    except Exception:  # the words must not stop the check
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
    except Exception:  # the words must not stop the check
        language = _DEFAULT
    return _fill(_lookup(key, language) or key, fields)


class alt_text(object):  # noqa: N801 (read as everywhere else: alt_text.t(…))
    t = staticmethod(_t)


def test_override():
    if os.environ.get("ALT_TEST_ANY_ENGINE") != "1":
        return False
    try:
        real = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        return False
    return os.path.realpath(os.path.expanduser("~")) != real


def main_checkout(dotgit_file):
    """The checkout a worktree belongs to, from its .git file ("gitdir: <main>/.git/worktrees/<name>"), or ""."""
    try:
        with open(dotgit_file) as f:
            line = f.readline().strip()
    except OSError:
        return ""
    if not line.startswith("gitdir:"):
        return ""
    gitdir = os.path.realpath(os.path.join(os.path.dirname(dotgit_file), line[7:].strip()))
    parts = gitdir.split(os.sep)
    if len(parts) > 2 and parts[-2] == "worktrees":
        return os.path.dirname(os.path.dirname(os.path.dirname(gitdir)))
    return os.path.dirname(gitdir)


POINTER = "~/.config/altention/engine"  # this machine's engine, written by the installer from that engine


def pointed():
    """The engine the pointer file names, or "" when there is none, it cannot be read, or it names a folder that is
    not there (then the places below decide: a broken pointer never refuses on its own)."""
    try:
        with open(os.path.expanduser(POINTER)) as f:
            path = os.path.expanduser(f.readline().strip())
    except (OSError, UnicodeDecodeError):
        return ""
    return path if path and os.path.isdir(path) else ""


def write_pointer(engine):
    """Write the pointer (the installer, once check() said official): its real path, atomically."""
    path = os.path.expanduser(POINTER)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        f.write(os.path.realpath(engine) + "\n")
    os.replace(path + ".tmp", path)


def _cannot_tell(reason):
    """An "unknown" answer's words: `reason`, then that it cannot be told (one key, so tests find it in any
    language: tests/install/acceptance.py)."""
    return alt_text.t("engine_id.cannot_tell", reason=reason)


def _decide(here, places, said, source=""):
    """The answer from the first of `places` that is there (a link to somewhere not there: unknown, a share not
    mounted yet), or None when none is; `said`: the machine list named it, so its absence is unknown too."""
    for place in places:
        if os.path.islink(place) and not os.path.exists(place):
            return ("unknown", "", _cannot_tell(alt_text.t("engine_id.link_nowhere", place=place)))
        if os.path.isdir(place):
            if os.path.realpath(place) == here:
                return ("official", here, "")
            return ("other", os.path.realpath(place), alt_text.t("engine_id.elsewhere", where=os.path.realpath(place),
                                                                  source=source or place, here=here))
    if said:
        return ("unknown", "", alt_text.t("engine_id.list_names_missing", place=places[0]))
    return None


def check(engine):
    here = os.path.realpath(engine)
    if test_override():
        return ("official", here, "")
    dotgit = os.path.join(here, ".git")
    if os.path.isfile(dotgit):
        main = main_checkout(dotgit)
        return ("other", main, alt_text.t("engine_id.worktree", here=here, main=main or alt_text.t("engine_id.another_checkout")))
    if os.path.lexists(dotgit) and not os.path.isdir(dotgit):  # a link to somewhere not there: a share not mounted yet
        return ("unknown", "", _cannot_tell(alt_text.t("engine_id.unreadable", path=dotgit)))
    if not os.path.lexists(dotgit) and not os.path.isfile(os.path.join(here, "altention", "engine_id.py")):
        return ("unknown", "", _cannot_tell(alt_text.t("engine_id.unreadable", path=dotgit)))  # not an engine's folder (yet)
    # no .git but the engine's files: unpacked from an archive, decided by the places below like a clone
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from altention import config
        root = config.root()
        m = (config.inventory().get("machines") or {}).get(config.this_machine())
    except Exception as e:  # a broken machine list: cannot tell where this machine's engine is
        return ("unknown", "", _cannot_tell(alt_text.t("engine_id.list_broken", error=e)))
    first = pointed()
    if first:  # the installer wrote where this machine's engine is: it alone decides (the supervisor reads it too)
        return _decide(here, [first], False, alt_text.t("engine_id.source_pointer", pointer=POINTER))
    named = m.get("engine") if isinstance(m, dict) and isinstance(m.get("engine"), str) and m["engine"].strip() else ""
    if named:  # the list says where: it alone decides (code-review 2026-10-06)
        return _decide(here, [os.path.expanduser(named)], True, alt_text.t("engine_id.source_list"))
    # else the default place decides when it is there; the altention command's link only when it is not
    found = _decide(here, [os.path.join(root, "engine")], False, alt_text.t("engine_id.source_default"))
    if found:
        return found
    cmd = os.path.expanduser("~/.local/bin/altention")
    if os.path.islink(cmd):
        if not os.path.exists(cmd):
            return ("unknown", "", _cannot_tell(alt_text.t("engine_id.link_nowhere", place=cmd)))
        return _decide(here, [os.path.dirname(os.path.dirname(os.path.realpath(cmd)))], False,
                       alt_text.t("engine_id.source_command")) or ("official", here, "")
    return ("official", here, "")


def refusal(engine, what, with_kind=False):
    """"" when `engine` may write; else one line saying why `what` was not done. with_kind: (check()'s kind, that
    line), so a caller can print a code that does not depend on the language (3h: fail core.engine.other|unknown)."""
    kind, where, why = check(engine)
    if kind == "official":
        said = ""
    elif kind == "other":
        said = alt_text.t("engine_id.refuse_other", why=why, what=what, where=where)
    else:
        said = alt_text.t("engine_id.refuse_unknown", why=why, what=what)
    return (kind, said) if with_kind else said


def warning(engine):
    """For read-only commands: a first line when this is not this machine's engine, else ""."""
    kind, where, why = check(engine)
    if kind == "official":
        return ""
    return alt_text.t("engine_id.warning", why=why if kind == "unknown" else alt_text.t("engine_id.official_at", where=where))


def main():
    kind, where, why = check(ENGINE)
    if kind == "official":
        print("%s %s" % (OK, where))
        return 0
    print(alt_text.t("engine_id.not_here_run_there", why=why, where=where) if where else alt_text.t("engine_id.not_here", why=why))
    return 1


if __name__ == "__main__":
    sys.exit(main())
