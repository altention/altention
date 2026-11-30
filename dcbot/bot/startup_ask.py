"""Startup dialogs the bot does not answer for the owner (the connector's screen.startup_choice()): Claude Code 2.1.303
asks, before a conversation starts, whether to allow the folder's CLAUDE.md to import files outside it. Yes reads
those files into the conversation with no tool, past the secrets guard; so unlike the trust and bypass dialogs
(screen.startup_key(), answered Yes by the bot) the owner decides. The dialog is posted in the channel with one
button per answer; the conversation waits (wait_ready() does not time out meanwhile, up to ASK_SECS). A press reads
the screen again: the same dialog still there, the arrows and Enter pick the answer (it takes no number key);
anything else, nothing is pressed and the message says so. Held in memory: a restart leaves old buttons dead (the
pane still shows the dialog; /screen and /key reach it)."""
import time
import traceback

import discord

from altention.connectors.claude_code import screen

from . import config, deliver, masking, tmuxio
from altention import text as alt_text

PREFIX = "sta"
ASK_SECS = 1800  # how long a conversation waits on the owner's answer before its opening is given up


def body(choice, note=""):
    text, said = masking.screen(choice["text"])  # C-127: masked before it is cut
    text = text.replace("```", "'''")[-1400:] + "\n```" + (said + "\n" if said else "")
    return (alt_text.t("startup_ask.dialog", text=text, note=note))[:1990]


class StartupAsk(object):
    def __init__(self, bridge):
        self.bridge, self.open = bridge, {}  # token -> {"channel", "pane", "title", "options", "msg"}

    async def post(self, ch, pane, choice):
        """Post the dialog with its answers as buttons; the token (None if it could not be posted)."""
        token = "%d" % (time.time() * 1000)
        v = discord.ui.View(timeout=None)
        for i, label in enumerate(choice["options"]):
            v.add_item(discord.ui.Button(label=masking.mask(label)[0][:80], custom_id="%s:%s:%d" % (PREFIX, token, i),
                                         style=discord.ButtonStyle.danger if label.startswith("Yes") else discord.ButtonStyle.secondary))
        try:
            msg = await deliver.deliver(ch, body(choice), view=v, intent="card")
        except Exception:
            traceback.print_exc()
            return None
        v.stop()
        self.open[token] = {"channel": ch.id, "pane": getattr(pane, "t", pane), "title": choice["title"],
                            "options": list(choice["options"]), "msg": msg.id}
        return token

    async def done(self, token, note):
        """The dialog is no longer waiting (the conversation came up, or its opening was given up): buttons away."""
        m = self.open.pop(token, None)
        if m is None:
            return
        ch = self.bridge.host.get_channel(m["channel"])
        try:
            await deliver.deliver(ch, view=None, content=None if not note else alt_text.t("startup_ask.question", note=note),
                                  intent="card", edit=m["msg"])
        except Exception:
            traceback.print_exc()

    async def on_interaction(self, interaction):
        if interaction.type != discord.InteractionType.component:
            return False
        parts = ((interaction.data or {}).get("custom_id") or "").split(":")
        if len(parts) != 3 or parts[0] != PREFIX:
            return False
        if interaction.user.id != config.OWNER_ID:
            await interaction.response.send_message(alt_text.t("startup_ask.owner_only"), ephemeral=True)
            return True
        m = self.open.get(parts[1])
        if m is None or not parts[2].isdigit() or int(parts[2]) >= len(m["options"]):
            await interaction.response.edit_message(view=None)
            return True
        await interaction.response.defer()
        index = int(parts[2])
        pane = tmuxio.pane(m["pane"])
        view = await pane.raw_screen()
        now = screen.startup_choice(view)
        msg = interaction.channel.get_partial_message(m["msg"])
        if now is None or now["title"] != m["title"] or now["options"] != m["options"]:
            self.open.pop(parts[1], None)
            await deliver.deliver(interaction.channel, edit=msg, intent="card", view=None, content=alt_text.t("startup_ask.gone"))
            return True
        for key in screen.keys_for(now, index):
            await pane.keys(key)
        self.open.pop(parts[1], None)
        await deliver.deliver(interaction.channel, edit=msg, intent="card", view=None, content=alt_text.t("startup_ask.chosen", title=masking.mask(m["title"])[0], option=masking.mask(m["options"][index])[0]))
        await self.bridge.host.audit(alt_text.t("startup_ask.audit_chosen", channel=getattr(interaction.channel, "name", "?"), title=masking.mask(m["title"])[0], option=masking.mask(m["options"][index])[0]))
        return True
