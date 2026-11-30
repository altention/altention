"""The plugin.json files of what exists today: they parse, name what is really there, and the core's hooks
are exactly the ones dchook installs."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import json
import os
import re
import sys
import unittest


def engine():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def files():
    return {"core": "altention/core.plugin.json", "chatlog": "chatlog/plugin.json", "progress": "progress/plugin.json",
            "usage": "usage/plugin.json", "planner": "planner/plugin.json", "council": "skills/council/plugin.json",
            "status": "status/plugin.json"}


def load(name):
    with open(os.path.join(engine(), files()[name]), encoding="utf-8") as f:
        return json.load(f)


def folder(name):
    return os.path.dirname(os.path.join(engine(), files()[name]))


class PluginJson(unittest.TestCase):
    def test_each_parses_and_names_itself(self):
        for name in files():
            d = load(name)
            self.assertEqual(d["name"], name)
            self.assertEqual(d["format"], 1)
            self.assertIn(d["machines"], ("all", "one"), name)
            for key in ("title", "description"):
                self.assertTrue(d.get(key), "%s: %s" % (name, key))

    def test_core_hooks_are_the_ones_dchook_installs(self):
        from altention.connectors.claude_code import hooks as hookspec
        command = "'{engine}/dcbot/tools/dchook' --global"
        want = sorted((ev, g.get("matcher") or "", h["command"], h.get("timeout"))
                      for ev, groups in hookspec.hooks(command, 20).items() for g in groups for h in g["hooks"])
        have = sorted((h["event"], h.get("matcher") or "", h["command"], h.get("timeout")) for h in load("core")["hooks"])
        self.assertEqual(have, want)
        self.assertEqual(len(have), 13)  # (12, and the secrets guard of K-03)

    def test_commands_point_at_files_that_exist(self):
        for name in files():
            d = load(name)
            lines = [h["command"] for h in d.get("hooks", [])]
            lines += [s["do"]["run"] for s in d.get("schedules", []) if s["do"].get("run")]
            lines += [s["run"] for s in d.get("setup", []) if s.get("run")] + [c["run"] for c in d.get("cron", [])]
            for line in lines:
                for where, rel in re.findall(r"\{(plugin|engine)\}/([\w./-]+)", line):
                    base = folder(name) if where == "plugin" else engine()
                    self.assertTrue(os.path.exists(os.path.join(base, rel)), "%s: %s" % (name, line))
            for s in d.get("skills", []):
                self.assertTrue(os.path.isfile(os.path.join(folder(name), s["path"], "SKILL.md")), "%s: %s" % (name, s))

    def test_schedules_have_one_time_and_one_action(self):
        for name in files():
            for s in load(name).get("schedules", []):
                self.assertEqual(len(set(s["when"]) & {"at", "every", "once"}), 1, "%s: %s" % (name, s["name"]))
                self.assertEqual(len(set(s["do"]) & {"message", "run"}), 1, "%s: %s" % (name, s["name"]))

    def test_data_says_how_it_is_synced(self):
        for name in files():
            for item in load(name).get("data", []):
                self.assertIn(item["sync"], ("timer", "on-request", "none"), "%s: %s" % (name, item["name"]))

    def test_nothing_of_one_installation(self):
        for name in files():
            with open(os.path.join(engine(), files()[name]), encoding="utf-8") as f:
                text = f.read()
            self.assertIsNone(re.search(r"\d{17,20}|git@|https?://|/mnt/|/Users/", text), name)


class PluginTables(unittest.TestCase):
    """A plugin's own tables of words (<plugin>/locale/<language>.json, C-117 1c): every language the engine
    speaks has one, with the same keys and the same fields to fill, so no installation's language falls back."""
    PREFIXES = {"usage": ("usage.", "spend.")}  # usage/spend.py keeps its own spend.* keys

    def fields(self, words):
        import string
        return {f for _, f, _, _ in string.Formatter().parse(words) if f}

    def test_same_keys_and_fields_in_every_language(self):
        from altention import text
        seen = 0
        for name in sorted(files()):
            loc = os.path.join(folder(name), "locale")
            if name == "core" or not os.path.isdir(loc):  # core: altention/locale
                continue
            tables = {}
            for lang in text.LANGUAGES:
                with open(os.path.join(loc, lang + ".json"), encoding="utf-8") as f:
                    tables[lang] = json.load(f)
            base = tables[text.DEFAULT]
            self.assertTrue(base, name)
            for lang, table in tables.items():
                self.assertEqual(set(table), set(base), (name, lang))
                for key, words in table.items():
                    self.assertTrue(isinstance(words, str) and words, (name, lang, key))
                    self.assertEqual(self.fields(words), self.fields(base[key]), (name, lang, key))
                    self.assertTrue(key.startswith(self.PREFIXES.get(name, (name + ".",))), (name, key))
            seen += 1
        self.assertGreaterEqual(seen, 5, "chatlog, progress, planner, status and usage have their tables")


if __name__ == "__main__":
    unittest.main()
