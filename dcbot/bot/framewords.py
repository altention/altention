"""The words of the frames the bot puts round what it posts ("dcbot.frames.*": 📨 from …, updated …, …N more
characters…), written in the installation's language and read back in any (C-117 2a; instance
docs/refactor/i18n-design.md, section A). A message stays in the language it was posted in, so a reader knows it by
the words of every language the engine has, and by those of older versions (bot/legacy.py); a writer says it in the
installation's language only (bot/messages.py's, read off the event loop). The installation's own wording
("dcbot.text") is not taken for these: what the bot writes here it must read back."""
import re

from altention import text as alt_text

from . import legacy, messages

LEGACY = "legacy"


def said(code, **fields):
    """The frame's words in the installation's language, the fields put in (for a writer). In the bot the language
    messages.load() read (no settings file read in the event loop); in a tool that never loads it (tools/dcctl),
    the setting itself."""
    language = messages.loaded["lang"] if messages.loaded["stamp"] is not False else None
    return alt_text.fill(alt_text.lookup("dcbot.frames." + code, language) or legacy.FRAMES[code], fields)


def languages():
    return tuple(alt_text.LANGUAGES) + (LEGACY,)


def words_in(language, code):
    """A frame's words in one language (LEGACY: as versions before v0.8.0 wrote them), None when it has none."""
    if language == LEGACY:
        return legacy.FRAMES.get(code)
    w = alt_text.table(language, "dcbot").get("dcbot.frames." + code)
    return w if isinstance(w, str) and w else None


def every(code):
    """A frame's words in every language, each once."""
    out = []
    for one in languages():
        w = words_in(one, code)
        if w and w not in out:
            out.append(w)
    return out


def heard(code, *also):
    """Is it one of the words for `code` ("off", "on", "default") the owner may type after a command (design D):
    those of every language ("dcbot.typed.<code>"), the zh-TW ones taken before v0.8.0, and `also` (as "0")?
    Returns the set; compare a lower-cased word with `in`."""
    out = {w.lower() for w in also}
    for one in alt_text.LANGUAGES:
        w = alt_text.table(one, "dcbot").get("dcbot.typed." + code)
        if isinstance(w, str) and w:
            out.add(w.lower())
    out.add(legacy.TYPED[code])
    return out


def pattern(words, **fields):
    """A regular expression of `words`, each {field} standing for the expression given for it (a named group, as
    the caller wants)."""
    out = re.escape(words)
    for name, expr in fields.items():
        out = out.replace(re.escape("{%s}" % name), expr)
    if words[-1:].isascii() and words[-1:].isalpha():
        out += "(?![A-Za-z])"  # ("{n} s": not the start of "10 steps")
    return out


def head(words):
    """What the words begin with before their first field (what a message they begin is known by)."""
    return words.split("{", 1)[0]


class Either:
    """Expressions built per language (`build(words)`, `words(code)` being one language's: None when that language
    lacks one, and the expression is then left out), compiled on first use and tried in turn: the first that
    finds the most wins (a frame with a part left optional, as a board's 更新於 line, is read in the language that
    has it). Each keeps its own named groups."""

    def __init__(self, build, flags=0):
        self.build, self.flags, self._made = build, flags, None

    def made(self):
        if self._made is None:
            out, seen = [], set()
            for one in languages():
                def w(code, one=one):
                    got = words_in(one, code)
                    if got is None:
                        raise LookupError(code)
                    return got
                try:
                    expr = self.build(w)
                except LookupError:
                    continue
                if expr not in seen:
                    seen.add(expr)
                    out.append(re.compile(expr, self.flags))
            self._made = out
        return self._made

    def match(self, s):
        found = [m for m in (p.match(s) for p in self.made()) if m]
        return max(found, key=lambda m: m.end()) if found else None

    def search(self, s):
        found = [m for m in (p.search(s) for p in self.made()) if m]
        return min(found, key=lambda m: (m.start(), -m.end())) if found else None

    def sub(self, repl, s, count=0):
        for p in self.made():
            if p.search(s):
                return p.sub(repl, s, count=count)
        return s
