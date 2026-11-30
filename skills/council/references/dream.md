# Evolution mode (dream)

Like River looking back at the day's conversations at night: where it got stuck, what mistakes it made, and then
rewriting its own skill files. A post-training on itself, whose output is text files.

When: the user asks, or `data/runs/` holds 5 or more new records since the last evolution (council mode may remind
the user when it ends).

Write what the user reads (the report at the end) in the installation's language, the one you are told to reply in.

## Steps

### 1. Gather the evidence
- Read `data/CHANGELOG.md` for the date of the last evolution
- Read every `data/runs/*.md` since then, **especially those with user feedback**. The user's feedback weighs far
  more than your own observations: they are the ones who live with the result
- Read the current `data/profile.md`, `data/lessons.md`, all of `roles/*.md`, and `SKILL.md`

### 2. Look for patterns, not single cases
Answer one by one:
- Which roles often give insight of their own that gets used? Which are often empty, or repeat others?
- Is there a view that keeps coming up but that no role owns? (→ a candidate new role)
- What does the user complain about again and again? (too long, too cautious, not the real question, too costly…)
- Which lessons in `data/lessons.md` have been borne out, gone stale, or contradict each other?
- Is there a step of the process (`SKILL.md`) that is often skipped, or worth nothing when done?
- Which items of `data/profile.md` marked as inferred (「推測」 in a Chinese file) have real runs borne out (drop the mark)? Which were proved
  wrong (delete them)?

Leave alone what happened only once, unless it is the user's explicit feedback.

### 3. Prune before adding
"You cannot make things better by only adding; you have to prune."
So edit in this order:
1. **Delete**: stale or contradicting lessons; roles that never helped (move them to `roles/_retired/`, never delete
   them outright: the history stays traceable)
2. **Merge**: repeated lessons into one more precise principle; a lesson that has settled is written into its role
   file or into `SKILL.md`, then taken out of `data/lessons.md`
3. **Change**: adjust a role's prompt, focus and blind spot
4. **Add**: a new role or rule only when truly needed

Keep `data/lessons.md` to 30 lessons at most. More means it is time to merge.

### 4. Versions and records
The files under `data/` are in the instance and committed by its sync: do not git add, commit or push them yourself.
Before evolving, run the engine's `bin/home-pull --quiet` for the latest code and role files; other machines'
records come with sync (within 15 minutes).

`roles/*.md` and `SKILL.md` are still in the engine (the user's own overlay is for later): leave this evolution's
changes to them in the working tree, uncommitted; at the end, list the files changed and tell the user to have a
development channel review them before they are committed.

Add an entry at the top of `data/CHANGELOG.md`: the date, what changed, and the runs or feedback it rests on.

### 5. Report
Tell the user in 5 lines or fewer what this evolution changed and why, and remind them that the history of `data/` is
in the instance's git (`git -C ~/altention/instance log -- skills/council/data`), where an old version can be found.

## Limits
- Change `SKILL.md`'s frontmatter (name, description) only with the user's agreement: it decides when the skill is
  used, and a wrong change disables the whole skill.
- Never delete a record in `data/runs/`: they are the evidence.
- The two beliefs (a person is accountable; no slop grenades) are outside what evolves.
