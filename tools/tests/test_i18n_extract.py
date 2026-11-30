"""tools/i18n extract (v0.8.0 C-117 stage 3): a plan of a file's words, then the words moved into the table with the
code saying, in zh-TW, byte for byte what it said before."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import contextlib  # noqa: E402
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402

from altention import text as alt_text  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("i18n_tool_x", os.path.join(os.path.dirname(HERE), "i18n"))
spec = importlib.util.spec_from_loader("i18n_tool_x", loader)
i18n = importlib.util.module_from_spec(spec)
loader.exec_module(i18n)
_sys.path.insert(0, os.path.dirname(HERE))
import i18n_extract as ix  # noqa: E402

TOOL = types.SimpleNamespace(CJK=i18n.CJK, KEEP=i18n.KEEP, matched=i18n.matched, docstrings=i18n.docstrings)

SAMPLE = '''"""A module (its docstring has 中文 and is not moved)."""
import os

from altention import text as words_

TITLE = "標題"  # at import: left


def plain():
    return "沒有欄位的字 {不是欄位}"


def percent(name, n, ratio):
    return "%s 有 %d 個，%.1f%%，%r" % (name, n, ratio, name)


def single(path):
    return "讀不到 %s" % path


def formatted(who, n):
    return "{} 說了 {n} 次 {{原樣}}".format(who, n=n)


def fstring(st, width):
    return f"頻道 {st['name']!r} 寬 {width:>4} {{大括號}}"


def multi(a, b):
    return ("第一行 %s"
            "第二行 %s" % (a,
                           b))


def braces(path):
    return "讀 %s {原樣}" % path


def auto(x, y):
    return "{} 和 {}".format(x, y)


def inner(a):
    return "%s：%s" % (a, "（沒有）")


def matched(text):
    return text.startswith("比對")


def kept():
    return "舊的字"  # i18n: keep (old words)


def default(x="預設"):
    return x


def picked(flag):
    return "是" if flag else "否"


def nested(path):
    return os.path.join(path, "子資料夾") + " / " + str(len("長度"))
'''

KEYS = {
    "plain": ("sample.plain", "Words without fields {not a field}", "フィールドのない文 {not a field}"),
    "percent": ("sample.count", "{name} has {n:d}, {ratio:.1f}%, {name!r}", "{name} は {n:d} 個、{ratio:.1f}%、{name!r}"),
    "single": ("sample.unreadable", "Cannot read {path}", "{path} を読めません"),
    "formatted": ("sample.said", "{who} said it {n} times {{as is}}", "{who} が {n} 回 {{そのまま}}"),
    "fstring": ("sample.channel", "Channel {name!r} width {width:>4} {{braces}}", "チャンネル {name!r} 幅 {width:>4} {{括弧}}"),
    "multi": ("sample.two_lines", "line one {a}line two {b}", "一行目 {a}二行目 {b}"),
    "braces": ("sample.braces", "Read {path} {{as is}}", "{path} を読む {{そのまま}}"),
    "auto": ("sample.and", "{x} and {y}", "{x} と {y}"),
}


class Extract(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        os.makedirs(os.path.join(self.root, "altention"))
        self.path = os.path.join(self.root, "altention", "sample.py")
        self.write(SAMPLE)

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def plan(self):
        with open(self.path, encoding="utf-8") as f:
            return ix.plan(f.read(), "altention/sample.py", "sample", TOOL)

    def filled(self, p, which=KEYS):
        """Keys and words given to the entries of the functions in `which` (by the entry's own source)."""
        for e in p["entries"]:
            for fn, (key, en, ja) in which.items():
                if e.get("skip") or not self.in_function(e, fn):
                    continue
                e.update({"key": key, "en": en, "ja": ja})
        return p

    def in_function(self, e, fn):
        lines = SAMPLE.splitlines()
        start = next(i for i, line in enumerate(lines, 1) if line.startswith("def %s(" % fn))
        end = next((i for i, line in enumerate(lines, 1) if i > start and line.startswith("def ")), len(lines) + 1)
        return start < e["line"] < end

    def table(self, lang):
        path = os.path.join(self.root, "altention", "locale", lang, "sample.json")
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def module(self, source, table=None):
        """The module run, its altention.text the table written (as text.t() says a key: fill())."""
        fake = types.SimpleNamespace(t=lambda key, **fields: alt_text.fill(table[key], fields))
        m = types.ModuleType("sample_run")
        real = _sys.modules.get("altention.text")
        pkg = _sys.modules["altention"]
        old = getattr(pkg, "text", None)
        try:
            _sys.modules["altention.text"] = fake
            pkg.text = fake
            exec(compile(source, "sample", "exec"), m.__dict__)
        finally:
            _sys.modules["altention.text"] = real
            pkg.text = old
        return m

    def test_the_plan_holds_what_the_check_counts(self):
        p = self.plan()
        by = dict((e["was"].split("(")[0][:12], e) for e in p["entries"])
        counted = i18n.scan_py(SAMPLE)
        self.assertEqual(len(p["entries"]), len(counted), "one entry per string the check counts")
        skipped = [e for e in p["entries"] if e.get("skip")]
        self.assertEqual(sorted(e["was"] for e in skipped), sorted(['"標題"', '"比對"', '"預設"', '"（沒有）"']),
                         "at import (a constant, a default), a match and words inside another entry are left")
        self.assertIn("plan again", next(e for e in skipped if e["was"] == '"（沒有）"')["skip"])
        self.assertEqual(next(e for e in p["entries"] if e["kind"] == "format" and "和" in e["was"])["zh-TW"], "{x} 和 {y}")
        self.assertEqual(next(e for e in p["entries"] if "原樣}" in e["was"] and e["kind"] == "percent")["zh-TW"],
                         "讀 {path} {{原樣}}")
        self.assertTrue(all(e["key"] == "" and e["en"] == "" and e["ja"] == "" for e in p["entries"]))
        pct = next(e for e in p["entries"] if e["kind"] == "percent" and "有" in e["was"])
        self.assertEqual(pct["zh-TW"], "{name} 有 {n:d} 個，{ratio:.1f}%，{name!r}", "the same value twice: one field")
        self.assertEqual(pct["fields"], [["name", "name"], ["n", "n"], ["ratio", "ratio"]])
        self.assertIn("note", pct, "a %d is pointed out")
        fs = next(e for e in p["entries"] if e["kind"] == "fstring")
        self.assertEqual(fs["zh-TW"], "頻道 {name!r} 寬 {width:>4} {{大括號}}")
        fm = next(e for e in p["entries"] if e["kind"] == "format")
        self.assertEqual(fm["zh-TW"], "{who} 說了 {n} 次 {{原樣}}")
        pl = next(e for e in p["entries"] if "沒有欄位" in e["was"])
        self.assertEqual(pl["zh-TW"], "沒有欄位的字 {不是欄位}", "no fields: the words as they are (fill() does not format)")
        self.assertNotIn("中文", json.dumps(by, ensure_ascii=False), "a docstring is not in it")
        self.assertFalse(any("舊的字" in e["was"] for e in p["entries"]), "a kept line is not in it")

    def test_applied_the_code_says_the_same_in_zh_tw(self):
        before = self.module(SAMPLE)
        p = self.plan()
        self.filled(p)
        for e in p["entries"]:  # the rest: keys of their own
            if not e.get("skip") and not e["key"]:
                e.update({"key": "sample.k%d_%d" % (e["line"], e["col"]), "en": "x", "ja": "y"})
                if e["fields"]:
                    e["en"] = e["ja"] = " ".join("{%s}" % f[0] for f in e["fields"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            shown = ix.apply(self.root, p)
        self.assertTrue(shown)
        with open(self.path, encoding="utf-8") as f:
            after_src = f.read()
        self.assertIn("words_.t(\"sample.count\", name=name, n=n, ratio=ratio)", after_src,
                      "the module's own alias of altention.text")
        zh = self.table("zh-TW")
        after = self.module(after_src, zh)
        calls = [("plain", ()), ("percent", ("lab", 3, 12.345)), ("single", ("/x",)), ("formatted", ("a", 2)),
                 ("fstring", ({"name": "c"}, 7)), ("multi", ("1", "2")), ("picked", (True,)), ("picked", (False,)),
                 ("nested", ("/p",)), ("braces", ("/b",)), ("auto", ("1", "2"))]
        for fn, args in calls:
            self.assertEqual(getattr(after, fn)(*args), getattr(before, fn)(*args), fn)
        self.assertEqual(after.TITLE, "標題")
        self.assertEqual(after.kept(), "舊的字")
        self.assertEqual(self.table("en")["sample.count"], KEYS["percent"][1])
        self.assertEqual(self.table("ja")["sample.said"], KEYS["formatted"][2])
        en = self.module(after_src, self.table("en"))
        self.assertEqual(en.percent("lab", 3, 12.345), "lab has 3, 12.3%, 'lab'")
        self.assertEqual(after.inner("a"), "a：（沒有）")
        self.assertEqual([r[1:] for r in i18n.scan_py(after_src)],
                         [(False, "標題"), (False, "（沒有）"), (True, "比對"), (False, "預設")],
                         "only what was left is still counted (a string over three lines is on one now)")

    def test_only_entries_with_a_key_move(self):
        p = self.filled(self.plan(), {"single": KEYS["single"]})
        ix.apply(self.root, p)
        with open(self.path, encoding="utf-8") as f:
            src = f.read()
        self.assertIn('words_.t("sample.unreadable", path=path)', src)
        self.assertIn('"沒有欄位的字 {不是欄位}"', src)
        self.assertEqual(list(self.table("zh-TW")), ["sample.unreadable"])

    def test_nothing_is_written_when_something_is_wrong(self):
        def refused(p, why):
            with open(self.path, "rb") as f:
                src = f.read()
            with self.assertRaises(ix.Refused) as got:
                ix.apply(self.root, p)
            self.assertIn(why, str(got.exception))
            with open(self.path, "rb") as f:
                self.assertEqual(f.read(), src)
            self.assertFalse(os.path.exists(os.path.join(self.root, "altention", "locale", "zh-TW", "sample.json")) and
                             why != "other words")

        p = self.filled(self.plan())
        bad = json.loads(json.dumps(p))
        next(e for e in bad["entries"] if e["key"] == "sample.count")["en"] = "{name} has {count}"
        refused(bad, "fields")
        bad = json.loads(json.dumps(p))
        next(e for e in bad["entries"] if e["key"] == "sample.count")["key"] = "other.count"
        refused(bad, "lower_snake")
        bad = json.loads(json.dumps(p))
        next(e for e in bad["entries"] if e["key"] == "sample.count")["ja"] = ""
        refused(bad, "no ja words")
        bad = json.loads(json.dumps(p))
        next(e for e in bad["entries"] if e["key"] == "sample.plain")["key"] = "sample.count"
        refused(bad, "other words")
        bad = json.loads(json.dumps(p))
        twice = dict(next(e for e in bad["entries"] if e["key"] == "sample.unreadable"), key="sample.unreadable2")
        bad["entries"].append(twice)
        refused(bad, "overlap")
        self.write(SAMPLE.replace("讀不到 %s", "讀不到了 %s"))
        refused(p, "make the plan again")
        self.write(SAMPLE)
        os.makedirs(os.path.join(self.root, "altention", "locale", "en"))
        with open(os.path.join(self.root, "altention", "locale", "en", "sample.json"), "w") as f:
            json.dump({"sample.plain": "something else"}, f)
        with self.assertRaises(ix.Refused) as got:
            ix.apply(self.root, p)
        self.assertIn("already in en", str(got.exception))

    def test_the_same_words_twice_share_a_key(self):
        self.write(SAMPLE + '\n\ndef again():\n    return "讀不到 %s" % path\n')
        p = self.plan()
        for e in p["entries"]:
            if e.get("zh-TW") == "讀不到 {path}":
                e.update({"key": "sample.unreadable", "en": "Cannot read {path}", "ja": "{path} を読めません"})
        self.assertEqual(sum(1 for e in p["entries"] if e["key"]), 2)
        ix.apply(self.root, p)
        self.assertEqual(self.table("zh-TW"), {"sample.unreadable": "讀不到 {path}"})

    def test_a_module_without_the_import_gets_it(self):
        self.write('"""Doc."""\nimport os\nimport sys\n\n\ndef f(x):\n    return "看 %s" % x\n')
        p = self.plan()
        p["entries"][0].update({"key": "sample.look", "en": "See {x}", "ja": "{x} を見る"})
        ix.apply(self.root, p)
        with open(self.path, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src, '"""Doc."""\nimport os\nimport sys\nfrom altention import text as alt_text\n\n\n'
                              'def f(x):\n    return alt_text.t("sample.look", x=x)\n')
        self.write('import os\nsys.path.insert(0, "x")\nimport json\n\n\ndef f(x):\n    return "看 %s" % x\n')
        p = self.plan()
        p["entries"][0].update({"key": "sample.look", "en": "See {x}", "ja": "{x} を見る"})
        ix.apply(self.root, p)
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("import json\nfrom altention import text as alt_text  # noqa: E402\n", f.read(),
                          "after code that sets the path up: marked as the other imports there are")

    def test_the_import_goes_after_the_last_one_when_lines_above_it_shrink(self):
        """#code-review on 25992c86: the import's place was counted on the file after a multi-line entry above it
        became one line: off by those lines, or past the end (IndexError)."""
        self.write('import os\n\n\ndef f(x):\n    return ("看 %s，"\n            "再看"\n            "一下" % x)\n\n\n'
                   'import json\n')
        p = self.plan()
        self.assertEqual(len(p["entries"]), 1)
        p["entries"][0].update({"key": "sample.look", "en": "See {x}, again", "ja": "{x} をもう一度"})
        ix.apply(self.root, p)
        with open(self.path, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src, 'import os\n\n\ndef f(x):\n    return (alt_text.t("sample.look", x=x))\n\n\nimport json\n'
                              'from altention import text as alt_text  # noqa: E402\n')
        self.write('import os\n\n\ndef f(x):\n    return ("看 %s，"\n            "再看" % x)\n\n\nimport json\n\n\ndef g():\n    pass\n')
        p = self.plan()
        p["entries"][0].update({"key": "sample.look2", "en": "See {x}, again", "ja": "{x} をもう一度"})
        ix.apply(self.root, p)
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("\nimport json\nfrom altention import text as alt_text  # noqa: E402\n\n\ndef g():", f.read())

    def test_a_format_field_called_key_is_renamed(self):
        """#code-review on 25992c86: t(key, **fields) takes key itself; a .format(key=…) field kept as it was
        failed at the first call (TypeError)."""
        self.write('import os\n\n\ndef f(k, key_):\n    return "鍵 {key}，另一個 {key_}".format(key=k, key_=key_)\n')
        p = self.plan()
        e = p["entries"][0]
        self.assertEqual(e["zh-TW"], "鍵 {key__}，另一個 {key_}")
        self.assertEqual(sorted(n for n, _ in e["fields"]), ["key_", "key__"])
        e.update({"key": "sample.keyed", "en": "Key {key__}, other {key_}", "ja": "キー {key__}、別 {key_}"})
        ix.apply(self.root, p)
        with open(self.path, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(self.module(src, self.table("zh-TW")).f("a", "b"), "鍵 a，另一個 b")

    def test_formats_it_cannot_say_the_same_are_skipped(self):
        for code, why in (('"%5s 寬" % x', "does not turn"), ('"%(a)s 名" % d', "does not turn"),
                          ('"%s 和 %s" % (a,)', "fewer values"), ('"%s 一個" % (a, b)', "more values"),
                          ('"{} 和 {}".format(*xs)', "*args"), ('"%-3d 左" % n', "does not turn")):
            self.write("import os\n\n\ndef f(x, d, a, b, xs, n):\n    return %s\n" % code)
            e = self.plan()["entries"][0]
            self.assertIn(why, e.get("skip", ""), code)

    def test_through_the_tool(self):
        out_path = os.path.join(self.root, "plan.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = i18n.main(["extract", "plan", "altention/sample.py", "--area", "sample", "--out", out_path,
                              "--root", self.root])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("skipped (by hand)", buf.getvalue())
        with open(out_path, encoding="utf-8") as f:
            p = json.load(f)
        self.filled(p, {"single": KEYS["single"]})
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = i18n.main(["extract", "apply", out_path, "--root", self.root])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn('+ words_.t("sample.unreadable", path=path)', buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = i18n.main(["extract", "plan", "altention/sample.py", "--area", "Bad-Area", "--root", self.root])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
