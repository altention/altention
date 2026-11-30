"""C-177: the model and how hard it reasoned, under a reply. The events come through the real hook (tools/dchook,
a real Claude Code payload) and the real enrich (tools/dcremote, the connector's): the footer reads only the event's
dc_turn_info, whichever harness put it there (manager 11-21)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import json
import os
import shutil
import tempfile
import unittest

from bot import events, frames
from tests import test_hook_fields as fields
from tests import tmuxguard  # noqa: F401  (no test reaches a real tmux server)

PROMPT = "a1b2c3d4-ffff-0000-1111-222233334444"


class Footer(fields.Fields):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="c177 ")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.transcript = os.path.join(self.tmp, "s.jsonl")

    def write(self, *rows):
        with open(self.transcript, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def stop(self, **extra):
        """The recorded Stop payload, through dchook and then the relay's enrich, as the bot receives it."""
        payload = dict(next(p for _, p in fields.payloads() if p["hook_event_name"] == "Stop"),
                       transcript_path=self.transcript, prompt_id=PROMPT, **extra)
        ev = self.through_the_hook(payload)
        fields.dcremote.enrich(ev, {})
        return ev

    def reply(self, model="claude-opus-5-5", **row):
        return dict({"type": "assistant", "message": {"role": "assistant", "model": model, "usage": {"input_tokens": 110000},
                                                       "content": [{"type": "text", "text": "done"}]}}, **row)

    def foot(self, ev):
        return events.footer({"Bash": 2}, 12, ctx=ev.get("context"), tail=events.footer_tail("lap", ev.get("prompt_id")),
                             info=ev.get("dc_turn_info"))

    def test_claude_code_model_and_effort_then_the_machine_and_the_id_last(self):
        self.write(self.reply(perTurnEffort="medium"))
        ev = self.stop()  # the recorded payload says effort {"level": "medium"}
        self.assertEqual(ev["dc_turn_info"], {"model": "opus", "model_id": "claude-opus-5-5", "reasoning": "medium"})
        line = self.foot(ev)
        self.assertEqual(line, "-# Bash×2 · 12 秒 · context 11% · opus · medium · lap · a1b2c3d4")
        reply = "the reply\n" + line
        self.assertTrue(frames.footed(reply))
        self.assertEqual(frames.unfooted(reply), "the reply", "the footer with a model is cut off as before")
        self.assertEqual(events.posted_ids([reply]), {"a1b2c3d4"}, "the id still last")

    def test_the_hooks_own_effort_wins_over_the_row(self):
        self.write(self.reply(perTurnEffort="medium"))
        self.assertEqual(self.stop(effort={"level": "high"})["dc_turn_info"]["reasoning"], "high")

    def test_nothing_known_nothing_said(self):
        self.write(self.reply(model="<synthetic>"))
        ev = self.stop(effort=None)
        self.assertNotIn("dc_turn_info", ev)
        self.assertEqual(self.foot(ev), events.footer({"Bash": 2}, 12, tail="lap · a1b2c3d4"))

    def test_a_model_not_named_the_claude_way_is_shown_as_it_is(self):
        self.write(self.reply(model="some-local-model"))
        ev = self.stop(effort=None)
        self.assertEqual(ev["dc_turn_info"], {"model": "some-local-model", "model_id": "some-local-model"})
        self.assertIn("· some-local-model · lap", self.foot(ev))

    def test_an_adapters_own_turn_info_is_kept_as_it_is(self):
        """#adapter-lab 11-21: an adapter writing Claude Code's hooks for pi or Codex puts it in the Stop payload."""
        self.write(self.reply(model="codex/gpt-5.6-sol", perTurnEffort="medium"))
        theirs = {"model": "gpt-5.6-sol", "reasoning": "off"}
        ev = self.stop(dc_turn_info=theirs)
        self.assertEqual(ev["dc_turn_info"], theirs, "not worked out again from the transcript")
        self.assertIn("· gpt-5.6-sol · off · lap", self.foot(ev))

    def test_an_adapters_newlines_and_long_values_keep_the_footer_one_line(self):
        """#code-review low on e0745da0: a value from an adapter with a line break, or very long, stays in the one
        small line: unfooted and posted_ids read it as before."""
        self.write(self.reply())
        ev = self.stop(dc_turn_info={"model": "qwen\n3.6\r\n27b", "reasoning": "x" * 300})
        line = self.foot(ev)
        self.assertNotIn("\n", line)
        self.assertNotIn("\r", line)
        self.assertIn("· qwen 3.6 27b · " + "x" * 40 + " · lap · a1b2c3d4", line)
        reply = "the reply\n" + line
        self.assertEqual(frames.unfooted(reply), "the reply")
        self.assertEqual(events.posted_ids([reply]), {"a1b2c3d4"})

    def test_odd_values_are_not_shown(self):
        for info in (None, "opus", [], {"model": "", "reasoning": 3}, {"model": "  "}):
            self.assertEqual(events.footer({}, 4, info=info), events.footer({}, 4), info)


if __name__ == "__main__":
    unittest.main()
