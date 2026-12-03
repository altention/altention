"""Interface text in one place (DESIGN.md 12.3; v0.8.0 language switching, C-117: instance docs/refactor/i18n-design.md).

The words are in altention/locale/<language>/<area>.json, flat {key: words}; a key's area is its first part
("steps.head" is in steps.json). t("key", **fields): the words in the installation's language (setting
"core.language"; zh-TW when not set or not one of LANGUAGES), else in en, else in zh-TW (the language the words were
first written in: an installation never sees a key while a translation is missing), else the key itself.
tn(key, n, **fields): "key.one" when n is 1, else "key.other" (zh-TW and ja write only .other); n is a field too.
items(list): the list joined as the language joins one ("、" or ", "). first_sentence(words), without_end(words): a
sentence cut or ended in any language (words another machine or version said: C-117 2b E).

A table is read the first time a key of its area is asked, and kept (the bot reads its own before the event loop
needs it: preload()). Nothing here raises: saying a thing must not fail because a table or the settings cannot be read.
"""
import json
import os
import sys
import unicodedata

from . import config

DEFAULT = "zh-TW"  # an installation that says no language; and the words' first language
FALLBACK = "en"
LANGUAGES = ("zh-TW", "en", "ja")
SPOKEN = ("zh-TW",)  # the languages whose table is written (release.py asks their CHANGELOG part); en, ja: stage 6
FAKE = "xx"  # tests only: every sentence of zh-TW in ⟦…⟧ (a word not wrapped was not moved into the table); known
FOR_CLAUDE = {"zh-TW": "Traditional Chinese (Taiwan)", "en": "English", "ja": "Japanese"}  # (v0.8.0 C-117 4d: what
# Claude is told to reply in; its notes are in English, manager 11-02)
FAKE_ON = "ALTENTION_FAKE_LANGUAGE"  # only while this is 1 (#code-review of a81fde96: an installation saying xx is zh-TW)
_tables = {}


def locale_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale")


def known(language):
    return language in LANGUAGES or (language == FAKE and os.environ.get(FAKE_ON) == "1")


def table(language, area):
    """{key: words} of one area in one language ({} when there is none, or it cannot be read: said once)."""
    got = _tables.get((language, area))
    if got is None:
        path = os.path.join(locale_dir(), language, area + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                got = json.load(f)
            if not isinstance(got, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            got = {}
        except (OSError, ValueError) as e:
            print("text: %s cannot be read (%s); the words of other languages are used" % (path, e), file=sys.stderr)
            got = {}
        _tables[(language, area)] = got
    return got


_spoken = []  # speak()'s language, while one is said for this process


def speak(language):
    """This process speaks `language` until it ends, whatever the settings say (None: the settings again). For the
    one time there is no instance to say one: install.sh discord on a new machine, before the language is written
    (v0.8.0 ja review A1: its token step came out in zh-TW, the default, for a machine whose locale is ja)."""
    _spoken[:] = [language] if language and known(language) else []


def lang():
    if _spoken:
        return _spoken[0]
    try:
        said = config.setting("core.language", DEFAULT)
    except config.ConfigError:  # showing text must not fail because a settings file is broken
        return DEFAULT
    return said if isinstance(said, str) and known(said) else DEFAULT


def chosen():
    """The language the installation chose (core.language, one this engine knows), None while it says none: such an
    installation speaks DEFAULT, and asks once whether to switch (C-224)."""
    try:
        said = config.setting("core.language")
    except config.ConfigError:
        return None
    return said if isinstance(said, str) and said != FAKE and known(said) else None


def for_claude(language=None):
    """The installation's language (or `language`) as Claude is told it: "Traditional Chinese (Taiwan)"…"""
    language = lang() if language is None else language
    return FOR_CLAUDE.get(language, FOR_CLAUDE[DEFAULT])


def chain(language):
    out = []
    for one in (language, FALLBACK, DEFAULT):
        if one not in out:
            out.append(one)
    return out


def lookup(key, language=None):
    """The words for `key` (the fields not filled in), None when no language has them."""
    language = language if language and known(language) else lang() if language is None else DEFAULT
    if language == FAKE:
        said = lookup(key, DEFAULT)
        return None if said is None else "⟦%s⟧" % said
    area = key.split(".", 1)[0]
    for one in chain(language):
        said = table(one, area).get(key)
        if isinstance(said, str) and said:
            return said
    return None


def fill(words, fields):
    try:
        return words.format(**fields) if fields else words
    except (KeyError, IndexError, ValueError):  # a field left out must not break the path that says it
        return words


def t(key, **fields):
    return fill(lookup(key) or key, fields)


def tn(key, n, **fields):
    """".one" and ".other" are taken from the same language: the first in the chain that has ".other" (zh-TW's
    "{n} 個" is said for 1 too, not en's "one")."""
    language = lang()
    wrap = language == FAKE
    said = None
    for one in chain(DEFAULT if wrap else language):
        got = table(one, key.split(".", 1)[0])
        other = got.get(key + ".other")
        if isinstance(other, str) and other:
            single = got.get(key + ".one") if n == 1 else None
            said = single if isinstance(single, str) and single else other
            break
    if said is None:
        return fill(key, dict(fields, n=n))
    return fill("⟦%s⟧" % said if wrap else said, dict(fields, n=n))


def items(things, language=None):
    return (lookup("text.items_sep", language) or "、").join(str(x) for x in things)  # i18n: keep (the last fallback when no table can be read)


def shown_width(words):
    """The columns `words` takes on a terminal: wide and full-width characters (Chinese, Japanese) two, combining
    marks none, the rest one."""
    return sum(0 if unicodedata.combining(c) or unicodedata.category(c) in ("Mn", "Me")
               else 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in str(words))


def pad(words, width):
    """`words` filled with spaces to `width` columns as shown (str.ljust counts characters, not columns)."""
    words = str(words)
    return words + " " * max(0, width - shown_width(words))


FULL_ENDS = ("IDEOGRAPHIC FULL STOP", "FULLWIDTH EXCLAMATION MARK", "FULLWIDTH QUESTION MARK")  # by name: no CJK here


def _ends_at(words, i):
    """Does a sentence end with words[i], in any language: a full-width end, or . ! ? before a space or the end."""
    c = words[i]
    if c in ".!?":
        return i + 1 == len(words) or words[i + 1].isspace()
    return ord(c) > 127 and unicodedata.name(c, "") in FULL_ENDS


def first_sentence(words):
    """`words` up to the end of its first sentence (in any language: what another machine or an older version said),
    or all of it when no sentence ends in it."""
    words = str(words)
    end = next((i for i in range(len(words)) if _ends_at(words, i)), None)
    return words if end is None else words[:end + 1]


def without_end(words):
    """`words` without the sentence ends at its end (any language), to go on in the same sentence."""
    words = str(words).rstrip()
    while words and _ends_at(words, len(words) - 1):
        words = words[:-1].rstrip()
    return words


def keys(prefix, language=DEFAULT):
    """The keys of `language` that begin with `prefix` (its area's table), in the table's order."""
    return [k for k in table(language, prefix.split(".", 1)[0]) if k.startswith(prefix)]


def preload(language, areas):
    """Read the tables a language's words of `areas` come from (the bot, off the event loop)."""
    language = language if known(language) else DEFAULT
    for one in chain(DEFAULT if language == FAKE else language):
        for area in areas:
            table(one, area)


class PluginWords:
    """A plugin's own table of words (text v1, C-117 1c): <its folder>/locale/<language>.json, flat {key: words}.
    t()/tn()/items() as the engine's, the chain being this installation's language, en, the plugin's own language
    (plugin.json "language"), the key. Nothing raises."""

    def __init__(self, folder, own):
        self.folder, self.own, self._tables = folder, own if own in LANGUAGES else DEFAULT, {}

    def table(self, language):
        got = self._tables.get(language)
        if got is None:
            got = {}
            if self.folder:
                path = os.path.join(self.folder, "locale", language + ".json")
                try:
                    with open(path, encoding="utf-8") as f:
                        got = json.load(f)
                    if not isinstance(got, dict):
                        raise ValueError("not an object")
                except FileNotFoundError:
                    got = {}
                except (OSError, ValueError) as e:
                    print("text: %s cannot be read (%s); the words of other languages are used" % (path, e), file=sys.stderr)
                    got = {}
            self._tables[language] = got
        return got

    def chain(self, language=None):
        language = language if language and known(language) else lang() if language is None else DEFAULT
        out = []
        for one in (DEFAULT if language == FAKE else language, FALLBACK, self.own):
            if one not in out:
                out.append(one)
        return out, language == FAKE

    def lookup(self, key, language=None):
        order, wrap = self.chain(language)
        for one in order:
            said = self.table(one).get(key)
            if isinstance(said, str) and said:
                return "⟦%s⟧" % said if wrap else said
        return None

    def t(self, key, **fields):
        return fill(self.lookup(key) or key, fields)

    def tn(self, key, n, **fields):
        order, wrap = self.chain()
        for one in order:
            got = self.table(one)
            other = got.get(key + ".other")
            if isinstance(other, str) and other:
                single = got.get(key + ".one") if n == 1 else None
                said = single if isinstance(single, str) and single else other
                return fill("⟦%s⟧" % said if wrap else said, dict(fields, n=n))
        return fill(key, dict(fields, n=n))

    def items(self, things, language=None):
        return items(things, language)


def for_plugin(name, folder=None):
    """The words of plugin `name` (its folder found as the engine finds plugins, unless `folder` says it). A plugin
    the engine cannot find has no words of its own: every key is said as itself."""
    if folder is None:
        from . import plugin as alt_plugin  # (plugin imports this module)
        try:
            for path in alt_plugin.candidates():
                if _name_of(path) == name:
                    folder = os.path.dirname(path)
                    break
        except Exception as e:  # finding it must not break the path that says something
            print("text: plugin %s not looked up (%s: %s)" % (name, type(e).__name__, e), file=sys.stderr)
    own = DEFAULT
    if folder:
        try:
            with open(os.path.join(folder, "plugin.json"), encoding="utf-8") as f:
                said = json.load(f).get("language")
            own = said if isinstance(said, str) and said in LANGUAGES else DEFAULT
        except (OSError, ValueError, AttributeError):
            pass
    return PluginWords(folder, own)


def _name_of(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("name")
    except (OSError, ValueError, AttributeError):
        return None
