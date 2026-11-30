"""The model a channel's conversations open with, set by a Claude: `altention dc post <channel> --model <name>|default
--why "…"` (manager 11-30, for #workflow's cost tries: Sonnet for some channels).

It is kept as the NEXT one (st["model_next"]: {"value": the name, or None for the installation's, "by", "why", "at"})
and becomes the channel's (st["model"], read by tmux_bridge.chosen()) only when a new conversation begins: a window
opened without --resume (tmux_bridge.open()) or a print-mode turn with no session (main.Bot.turn()). Never in the
middle of one: print mode reads the model each turn, and a window opened again with --resume would take it too.

Said in #audit (who, why) and in the channel; the channel is told again when a new conversation takes it."""
import re
import time

from . import config, deliver, kinds, messages

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,79}$")  # as altention.dc.post.MODEL_NAME (a post may come
# from anything that writes the spool, not only that command)
DEFAULT = "default"  # --model default: back to the installation's (dcbot.default_model, else the bot's own)


def take_next(st):
    """A new conversation of the channel begins: the model set for it becomes the channel's (a value of None: the
    installation's). What was set ({"value", "by", …}) when one was waiting, else None (nothing changed)."""
    nxt = st.pop("model_next", None)
    if not isinstance(nxt, dict):
        return None
    if nxt.get("value"):
        st["model"] = nxt["value"]
    else:
        st.pop("model", None)
    return nxt


def now_of(bot, st):
    """The model the channel's conversations open with now, as words (the installation's said so)."""
    from .tmux_bridge import chosen
    try:
        value, whose = chosen(st, "model", "dcbot.default_model", config.MODEL)
    except Exception:  # the installation's settings cannot be read: what with_() would use then
        value, whose = config.MODEL, None
    return value if whose == "channel" else messages.model("default_is", model=value)


def refused(ch, st):
    """Why --model is not done in `ch`, or None."""
    if not st or kinds.channel_kind(st) != kinds.CONVERSATION:
        return messages.model("not_claude", channel=ch.name)
    if st.get("pane") and not st.get("home"):  # the owner's own pane: its Claude was started by the owner
        return messages.model("attached", channel=ch.name)
    return None


async def ask(bot, ch, sender, post):
    """--model for channel `ch` from `sender` (words: "#xxx" or who). (ok, what the sender is told)."""
    value = str(post.get("set_model") or "")
    if not NAME.match(value):
        return False, messages.model("bad_name", model=value[:80])
    st = bot.channels_state.get(str(ch.id)) or {}
    why_not = refused(ch, st)
    if why_not:
        return False, why_not
    why = post.get("why") or ""
    value = None if value == DEFAULT else value
    st = bot.chan(ch)
    was = now_of(bot, st)
    st["model_next"] = {"value": value, "by": sender, "why": why, "at": time.time()}
    bot.save()
    shown = value or messages.model("default")
    await deliver.deliver(ch, messages.model("channel", by=sender, model=shown, why=why), silent=True, intent="status")
    await bot.audit(messages.model("audit", by=sender, channel=ch.name, model=shown, was=was, why=why))
    return True, messages.model("done", channel=ch.name, model=shown, was=was)


def taken_words(value):
    """What the channel is told when a new conversation took the model set for it."""
    return messages.model("taken", model=value or messages.model("default"))
