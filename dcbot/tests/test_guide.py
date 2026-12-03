"""The guide channel: GUIDE.md is cut into messages and the channel is brought in line with as few changes as possible."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py; 11-08: one left a real dcremote-owner)
import importlib.machinery
import importlib.util
import os
import re
import tempfile
import unittest
from unittest import mock
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
loader = importlib.machinery.SourceFileLoader("dcctl", os.path.join(ROOT, "tools", "dcctl"))
dcctl = importlib.util.module_from_spec(importlib.util.spec_from_loader("dcctl", loader))
loader.exec_module(dcctl)
N = dcctl.NOTE_MARK


class Guide(unittest.TestCase):
    def test_chunks_follow_sections(self):
        self.assertEqual(dcctl.guide_chunks("# T\nintro\n\n## A\na1\na2\n\n## B\nb\n"),
                         ["# T\nintro", "## A\na1\na2", "## B\nb"])
        long = dcctl.guide_chunks("## A\n" + "\n".join("x" * 50 for _ in range(10)), limit=200)
        self.assertTrue(len(long) > 1 and all(len(c) <= 200 for c in long))

    def test_the_real_guide_fits_discord(self):
        with open(os.path.join(ROOT, "GUIDE.md"), encoding="utf-8") as f:
            chunks = dcctl.guide_chunks(f.read())
        self.assertTrue(all(0 < len(c) <= 2000 for c in chunks))
        self.assertTrue(all(not c.startswith(N) for c in chunks))
        self.assertTrue(all(c.startswith("#") for c in chunks), "every message starts at a heading")

    def test_plan(self):
        chunks = ["g1", "g2"]
        self.assertEqual(dcctl.guide_plan([], chunks, N + "first"), ([], [], ["g1", "g2", N + "first"]))
        mine = [("1", "g1"), ("2", "old"), ("3", N + "a")]
        self.assertEqual(dcctl.guide_plan(mine, chunks), ([("2", "g2")], [], []))  # edited in place
        self.assertEqual(dcctl.guide_plan(mine, chunks, N + "b"), ([("2", "g2")], [], [N + "b"]))
        self.assertEqual(dcctl.guide_plan([("1", "g1"), ("2", "g2")], chunks), ([], [], []))

    def test_plan_keeps_the_last_notices(self):
        mine = [("1", "g")] + [(str(i), N + str(i)) for i in range(2, 8)]  # six notices
        edits, deletes, posts = dcctl.guide_plan(mine, ["g"], N + "new", keep=5)
        self.assertEqual((edits, deletes, posts), ([], ["2", "3"], [N + "new"]))

    def test_plan_reposts_when_the_guide_changes_length(self):
        mine = [("1", "g1"), ("2", N + "a"), ("3", N + "b")]
        self.assertEqual(dcctl.guide_plan(mine, ["g1", "g2"], N + "c"),
                         ([], ["1", "2", "3"], ["g1", "g2", N + "a", N + "b", N + "c"]))
        out_of_order = [("1", N + "a"), ("2", "g1")]
        self.assertEqual(dcctl.guide_plan(out_of_order, ["g1"]), ([], ["1", "2"], ["g1", N + "a"]))



class Languages(unittest.TestCase):
    """C-227: #guide in the installation's language. GUIDE.<lang>.md and guide/channels.<lang>.md say what GUIDE.md
    (zh-TW, the source) says: the same sections, the same {{…}} names and the same commands, so a command added to one
    and not the others fails here (release A15 reads only GUIDE.md)."""
    LANGS = ("en", "ja")

    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
            return f.read()

    @staticmethod
    def names(text):
        return sorted(set(re.findall(r"\{\{[#^/>]? *([\w.]+) *\}\}", text)))

    @staticmethod
    def commands(text):
        return sorted(set(re.findall(r"(?<![\w!/`-])[!/][a-z][a-z-]*", text)))

    def test_each_language_says_the_same_as_the_source(self):
        zh = self.read("GUIDE.md")
        for lang in self.LANGS:
            text = self.read("GUIDE.%s.md" % lang)
            chunks = dcctl.guide_chunks(text)
            heads = lambda t: len(re.findall(r"(?m)^## ", t))  # noqa: E731  (a longer language may need more messages)
            self.assertEqual(heads(text), heads(zh), lang)
            # (the commands are longer than one message in en and ja: cut between lines, the rest goes on in the next)
            self.assertTrue(all(0 < len(c) <= 2000 and not c.startswith(N) for c in chunks), lang)
            self.assertEqual(self.names(text), self.names(zh), lang)
            self.assertEqual(self.commands(text), self.commands(zh), lang)
            self.assertEqual(self.names(self.read("guide", "channels.%s.md" % lang)), self.names(self.read("guide", "channels.md")), lang)

    def test_the_guide_in_the_installations_language(self):
        values = dict(dcctl.GUIDE_DEFAULTS, skill_examples="", bot_machine="lap", attach_machines="", machines="lap",
                      default_cwd="~", engine="~/e", chat_channel="#chat", audit_channel="#audit", guide_channel="#guide",
                      example_machine="")
        includes = {"channels": "- c"}
        for lang, head in (("zh-TW", "# 機器人使用說明"), ("en", "# How to use the bot"), ("ja", "# ボットの使い方"),
                           ("xx", "# 機器人使用說明")):  # a language it is not in: the source
            with mock.patch.object(dcctl.alt_text, "lang", return_value=lang), \
                    mock.patch.object(dcctl, "guide_values", return_value=(values, includes)):
                self.assertTrue(dcctl.guide_text().startswith(head + "\n"), lang)
        with tempfile.TemporaryDirectory() as d:
            for name in ("x.md", "x.en.md"):
                with open(os.path.join(d, name), "w") as f:
                    f.write(name)
            with mock.patch.object(dcctl.alt_text, "lang", return_value="en"):
                self.assertEqual(dcctl.in_language(os.path.join(d, "x.md")), os.path.join(d, "x.en.md"))
            with mock.patch.object(dcctl.alt_text, "lang", return_value="ja"):
                self.assertEqual(dcctl.in_language(os.path.join(d, "x.md")), os.path.join(d, "x.md"))


if __name__ == "__main__":
    unittest.main()
