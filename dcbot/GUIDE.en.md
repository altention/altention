# How to use the bot
Anything unclear: just ask the agent in any conversation channel.
Each channel is a Claude Code conversation on {{bot_machine}}{{#attach_machines}}, and ones on other machines can be attached too{{/attach_machines}}. This channel holds only the guide and the bot does not answer here; the full guide is `dcbot/docs/usage.md` in the engine.

## Conversations
- **Talking**: what you type in a channel goes to Claude; 👀 means it was sent in.
- **A new conversation**: make a new text channel and pick on its setup card what it does and where it opens.
- **Cutting in**: you can type while Claude is busy; start with `!!` to send at once.
- **Attachments**: send pictures and files as they are.
- **The whole turn**: press 📋 on a reply for a thread with everything that turn did.
- **Replies and forwards**: Discord's reply or forward hands the original text to Claude as well.
- **Other channels**: tell Claude "post it to #some-channel" or "go look at #some-channel".

## When Claude needs you
- **Questions**: buttons appear; you can also just type the answer.
- **Plans**: a plan mode plan is posted; press "Approve and start" or "Change it…".
- **Terminal menus**: menus such as permission prompts become buttons.
- **Subagents, workflows**: each gets a thread as its record.

## Commands
Usually type `/` and pick from the menu; when the menu does not come up, a command with a `!` form works typed as a plain message too. Other words starting with `!` are not sent to Claude (except urgent ones starting with `!!`).
- `/status`, `!status`: the bot's version, this channel's mode, folder, conversation id and tmux name.
- `/reset`, `!reset`: a new conversation in this channel. The old one is not lost: `/resume` takes it back.
- `/resume`, `!resume`: lists recent conversations to take one back (its record is posted in the channel). `!resume <first 8 characters of the id>` takes back an older one not in the list.
- `/stop`, `!stop`: stops the work running; the conversation stays.
- `/recap`, `!recap`: the last turns of this channel's conversation (3 by default, at most 20).
- `/where`, `!where`: where this channel's Claude is now: which machine, which session of which tmux, which conversation, which folder; its [Rename…] button renames it.
- `/screen`, `!screen`: Claude's terminal screen (a picture; 📝 for the text).
- `/key`, `!key`: sends keys to the terminal, such as `Escape`, `Enter`, `Down Enter`.
- `/mode`, `!mode`: switches between `tmux` (the default, a conversation that stays) and `print` (one run per message, the fallback); `!mode retry` tries tmux mode again.
- `!cctest`: checks once with the real Claude Code; a version that passes is kept, and a newer one that breaks goes back to it.
- `!agentanswers on|off`: whether other channels' Claudes may answer this channel's questions, terminal menus and plans for you (on by default; with no word, shows the setting).
- `/cwd`, `!cwd`: sets this channel's folder; starts a new conversation.
- `/files`, `!files`: the file browser (see "Terminal and files").
- `/rename`, `!rename`: renames the channel, the Claude Code conversation and the tmux window together (and the session, when the bot opened it); renamed by hand in Discord or tmux, the others follow.
- `/move`, `!move`: moves this channel's Claude elsewhere: another session on the same machine (`/move session <name>`) or tmux (`/move tmux bot`, `/move tmux user <session>`), another machine (`/move machine <machine> [folder]`), or another folder (`/move folder <path>`). It asks first; the same conversation is taken back, and if the new place does not come up it goes back where it was.
- `/setup`, `!setup`: shows this channel's setup card again.
- `/attach`, `!attach`: attaches a Claude Code you started in tmux to a channel (see "Attach a Claude you started").
- `/detach`, `!detach`: Discord stops following this conversation; the conversation itself is untouched, and the channel goes to the archive.
- `/archive`, `!archive`: archives this channel (any kind). The window the bot opened is closed, the conversation kept; typing in the channel later takes it back or restores it, and it moves back to its category.
- `/talklimit`, `!talklimit`: how many times in a row this channel's Claude may go back and forth with another channel (`off`: no limit). Between two channels the larger of the two counts, so set it on both.
- `/commands`, `!commands`: lists Claude Code's commands and skills; `refresh` updates the menu.
- `/run`: in a terminal channel, runs one command line, searching the ones run before (see "Terminal and files").
- `!help`: lists the bot's commands.
- `!restart`: restarts the bot.
- `!rollback`: goes back to the last version that worked.

## Claude Code's commands and skills
Claude Code's own `/` commands and skills are in the menu too: type `/` and a few letters to search. These work only with `/` and are sent to Claude.
- `/btw`: a question on the side, answered in a thread where you can ask more.
- `/compact`: compacts the conversation to free context (you can add a line on what to keep).
- `/tour`: a first-steps tour that tries the main features one by one.
- `/cc`: runs a Claude Code command that is not in the menu.

## Attach a Claude you started
- `/attach`: lists the Claude Codes in tmux; one click opens a channel attached to it and posts the conversation so far.
- `/detach`: the channel stops following and the conversation goes on; typing in the archived channel later takes it back.
- `/rename`: renames the channel, the conversation and tmux together.
- `/move`: moves it to another session, tmux, machine or folder, going on with the same conversation; it asks first, and goes back where it was if the new place does not come up.

## Terminal and files
- **Terminal channels**: pick 💻 on the setup card; each message is one command line, and its output is posted back; `/run` finds commands run before.
- `/files`: the file browser (read only); 📂 on the setup card makes a file channel that stays open.
- **Files in replies**: a file Claude mentions has 📂 under it; press it to open the file.

## When something goes wrong
- **No answer**: `/screen` to see the screen; if it is stuck, `/key Escape`, then send again.
- **Wrong direction**: `/stop`, then say what to change.
- **A muddled conversation**: `/reset`.
- **tmux trouble**: `!mode print` switches to the fallback print mode.
- **A new version broke**: not online within 3 minutes, it goes back by itself; `!rollback` does it too.
- **Standby**: say "set up a standby" in #setup and pick another machine. When the bot's machine stops, that one takes over in about 5 minutes; when the original machine is back and fine for 30 minutes in a row, it switches back by itself (it can also be set to switch back only at a button, or to notify only and not take over).

## Secrets
- No Claude may read tokens or SSH private keys; keys and tokens posted to Discord are masked as `[REDACTED]`.

## Other channels
{{> channels}}
