"""A channel's life done by another channel's Claude (C-164 stage 0, C-114 first batch; manager 11-01 and 11-21):
`altention dc post <channel> --detach | --archive [--force] | --unarchive back|new|restore [--force] | --stop --why "…"`.

Each goes the way the owner's command or button goes, through the same code (Bot.detach(), Archive.put(),
Archive.back_check()/back_now(), new_here(), restore_now(), Bot.stop_work()); none asks with a button. What the owner
would be asked is refused with why instead, and --force says go where the button would ("還是封存" for a channel at
work, "移到這裡" for a conversation another channel follows now). Every one is said in #audit (who, why) and in the
channel. Its own channel: --archive and --stop would end the very turn that asks (refused; --detach and --unarchive
are not, nothing of it is stopped). The words: messages.chanop()."""
import traceback

from . import archive as archive_mod, deliver, kinds, messages

OPS = ("detach", "archive", "unarchive", "stop")
HOW = ("back", "new", "restore")  # --unarchive's


class ChanOps(object):
    def __init__(self, posts):
        self.posts, self.bot = posts, posts.bot

    async def ask(self, ch, sender_ch, sender, post):
        """The op asked in `post` ({"chanop": {"op", "how", "force"}, "why"}) for `ch`, from `sender` (its channel
        `sender_ch`, or None): (ok, what the sender is told)."""
        asked = post.get("chanop") if isinstance(post.get("chanop"), dict) else {}
        op, how, force = asked.get("op"), asked.get("how"), bool(asked.get("force"))
        why = post.get("why") or ""
        if op not in OPS or (op == "unarchive" and how not in HOW):
            return False, messages.chanop("unknown", op=op)
        own = sender_ch is not None and sender_ch.id == ch.id
        st = self.bot.channels_state.get(str(ch.id)) or {}
        try:
            ok, said = await getattr(self, op)(ch, st, own, force, how)
        except Exception as e:
            traceback.print_exc()
            return False, messages.chanop("failed", channel=ch.name, error="%s: %s" % (type(e).__name__, e))
        if ok:
            line = messages.chanop("done_" + (op if op != "unarchive" else "unarchive_" + how), by=sender, why=why)
            try:
                await deliver.deliver(ch, line, silent=True, intent="status")
            except Exception:
                traceback.print_exc()
            await self.bot.audit(messages.chanop("audit", by=sender, channel=ch.name, op=op + (" " + how if how else "")
                                                 + (" --force" if force else ""), why=why, said=said))
        return ok, said

    async def detach(self, ch, st, own, force, how):
        if st.get("archived"):
            return False, messages.chanop("archived", channel=ch.name)
        if not st.get("pane"):
            return False, messages.chanop("not_attached", channel=ch.name)
        return True, await self.bot.detach(ch, self.bot.chan(ch))

    async def archive(self, ch, st, own, force, how):
        arch = self.bot.archive
        why_not = arch.refused(ch, self.bot.chan(ch))
        if why_not:
            return False, why_not
        if own and kinds.channel_kind(st) == kinds.CONVERSATION:
            return False, messages.chanop("own", channel=ch.name, op="--archive")
        if not force and kinds.channel_kind(st) == kinds.CONVERSATION and await arch.still_working(self.bot.chan(ch)):
            return False, messages.chanop("busy", channel=ch.name)
        text, view = await arch.put(ch, force=force)
        if view is not None:  # (put() asks: a channel at work it did not see as such above) nothing done
            return False, messages.chanop("busy", channel=ch.name)
        return bool(self.bot.channels_state.get(str(ch.id), {}).get("archived")), text

    async def unarchive(self, ch, st, own, force, how):
        arch, rec = self.bot.archive, st.get("archived")
        if not rec:
            return False, messages.chanop("not_archived", channel=ch.name)
        conversation = archive_mod.conversation_record(rec)
        if how == "restore":
            if conversation:
                return False, messages.chanop("restore_conversation", channel=ch.name)
            return True, await arch.restore_now(ch, self.bot.chan(ch), say=False)  # (the done line below says it there)
        if not conversation:
            return False, messages.chanop("not_conversation", channel=ch.name)
        if st.get("pane") or st.get("tmux") or st.get("home"):
            return False, messages.chanop("in_use", channel=ch.name)
        if how == "new":
            await arch.new_here(ch, rec)
            return True, messages.chanop("new_card", channel=ch.name)
        if not (rec.get("pane") or rec.get("session_id")):
            return False, messages.chanop("nothing_to_take_back", channel=ch.name)
        alive, other_ch = await arch.back_check(ch, rec)
        if alive == "unknown":
            return False, other_ch
        if other_ch is not None and not force:
            return False, messages.chanop("followed", channel=ch.name, other=other_ch.name)
        await arch.back_now(ch, rec, alive, other_ch)
        now = self.bot.channels_state.get(str(ch.id)) or {}
        if now.get("archived") or not now:
            return False, messages.chanop("not_taken_back", channel=ch.name)
        return True, messages.chanop("taken_back", channel=ch.name)

    async def stop(self, ch, st, own, force, how):
        if own:
            return False, messages.chanop("own", channel=ch.name, op="--stop")
        if kinds.channel_kind(st) not in (kinds.CONVERSATION, kinds.TERMINAL) and \
                not (getattr(self.bot, "procs", None) or {}).get(str(ch.id)):  # (archived, files, a record; unset
            # unless a first `claude -p` runs before its conversation id is kept)
            return False, messages.chanop("nothing_running", channel=ch.name)
        # a conversation's: stop_work() says when nothing runs, by the channel's mode as !stop goes (print by default too)
        return await self.bot.stop_work(ch, self.bot.chan(ch))
