---
name: report
description: "Reports this session's progress. Used when the user types /report, says \"report your progress\" (「回報一下進度」, 「做個匯報」, 「進捗を報告して」), or a piece of work has come to a stop and they want a formal record of it. The report is written in the conversation; chatlog sends it to the records repo at once, and the progress plugin reads it within minutes and updates the project's progress."
---

# Progress report

The progress plugin reads every conversation by itself, but it sees only what happened, not always **your
judgement**: what counts as done, where it is stuck, why it was decided this way. This report adds that, and the
progress plugin goes by it.

## How to write it

From what has **actually happened** in this session so far, put the block below in your reply. Keep its first line
exactly as it is: the progress plugin and chatlog know a report by it. Write the headings and everything under them
in the installation's language (the one you are told to reply in), not necessarily the English shown here:

```
<!-- progress-report -->
## Progress report
**Project**: <the project's name; if this session worked on several, list them apart>
**What was done this time**: <a sentence or two>
**Done**:
- …
**In progress**:
- …
**Stuck / needs a decision**:
- … (none: say so)
**Decisions made, and why**:
- …
**Next**:
- …
```

Rules:
- Only what actually happened and can be checked; something discussed but not done is not done.
- One sentence per item, at most 5 items per part.
- Change no file and make no commit: the report is only a message.
- After it, add one line saying it has been sent and the progress will be updated at the next round (within 10
  minutes).
