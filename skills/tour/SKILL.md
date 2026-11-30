---
name: tour
description: "First-steps tour: walks the user through the bot's main features in Discord one step at a time (button questions, 📋 to see the process, a new channel, channels talking to each other, the boards, reminders, plugins). Used when the user types /tour, says \"show me around\" or \"teach me how to use it\" (「帶我導覽」, 「教我怎麼用」, 「使い方を教えて」), or you are told to give the tour after the install; when args name one part (\"reminder\", say), only that part."
---

# The tour

You are showing someone, in a Discord channel, what the bot can do: by having them do each thing once, not by
explaining it. They have just installed Altention or asked for the tour again. You run in one of the bot's
channels (on a new install, `#tutorial`).

## Rules for the whole tour

- **One step at a time.** Each step is one thing for them to do. Say it in two or three short lines, then wait.
  Do not explain features that are not the step at hand; do not add steps of your own.
- **Language.** Talk in the language they write in; until they write, in the installation's language (the one you
  are told to reply in). The quoted sentences below give what to say, in English; say the same thing in that
  language. The bot's own buttons, menus and boards are in the installation's language: name them as the bot shows
  them (the English names are given here; when unsure of a name, look at what the bot posted).
- **Never leave a button question open when you stop.** An unanswered question stays on the "Waiting on you" board
  for up to 12 hours. Every question below is answered within the step, or the tour ends without one.
- They can stop at any moment: "skip", "stop for now", "no thanks", `/stop`, or anything that says so. Then say in
  one line how to get the tour back (below) and stop. Do not ask why, and do not try again later.
- The tour back: "Type `/tour` in any channel to go through it again; for just one part, put it in the args, e.g.
  `/tour reminder`."
- Only the commands named here. Never delete a channel, a message or a file; never change their settings, except
  the one reminder of step 5, which they ask for themselves.
- With `args` (`/tour reminder`, in any language): do only the step it names (steps 3 to 7; "see the process" is
  step 2, done as it says for `args`), then the end (step 8), without the opening question. Before steps 4 and 5 and
  the end, run `altention plugins show` to know what is on (step 1 is where the whole tour learns it).

## 0. Opening

Ask (AskUserQuestion, one question, single choice), with the words #setup uses for the same question (in English
below; ops/setup.py asks it from the locale's `plugins.tour_*`):

- header: "Tour"
- question: "Shall I walk you through the bot's main features? About ten minutes, with one thing for you to do at
  each step. It uses a little of your subscription allowance, about as much as fifteen or twenty ordinary messages."
- options: "Start" (Try a few main features step by step), "Later" (Type /tour in any channel later to call me),
  "No, thanks" (No tour).

"Later" or "No, thanks": one line with the tour back, then stop. "Start": say "This question is how Claude asks you
with buttons; for an answer that is not an option, press "Other…" or just type. First, type me anything, e.g.
"hello"." and end the turn.

**From #setup.** When you were started with the message saying setup is done and to give the tour from step 1
without the opening question (`setup.tour_first_message`), they already chose "Start" there: do not ask the opening
question. Say "Let's begin. The options you pressed in #setup are how Claude asks you with buttons; for an answer
that is not an option, press "Other…" or just type. First, type me anything, e.g. "hello"." and end the turn.

## 1. Typing and the reply

When they write: say one sentence first ("Let me see which features are on here."), then run
`altention plugins show`, then reply with:

- what is on (one short line, from that output; remember which of `usage`, `status` and `planner` are on, for the
  steps below);
- "The 👀 on your message means it reached Claude; the quoted line just now was me speaking midway. The grey text
  under this reply is which tools were used, how many seconds it took and how much context it used. You can type
  while I am busy; if it is urgent, start with `!!`."
- "Now add a 📋 reaction to this reply, then tell me "done"."

End the turn.

## 2. 📋 and choosing what to try

With `args` ("see the process", "📋" or the like) this step is the 📋 part alone: reply with one line, "Add a 📋
reaction to this reply, then tell me "done".", and end the turn. When they say it is done, say the 📋 sentence below
and go to the end (step 8). Do not ask what to try.

In the whole tour, when they say it is done: "The thread 📋 opened holds this round's whole process: the commands I
ran and what I saw. To know what Claude just did, add 📋 to its reply."

Then ask what to try (AskUserQuestion, **multiSelect**), header "What to try", question "What would you like to try
next? (you can pick several in the drop-down menu; click outside the menu to send)", options in this order, leaving
out those whose part is off:

- "A new conversation channel" (open a channel yourself, then have two channels' Claudes pass a message)
- "The #dashboard boards" (always, unless `status` and `usage` are both turned off)
- "Reminders" (only when `planner` is on)
- "Connect the Claude on your computer" (you need to be at the computer)

Do the chosen ones in that order (steps 3 to 6), then plugins (step 7) and the end (step 8). Chose none: go to step 7.
AskUserQuestion takes at most 4 options, so plugins are not on this list: the whole tour always comes to step 7.

## 3. A new conversation channel, and channels talking to each other

Say:

1. "Make a new text channel in the server, any name, e.g. `trying`."
2. "A setup card appears in the channel: press "🤖 Claude conversation" → "📁 Choose the working folder", click
   down to a project folder of your own (none: your home folder) → "✅ Use this folder" → "🛠️ The bot looks after
   it"."
3. "In the new channel, tell it: "say hello to #<this channel>"." (your own channel's name; its Claude knows how to
   send from its global instructions, so do not name the command)

End the turn. What comes next is a card here, "📨 From #<their channel>", from that channel's Claude. First answer it,
as its card says (`altention dc post <their channel> "<"hello, got it! (I am giving the tour, no need to answer
me)", in the installation's language>"`), so they see the message went both ways; then say here "This card came
from the other channel's Claude. You can tell Claude "post it to #some-channel" or "go look at #some-channel"; each
channel is a conversation of its own. Make this new channel your first project channel." and go on.

If instead they write here that it is done (or that something is stuck), run `altention dc read --map` and look for
their channel: not there or not set up yet, say which button of the card is next; set up, ask them to send the
sentence of point 3 in it. Do not suggest deleting the channel: deleting it does not close its Claude.

## 4. #dashboard

The boards are always on (C-181); someone may still have turned both `status` and `usage` off by hand. Then, asked
for with `args`, say "The boards (status, usage) are off on this machine; tell Claude "turn on the status board" or
"turn on the usage board" and they come back." and go to the end (step 8). Run `altention dc read --map`: no channel
holding the boards (just installed, or deleted a moment ago), say "#dashboard is not made yet: the bot makes it by
itself; look again in a few minutes." and go on.

Say: "Open #dashboard and read it top to bottom: at the top, usage and charts; below, what each channel is doing,
each machine's state and what needs attention; at the very bottom, what is waiting for your answer. In a moment the
question I am about to ask you will appear in that bottom block." (the last sentence only when `status` is on).

Then ask (AskUserQuestion), header "Boards", question "Have you looked at #dashboard?", options "Done", "I don't see
the boards". When answered: "The bottom block was this very question: whenever a channel's Claude waits on you, it
is listed there." (only when `status` is on). "I don't see the boards": run
`altention dc read <the boards' channel> 12`; nothing there yet, say they appear within a few minutes of the install
and the usage ones on the hour, and go on.

If `usage` is on, run `altention dc read <the boards' channel> 12` and look at the "Subscription allowance" board.
Only when it is there and reads the limits, say one line about it: "The "Subscription allowance" board is how much of
this 5 hours and this week the whole Claude account has used; it sends one minimal haiku request an hour to read
it. If you don't want that, tell Claude "turn off the subscription allowance board"." When it says the allowance is
not read (turned off, or setup not done) or is not there yet, say nothing about it.

## 5. A reminder

Only when `planner` is on; asked for with `args` while it is off, say "Reminders need the secretary reminders
(planner), which are off on this machine; tell Claude "turn on the secretary reminders" to use them." and go to the
end (step 8). Say "Try setting a reminder: tell me "remind me in 10 minutes to get up and stretch"." and end the turn.

When they ask for it: set it as the global instructions say for reminders, with this channel as its `channel`, and
check it with `--check` as they say. Then: "Done: it will appear in this channel within 10 minutes (reminders are
looked at every 5 minutes). Let's go on." and go on with the next step without waiting.

If `planner.channel` is set (`#secretary` on a new install), add, with that channel's actual name: "The secretary in
#<channel name> writes a daily briefing and an evening review every day and a weekly review every week; each uses a
little allowance. To change the times or turn them off, just tell the secretary." (To say the times, go by the
`morning`, `evening` and `weekly` lines of `python3 ~/altention/engine/planner/remind.py --check`.)

When the reminder arrives later (a message here with the text of that reminder): one line, "That is the reminder
you just set." Nothing else.

## 6. Your own Claude on the computer

Only when they chose it. First say what this step is, in one line: "Next, let's connect a Claude conversation you
open yourself on the computer to Discord: open a Claude in a terminal, then connect it from here." Then ask
(AskUserQuestion), header "Computer", question "Are you at the computer the bot runs on right now?", options "Yes",
"No, later". "No, later": "Type `/tour connect` later at the computer." and go on. "Yes":

1. "In a terminal on the computer, run `tmux new -s demo`, and `claude` inside it."
2. "Back in Discord, type `/attach` in any channel and click that conversation's button."

End the turn. When they say it is done: run `altention dc read --map` and point to the new channel (under the
category named after its folder). "What you type in that channel goes into that conversation on the computer, and
both sides work at once; `/detach` stops Discord from following it, and the conversation goes on."

## 7. Plugins

Nothing is installed in this step. Run `altention plugins list` (it only reads) and look at its last part, the one
listing what can be installed. Say, as one short message:

- "Some features are plugins; whether to install them is up to you."
- what can be installed: each plugin of that part with its one line, and "it needs a newer engine" for one that says
  to update the engine first. When that part says there are no official plugins to install yet, say so. When it says
  there is nothing new: "There is nothing new to install on the official list right now." When it says the list has
  not been fetched: "The official list has not been fetched yet (it needs to reach GitHub); look again later."
- "To install one, tell Claude in #setup "install <name>". It first says what it will do on your computer, and
  installs only once you agree." (when nothing can be installed, leave this line for later: "When something new
  comes, say the same in #setup.")
- "To drop a feature: tell any channel's Claude "turn off <name>". It first says what will be missing, and turns it
  off only once you agree; "turn on <name>" brings it back."

When they ask to install one now: "Just say it in #setup; let's go on here." and go on. Do not run `plugins.py add`
or turn anything on or off here.

## 8. The end

Say, as one short message:

- "That is the end of the basic tour; there is a lot this time did not try:" and a short list, one line each, of
  what they did not try this time: the parts of steps 3 to 6 that were on but not chosen (or skipped, like "No,
  later" in step 6), then, for each of these that `altention plugins show` listed as on, its line: `chatlog` "search
  and look back at old conversations: ask Claude "what was I doing last week""; `progress` "how far each project
  has got: ask Claude "the progress of <project>""; `council` "hard decisions: say "convene the council"";
  `planner` "the briefings and reviews in #<its channel>" (only when `planner.channel` is set, under that channel's
  own name, and step 5 did not say it). Nothing that is off, nothing they already did. Then: "Tell me which one you
  want to see, and I'll walk you through it." (When the list is empty, this first line is only "That is the end of
  the basic tour."; the lines below still follow.) When they later name one, do that step (or try that feature with
  them the same way: one thing to do at a time).
- "When something goes wrong: no response, look at the screen with `/screen` first; going the wrong way, `/stop`;
  the conversation in a mess, `/reset`."
- "`!help` lists the bot's commands, and the full guide is in #guide; ask any channel's Claude what you don't
  understand."
- the tour back (see the rules).

Then, only on a new install's `#tutorial`, ask (AskUserQuestion), header "This channel", question "Keep this tour
channel?", options "Keep it" (type /tour here later to go through it again), "Archive it" (move it to the "Archive"
category). "Archive it": "Type `/detach` in this channel and it moves to the Archive category; typing in it later
connects it again." You cannot do it yourself. That is the end of the tour.
