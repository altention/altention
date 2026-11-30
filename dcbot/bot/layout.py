"""Where the bot's own channels stand on the server (C-57 D1): a new installation gets its basic layout on its first
start, the main area (no category) and the system category at the bottom:
  - in the system category (config.SYSTEM_CATEGORY, "系統"): #audit and #guide;
  - in the main area: #update (the engine's updates, config.UPDATE_CHANNEL) and #chat (main.first_chat).
An installation that is not new is left as it is here (moving its channels is the reconcile's, ops/setup.py, through
the spool's move_to: posts.Posts.move_to). Any category the bot makes later is made with new_category(), which keeps
the system category last if it was last (an installation whose owner put it elsewhere keeps it there, manager
2026-10-20)."""
import asyncio

import discord

from altention import text as alt_text

from . import categories, config

# The channels' topics, in the installation's language when the channel is made (layout.guide_topic: as tools/dcctl's
# guide() makes it; layout.update_topic: ops/setup.py makes #update with it too). Never read back.


def system_is_last(guild):
    """Is the system category there and below every other category?"""
    cats = list(getattr(guild, "categories", []) or [])
    system = categories.system(cats)
    return system is not None and all(c.position < system.position for c in cats if c is not system)


async def keep_system_last(guild):
    """The system category, if there is one, moved below every other category. Never raises. discord.py's move puts a
    channel before the first one whose position is at least the one asked for (abc.GuildChannel._move): asking for
    the last category's own position would put it just above that one (#code-review of 1af1489), so one past it."""
    cats = list(getattr(guild, "categories", []) or [])
    system = categories.system(cats)
    if system is None:
        return
    last = max(c.position for c in cats)
    if system.position >= last and sum(1 for c in cats if c.position == last) == 1:
        return
    try:
        await system.edit(position=last + 1)
    except discord.HTTPException as e:
        print("[layout] could not move %s to the bottom: %s" % (config.SYSTEM_CATEGORY, e), flush=True)


async def new_category(guild, name):
    """A category the bot makes: made, and the system category kept below it if it was the last one before (one the
    owner put elsewhere is left there: the owner's own dividers, manager 2026-10-20)."""
    was_last = system_is_last(guild)
    cat = await guild.create_category(name)
    if name != config.SYSTEM_CATEGORY and was_last:
        await keep_system_last(guild)
    return cat


async def system_category(guild):
    """The system category, made (at the bottom, its id kept: bot/categories.py) when there is none."""
    loop = asyncio.get_running_loop()
    if MAKING.get("loop") is not loop:
        MAKING.update(loop=loop, lock=asyncio.Lock())
    async with MAKING["lock"]:
        cat = categories.system(guild.categories)
        if cat is None:
            cat = await new_category(guild, config.SYSTEM_CATEGORY)
            categories.keep("system", cat.id)
        return cat


MAKING = {}  # the running loop's lock: one category made at a time, in this bot (a lock belongs to one loop)


async def category(guild, name):
    """The category by that name, made (below the others when it is the system one) when there is none. Posts to
    different channels are handled side by side: two of them naming a new category both found none and each made one
    (C-80: three 「插件：activity」). So looked up again and made under one lock: discord.py puts a category it made
    in the guild's list as soon as Discord answers, and the second one finds it there."""
    loop = asyncio.get_running_loop()
    if MAKING.get("loop") is not loop:
        MAKING.update(loop=loop, lock=asyncio.Lock())
    if name in categories.names("system"):  # (altention dc post --move-to <the system category's name>)
        return await system_category(guild)
    async with MAKING["lock"]:
        return discord.utils.get(guild.categories, name=name) or await new_category(guild, name)


async def channel_in(guild, name, topic, cat):
    """The text channel by that name: made in `cat` (None: the main area) when there is none; one standing in no
    category is moved into `cat`; one inside another category is left where the owner put it. None if Discord refuses."""
    ch = discord.utils.get(guild.text_channels, name=name)
    try:
        if ch is None:
            return await guild.create_text_channel(name, topic=topic, category=cat)
        if cat is not None and getattr(ch, "category", None) is None:
            await ch.edit(category=cat)
    except discord.HTTPException as e:
        print("[layout] #%s: %s" % (name, e), flush=True)
    return ch


# The topics the engine writes with no field in them (v0.8.0 ja review A9): a channel whose topic is one of these as
# another language words it is given the installation's when the language changes; any other topic (the owner's own,
# one with a field: an attached pane's, which the reconcile's look words again) is left alone.
TOPICS = ("main.setup_topic", "main.chat_topic", "setup.dashboard_topic", "setup.secretary_topic", "setup.tour_topic",
          "layout.guide_topic", "dcctl.guide_topic", "layout.update_topic", "layout.audit_topic", "posts.topic_log",
          "posts.topic_notify", "standby.lease_topic")


def topic_now(topic, language):
    """`topic` in `language`, when it is one of TOPICS in another language; None when it is not (or already is)."""
    if not isinstance(topic, str) or not topic:
        return None
    for key in TOPICS:
        want = alt_text.lookup(key, language)
        if not want or topic == want:
            continue
        if any(topic == alt_text.lookup(key, other) for other in alt_text.LANGUAGES if other != language):
            return want
    return None


async def topics_in(guild, language):
    """Every text channel whose topic topic_now() words anew, edited (one edit a channel: Discord allows two in ten
    minutes). How many were. Never raises: one Discord refuses is printed and the rest go on."""
    done = 0
    for ch in list(getattr(guild, "text_channels", []) or []):
        want = topic_now(getattr(ch, "topic", None), language)
        if want is None:
            continue
        try:
            await ch.edit(topic=want)
            done += 1
        except discord.HTTPException as e:
            print("[layout] #%s topic: %s" % (getattr(ch, "name", "?"), e), flush=True)
    return done


async def first_layout(guild):
    """A new installation's basic layout. Returns the #audit channel (or None)."""
    try:
        system = await system_category(guild)
    except discord.HTTPException as e:
        print("[layout] could not make %s: %s" % (config.SYSTEM_CATEGORY, e), flush=True)
        system = None
    audit = await channel_in(guild, config.AUDIT_CHANNEL, alt_text.t("layout.audit_topic"), system)
    await channel_in(guild, config.GUIDE_CHANNEL, alt_text.t("layout.guide_topic"), system)
    await channel_in(guild, config.UPDATE_CHANNEL, alt_text.t("layout.update_topic"), None)
    return audit
