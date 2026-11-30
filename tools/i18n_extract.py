"""tools/i18n extract (v0.8.0 C-117 stage 3): words written into a Python file moved into the table of words, the
same way for every batch, so that the diffs of stage 3 all look alike and a review reads the keys and the
translations, not the mechanics.

Two steps:
  i18n extract plan FILE --area AREA [--out PLAN]   every counted string of FILE as a plan (JSON): where it is, the
                                                    zh-TW words it becomes (fields named), an empty key, en and ja.
                                                    What cannot be moved mechanically is in the plan as "skip" with
                                                    why (compared or matched, run at import, a %-format it cannot
                                                    say the same way); the rest is for the person to give keys and
                                                    translations to.
  i18n extract apply PLAN                           every entry of the plan that has a key: its expression replaced
                                                    with <alias>.t("key", field=…) (the module's alias of
                                                    altention.text, imported when it has none), and its words added
                                                    to altention/locale/{zh-TW,en,ja}/<area>.json; before and after
                                                    printed for each. An entry left without a key stays as it is.
Nothing is written when anything is wrong (a key already in the table with other words, a changed file, a result
that does not parse). What the zh-TW words say is what the code said: a %-format or an f-string becomes the same
sentence with named fields ({name}); braces of the words themselves are doubled when there are fields (str.format).
Standard library only, Python 3.8.
"""
import ast
import json
import os
import re
import string
import sys

LOCALE = os.path.join("altention", "locale")
LANGS = ("zh-TW", "en", "ja")
PERCENT = re.compile(r"%(?:\((?P<named>[^)]*)\))?(?P<flags>[-+ #0]*)(?P<width>\*|\d+)?(?:\.(?P<prec>\*|\d+))?"
                     r"(?P<conv>[diouxXeEfFgGcrsa%])")
SIMPLE_SPEC = {"s": "", "r": "!r", "a": "!a"}  # conversions said the same way by str.format
NUMBER = set("dixXeEfFgGo")  # said by str.format with the same letter (and precision), %d/%i as "d" (see why_d)
KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")


class Refused(Exception):
    pass


def _parents(tree):
    up = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            up[id(c)] = n
    return up


def _at_import(node, up):
    """True when `node` is evaluated when the module is imported (not inside a function's body): t() there fixes the
    language at import, so it is left for a hand to turn into a function or a lookup at call time."""
    child, q = node, up.get(id(node))
    while q is not None:
        if isinstance(q, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return not any(child is b for b in q.body)
        if isinstance(q, ast.Lambda):
            return child is not q.body
        child, q = q, up.get(id(q))
    return True


def _name_of(expr, taken):
    """A field name for an expression put into the words: its own name when it has one, else v1, v2…"""
    base = None
    if isinstance(expr, ast.Name):
        base = expr.id
    elif isinstance(expr, ast.Attribute):
        base = expr.attr
    elif isinstance(expr, ast.Subscript) and isinstance(getattr(expr, "slice", None), ast.Constant) \
            and isinstance(expr.slice.value, str) and expr.slice.value.isidentifier():
        base = expr.slice.value
    elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "len":
        base = "n"
    base = base.strip("_").lower() if base else ""
    if not base or not base.isidentifier() or base in ("self", "key"):
        base = "v"
    name, i = (base, 1) if base != "v" else ("v1", 1)
    while name in taken:
        i += 1
        name = "%s%d" % (base, i)
    taken.add(name)
    return name


def _field(expr, src, taken, fields):
    """The field name of `expr`, added to `fields` [(name, source)]; the same expression twice is one field."""
    code = ast.get_source_segment(src, expr)
    for name, seen in fields:
        if seen == code:
            return name
    name = _name_of(expr, taken)
    fields.append((name, code))
    return name


def _esc(words):
    return words.replace("{", "{{").replace("}", "}}")


def _percent(fmt, args, src):
    """(the words with named fields, [(name, expression source)]) for `fmt % args`; Refused when str.format cannot
    say it the same way."""
    items = list(args.elts) if isinstance(args, ast.Tuple) else [args]
    if isinstance(args, ast.Dict) or any(isinstance(a, ast.Starred) for a in items):
        raise Refused("a %-format with a dict or *args")
    out, fields, taken, pos, i = [], [], set(), 0, 0
    for m in PERCENT.finditer(fmt):
        out.append(_esc(fmt[pos:m.start()]))
        pos = m.end()
        if m.group("conv") == "%":
            out.append("%")
            continue
        if m.group("named") is not None or m.group("width") == "*" or m.group("prec") == "*":
            raise Refused("a %%-format the tool does not turn: %s" % m.group(0))
        if i >= len(items):
            raise Refused("fewer values than %-fields")
        conv, flags, width, prec = m.group("conv"), m.group("flags"), m.group("width"), m.group("prec")
        if conv in SIMPLE_SPEC:
            if flags or width or prec:
                raise Refused("a %%-format the tool does not turn: %s" % m.group(0))
            spec = SIMPLE_SPEC[conv]
        elif conv in NUMBER:
            if flags.replace("0", "") or (width and conv not in "dixXo") or (prec and conv in "dixXo"):
                raise Refused("a %%-format the tool does not turn: %s" % m.group(0))
            letter = "d" if conv in "di" else conv
            spec = ":" + ("0" if "0" in flags else "") + (width or "") + ("." + prec if prec else "") + letter
        else:
            raise Refused("a %%-format the tool does not turn: %s" % m.group(0))
        name = _field(items[i], src, taken, fields)
        out.append("{%s%s}" % (name, spec))
        i += 1
    out.append(_esc(fmt[pos:]))
    if i != len(items):
        raise Refused("more values than %-fields")
    return "".join(out), fields


def _format_call(fmt, call, src):
    """For "words {…}".format(…): positional fields named, keyword fields kept, except one called key: t()'s own
    first parameter, renamed key_ (#code-review on 25992c86)."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        raise Refused(".format with *args or **kwargs")
    taken = set(k.arg for k in call.keywords)
    kept = {}
    for k in call.keywords:
        name = k.arg
        while name == "key" or (name != k.arg and name in taken):
            name += "_"
        kept[k.arg] = name
    taken |= set(kept.values())
    names = [_name_of(a, taken) for a in call.args]
    out, auto = [], 0
    try:
        parsed = list(string.Formatter().parse(fmt))
    except ValueError as e:
        raise Refused("a .format string that does not parse (%s)" % e)
    for literal, field, spec, conv in parsed:
        out.append(_esc(literal))
        if field is None:
            continue
        head = re.match(r"^[^.\[]*", field).group(0)
        rest = field[len(head):]
        if head == "":
            head, auto = str(auto), auto + 1
        if head.isdigit():
            if int(head) >= len(names):
                raise Refused("a .format field without a value")
            head = names[int(head)]
        else:
            head = kept.get(head, head)
        out.append("{%s%s%s%s}" % (head, rest, "!" + conv if conv else "", ":" + spec if spec else ""))
    fields = [(n, ast.get_source_segment(src, a)) for n, a in zip(names, call.args)]
    fields += [(kept[k.arg], ast.get_source_segment(src, k.value)) for k in call.keywords]
    return "".join(out), fields


def _fstring(node, src):
    out, fields, taken = [], [], set()
    for part in node.values:
        if isinstance(part, ast.Constant):
            out.append(_esc(part.value))
            continue
        if not isinstance(part, ast.FormattedValue):
            raise Refused("an f-string part the tool does not know")
        spec = ""
        if part.format_spec is not None:
            if not all(isinstance(v, ast.Constant) for v in part.format_spec.values):
                raise Refused("an f-string with a computed format")
            spec = ":" + "".join(v.value for v in part.format_spec.values)
        conv = {-1: "", 115: "!s", 114: "!r", 97: "!a"}[part.conversion]
        name = _field(part.value, src, taken, fields)
        out.append("{%s%s%s}" % (name, conv, spec))
    return "".join(out), fields


def plan(src, rel, area, i18n):
    """The plan of one file's source: {"file", "area", "entries": [...]}; `i18n` is tools/i18n (its CJK, KEEP and
    matched(), so the plan holds what the check counts)."""
    tree = ast.parse(src)
    up = _parents(tree)
    docs = i18n.docstrings(tree)
    lines = src.splitlines()
    entries, seen = [], set()
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Constant) and isinstance(n.value, str) and i18n.CJK.search(n.value)) or id(n) in docs:
            continue
        node, parent = n, up.get(id(n))
        if isinstance(parent, ast.JoinedStr):
            if id(parent) in seen:
                continue
            seen.add(id(parent))
            node, parent = parent, up.get(id(parent))
        end = node.end_lineno
        if any(i18n.KEEP.search(lines[i - 1]) for i in range(node.lineno, end + 1)):
            continue
        whole, kind = node, "plain"
        if isinstance(node, ast.JoinedStr):
            kind = "fstring"
        elif isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Mod) and parent.left is node:
            whole, kind = parent, "percent"
        elif isinstance(parent, ast.Attribute) and parent.attr == "format" and isinstance(up.get(id(parent)), ast.Call) \
                and up[id(parent)].func is parent:
            whole, kind = up[id(parent)], "format"
        e = {"line": whole.lineno, "col": whole.col_offset, "end_line": whole.end_lineno, "end_col": whole.end_col_offset,
             "was": ast.get_source_segment(src, whole), "kind": kind, "key": "", "en": "", "ja": ""}
        try:
            if i18n.matched(node, up):
                raise Refused("compared or matched: decide by a code (by hand)")
            if _at_import(whole, up):
                raise Refused("run when the module is imported: the language would be fixed then (by hand)")
            if kind == "plain":
                words, fields = n.value, []
            elif kind == "fstring":
                words, fields = _fstring(node, src)
            elif kind == "percent":
                if not i18n.CJK.search(n.value):
                    raise Refused("no words")
                words, fields = _percent(n.value, parent.right, src)
            else:
                words, fields = _format_call(n.value, whole, src)
            e.update({"zh-TW": words, "fields": [list(f) for f in fields]})
            if kind == "percent" and re.search(r"%[-+ #0]*\d*[di]", n.value):
                e["note"] = "%d said as {:d}: a value that is not an int fails here (fill() then gives the words unfilled)"
        except Refused as why:
            e.update({"skip": str(why)})
        entries.append(e)
    entries.sort(key=lambda e: (e["line"], e["col"]))
    span = lambda e: ((e["line"], e["col"]), (e["end_line"], e["end_col"]))  # noqa: E731
    for e in entries:  # words inside another entry's ("%s：%s" % (a, "（沒有）")): a field of it once that one moved
        outer = next((o for o in entries if o is not e and not o.get("skip") and span(o)[0] <= span(e)[0]
                      and span(e)[1] <= span(o)[1]), None)
        if outer is not None and not e.get("skip"):
            e["skip"] = "inside the entry of line %d: move that one, then plan again" % outer["line"]
    return {"file": rel, "area": area, "entries": entries}


def _alias(src, tree):
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module == "altention" and n.level == 0:
            for a in n.names:
                if a.name == "text":
                    return a.asname or "text", None
    # not imported: after the module's last top-level import (an E402 mark when other code comes before it)
    last, other = None, False
    for i, n in enumerate(tree.body):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            last = n
        elif last is None and not (i == 0 and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)):
            other = True
    if last is None:
        raise Refused("no import in the module to put altention.text after")
    noqa = other or any(not isinstance(n, (ast.Import, ast.ImportFrom)) and not (
        i == 0 and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
        for i, n in enumerate(tree.body) if n.lineno < last.lineno)
    return "alt_text", (last.end_lineno, "from altention import text as alt_text%s\n" % ("  # noqa: E402" if noqa else ""))


def _offsets(raw):
    """Byte offset of the start of each line (1-based index) of the file's bytes."""
    starts, pos = [0, 0], 0
    for line in raw.splitlines(keepends=True):
        pos += len(line)
        starts.append(pos)
    return starts


def _call(alias, key, fields):
    args = "".join(", %s=%s" % (name, expr) for name, expr in fields)
    return '%s.t("%s"%s)' % (alias, key, args)


def _read_table(root, lang, area):
    path = os.path.join(root, LOCALE, lang, area + ".json")
    if not os.path.exists(path):
        return path, {}
    with open(path, encoding="utf-8") as f:
        return path, json.load(f)


def apply(root, p):
    """Apply plan `p` (as plan() gives it, keys and words filled in). [(line, before, after)] of what changed;
    Refused (nothing written) when something is wrong."""
    rel, area = p["file"], p["area"]
    path = os.path.join(root, rel)
    with open(path, "rb") as f:
        raw = f.read()
    src = raw.decode("utf-8")
    tree = ast.parse(src)
    todo = [e for e in p["entries"] if e.get("key") and not e.get("skip")]
    if not todo:
        raise Refused("no entry has a key")
    tables = dict((lang, _read_table(root, lang, area)) for lang in LANGS)
    added = dict((lang, {}) for lang in LANGS)
    starts = _offsets(raw)
    alias, insert = _alias(src, tree)
    changes, shown = [], []
    for e in todo:
        key = e["key"]
        if not KEY.match(key) or key.split(".", 1)[0] != area:
            raise Refused("%s: a key is %s.lower_snake (line %d)" % (key, area, e["line"]))
        for lang in LANGS:
            words = e.get(lang)
            if not isinstance(words, str) or not words:
                raise Refused("%s: no %s words (line %d)" % (key, lang, e["line"]))
            have = tables[lang][1].get(key, added[lang].get(key))
            if have is not None and have != words:
                raise Refused("%s: already in %s with other words (line %d)" % (key, lang, e["line"]))
            added[lang][key] = words
        names = [f[0] for f in e.get("fields") or []]
        for lang in LANGS:  # every language fills the same fields
            used = set(f[1].split(".")[0].split("[")[0].split("!")[0] for f in string.Formatter().parse(e[lang])
                       if f[1] is not None) if names else set()
            if names and used != set(names):
                raise Refused("%s: %s says fields %s, the code gives %s (line %d)" % (
                    key, lang, sorted(used), sorted(names), e["line"]))
        a = starts[e["line"]] + e["col"]
        b = starts[e["end_line"]] + e["end_col"]
        if raw[a:b].decode("utf-8") != e["was"]:
            raise Refused("line %d is not what the plan read: make the plan again" % e["line"])
        new = _call(alias, key, [tuple(f) for f in e.get("fields") or []])
        changes.append((a, b, new.encode("utf-8")))
        shown.append((e["line"], e["was"], new))
    for (a1, b1, _), (a2, _, _) in zip(sorted(changes), sorted(changes)[1:]):
        if a2 < b1:
            raise Refused("two entries overlap (byte %d)" % a2)
    if insert:  # where it goes in the file as it is, with the rest (#code-review on 25992c86: lines counted after
        # a multi-line entry became one were off)
        changes.append((starts[insert[0] + 1], starts[insert[0] + 1], insert[1].encode("utf-8")))
    out = raw
    for a, b, new in sorted(changes, reverse=True):  # (an entry starting where the import goes is replaced first)
        out = out[:a] + new + out[b:]
    try:
        ast.parse(out.decode("utf-8"))
    except SyntaxError as e:
        raise Refused("the result does not parse (%s)" % e)
    for lang in LANGS:
        tpath, table = tables[lang]
        table = dict(table)
        table.update((k, v) for k, v in added[lang].items() if k not in table)
        os.makedirs(os.path.dirname(tpath), exist_ok=True)
        with open(tpath + ".tmp", "w", encoding="utf-8") as f:
            json.dump(table, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tpath + ".tmp", tpath)
    with open(path + ".tmp", "wb") as f:
        f.write(out)
    os.replace(path + ".tmp", path)
    return shown


def main(args, root, i18n):
    if args[:1] == ["plan"] and len(args) >= 2:
        rest = args[2:]
        area, out = None, None
        while rest:
            if rest[0] == "--area" and len(rest) > 1:
                area, rest = rest[1], rest[2:]
            elif rest[0] == "--out" and len(rest) > 1:
                out, rest = rest[1], rest[2:]
            else:
                print("i18n extract plan FILE --area AREA [--out PLAN]", file=sys.stderr)
                return 2
        if not area or not re.match(r"^[a-z][a-z0-9_]*$", area):
            print("--area takes the area: the first part of the keys, the table's file name (lower_snake)", file=sys.stderr)
            return 2
        rel = os.path.relpath(os.path.abspath(args[1]), root) if os.path.isabs(args[1]) else args[1]
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            p = plan(f.read(), rel, area, i18n)
        text = json.dumps(p, ensure_ascii=False, indent=1) + "\n"
        if out:
            with open(out, "w", encoding="utf-8") as f:
                f.write(text)
            left = sum(1 for e in p["entries"] if not e.get("skip"))
            print("%s: %d to move, %d skipped (by hand) → %s" % (rel, left, len(p["entries"]) - left, out))
        else:
            sys.stdout.write(text)
        return 0
    if args[:1] == ["apply"] and len(args) == 2:
        with open(args[1], encoding="utf-8") as f:
            p = json.load(f)
        try:
            shown = apply(root, p)
        except Refused as why:
            print("nothing written: %s" % why, file=sys.stderr)
            return 1
        for line, was, now in shown:
            print("%s:%d\n- %s\n+ %s" % (p["file"], line, was.replace("\n", "\n  "), now))
        print("%d moved into %s/*/%s.json" % (len(shown), LOCALE, p["area"]))
        return 0
    print(__doc__, file=sys.stderr)
    return 2
