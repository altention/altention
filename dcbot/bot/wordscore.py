"""The words of the bot's modules that run on other machines too (tools/dcremote imports them there): attachcore,
filecore, tmuxref, events, tmuxio, and tools/dcremote and tools/dchook themselves (C-117 stage 3c' D). Standard
library only, Python 3.8 is enough, as those modules: the locale tables are read through a copy of
altention/text.py's lookup() and fill() (the words reader, manager 11-23), the same word for word as every other
copy (altention/tests/test_words_reader.py), and the installation's language found as altention/engine_id.py finds
it. Every machine reads its own engine's tables in the installation's language (one instance for all), so what
another machine says reaches Discord in it; an older engine over there says what it always said. Never raises: a
table that cannot be read is passed over (the next language, at last the key itself)."""
import json
import os
import sys

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_NAME = "dcbot"  # what the reader's stderr line starts with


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


def t(key, **fields):
    """text.t(): `key`'s words in the installation's language, `fields` filled in; the key itself when no table
    has it."""
    return _fill(_lookup(key, _language()) or key, fields)
