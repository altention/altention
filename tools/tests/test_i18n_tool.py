"""tools/i18n (v0.8.0 C-117 stage 1a): what is counted, the check, shrink only lowering, moved, init only once."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("i18n_tool", os.path.join(os.path.dirname(HERE), "i18n"))
spec = importlib.util.spec_from_loader("i18n_tool", loader)
i18n = importlib.util.module_from_spec(spec)
loader.exec_module(i18n)


class Tool(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def run_(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = i18n.main(list(args) + ["--root", self.root])
        return code, out.getvalue()

    def counts(self):
        with open(os.path.join(self.root, i18n.COUNTS)) as f:
            return json.load(f)["files"]

    def test_what_is_counted(self):
        self.write("a/m.py", '"""文件字串不算。"""\n'
                             'def f(x):\n'
                             '    """這個也不算。"""\n'
                             '    # 註解不算\n'
                             '    say("給人看的")\n'
                             '    name = "x"\n'
                             '    if x == "比對":\n'
                             '        pass\n'
                             '    if x.startswith("開頭"):\n'
                             '        pass\n'
                             '    s = f"一個 {name} f 字串，算一次"\n'
                             '    old = "舊樣式"  # i18n: keep\n'
                             '    return "English is not counted"\n')
        self.write("a/run.sh", '#!/bin/bash\n# 註解\necho "裝好了"\necho done\n')
        self.write("a/tool", "#!/usr/bin/env python3\nprint('沒有副檔名的 Python')\n")
        self.write("a/tests/test_x.py", 'X = "測試不算"\n')
        self.write("tools/dev.py", 'X = "開發工具不算"\n')
        self.write("altention/locale/gen.py", 'X = "字表的資料夾不算"\n')
        self.write("docs/x.py", 'X = "文件資料夾不算"\n')
        found = i18n.scan(self.root)
        self.assertEqual(sorted(found), ["a/m.py", "a/run.sh", "a/tool"])
        self.assertEqual([(line, m) for line, m, _ in found["a/m.py"]], [(5, False), (7, True), (9, True), (11, False)])
        self.assertEqual([line for line, _, _ in found["a/run.sh"]], [3])
        self.assertEqual(i18n.tally(found)["a/m.py"], {"text": 4, "match": 2})

    def test_check_fails_on_a_copy_of_the_language_lookup_not_listed(self):
        """C-245: a file that finds the installation's language or reads the tables itself is listed in tools/i18n
        (altention/tests/test_language_copies.py tests each listed one), else check fails and names it."""
        self.write("a/m.py", 'say("一")\n')
        self.assertEqual(self.run_("init")[0], 0)
        self.assertEqual(self.run_("check")[0], 0)
        for body in ('    return json.load(f).get("core", {}).get("language")\n',
                     '    return json.load(f)["core"]["language"]\n',
                     '    return config.setting("core.language")\n',
                     '# --- words reader v1: the same in every copy\n'):
            self.write("a/own.py", "import json\n\n\ndef lang(f):\n" + body)
            code, out = self.run_("check")
            self.assertEqual(code, 1, body)
            self.assertIn("a/own.py", out)
            self.assertIn("LANGUAGE_COPIES or WORDS_COPIES", out)
        for body in ('    return d.get("language")\n',  # (a plugin.json's own language, not the installation's)
                     '    return {"key": "core.language"}\n',  # (the setting's name)
                     '    # core["language"] in a comment\n    return None\n'):
            self.write("a/own.py", "def lang(d):\n" + body)
            self.assertEqual(self.run_("check")[0], 0, body)
        self.write("a/own.py", 'def lang(d):\n    return d["core"]["language"]\n')
        with mock.patch.object(i18n, "NOT_COPIES", {"a/own.py": "says what is set"}):
            self.assertEqual(self.run_("check")[0], 0, "listed as no copy")
        with mock.patch.object(i18n, "LANGUAGE_COPIES", (("a/own.py", "lang", "zh-TW"),)):
            self.assertEqual(self.run_("check")[0], 0, "listed as a copy")

    def test_check_fails_on_more_and_says_how(self):
        self.write("a/m.py", 'say("一")\n')
        self.assertEqual(self.run_("init")[0], 0)
        self.assertEqual(self.run_("init")[0], 1, "only once")
        self.assertEqual(self.run_("check")[0], 0)
        self.write("a/m.py", 'say("一")\nsay("二")\n')
        code, out = self.run_("check")
        self.assertEqual(code, 1)
        self.assertIn("a/m.py: 2 strings with Chinese/Japanese words, 1 allowed", out)
        self.assertIn("a/m.py:2  二", out)
        self.assertIn("altention/locale/zh-TW/<area>.json", out, "where the words go")
        self.assertIn('t("<key>"', out, "which function says them")
        self.write("b/new.py", 'if x == "新":\n    pass\n')
        code, out = self.run_("check")
        self.assertIn("b/new.py: 1 strings with Chinese/Japanese words, 0 allowed", out)
        self.assertIn("b/new.py: 1 of them compared or matched, 0 allowed", out)

    def test_a_file_that_does_not_parse_fails(self):
        """#code-review of 89937227: not counted as 0 and let through."""
        self.write("a/m.py", 'say("一")\n')
        self.run_("init")
        self.write("a/m.py", 'say("一"\nsay("二")\n')
        code, out = self.run_("check")
        self.assertEqual(code, 1, out)
        self.assertIn("a/m.py: does not parse as Python", out)

    def test_fewer_needs_no_change_and_shrink_only_lowers(self):
        self.write("a/m.py", 'say("一")\nsay("二")\n')
        self.write("a/n.py", 'say("三")\n')
        self.run_("init")
        self.write("a/m.py", 'say("一")\n')
        os.remove(os.path.join(self.root, "a/n.py"))
        self.assertEqual(self.run_("check")[0], 0, "fewer: fine without touching the counts")
        self.write("a/m.py", 'say("一")\nsay("二")\n')
        self.assertEqual(self.run_("check")[0], 0, "back to what is held")
        self.write("a/m.py", 'say("一")\n')
        self.assertEqual(self.run_("shrink")[0], 0)
        self.assertEqual(self.counts(), {"a/m.py": {"text": 1, "match": 0}}, "lowered; a file at 0 dropped")
        self.write("a/m.py", 'say("一")\nsay("二")\n')
        self.run_("shrink")
        self.assertEqual(self.counts()["a/m.py"]["text"], 1, "never raised")

    def test_moved(self):
        self.write("a/m.py", 'say("一")\nsay("二")\n')
        self.run_("init")
        self.write("a/m.py", 'say("一")\n')
        self.write("a/n.py", 'say("二")\nsay("三")\n')
        self.assertEqual(self.run_("moved", "a/m.py", "a/n.py")[0], 0)
        self.assertEqual(self.counts(), {"a/m.py": {"text": 1, "match": 0}, "a/n.py": {"text": 1, "match": 0}})
        code, out = self.run_("check")
        self.assertEqual(code, 1, "only what left a/m.py moves: the new one still fails")
        self.assertEqual(self.run_("moved", "a/m.py", "a/n.py")[0], 1, "nothing more to move")

    def test_missing_english_only_goes_down(self):
        """manager 11-20: the keys of zh-TW's table en has no words for; ja is listed, not held."""
        zh = {"a.one": "一", "a.two": "二", "a.three": "三"}
        self.write("altention/locale/zh-TW/a.json", json.dumps(zh, ensure_ascii=False))
        self.write("altention/locale/en/a.json", json.dumps({"a.one": "one", "a.two": ""}))
        self.write("a/m.py", 'say("x")\n')
        self.run_("init")
        with open(os.path.join(self.root, i18n.COUNTS)) as f:
            self.assertEqual(json.load(f)["missing"], {"en": 2}, "an empty string is missing too")
        self.assertEqual(self.run_("check")[0], 0)
        zh["a.four"] = "四"
        self.write("altention/locale/zh-TW/a.json", json.dumps(zh, ensure_ascii=False))
        code, out = self.run_("check")
        self.assertEqual(code, 1, out)
        self.assertIn("altention/locale/en: 3 keys of zh-TW's table have no words in en, 2 allowed", out)
        self.assertIn("(tools/i18n missing en lists them all)", out, "no git here to say which are new")
        self.assertIn("altention/locale/en/<area>.json", out)
        self.write("altention/locale/en/a.json", json.dumps({"a.one": "one", "a.two": "two", "a.four": "four"}))
        self.assertEqual(self.run_("check")[0], 0, "fewer: fine")
        self.run_("shrink")
        with open(os.path.join(self.root, i18n.COUNTS)) as f:
            self.assertEqual(json.load(f)["missing"], {"en": 1}, "shrink lowers it")
        code, out = self.run_("missing")
        self.assertEqual(code, 0)
        self.assertIn("en: 1 missing\n  a.three", out)
        self.assertIn("ja: 4 missing", out)
        self.run_("moved", "a/m.py", "a/m.py")
        with open(os.path.join(self.root, i18n.COUNTS)) as f:
            self.assertEqual(json.load(f)["missing"], {"en": 1}, "another subcommand keeps it")

    def test_missing_names_the_new_keys_not_the_last_ones(self):
        """#code-review of a81fde96: a new key in an earlier area file is the one named."""
        self.write("altention/locale/zh-TW/b.json", json.dumps({"b.old": "舊"}, ensure_ascii=False))
        self.write("altention/locale/zh-TW/c.json", json.dumps({"c.old": "舊"}, ensure_ascii=False))
        self.write("a/m.py", 'say("x")\n')
        git = lambda *a: subprocess.run(["git", "-C", self.root] + list(a), stdout=subprocess.DEVNULL,  # noqa: E731
                                        stderr=subprocess.DEVNULL, check=True, timeout=60)
        self.run_("init")
        git("init", "-q")
        git("add", "-A")
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "one")
        self.write("altention/locale/zh-TW/a.json", json.dumps({"a.new": "新"}, ensure_ascii=False))
        code, out = self.run_("check")
        self.assertEqual(code, 1, out)
        self.assertIn("new since upstream: a.new", out)
        self.assertNotIn("c.old", out)

    def plugin(self, rel, **fields):
        d = {"format": 1, "name": "demo", "language": "zh-TW", "title": "示範", "description": "一個示範插件",
             "secrets": [{"name": "tok", "label": "權杖"}], "guide": [{"id": "g1", "title": "第一步", "do": ["做這個"]}]}
        d.update(fields)
        self.write(rel, json.dumps(d, ensure_ascii=False))

    def test_every_plugin_json_has_its_other_languages(self):
        """manager 12-01: an English installation's plugin list came out in Chinese (no plugin.json had "i18n")."""
        self.write("a/m.py", 'say("x")\n')
        self.plugin("demo/plugin.json")
        self.run_("init")
        code, out = self.run_("check")
        self.assertEqual(code, 1, out)
        for field in ("title", "description", "secrets.tok.label", "guide.g1.title", "guide.g1.do"):
            self.assertIn("demo/plugin.json  %s  (en)" % field, out)
            self.assertIn("demo/plugin.json  %s  (ja)" % field, out)
        self.assertIn('"i18n"', out)
        words = {"title": "Demo", "description": "A demo plugin", "secrets.tok.label": "Token",
                 "guide.g1.title": "First step", "guide.g1.do": ["Do this"]}
        ja = dict(words, title="デモ", description="デモのプラグイン")
        self.plugin("demo/plugin.json", i18n={"en": words, "ja": ja})
        self.assertEqual(self.run_("check"), (0, self.run_("check")[1]))
        self.plugin("demo/plugin.json", i18n={"en": dict(words, title="示範"), "ja": ja})
        code, out = self.run_("check")
        self.assertEqual(code, 1, "English words with Chinese in them are none")
        self.assertIn("demo/plugin.json  title  (en)", out)
        self.plugin("demo/plugin.json", i18n={"en": dict(words, **{"guide.g1.do": "Do this"}), "ja": ja})
        self.assertIn("guide.g1.do  (en)", self.run_("check")[1], "a list's words are a list")
        self.plugin("core/core.plugin.json", language="en", title="Demo", description="English", secrets=[], guide=[])
        self.plugin("demo/plugin.json", i18n={"en": words, "ja": ja})
        self.assertEqual(self.run_("check")[0], 0, "written in English: nothing to add")
        self.plugin("demo/tests/plugin.json")
        self.assertEqual(self.run_("check")[0], 0, "tests aside")
        self.write("demo/plugin.json", "{broken")
        code, out = self.run_("check")
        self.assertEqual(code, 1)
        self.assertIn("demo/plugin.json: ", out)

    def test_the_fields_are_plugin_py_s(self):
        sys_path = list(__import__("sys").path)
        from altention import plugin
        self.assertEqual(i18n.WORD_FIELDS, plugin.WORD_FIELDS)
        self.assertEqual(i18n.WORD_LISTS[:len(plugin.WORD_LISTS)], plugin.WORD_LISTS)
        self.assertEqual(i18n.WORD_LISTS[len(plugin.WORD_LISTS):], (("activity.pages", "id", ("title", "file_button")),),
                         "word_at()'s own one besides offer.cost")
        self.assertEqual(sys_path, __import__("sys").path)

    def test_skill_descriptions_in_english_only_go_down(self):
        self.write("a/m.py", 'say("x")\n')
        self.write("skills/a/SKILL.md", "---\nname: a\ndescription: 一個中文說明的 skill\n---\n內文不算\n")
        self.write("skills/b/SKILL.md", '---\nname: b\ndescription: "Says hello when asked (「打個招呼」, \\"say hi\\", 「挨拶して」)."\n---\n')
        self.write("skills/c/SKILL.md", '---\nname: c\ndescription: Installs it ("install it", "幫我安裝").\nwhen: 中文的別的欄位不算\n---\n')
        self.write("skills/d/SKILL.md", '---\nname: d\ndescription: >\n  English first,\n  然後一大段中文說明，不是引用的例子\n---\n')
        self.write("docs/x/SKILL.md", "---\ndescription: 文件裡的不算\n---\n")
        self.run_("init")
        with open(os.path.join(self.root, i18n.COUNTS)) as f:
            self.assertEqual(json.load(f)["skills"], 2, "a and d; b and c only quote what a person says")
        self.assertEqual(self.run_("check")[0], 0)
        self.write("skills/e/SKILL.md", "---\nname: e\ndescription: 「整句都包在引號裡」\n---\n")
        code, out = self.run_("check")
        self.assertEqual(code, 1, "nothing in English left")
        self.assertIn("SKILL.md: 3 skills", out)
        self.assertIn("  skills/e/SKILL.md", out)
        for name in ("a", "d", "e"):
            self.write("skills/%s/SKILL.md" % name, "---\nname: x\ndescription: In English now\n---\n")
        self.assertEqual(self.run_("check")[0], 0)
        self.run_("shrink")
        with open(os.path.join(self.root, i18n.COUNTS)) as f:
            self.assertNotIn("skills", json.load(f), "at 0 it is dropped")
        self.write("skills/a/SKILL.md", "---\nname: a\ndescription: 又是中文\n---\n")
        self.assertEqual(self.run_("check")[0], 1)

    def test_usage(self):
        self.assertEqual(self.run_()[0], 2)
        self.assertEqual(self.run_("check")[0], 2, "no counts yet")
        self.assertEqual(self.run_("bogus")[0], 2)


if __name__ == "__main__":
    unittest.main()
