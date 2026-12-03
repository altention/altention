---
name: council
description: "A multi-perspective AI council: sub-agents play different experts (empiricist, researcher, reviewer, engineer, cost, contrarian, long-term…) and analyse one question in parallel; a random one sums up, and the result is a decision panel for a person to judge by. It reflects after each run and writes its lessons back. Use it for a vague, high-stakes decision or strategy question with no standard answer (whether to do it, which way, A or B, an architecture trade-off, is a research direction worth it, what next, \"convene the council\", 「召開議會」, 「幫我多角度想想」, 「評議会を開いて」, second opinion, devil's advocate, stress-test this plan), even without the word \"council\". Not for learning or explaining a concept. Also the evolution mode, on \"council dream\" or a request to reflect or tidy its lessons (\"council, reflect on your lessons\", 「讓議會反思」, 「評議会に振り返らせて」)."
---

# Council: a multi-perspective council that evolves

After Tobi Lütke's practice: an important decision goes to a small council of 5–6 experts from different
backgrounds; each analyses it on their own, one chosen at random sums up, and the strongest model reads it all and
hands it back to a person to decide. Plus Shopify River's "dreaming": it looks back at how it did from time to time
and writes the lessons back into the skill's files.

Two beliefs shape this skill:
1. **A machine cannot be accountable; a person can.** What the council hands over is a decision panel: the options,
   the trade-offs and the key uncertainties laid out so the user can judge well. It may recommend, but says plainly
   that the user decides, and never pretends to a certain answer.
2. **No slop grenades.** Inside, the council may be long; what reaches the user is only the distilled part. The
   reader's attention is the scarcest thing there is.

**Language.** Write everything the user reads (the questions, the panel, the closing line) in the installation's
language, the one you are told to reply in; the headings below are in English only to show the shape. Tell each
sub-agent to answer in that language too.

This skill's folder (`$COUNCIL` below) is `~/.claude/skills/council/`, usually a symbolic link to `skills/council/`
in the engine (by default `~/altention/engine`). The user works on several machines: the council's memory (`data/`)
is in the user's instance, and sync carries it between the machines.

## Where the data is
- `$COUNCIL/data/` (`profile.md`, `lessons.md`, `CHANGELOG.md`, `runs/`) is the user's own data, in the instance;
  `data/` is a link to the instance's folder. Read and write those paths directly; **do not git add, commit or push
  yourself**: the instance's sync commits them every 15 minutes and carries them to the other machines.
- At the start you may run the engine's `bin/home-pull --quiet` for the latest code and role files (if it fails,
  say so in a line and go on).

## Which mode

- The user comes with a question or a decision → **council mode** (below).
- The user says "council dream", or asks the council to reflect, tidy up or evolve → read `references/dream.md` and
  run the **evolution mode**.

## Council mode

### 0. Load what has been learned
First read `$COUNCIL/data/profile.md` for the user's background, usual kinds of decision and how they like the
output; then `$COUNCIL/data/lessons.md`, the lessons left by past runs: newer than this file's defaults, and they win
where the two disagree. Then list `$COUNCIL/roles/` for the roles there are (`_retired/` aside).

**The council only discusses; it does not act.** In the whole run, every sub-agent included, change no code, make no
commit, touch no production system or shared resource. The one exception is writing `$COUNCIL`'s own records.

### 1. Make the question clear (ask at most once)
Rewrite the user's question as a **decision question**: what is to be decided, under what limits, what counts as
success, over what time scale. If a key fact that would change the conclusion a lot is missing (budget, time, a hard
limit), ask once, at most 3 questions; otherwise make sensible assumptions and write them down.

If the user has already said what they think or lean to, write it down and give it to the council as "the user's
current leaning". A user asking "what do you think?" usually wants to be challenged or confirmed.

### 2. Form the council
4 roles by default; 6 only for a high-stakes or cross-field question. The user cares about their allowance: for a
"quick council", only 3 roles, all on sonnet. `contrarian` and `empiricist` attend almost every time: the first
resists consensus bias and also challenges the user's own leaning; the second finds the cheapest way to check each
option. `long-term` resists the short-sightedness of choosing the path with quick feedback. Add `reviewer` for a
research question, `user-advocate` for a product or API question. A role the question needs but that does not exist
may be defined on the spot; the reflection afterwards decides whether to keep it as a new role file.

**Different models**: different models have different blind spots. Spread the roles over models with the Agent
tool's `model` parameter; do not use one model for all. To save allowance, most roles on sonnet and 1–2 key roles on
opus or fable.

### 3. Analyse in parallel, apart
Send all the roles out in parallel **in one message** (the Agent tool, general-purpose). Each prompt holds:
- the role file's whole content (pasted in: the sub-agent may not be able to read it)
- the decision question and its background, the assumptions made, the user's current leaning (if any)
- what it can use: if the question is about the current project's code or files, their paths; it may search the web
  for outside facts
- the output it must give (under 400 words):
  ```
  Position: one sentence
  Main arguments: 3–5, each with its grounds (data, source, reasoning)
  Biggest risk / where I may be wrong:
  The one thing I would check first:
  Confidence: low / medium / high, and why
  ```
  Also tell the sub-agent: write in the installation's language, plainly; explain a term in one sentence the first
  time it appears; no LaTeX in terminal output; mark evidence and guesses apart.

The roles do not see each other's answers: that is what makes them independent opinions, not pulled into group
thinking in the first round.

### 4. A random synthesis
Pick the synthesizer at random from the roles present with
`python3 -c "import random,sys; print(random.choice(sys.argv[1:]))" <role names...>`, then send one more sub-agent
(on a different model from the one it analysed with) to play that role, read **all** the positions and give:
- where they agree, and where they truly disagree (is the disagreement about facts, values or assumptions?)
- the options that hold up (usually 2–4)

A random synthesizer keeps one kind of view from always setting the tone.

### 5. The ruling: the decision panel
You (the main model) read all the original positions and the synthesis, judge for yourself whether the synthesizer
left out or bent a minority view, then hand the user:

```markdown
## Decision panel: <question>

**What is being decided**: the question and its limits in a sentence (if understood wrong, the user can say so at once)
**In one sentence**: I suggest X, because… (but you decide)
**On your current leaning**: (only when the user said one) whether the council backs or challenges it, and why

### Options
| Code | What to do | Biggest cost / risk | Cheapest way to check | Reversible? |
|---|---|---|---|---|
| A | … | … | … | … |

### Where the council truly disagrees
- … (say whether it comes from facts, values or assumptions)

### Watch out for
- At most 2, only what really deserves attention: the minority view most easily missed, say; or an option that is
  "the industry standard" or "gives the quickest feedback", to be checked for only looking safe

### Next: check this first
- The one action that brings the uncertainty down fastest

<details><summary>Each role's original position</summary>…2–3 lines each…</details>
```

The whole panel reads in about one screen; the full content opens when the user wants it. The options are coded
A/B/C so the user can just answer "B". Also:
- the installation's language, top-down, plain
- a term explained in one sentence the first time it appears
- no LaTeX, no emoji
- evidence and guesses marked apart; research claims with their sources

### 6. Record and reflect (every time: this is what the evolution runs on)
After the panel:

1. Write a record of the run to `$COUNCIL/data/runs/YYYY-MM-DD-<hostname -s>-<slug>.md` (the host name in the file
   name, so two machines never write the same name): the question, the roles present and their models, the
   synthesizer, the conclusion, and **what you saw of the council itself** (which role gave the most, or was the
   emptiest? any roles repeating each other? was the question framed well? was it worth what it cost?).
2. If the run showed a lesson that **generalises**, add a line to `data/lessons.md`:
   `- [YYYY-MM-DD] the lesson (evidence: data/runs/<file>)`. Only what will really change what happens next time;
   not details true of this question alone.

   In `data/` (the records, lessons, feedback, profile), follow the format and language the file already has: an
   installation that began in another language keeps its own (`教訓（證據：…）`, `## 使用者回饋`); the English forms
   here are for a file that has none yet.
3. End your reply with one line inviting feedback, such as "Which role helped most or least this time? Your
   feedback makes the council better." Feedback the user gives later goes into that run's record under
   `## User feedback`, and into `data/lessons.md` when it calls for it.

What changes under `data/` is not committed by you (see "Where the data is"): sync does it.

Do not rework the role files in council mode. Structural changes are for the evolution mode, where patterns over many
runs can be seen, instead of overreacting to one result.

## Map of the files

- `data/profile.md`: the user's background and preferences, read every time
- `data/lessons.md`: the lessons gathered, read every time
- `roles/*.md`: the roles, each with its own "Evolution notes" section
- `data/runs/`: each run's record and the user's feedback
- `references/dream.md`: the evolution mode, step by step
- `data/CHANGELOG.md`: what each evolution changed, and why
