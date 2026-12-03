"""skills/update is what #setup's Claude uses when an update needs the person. Every sentence an update notice or
card tells them to say there (「到 #setup 跟 Claude 說「…」」 in altention/update.py and altention/update_go.py, or their
zh-TW words in altention/locale/zh-TW/) is in
the skill's description, so saying it brings the skill up (manager 2026-10-20: three notices named a sentence the
description did not have). A new or reworded sentence in those files fails here until the skill has it.

The description is read as Claude Code reads it, as YAML: unquoted, " #" starts a comment and the rest is dropped
(#code-review-2 of 6b503b3: the update and setup skills reached the model cut at "handed to" and "in Discord's"),
so every SKILL.md in the engine is checked to read whole."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)

import glob
import json
import os
import re
import unittest

try:
    import yaml
except ImportError:  # a machine without PyYAML: the line itself is checked (quoted, or nothing YAML reads apart)
    yaml = None

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAY = re.compile(r"到 #setup 跟 Claude 說「([^」]+)」")
SAY_EN = re.compile(r'Claude(?: in #setup)?,? "([^"]+)"')  # the same sentence in the en and ja tables (i18n 3d)
SAY_JA = re.compile(r"Claudeに「([^」]+)」")
CHAT = re.compile(r"到 #chat 跟 Claude 說「([^」]+)」")
CHAT_EN = re.compile(r'Claude in #chat "([^"]+)"')
KANA = re.compile(r"[\u3040-\u30ff]")
HAN = re.compile(r"[\u4e00-\u9fff]")


def read(*path):
    with open(os.path.join(ENGINE, *path), encoding="utf-8") as f:
        return f.read()


def skills():
    return sorted(glob.glob(os.path.join(ENGINE, "skills", "*", "SKILL.md"))
                  + glob.glob(os.path.join(ENGINE, ".claude", "skills", "*", "SKILL.md"))
                  + glob.glob(os.path.join(ENGINE, "*", "skills", "*", "SKILL.md")))


def description(path):
    """(the description as YAML gives it, the one the line means: unquoted, or its JSON-style quotes taken off)."""
    with open(path, encoding="utf-8") as f:
        head = f.read().split("---", 2)[1]
    line = next(l for l in head.splitlines() if l.startswith("description:"))[len("description:"):].strip()
    meant = json.loads(line) if line.startswith('"') else line
    if yaml is not None:
        return yaml.safe_load(head)["description"], meant
    return (meant if line.startswith('"') or not re.search(r" #|: ", line) else None), meant


class Triggers(unittest.TestCase):
    def test_every_description_reads_whole(self):
        found = skills()
        self.assertIn(os.path.join(ENGINE, "skills", "update", "SKILL.md"), found)
        for path in found:
            got, meant = description(path)
            self.assertEqual(got, meant, os.path.relpath(path, ENGINE))

    def test_every_sentence_sent_to_setup_is_in_the_description(self):
        said = set()
        for name in ("update", "update_go"):  # the words, in the code or (i18n stage 3) in the zh-TW table
            said |= set(SAY.findall(read("altention", name + ".py")))
            if os.path.exists(os.path.join(ENGINE, "altention", "locale", "zh-TW", name + ".json")):
                said |= set(SAY.findall(" ".join(json.loads(read("altention", "locale", "zh-TW", name + ".json")).values())))
        self.assertIn("引擎更新卡住了，幫我處理", said, "the pattern still finds the notices' sentences")
        got, _ = description(os.path.join(ENGINE, "skills", "update", "SKILL.md"))
        for sentence in sorted(said):
            self.assertIn("「%s」" % sentence, got or "", sentence)


    def test_the_sentences_in_every_language(self):
        """i18n 3d: a notice in English or Japanese names its sentence in that language; the skill's description has
        each, and the body lists them side by side (#release: when locale words change, SKILL.md changes too)."""
        tables = {lang: {} for lang in ("zh-TW", "en", "ja")}
        for lang in tables:
            for name in ("update", "update_go"):
                tables[lang].update(json.loads(read("altention", "locale", lang, name + ".json")))
        got, _ = description(os.path.join(ENGINE, "skills", "update", "SKILL.md"))
        body = read("skills", "update", "SKILL.md")
        seen = 0
        for key, words in tables["zh-TW"].items():
            for zh in SAY.findall(words):
                en, ja = SAY_EN.findall(tables["en"][key]), SAY_JA.findall(tables["ja"][key])
                self.assertEqual((len(en), len(ja)), (1, 1), key)
                self.assertIn('"%s"' % en[0], got, key)
                self.assertIn("「%s」" % ja[0], got, key)
                self.assertIn("「%s」 = \"%s\" = 「%s」" % (zh, en[0], ja[0]), body, key)
                seen += 1
        self.assertGreater(seen, 5)

    def test_every_skill_is_brought_up_in_each_language_c228(self):
        """C-228: one description per skill, in English, with what the person says to bring it up in each language
        the engine speaks: a "…" in English, a 「…」 in Chinese (no kana) and a 「…」 in Japanese (kana)."""
        for path in skills():
            meant = description(path)[1]
            said = re.findall(r"「([^」]+)」", meant)
            name = os.path.relpath(path, ENGINE)
            self.assertTrue(re.search(r'"[A-Za-z/][^"]*"', meant), (name, "en"))
            self.assertTrue([w for w in said if KANA.search(w)], (name, "ja"))
            self.assertTrue([w for w in said if HAN.search(w) and not KANA.search(w)], (name, "zh-TW"))

    def test_the_pinned_sentence_in_the_global_notes(self):
        """The detached notice sends the person to #chat, where the global notes (CLAUDE.global.md) carry the item."""
        zh = CHAT.findall(json.loads(read("altention", "locale", "zh-TW", "update.json"))["update.detached_alert"])
        en = CHAT_EN.findall(json.loads(read("altention", "locale", "en", "update.json"))["update.detached_alert"])
        ja = SAY_JA.findall(json.loads(read("altention", "locale", "ja", "update.json"))["update.detached_alert"])
        self.assertEqual((len(zh), len(en), len(ja)), (1, 1, 1))
        notes = read("CLAUDE.global.md")
        for said in ("「%s」" % zh[0], '"%s"' % en[0], "「%s」" % ja[0]):
            self.assertIn(said, notes)
            self.assertIn(said, read("skills", "update", "SKILL.md"))


if __name__ == "__main__":
    unittest.main()
