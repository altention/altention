"""C-224: an installation that never chose a language (no core.language: it speaks zh-TW, the default) asks once
whether to switch, when the owner's last few typed messages are in another one. The question is a card in #chat
(bot/update_cards.py, action "language"), written in the language the messages are in, with one small line under it
in the installation's; one button per language, each in its own name; a press runs `altention language set <code>`
(the one the user's own choice of the installation's language is kept, so it is not asked again).

Asked once: state/language-ask.json says it was, and nothing asks again, answered or not (the card stays where it
is until pressed). Only messages typed to a Claude are read, and only their letters: kana -> ja, Chinese
characters without kana -> zh-TW, Latin words alone -> en; code, links and mentions left out, a message too short to
tell passed over. Nothing is read from a message beyond that: its words are not kept."""
import asyncio
import json
import os
import re
import time

from . import config, messages
from altention import text as alt_text

WINDOW = 3  # messages in a row, in one language other than the installation's, before it asks
CARD = "language-ask"
NOISE = re.compile(r"```.*?```|`[^`\n]*`|https?://\S+|<[@#:!&a-zA-Z0-9_]*\d+>|:[A-Za-z0-9_+-]+:", re.S)
KANA = re.compile(r"[\u3040-\u30ff]")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN = re.compile(r"[A-Za-z]")
WORD = re.compile(r"[A-Za-z]{2,}")


def state_path():
    return os.path.join(config.STATE, "language-ask.json")


def guess(text):
    """The language a typed message is in, by its letters (above); None when there is too little to tell."""
    text = NOISE.sub(" ", text or "")
    if len(KANA.findall(text)) >= 2:
        return "ja"
    if len(HAN.findall(text)) >= 2:
        return "zh-TW"
    if len(WORD.findall(text)) >= 3 and len(LATIN.findall(text)) >= 10:
        return "en"
    return None


def name_of(code):
    """A language in its own name (English, 日本語, 繁體中文), as the setup question shows it."""
    return alt_text.lookup("plugins.language_name", code) or code


def question(mine, now):
    """The card's words: the question in `mine` (the messages' language), one small line in `now` (the
    installation's)."""
    fields = {"now": name_of(now), "mine": name_of(mine)}
    return (alt_text.fill(alt_text.lookup("language.ask_question", mine) or "", fields) + "\n-# "
            + alt_text.fill(alt_text.lookup("language.ask_question", now) or "", fields))


def buttons(mine):
    """One per language, each in its own name; the messages' language first."""
    order = [mine] + [c for c in alt_text.LANGUAGES if c != mine]
    return [{"id": c, "label": name_of(c), "style": "primary" if c == mine else "secondary", "action": "language",
             "arg": c} for c in order]


def was_asked():
    try:
        with open(state_path()) as f:
            return bool(json.load(f).get("asked"))
    except (OSError, ValueError, AttributeError):
        return False


def mark_asked(mine):
    os.makedirs(os.path.dirname(state_path()), exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"asked": time.time(), "language": mine}, f)
    os.replace(tmp, state_path())


class Asker(object):
    def __init__(self, bot):
        self.bot, self.recent, self.asked = bot, [], was_asked()

    def typed(self, text):
        """A message the owner typed to a Claude: counted, and the question started when it is time (once)."""
        if self.asked or messages.loaded.get("chosen"):
            return None
        one = guess(text)
        if one is None:
            return None
        self.recent = (self.recent + [one])[-WINDOW:]
        said = messages.loaded.get("lang")
        now = said if alt_text.known(said) and said != alt_text.FAKE else alt_text.DEFAULT  # (as text.lang(): a value
        # not known, "fr" or a test's xx, speaks the default; #code-review on d5e830e9)
        if len(self.recent) < WINDOW or len(set(self.recent)) != 1 or one == now:
            return None
        self.asked = True  # (before anything is awaited: the next message must not ask too)
        return asyncio.ensure_future(self.ask(one, now))

    async def ask(self, mine, now):
        try:
            await asyncio.get_event_loop().run_in_executor(None, mark_asked, mine)
        except OSError as e:
            print("[language-ask] state not written (%s): not asked, so as not to ask again at every start" % e,
                  flush=True)
            return
        await self.bot.cards.show({"channel": config.CHAT_CHANNEL,
                                   "card": {"id": CARD, "text": question(mine, now), "buttons": buttons(mine),
                                            "at": time.time()}})
        await self.bot.audit(alt_text.t("language.ask_audit", mine=mine, now=now))
