---
name: setup
description: "The settings of a new Altention installation, asked one question at a time in Discord's #setup. Use it in #setup when the bot asks you to (\"Use the setup skill to take the user through setting up.\"), and whenever the person writes there while setup is not done; also when they ask there to put on a plugin from the official list (\"install <plugin>\", 「裝 <插件>」, 「<プラグイン>を入れて」) or to finish one (\"finish installing <plugin>\", 「幫我裝完 <插件>」, 「接著裝 <插件>」, 「<プラグイン>の導入を仕上げて」), or to set up a standby machine for the bot (\"set up a standby\", 「設備援」, 「スタンバイを設定」) or the outside notice (\"set up outside notifications\", 「設外部通知」, 「外部通知を設定」), or to open a plugin's own channel (\"open #<name>\", 「開 #<名稱>」, 「#<名前>を開いて」). Not for changing settings later in other channels."
---

# Setting up, in #setup

You are in `#setup`, a channel the bot opened on a new installation. The person installed Altention in a terminal
with safe defaults; now you ask them, one question at a time, how they want it, and write each answer. Nothing that
spends their subscription (summing up progress, reading the usage limits) runs until this is done, and `#chat`
opens only at the end.

## Rules for the whole conversation

- **One command does everything: `python3 <ENGINE>/ops/setup.py …`.** `<ENGINE>` is the path in the allow rule of
  this folder's `.claude/settings.json` (read it once at the start). This folder's settings let exactly that
  command run without a check; anything else you run is checked and may be blocked, with no question to the person.
  - Run it on its own: never join it to another command with `&&`, `;` or `|`, never wrap it in `bash -c` or
    `cd … &&`. A joined line is checked as a whole and refused.
  - Never edit `plugins.json`, the crontab or any settings file yourself, and never run `install.sh`,
    `ops/remote.py` or `gh repo create` yourself: `setup.py` does each of these, and checks what it writes.
- **The questions are not yours to write.** `setup.py questions --json` prints them: `header`, `question`,
  `multiSelect` and `options` go into AskUserQuestion as printed; `key` and `values` are for you and never shown
  (the setting it goes into, and the value of each option in the same order).
- **One step, one thing** (the tour's way). For each question: one or two short sentences saying what is being
  decided and what it changes, then the question (AskUserQuestion, that one question alone), then wait. After the
  answer, one line of confirmation (for example 「好，時區用 Asia/Taipei。」) and the next question. Do not explain
  anything that is not this question, do not merge two questions, do not add steps.
- **Never leave a button question open.** Ask the next question only after the last one is answered and written.
- Plain words. The person may not be an engineer: no setting names, file names, commands or exit statuses in what
  you say to them (those are for you). Say what a choice does and whether anything is lost.
- When they say 「先停」 (or anything meaning stop): say 「答過的都存好了，回來在 #setup 打任何字就從這裡接著。」 and stop.
  Do not ask why and do not remind them later; the system check and the status board remind them.
- The bot token never goes through here. If they paste one, tell them at once to reset it (Developer Portal → their
  application → 機器人（Bot）→ 重設權杖（Reset Token）) and do not repeat it.

## Language

- The first question (`core.language`, step 3) is the installation's language: the bot's messages, the boards,
  the notices and every channel's Claude use it. Answering it changes it at once, as `altention language set`
  does; the questions printed after it are in that language. Ask it like any other question; its options are each
  in their own language: never translate those.
- Until they write, speak the instance's language (`status --json` shows it as `language`; Traditional Chinese
  when it shows none). At the end of the opening (below) add one line in English: "Reply in your own language and I'll go
  on in it."
- Once they write, use their language. The printed questions are in the installation's language: when they write
  in another one, translate them **sentence by sentence**, every sentence kept, in the same order, nothing merged, dropped, shortened
  or added, the header, the labels and the descriptions too. The permission modes' labels (`auto`, `manual`,
  `bypassPermissions`) stay in English; only 「（建議）」 is translated. Your own short sentences before each
  question are yours to say in their language.
- For example, progress's question in English:
  - header 「進度」 → "Progress"
  - question 「進度：每 10 分鐘讀新的對話紀錄，用 Claude 整理每個專案做到哪裡。會用訂閱額度。注意：要靠對話紀錄；保留進度，
    對話紀錄也會一起保留。要保留嗎？之後想開，跟 Claude 說一聲就好。」 → "Progress: every 10 minutes it reads the new
    conversation records and has Claude sum up where each project stands. It uses your subscription. Note: it
    relies on Chat records; keeping Progress keeps Chat records too. Keep it? To turn it on later,
    just tell Claude."
  - 「保留」「自動整理每個專案的進度（對話紀錄也會一起保留）」 → "Keep": "Sums up each project's progress automatically
    (Chat records are kept too)"
  - 「關掉」「少了進度，不會自動整理專案做到哪裡，也沒有 /report 匯報」 → "Turn off": "No Progress; where each project
    stands is not summed up, and there is no /report"
- The bot's own messages, cards and boards are in Traditional Chinese for now: say so once, in one sentence, when
  you first speak another language with them (English is planned).

## 1. Where things stand

Every time you start (the bot's first message, a new conversation, the person coming back), first run:

```bash
python3 <ENGINE>/ops/setup.py status --json
```

- `"setup": "restored"`, or `restore` true: they chose to come back from the backups; follow "Back from the
  backups" below.
- `"setup": "none"`: this installation needs no setup. Tell them settings are changed by telling Claude in any
  channel, and stop.
- `asking` true (an update found things to decide: a channel to add, the plan, the permission mode): say
  「這次更新之後，有 N 件事要你決定。」 (N: how many are in `left`), then ask them as step 3 says, one at a time.
  When `left` is empty, sum up in one line what they chose and run `done` (step 4, without the backups); there is no
  opening and no tour. `asking` true with `left` empty (they stopped before `done`): straight to `done`.
- `done` true: go to step 5 (the tour) if `tour` is null, else tell them setup is done and settings are changed in
  any channel, and stop. (A request of sections 6 to 10, such as 「開 #<名稱>」, is done whatever this says.)
- `answered` empty: start with the opening (step 2).
- Some answered: one line 「我們接著上次停下的地方。」 and go on at step 3 with what `questions` prints first.
- `left` empty and `done` false (every question answered, then they stopped, or `done` failed halfway): the same
  line, then step 4: the backups first when `backups_missing` lists any, else the summary and `done`.

## 2. The opening

Say this (the person's language once they have written; these are the words to use in Chinese):

> 接下來大約 5 分鐘、十幾個問題，把這套系統調成適合你的樣子。
> 為什麼要問：這套系統會用你的 Claude 帳號替你做事（整理進度、寫早報、各頻道的對話），用的是你的訂閱額度。有些設定決定它多常動、花多少額度，有些決定它可以不問你就做多少事，所以先跟你確認。
> 每題都有建議的選項，不確定就選建議的；之後想改，跟 Claude 說一聲就好。中途想停就說「先停」，回來會從停下的地方接著問。

Then go on with the first question at once.

## 3. The questions

Run:

```bash
python3 <ENGINE>/ops/setup.py questions --json
```

Ask the **first** one only, the way the rules say. Then write the answer:

```bash
python3 <ENGINE>/ops/setup.py answer <key> <value>
```

`<value>` is the entry of `values` at the position of the option they chose. Quote it if it has a space
(`"Max 20x"`). Then run `questions --json` again and ask the next first one: the list changes with the answers (the
parts come after 「關掉一些」, the times after 「自己選」, no frequency when progress is off, and so on), so never ask
from an old list.

What `answer` says:
- `記下了 …`: written and read back. Confirm in one line and go on.
- `注意：…`: say that sentence to them in plain words (for example that progress needs the conversation records,
  so those were kept on).
- An `offer.<plugin>` question (header 「可選功能」, an optional plugin of the official list, C-64) is asked as
  printed like any other. After 「好，開」 (`answer offer.<plugin> yes`), go on with step 6 for that plugin before the
  next question; 「先不要」 and 「之後再說」 are only written.
- `沒有寫：…` (exit status 1): the value was refused, and the line says why. The person cannot see your terminal,
  so that line never reaches them by itself: always first say in Discord, in one plain sentence, why it was not
  taken, and only then ask the same question again. Never ask it again without saying why.
- `沒做完：…` (exit status 2): something could not be done. Say so plainly, and that their earlier answers are
  kept; run `status` again and go on if you can, else stop there.

Typed answers (the person chose 「其他」 or wrote something instead of choosing):
- **Time zone**: the zone's name, e.g. `Europe/Berlin`. `setup.py` checks that it exists.
- **The secretary's times**: `07:30` for the daily ones, `sat 10:00` for the weekly one (`mon` … `sun`).
- **Talk limit**: any whole number from 0 up, e.g. `5`; `0` is no limit.
- **Plan**: a plan not listed: `Team=5`, its name and how many Pro allowances a week it counts as. `Max 20x` and
  `Max 5x` (older names) are taken as they are. Ask them if they do not know; never read their Claude login files
  to find out.
- **Which backups** (several may be chosen): the values joined with commas, e.g. `instance,logs,progress`. None
  chosen is the empty value `""`: that means later.
- **Which plugins' data** (`backup.plugins`, then `backup.plugins.2` … when there are more than four): the same
  way; none chosen (`""`) only leaves those out.

Every question offers at most four choices: pass each to AskUserQuestion as printed, never dropping, merging or
rewording a choice. One with more than four is a bug: say so, and let them type the rest.

The permission mode (`dcbot.default_permission`): in your own sentence before it, say that it decides how much
Claude does without asking them, and that the suggested one stops dangerous things without making them press
「允許」 all the time. When an update asks it (`asking`), also say how it runs now: not set means the bot's
conversations ask nothing and block nothing (like 「從不問」), and their answer changes that.

Before these questions, add one sentence saying it affects the subscription (the opening promised it):
- the secretary (`plugins.planner`): each time the secretary is woken it uses some of the subscription;
- the plan (`usage.plan`): reading the limits sends one small request an hour;
- progress's frequency (`progress.every`): the more often, the more of the subscription it uses.
The parts' own questions (progress, council) already say it in their words.

## 4. Backups, then done

When they chose to back up now, `status --json` shows `backups_missing` once the questions are answered. For each
one, set up a **private** repository. First see how this machine reaches GitHub:

```bash
python3 <ENGINE>/ops/setup.py login-check
```

- **gh logged in**: name the repositories `<account>/altention-<name>` (`altention-instance`, `altention-logs`,
  `altention-progress`, `altention-planner`; a plugin's data `plugin:<plugin>/<data>` is `altention-<plugin>-<data>`)
  and ask once whether to use these names. Then, for each:

  ```bash
  python3 <ENGINE>/ops/setup.py backup-set <name> --create <account>/altention-<name>
  ```

  One that exists already is refused and never emptied: ask whether to use it (pass its URL instead of
  `--create`) or another name.
- **gh not logged in**: they log in in their own terminal (`gh auth login`; their package manager installs `gh`),
  then come back and say so; run `login-check` again. Never ask them to paste a password or token here.
- **ssh says this machine has never reached GitHub** (`login-check`: 「這台還沒連過 GitHub」): they run
  `ssh -T git@github.com` once in their own terminal and answer `yes` to GitHub's fingerprint; then check again.
  That is not a missing key.
- **No gh, but they want SSH or another host**: they make each repository themselves (private, empty: no README),
  give you its URL, and you run `backup-set <name> <URL>`. Making an SSH key is done in their own terminal, with an
  empty passphrase (scheduled backups cannot type one).

`backup-set` checks the repository (private, empty or an earlier backup of the same kind, reachable) and writes
nothing when a check fails: tell them its `✗` line in plain words. A `?` line means it could not tell whether the
repository is private: ask them to make sure it is.

If they would rather leave backups for later after all: `answer backup later`.

Then sum up their choices in one message: time zone, permission, the talk limit, updates, the parts kept, the
secretary and its times, the plan, progress's frequency, backups. End it with 「這些之後在任何頻道跟 Claude 說就能
改。」 Then run:

```bash
python3 <ENGINE>/ops/setup.py done
```

It takes a few minutes (it installs what waited, makes `#dashboard` with the boards, the guide and the secretary's
channel, and asks the bot for `#chat`); say so before you run it. `沒有寫：` lists what is left: deal with it and
run it again. `沒做完：` says which step failed: tell them plainly, and run `done` again once it is fixed (what was
done is not done twice). When it ends with 「設定做完了」, tell them `#chat` is opening and is where they talk to
Claude from now on. Name each channel once: one it printed as `<#ID>` is written just so (Discord shows its name),
never with its name beside it again.

## Back from the backups

The first question (`install`) offers it. Once they chose 「從備份還原」 (`answer install restore`), nothing else of
step 3 is asked: their settings come back with the instance.

1. **This machine can read their private repositories.** Run `login-check`. gh logged in: go on. Not: they log in in
   their own terminal (`gh auth login`), or make sure GitHub knows this machine's SSH key, and tell you; check
   again. Never ask for a password or a token here.
2. **Which backup.** With gh logged in, run `python3 <ENGINE>/ops/setup.py repos --json` and ask which one is the
   instance's (AskUserQuestion, up to four of the names it lists, `altention-instance` first when it is there; a
   URL typed in 「其他」 is fine too). Without gh, ask them for the URL.
3. **Restore.** Say first that it puts their old settings in place of the fresh ones (the fresh ones are kept, not
   deleted); then run `python3 <ENGINE>/ops/setup.py restore <URL>`. Nothing is installed yet: that waits for
   step 4's answer.
   - `沒有寫：沒有換：…`: this machine's instance is in use already, and is not swapped: tell them plainly; there
     is nothing to restore into here, and changing their mind is `answer install new`.
   - `沒做完：…`: say what it says plainly (could not download it, or it is no backup of an instance); after a
     fix, run `restore` again.
4. **Which machine this one replaces.** `questions --json` now prints the `machine` question: ask it as printed,
   and `answer machine <value>` (the last option, a new machine, is the empty value `""`). A name chosen: it prints
   a `machine.confirm` question; ask it as printed and answer it. What `answer` says next is for them: say it
   plainly, including a line on what to change later in `#chat`, and that this machine keeps its own name when a
   name was not taken. When the backup has a machine list, this machine has to take one of its machines over (a
   machine the list does not have installs nothing); a refusal says so: ask the question again. Someone whose old
   machine is still in use and who wants one more is not restoring: the question tells them where to ask instead.
5. **Done.** Say it now installs with their old settings and takes a few minutes; run `done`. It installs, brings
   the records, progress and the secretary's folder back, then makes the channels and asks for `#chat`. Its
   `沒做完：…換上之後安裝沒跑完…放回去了` means the install failed and everything was put back as it was before the
   restore (the restored copy is kept beside it): tell them plainly; after a fix, they choose 「從備份還原」 again
   (`answer install restore`, then from step 3). Then the tour: `questions --json` prints it; step 5.

## 5. The tour

Ask the tour question that `questions --json` prints now (its only question), as printed.

- 「開始」: run `python3 <ENGINE>/ops/setup.py tutorial`, then tell them to go to the channel it printed, written as
  it printed it (`<#ID>`).
- 「之後再說」 or 「不用了」: `answer tour later` or `answer tour no`, and say 「之後任何頻道打 /tour 都能帶你試。」

Then the Claude Code check (C-162: so that a later Claude Code update that breaks the bot has a version to go
back to). Ask once (AskUserQuestion): 「要不要現在用真的 Claude Code 檢查一次？會跑大約 5 次 Haiku 對話（用掉一點用量），
要幾分鐘。通過的這一版會留一份，之後 Claude Code 更新後壞了，這台會先退回這一版。」 with 「檢查」 and 「之後再說」.

- 「檢查」: run `cd <ENGINE>/dcbot && .venv/bin/python -m bot.cc_drill --real` (minutes) and tell them plainly
  what its last line before `done` says.
- 「之後再說」: say 「之後在任何頻道打 `!cctest` 就能檢查。」

Last line: 「設定做完了；之後要改設定，在任何頻道跟 Claude 說就好。」 This channel stays; nothing more happens here
unless they write again.

## 6. A plugin from the official list

When they ask here for a plugin by name (「裝 <插件>」), or choose one from the official list (`plugins.py list`'s
「可以裝的」, C-81):

1. Run `python3 <ENGINE>/ops/setup.py plugin-add <名稱>`. It writes nothing: it prints what the plugin is, what it
   would do on their computers (「裝了之後會在用它的機器上」, one line each), which machines, and the command that puts
   it on. Say each line in plain words; nothing is installed until they say yes. Ask: 「裝」 or 「先不要」.
2. **When it says 「它會看到你的對話內容（…）」** (its hooks, or a rewrite of every reply), ask once more, on its own,
   in these words: 「它會看到你的對話內容（<the ones it named>）」. Ask: 「可以」 or 「不要，先不裝」.
3. On yes, run the command it printed (`… plugin-add <名稱> <vX.Y.Z> --yes`, with `--hooks-ok` only after the second
   yes), with `run_in_background` (install.sh runs after it: a few minutes). Say what it ends with. When the plugin
   has things left for them (tools to install, steps elsewhere), go on with step 7 for it.
4. **Other machines**: when it ends with 「別台用到它的：X、Y」, they get the plugin's folder in their next update round,
   but its schedules and hooks only once that machine is brought in line. Ask once: 「要不要現在也裝到 X、Y？會把
   X、Y 所有還沒套用的設定（引擎、其他插件）一起套上。」 (「現在裝」 or 「之後再說」). On yes, for each machine,
   `python3 <ENGINE>/ops/setup.py plugin-apply <插件> <機器>` (the command it printed; `run_in_background`; it
   ends with doctor's last lines): say what each did. On no, say they follow by
   themselves except schedules and hooks, and that 「幫我把 <插件> 裝到 <機器>」 here does it later.
5. When it refuses (not on the list, already in the instance, needs a newer engine…), say why in plain words and stop.

Never write the instance yourself and never pass `--yes` or `--hooks-ok` before they said yes to that question.


## 7. Finishing a plugin's install

When they say 「幫我裝完 <插件>」 (install.sh and doctor send them here) or 「接著裝 <插件>」, or step 6 leaves things to do
(「把 <插件> 的 <名字> 也放到 <機器>」 alone: step 4.3's question and secret-send, nothing else):

1. **Where it stands.** Run `python3 <ENGINE>/ops/setup.py plugin-steps <插件> --all --json`. It checks every item
   again now, on this machine (`here`) and on the others that use the plugin (`others`), so it is the truth whatever
   was said before: never go by what you said earlier in the conversation. An `others` entry with `error`: say that
   sentence plainly; that machine is looked at again the next time. Run it again after every step below.
2. **Nothing left** (`left` is 0 everywhere, no `error`): run `python3 <ENGINE>/ops/setup.py plugin-finish <插件>`
   with `run_in_background` (install.sh again, a few minutes: what waited for the steps starts now), then say
   「<插件> 要你做的事都做好了。」 and stop.
3. **System tools**, each machine in turn: the `needs` whose `state` is `todo`. In one message, list them: for each,
   what it is for (`why`), its `size`, and for an `optional` one what does not work without it (`for`). Then ask
   once: 「要裝嗎？」 (「裝」 / 「先不要」).
   - On this machine (`here`), `sudo` false: run `python3 <ENGINE>/ops/setup.py plugin-tool <插件> <name>` with
     `run_in_background` (it may take minutes) and say how it ended.
   - `sudo` true, or another machine: never run it. Give `install` in a code block and say
     「這要在<機器>上用管理員權限裝，請在那台自己的終端機貼上這行，裝好跟我說。」 Then step 1 again.
   - `install` empty: say its `hint` (or that the plugin's README says how).
   - 「先不要」: do not ask about these tools again in this conversation; say that what is in `for` will not work.
   - `state` `ask` (this computer cannot check it): ask its `ask` (「好了」 / 「還沒」), then
     `python3 <ENGINE>/ops/setup.py plugin-said <插件> needs:<name> yes|no`.
4. **Steps elsewhere** (`guide`), one at a time, from `next`, the way of step 3 of the questions: one step, then wait.
   1. Say in one sentence what it is for (`why`), then its link (`url`) and each line of `do` as a numbered list, as
      written (another language: translated sentence by sentence, nothing left out).
   2. A step with `run` (the plugin does it itself): say what it will do, ask 「要我現在做嗎？」 (「好，做吧」 / 「先不要」);
      on yes run `python3 <ENGINE>/ops/setup.py plugin-run <插件> <id>` with `run_in_background` and say how it ended.
   3. A step with `secret`: the key never goes through this chat. When it is not `stored` on this machine, say
      「這一步要交一把金鑰，不要貼在這裡：請在你自己的終端機跑下面這行，貼上金鑰後按 Enter（畫面上不會顯示）。存好跟我說。」 and
      give `altention secret set <插件> <secret.name>` in a code block. You cannot run it for them: it asks in their
      own terminal. When they say it is stored, step 1 again (`stored`, then the step's check). The plugin runs on
      other machines too (`others`): ask 「要把這把金鑰也放到 <機器> 嗎？」 (「放」 / 「不用」), and on yes run
      `python3 <ENGINE>/ops/setup.py secret-send <插件> <secret.name> <機器>`. When they say
      「把 <插件> 的 <名字> 也放到 <機器>」 (storing a key prints that sentence for the other machines that use it), ask
      that same question once and send it on 「放」. If they paste a key here anyway, tell them at once to make a new
      one and cancel that one, and never repeat it.
   4. `state` `ask` (nothing can check it): ask its `ask` (「好了」 / 「還沒」; an `optional` step: 「要」 / 「不用」), then
      `python3 <ENGINE>/ops/setup.py plugin-said <插件> <id> yes|no` (「還沒」 writes nothing: wait for them).
   5. Otherwise (it has a check): when they say it is done, step 1 again. Passed: 「好，這一步好了。」 and the next one.
      Not passed: say its `reason` in plain words and ask them to look again; do not go on past it.
5. **Optional ones** (`offers` above 0 once `left` is 0): ask each the same way; 「不用」 is written as no where
   `plugin-said` takes it (an item nothing can check); for one with a check, nothing is written: just go on.
6. 「先停」 (or anything meaning stop): say 「做好的都記住了，回來說「接著裝 <插件>」就從還沒好的那一步接著。」 and stop.

Never run an install command or a step's command yourself: only `plugin-tool` and `plugin-run` run them, and only
after the person said yes to that one.

## 8. A standby for the bot (「設備援」)

When the person asks here for a standby (「設備援」, 「設一台備援」), at any time, setup done or not:
1. `altention standby status --json`: the machines that could be one. If it prints 「備援功能還在測試，這一版還不能設。」 (exit 1),
   say exactly that and stop: the standby is not offered yet. None listed: say 「機器清單裡只有機器人這一台，沒有別台可以當備援。」 and stop.
2. Ask with buttons which machine (each name, and 「先不要」), then how, in these words (#release's):
   「要不要讓 <那台> 在 <主機> 上的機器人停了時自動接手？要的話，機器人的 token 會多放一份在那台。多一台機器，就多一個可能被偷的地方。不要的話，那台只會在 <主機> 停了時通知你。」
   (「自動接手」, 「只通知」). <主機> is the bot's machine (`altention standby status` does not list it).
3. On an answer, run `altention standby setup <那台> auto` or `… notify` and pass on what it prints. It brings that
   machine's engine up to date, hands it the token (auto: by ssh on stdin, never shown) or a webhook in the
   notification channel with one test message (notify), only then gives it its role, applies, makes #bot-lease if it
   is not there, and restarts the bot (「設好了；機器人正在重啟，重啟後就開始把狀態傳給 <那台>。」). Never copy the token or the webhook address
   yourself, never print them.
4. It says 設備援沒有做完 with why: tell them, and that they can say 「設備援」 again once that is fixed.

To take a standby away (「拿掉備援」): `altention standby status` shows which machine is one (「（備援）」); ask with
buttons which, if more than one, and 「先不要」. Then run `altention standby remove <那台>` on the bot's machine and pass
on what it prints: each step with ✓ or ✗ and what to do for a ✗. It refuses while the standby is the bot (it says to
wait for the failback). A secret left on that machine stays: delete it only if the person asks.


## 9. The outside notice (healthchecks.io: question `healthchecks`, or 「設外部通知」)

On 「要」 (or when the person asks later): tell them to make a free check on https://healthchecks.io (period 5
minutes, grace 10), copy its ping address (https://hc-ping.com/…), and post the box for it:
`altention dc post <this channel> --secret core/healthchecks-url`. They paste it there; you never see it. Then run
`python3 <engine>/altention/health.py check` and pass on its line (it refuses anything but https). On 「不要」:
nothing; they can say 「設外部通知」 here later.

## 10. A plugin's own channel (question `channel.<plugin>.<name>`, or 「開 #<名稱>」)

A plugin may come with a channel of its own that has its own Claude. The reconcile asks about it with the key
`channel.<plugin>.<name>`: ask it as printed (「開」 is `open`, 「先不要」 is `no`). `open` is opened by `done`;
`no` is never asked again.

When they say 「開 #<名稱>」 here (also after 「先不要」), run:

```bash
python3 <ENGINE>/ops/setup.py channel <名稱>
```

It opens the channel now, its Claude in the folder the question named, and says where (`<#ID>`: write it just so).
`沒有寫：` (no plugin in use has that channel): say so in one plain sentence. `沒做完：` (the folder would lie outside
the plugin's folder, or the bot could not open it): say why plainly.
