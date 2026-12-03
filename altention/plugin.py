"""Plugins: read and check plugin.json files, and work out which plugins this machine runs (stage 3a.1).

A plugin is a folder with a plugin.json (DESIGN.md section 6). Where they are looked for:
- the engine: altention/core.plugin.json (the core itself), <engine>/<folder>/plugin.json, <engine>/skills/*/plugin.json,
  <engine>/plugins/*/plugin.json (built-in plugins, once stage 4 moves them there);
- external plugins: <root>/plugins/*/plugin.json (~/altention/plugins/my-plugin …); one counts only when the
  instance's plugins.json says where it comes from ("source" and "version", or "local": true; C-61 E1): any other
  is a draft, listed by plugins.py but never installed, scheduled or asked about;
- local plugins: <instance>/plugins/*/plugin.json.

plugin.json is public, so it holds no personal values; those live in the instance's plugins.json:
    "plugins": {"<name>": {"on": "host-a" | ["host-a", "host-b"], "disabled_on": ["host-b"], …}}
A plugin with "machines": "all" runs on every machine unless the instance lists the machine in disabled_on (written
"on purpose", and doctor says so rather than calling it broken). One with "machines": "one" runs where the
instance's "on" says, else on the bot's machine, and with "standby": true on the standby machines too (C-181: the
status boards, whose own code posts only where the bot is right now). The core always runs and cannot be turned off.

When what decides it cannot be read (the instance's settings or the machine list broken or unreadable, or "on"
naming a machine not in the list), a plugin's place is "unknown", never "off": plan shows it as unknown, and apply
and the self-repair add and remove nothing for it, only report (so a broken machines.json pushed to every
machine never takes anyone's cron lines or hooks away). A plugin.json that cannot be read is listed too, as
unknown. So plan, apply and the self-repair may remove an installed item only when it belongs to a plugin whose
plugin.json was read and which is plainly "off" (or "disabled") on this machine: never because a plugin is
missing from the list, never for "unknown". Settings of a plugin's own (usage.channel …) stay in the
instance's top-level sections; {setting:usage.channel} reads them.

A plugin may declare "rewrite" (C-71b): a command the Discord bot hands Claude's final reply to before posting it,
which gives it back as Discord messages with pictures; its fields and its input and output are in
dcbot/bot/rewrite.py (check() checks the shape).

A plugin may declare "uses" (C-94): {"<interface>": <version>}, what it needs of the engine, against the engine's
altention/interfaces.json. One that asks for an interface or a version this engine does not offer is "blocked" here:
like "disabled", nothing of it is installed or scheduled and what was is taken away, and plugins.py list, doctor and
the update card say why. A plugin without "uses" is taken as before. When interfaces.json cannot be read, a plugin
that declares "uses" is "unknown" (nothing added or removed). A plugin may offer interfaces of its own, declared in
its plugin.json "interfaces" as in interfaces.json (manager 2026-10-24): those of the plugins on here join the
engine's, so a plugin using one is blocked where its provider is not on; a name the engine or another plugin
already offers is not taken (a problem said, the rest of that plugin as before).

A plugin may declare "activity" (C-54a): {"pages": [{"id", "title", "access": "owner" | "guild"}, …]}, the pages of a
Discord Activity it serves. `altention dc post --activity <plugin>/<page>` posts a button that opens one; the bot lets
only the owner press it for an "owner" page (the default), and writes what was asked for where the plugin reads it
(dcbot/bot/activity.py). Fields of the plugin's own (where a page's files are, what it may call) are left to it.

What a plugin needs before it is set up (C-77): needs[] (system tools; "install" per system, "why", "size",
"optional", "for", "ask") and guide[] (steps the person takes outside, each with a check or an ask; a "secret" names
one of secrets[]), and "offer" (when and at what cost it is offered); check() checks the shape, plugin_steps.py works
out where a plugin stands.

Compatibility as everywhere in the core: missing fields take defaults, unknown fields are ignored, a newer
"format" is read with a warning. A plugin.json that cannot be read is reported and skipped; the others still load
(the bot, hooks and the scheduler must keep running on a broken file; only one-off tools stop on it).
Nothing here writes anything. Standard library only, Python 3.8.
"""
import glob
import json
import os
import re
import shlex
import shutil
import sys

from . import config, text
from altention import text as alt_text

FORMAT = 1
ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNC = ("timer", "on-request", "none")
CORE_ONLY = ("cron", "settings")  # blocks only the core may declare
# Keys the engine no longer reads (C-95): still accepted, so an older plugin keeps working; plugins.py list and
# release.py check-plugin remind its author to delete them. Each: (where, what to do instead).
RETIRED = (("commands", "plugin.retired_commands"), ("requires[].data", "plugin.retired_requires_data"),
           ("secrets[].path", "plugin.retired_secret_path"))  # (where, the key of what to do) the last: C-77 G3
ON_WORDS = ("all", "bot", "one", "sources", "standby")  # what a step's "on" may say besides machine names
STANDBY_ROLE = "dcbot-standby"  # C-163: "standby" in an "on" is every machine of the list with this role


def standby_machines():
    """The machines of the list that have the standby role (STANDBY_ROLE); empty when the list cannot be read."""
    try:
        return {n for n, m in (config.inventory().get("machines") or {}).items()
                if STANDBY_ROLE in ((m or {}).get("roles") or [])}
    except Exception:
        return set()
# The engine update and the engine/instance sync never go into the scheduler (DESIGN 8): they must keep running when
# the time zone, plugins.json or the scheduler's state are broken, or a fix pushed to every machine never arrives.
# (only what is written out: a wrapper script that pulls inside is not seen; the guarantee is the sync's own cron line)
SYNC_RUN = re.compile(r"altention[./]sync\b|altention[./]update\b|\bhome-pull\b"
                      r"|\bgit\b[^;&|]*\s(pull|fetch)(\s|$)")
OS_NAMES = ("debian", "fedora", "arch", "macos")  # the keys of needs[].install (C-77)
OFFER_WHEN = ("install", "asked")  # C-64: at setup, when something asks for it (owner 10-21: a new plugin on the list is not asked about)
ACCESS = ("owner", "guild")  # who may open an Activity page (C-54a): the owner alone, or anyone in the server
TOKEN = re.compile(r"\{(engine|plugin|python|claude|instance|data|root|setting:[A-Za-z0-9_.-]+)\}")


class Problem(str):
    """A problem for people (the words), with what a program goes by (i18n 2b): `code`, and `key`, the same problem
    whatever its words (a problem said once an hour is told apart by it)."""
    def __new__(cls, words, code, key=None):
        s = str.__new__(cls, words)
        s.code, s.key = code, key or code
        return s


class PluginError(Exception):
    pass


class NewerEngine(PluginError):
    """A plugin.json written for a newer engine (a "uses" entry in v0.6.0's {"v": N, …} shape): said as that, not as
    unreadable (manager 2026-11-03)."""


def candidates(engine=None, instance=None, root=None):
    """Every plugin.json path, the core's first, without duplicates (a folder linked in twice counts once)."""
    engine = engine or ENGINE
    instance = instance if instance is not None else config.instance_dir()
    root = root or config.root()
    found = [os.path.join(engine, "altention", "core.plugin.json")]
    for pattern in (os.path.join(engine, "*", "plugin.json"), os.path.join(engine, "skills", "*", "plugin.json"),
                    os.path.join(engine, "plugins", "*", "plugin.json"), os.path.join(root, "plugins", "*", "plugin.json")):
        found += sorted(glob.glob(pattern))
    if instance:
        found += sorted(glob.glob(os.path.join(instance, "plugins", "*", "plugin.json")))
    seen, out = set(), []
    for path in found:
        real = os.path.realpath(path)
        if os.path.exists(real) and real not in seen:
            seen.add(real)
            out.append(path)
    return out


# C-117 1c (text v1): plugin.json's words for people, and where "i18n" may give them in another language. Top-level
# fields by name; a list's entry by its own id/name/key ("guide.<id>.title"), never by its place.
WORD_FIELDS = ("title", "description", "pitch", "keep", "lose")
WORD_LISTS = (("guide", "id", ("title", "why", "do", "ask")), ("needs", "name", ("hint", "why", "ask", "size", "for")),
              ("secrets", "name", ("label",)), ("asks", "key", ("question",)))


def word_at(d, field):
    """The words plugin.json `d` has at `field` ("title", "guide.<id>.do", "activity.pages.<id>.title",
    "offer.cost"): a string, a list of strings (guide's do), or None when there is no such field."""
    if field in WORD_FIELDS:
        return d.get(field)
    if field == "offer.cost":
        return d["offer"].get("cost") if isinstance(d.get("offer"), dict) else None
    lists = [(name, key, fields, name + ".") for name, key, fields in WORD_LISTS]
    lists.append(("activity.pages", "id", ("title", "file_button"), "activity.pages."))
    for name, key, fields, head in lists:
        if not field.startswith(head) or "." not in field[len(head):]:
            continue
        which, part = field[len(head):].rsplit(".", 1)
        if part not in fields:
            return None
        rows = (d.get("activity") or {}).get("pages") if name == "activity.pages" else d.get(name)
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get(key) == which:
                return row.get(part)
        return None
    return None


def language_of(d):
    """The language plugin.json `d` is written in (its "language"; zh-TW when it says none, as all did before)."""
    said = d.get("language") if isinstance(d, dict) else None
    return said if isinstance(said, str) and said in text.LANGUAGES else text.DEFAULT


def words(d, field, language=None):
    """The words at `field` of plugin.json `d` for an installation of `language` (default: this one's): its "i18n"
    words in that language when the plugin is written in another and has them, else the field as it stands."""
    if not isinstance(d, dict):
        return None
    language = language or text.lang()
    own = word_at(d, field)
    if language != language_of(d):
        i18n = d.get("i18n")
        per = i18n.get(language) if isinstance(i18n, dict) else None
        said = per.get(field) if isinstance(per, dict) else None
        if _same_kind(own, said):
            return said
    return own


def _same_kind(own, said):
    if isinstance(own, str):
        return isinstance(said, str) and said.strip() != ""
    return isinstance(own, list) and isinstance(said, list) and all(isinstance(x, str) for x in said)


def _check_words(d, path):
    """"language" and "i18n" (text v1): no plugin.format bump, an older engine ignores both. A language this engine
    does not know (one a later engine adds) is not a refusal: language_notes() says it (#code-review of b3c2a066)."""
    if "language" in d:
        _need(isinstance(d["language"], str) and d["language"].strip(), path,
              text.t("plugin.language_shape", languages=", ".join(text.LANGUAGES)))
    if "i18n" not in d:
        return
    _need(isinstance(d["i18n"], dict), path, text.t("plugin.i18n_shape"))
    for language, fields in d["i18n"].items():
        _need(isinstance(fields, dict), path, text.t("plugin.i18n_shape"))
        if language not in text.LANGUAGES:
            continue  # (its words are never shown here)
        for field, said in fields.items():
            own = word_at(d, field) if isinstance(field, str) else None
            _need(own is not None, path, text.t("plugin.i18n_field", language=language, field=field))
            _need(_same_kind(own, said), path, text.t("plugin.i18n_words", language=language, field=field))


def language_notes(d):
    """Reminders, not refusals, of plugin.json `d` (already checked): it does not say its language (#release 11-20:
    it is then taken as zh-TW, which a plugin written in English is not); it names a language this engine does not
    know, in "language" (taken as zh-TW here) or in "i18n" (those words are not shown here)."""
    if not isinstance(d, dict):
        return []
    out = []
    if "language" not in d:
        out.append(text.t("plugin.language_missing"))
    elif d["language"] not in text.LANGUAGES:
        out.append(text.t("plugin.language_unknown", language=d["language"], languages=", ".join(text.LANGUAGES)))
    for language in d["i18n"] if isinstance(d.get("i18n"), dict) else ():
        if language not in text.LANGUAGES:
            out.append(text.t("plugin.i18n_unknown", language=language, languages=", ".join(text.LANGUAGES)))
    return out


def _need(cond, path, what):
    if not cond:
        raise PluginError(alt_text.t("plugin.where_what", path=path, what=what))


def _list_of(d, key, path, fields, optional=()):
    """d[key] is a list of objects having `fields` (each a str key, or (key, type))."""
    items = d.get(key, [])
    _need(isinstance(items, list), path, alt_text.t("plugin.list_kind", field=key))
    for i, item in enumerate(items):
        _need(isinstance(item, dict), path, alt_text.t("plugin.list_entry_kind", field=key, i=i))
        for f in fields:
            name, kind = f if isinstance(f, tuple) else (f, str)
            _need(isinstance(item.get(name), kind), path, alt_text.t("plugin.list_entry_missing", field=key, i=i, name=name))
        for name, kind in optional:
            if name in item and item[name] is not None:
                _need(isinstance(item[name], kind), path, alt_text.t("plugin.list_entry_type", field=key, i=i, name=name))
    return items


def folder_ok(text):
    """A channels[].folder: a path inside the plugin's data folder, as written (no absolute path, no ~, no ..)."""
    t = text.strip() if isinstance(text, str) else ""
    parts = re.split(r"[/\\]+", t)
    return bool(t) and "\0" not in t and not os.path.isabs(t) and not t.startswith("~") and ".." not in parts


def channel_folder(name, c, settings=None):
    """(folder, base) where the Claude of plugin `name`'s channel `c` (kind "claude") works (plugin.format 5): the
    value of its folder_setting when set (any path, ~ expanded; base None), else {data}/<name>/<folder> (no folder:
    {data}/<name>), base {data}/<name>. Nothing made or resolved here: make_channel_folder()."""
    key = c.get("folder_setting")
    if isinstance(key, str) and key:
        try:
            value = config.setting(key) if settings is None else _dig(settings, key)
        except Exception:
            value = None
        if isinstance(value, str) and value.strip():
            return os.path.expanduser(value.strip()), None
    base = os.path.join(expand("{data}"), name)
    folder = c.get("folder")
    return (os.path.join(base, folder.strip()) if isinstance(folder, str) and folder_ok(folder) else base), base


def _dig(settings, key):
    v = settings
    for k in key.split("."):
        v = v.get(k) if isinstance(v, dict) else None
    return v


def make_channel_folder(folder, base):
    """`folder` made (700) when missing. Under `base` (not None), its real path must stay there, before and after:
    a symbolic link pointing out is refused (manager 11-20). PluginError says why."""
    def inside():
        real, top = os.path.realpath(folder), os.path.realpath(base)
        return real == top or real.startswith(top.rstrip(os.sep) + os.sep)
    if base is not None and not inside():
        raise PluginError(alt_text.t("plugin.channel_folder_outside", folder=folder, real=os.path.realpath(folder), base=base))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    if base is not None and not inside():
        raise PluginError(alt_text.t("plugin.channel_folder_outside", folder=folder, real=os.path.realpath(folder), base=base))
    return folder


def _length(text):
    """Minutes in "10m" or "2h", None if it is not such a length."""
    m = re.match(r"^(\d+)([mh])$", str(text))
    return int(m.group(1)) * (60 if m.group(2) == "h" else 1) if m else None


def check(d, path="plugin.json", core=False):
    """Raise PluginError naming the file and the field if `d` is not a usable plugin.json; return d. `core`: this is
    the engine's own altention/core.plugin.json, the only file that may be named core."""
    _need(isinstance(d, dict), path, alt_text.t("plugin.not_object"))
    fmt = d.get("format", 1)
    _need(isinstance(fmt, int), path, alt_text.t("plugin.format_kind"))
    if fmt > FORMAT:
        sys.stderr.write(alt_text.t("plugin.format_newer", path=path, fmt=fmt, format=FORMAT))
    for key in ("name", "title", "description"):
        _need(isinstance(d.get(key), str) and d[key].strip(), path, alt_text.t("plugin.field_missing", field=key))
    _need(check_name(d["name"]), path, alt_text.t("plugin.name_chars"))
    _need(d.get("machines", "all") in ("all", "one"), path, alt_text.t("plugin.machines_kind"))
    _need(type(d.get("standby", False)) is bool, path,
          alt_text.t("plugin.standby_kind"))
    _need(not (d.get("standby") is True and d.get("machines") != "one"),
          path, alt_text.t("plugin.standby_kind"))
    _need((d["name"] == "core") == core, path, alt_text.t("plugin.core_name_taken")
          if not core else alt_text.t("plugin.core_name"))
    if not core:
        for key in CORE_ONLY:
            _need(key not in d, path, alt_text.t("plugin.core_only", field=key))
    _list_of(d, "hooks", path, ["event", "command"], [("matcher", str), ("timeout", int)])
    for i, s in enumerate(_list_of(d, "schedules", path, ["name", ("when", dict), ("do", dict)])):
        _need(isinstance(s.get("scheduler", True), bool), path, alt_text.t("plugin.scheduler_kind", i=i))
        if s.get("redraws_board") is not None:  # v0.8.0 C-117 4a: what altention language set runs at once
            _need(isinstance(s["redraws_board"], bool), path, text.t("plugin.redraws_board_shape", i=i))
            _need(not s["redraws_board"] or ("run" in s["do"] and any(
                isinstance(c, dict) and c.get("kind") == "board" for c in d.get("channels") or [])), path,
                text.t("plugin.redraws_board_where", i=i))
        _need(not forbidden_run(s), path, alt_text.t("plugin.schedule_is_sync", i=i, name=s.get("name")))
        _need(sum(k in s["when"] for k in ("at", "every", "once")) == 1, path,
              alt_text.t("plugin.schedule_when_one", i=i))
        _need(sum(k in s["do"] for k in ("message", "run")) == 1, path, alt_text.t("plugin.schedule_do_one", i=i))
        w = s["when"]
        if "at" in w:
            _need(re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(w["at"])) is not None, path,
                  alt_text.t("plugin.schedule_at_format", i=i))
        if "every" in w and w.get("offset") not in (None, "machine"):
            every, off = _length(w["every"]), _length(w["offset"])
            _need(every and off is not None and off < every, path, alt_text.t("plugin.schedule_offset_short", i=i))
    for i, s in enumerate(_list_of(d, "setup", path, ["name"], [("optional", bool), ("today", str), ("lazy", bool)])):
        _need("run" in s and (s["run"] is None or isinstance(s["run"], str)), path,
              alt_text.t("plugin.setup_run_kind", i=i))
    for i, s in enumerate(_list_of(d, "data", path, ["name", "path"], [("private", bool)])):
        _need(s.get("sync", "timer") in SYNC, path, alt_text.t("plugin.data_sync_kind", i=i, allowed=text.items(SYNC)))
    _list_of(d, "skills", path, ["name", "path"])
    for i, n in enumerate(_list_of(d, "needs", path, ["name", "check"], [  # C-61 E2: system tools, looked for, never installed
            ("hint", str), ("why", str), ("size", str), ("optional", bool), ("ask", str), ("install", dict), ("for", list)])):
        _need(all(isinstance(k, str) and isinstance(v, str) for k, v in n.get("install", {}).items()), path,
              alt_text.t("plugin.needs_install_kind", i=i, systems=text.items(OS_NAMES)))
        _need(all(isinstance(x, str) for x in n.get("for", [])), path, alt_text.t("plugin.needs_for_kind", i=i))
    secrets = d.get("secrets") if isinstance(d.get("secrets"), list) else []
    secret_names = [s.get("name") for s in secrets if isinstance(s, dict)]
    ids = []
    for i, g in enumerate(_list_of(d, "guide", path, ["id", "title"], [  # C-77: steps the user takes outside (plugin_steps)
            ("why", str), ("url", str), ("do", list), ("ask", str), ("run", str), ("optional", bool), ("secret", dict),
            ("after", list), ("gate", list)])):
        _need(check_name(g["id"]) and g["id"] not in ids, path, alt_text.t("plugin.guide_id", i=i))
        ids.append(g["id"])
        _need(g.get("check") is None or isinstance(g["check"], str), path, alt_text.t("plugin.guide_check_kind", i=i))
        _need(g.get("check") is not None or isinstance(g.get("ask"), str), path, alt_text.t("plugin.guide_ask_needed", i=i))
        for key in ("do", "after", "gate"):
            _need(all(isinstance(x, str) for x in g.get(key) or []), path, alt_text.t("plugin.guide_list_kind", i=i, field=key))
        _need(all(x in ids[:-1] for x in g.get("after") or []), path, alt_text.t("plugin.guide_after", i=i))
        sec = g.get("secret")
        if sec is not None:
            _need(isinstance(sec.get("name"), str) and isinstance(sec.get("label"), str), path,
                  alt_text.t("plugin.guide_secret_fields", i=i))
            _need(sec["name"] in secret_names, path, alt_text.t("plugin.guide_secret_name", i=i, name=sec["name"]))
    if "offer" in d:  # C-64: when and at what cost it is offered; the words are "pitch"; the answers are the instance's
        o = d["offer"]
        _need(isinstance(o, dict) and isinstance(o.get("cost", ""), str), path, alt_text.t("plugin.offer_kind"))
        _need(o.get("when", "install") in OFFER_WHEN, path, alt_text.t("plugin.offer_when_kind", allowed=text.items(OFFER_WHEN)))
    _list_of(d, "requires", path, ["plugin"])
    for i, c in enumerate(_list_of(d, "channels", path, ["name"], [("kind", str), ("setting", str), ("name_setting", str),
                                                                  ("folder", str), ("folder_setting", str)])):
        _need(c.get("category", "main") in ("main", "system"), path, alt_text.t("plugin.channel_category", i=i))
        for key in ("folder", "folder_setting"):  # plugin.format 5: where a Claude channel's Claude works
            _need(c.get(key) is None or c.get("kind") == "claude", path, alt_text.t("plugin.channel_claude_only", i=i, field=key))
        _need(c.get("folder") is None or folder_ok(c["folder"]), path,
              alt_text.t("plugin.channel_folder_kind", i=i))
    for i, a in enumerate(_list_of(d, "asks", path, ["key", "question"])):  # C-57 S3: a setting the reconcile asks in #setup
        _need(isinstance(a.get("unless", {}), dict), path, alt_text.t("plugin.asks_unless_kind", i=i))
    for i, s in enumerate(_list_of(d, "secrets", path, ["name"], [("path", str), ("label", str)])):  # C-77 G3: the path is fixed
        _need(check_name(s["name"]), path, alt_text.t("plugin.secret_name_chars", i=i))
    if core:
        for i, c in enumerate(_list_of(d, "cron", path, ["name", ("when", (str, dict)), "run"])):
            w = c["when"]
            if isinstance(w, dict):  # 3a.10: every/offset/after, for this machine's minute
                _need(set(w) <= {"every", "offset", "after"} and "every" in w and _length(w["every"]), path,
                      alt_text.t("plugin.cron_when_every", i=i))
                _need(w.get("offset") in (None, "machine") or _length(w["offset"]) is not None, path,
                      alt_text.t("plugin.cron_offset_kind", i=i))
                _need("after" not in w or _length(w["after"]) is not None, path, alt_text.t("plugin.cron_after_kind", i=i))
    _need(re.match(r"^>=\s*v?[0-9]+\.[0-9]+\.[0-9]+$", str(d.get("engine", ">=0.0.0")).strip()) is not None, path,
          alt_text.t("plugin.engine_kind"))  # C-61 E3
    _need(isinstance(d.get("test", ""), str), path, alt_text.t("plugin.test_kind"))  # C-61 E3
    if "rewrite" in d:  # C-71b: the bot hands Claude's final reply to this command before posting it (dcbot/bot/rewrite.py)
        r = d["rewrite"]
        _need(isinstance(r, dict), path, alt_text.t("plugin.rewrite_kind"))
        _need(isinstance(r.get("command"), str) and r["command"].strip(), path, alt_text.t("plugin.rewrite_command_kind"))
        t = r.get("timeout", 30)
        _need(isinstance(t, int) and not isinstance(t, bool) and 0 < t <= 60, path, alt_text.t("plugin.rewrite_timeout_kind"))
        when = r.get("when", "")
        _need(isinstance(when, str), path, alt_text.t("plugin.rewrite_when_kind"))
        try:
            re.compile(when)
        except re.error as e:
            _need(False, path, alt_text.t("plugin.rewrite_when_regex", e=e))
    if "activity" in d:  # C-54a: pages a Discord Activity opens; the bot's 打開 button checks `access` (dcbot/bot/activity.py)
        a = d["activity"]
        _need(isinstance(a, dict) and isinstance(a.get("pages", []), list), path, alt_text.t("plugin.activity_kind"))
        ids = []
        for i, page in enumerate(a.get("pages", [])):
            _need(isinstance(page, dict), path, alt_text.t("plugin.page_kind", i=i))
            _need(isinstance(page.get("id"), str) and check_name(page["id"]), path,
                  alt_text.t("plugin.page_id", i=i))
            _need(page["id"] not in ids, path, alt_text.t("plugin.page_id_twice", id=page["id"]))
            ids.append(page["id"])
            _need(isinstance(page.get("title", ""), str), path, alt_text.t("plugin.page_title_kind", i=i))
            _need(page.get("access", "owner") in ACCESS, path,
                  alt_text.t("plugin.page_access", i=i))
            _need(isinstance(page.get("opens_files", False), bool), path,  # C-116: buttons on files posted with --file
                  alt_text.t("plugin.page_opens_files", i=i))
            _need(isinstance(page.get("file_button", ""), str) and len(page.get("file_button", "")) <= 80, path,
                  alt_text.t("plugin.page_file_button", i=i))
    uses = d.get("uses", {})
    _need(isinstance(uses, dict), path, alt_text.t("plugin.uses_kind"))
    for k, v in uses.items():
        _need(_version_ok(v) or (isinstance(v, dict) and _version_ok(v.get("v")) and set(v) <= {"v", "optional"}
                                 and isinstance(v.get("optional", False), bool)), path,
              text.t("plugin.uses_shape", name=k))
    offers = d.get("interfaces", {})
    _need(isinstance(offers, dict), path, alt_text.t("plugin.interfaces_kind"))
    for k, e in offers.items():
        _need(re.match(r"^[a-z][a-z0-9.-]*$", k) is not None, path, alt_text.t("plugin.interface_name_chars", k=k))
        _need(isinstance(e, dict) and isinstance(e.get("version"), int) and not isinstance(e["version"], bool)
              and e["version"] >= 1, path, alt_text.t("plugin.interface_version_kind", k=k))
        _need(isinstance(e.get("what", ""), str), path, alt_text.t("plugin.interface_what_kind", k=k))
        for key in ("paths", "also"):
            _need(isinstance(e.get(key, []), list), path, alt_text.t("plugin.interface_list_kind", k=k, field=key))
    _need(isinstance(d.get("provides", ""), str), path, alt_text.t("plugin.provides_kind"))
    _need(isinstance(d.get("pitch", ""), str), path, alt_text.t("plugin.pitch_kind"))
    _need(isinstance(d.get("schedule_files_default", ""), str), path, alt_text.t("plugin.schedule_files_default_kind"))
    _need(isinstance(d.get("keep", ""), str), path, alt_text.t("plugin.keep_kind"))
    _need(isinstance(d.get("lose", ""), str), path, alt_text.t("plugin.lose_kind"))
    _need(isinstance(d.get("order", 0), int) and not isinstance(d.get("order", 0), bool), path, alt_text.t("plugin.order_kind"))
    _check_words(d, path)
    return d


def retired(d):
    """The RETIRED keys plugin.json `d` (already checked) still has: [(where, what to do)]."""
    out = []
    if "commands" in d:
        out.append(RETIRED[0])
    if any(isinstance(r, dict) and "data" in r for r in d.get("requires", [])):
        out.append(RETIRED[1])
    if d.get("name") != "core" and any(isinstance(s, dict) and "path" in s for s in d.get("secrets", [])):  # the core's lie elsewhere
        out.append(RETIRED[2])
    return [(where, text.t(key)) for where, key in out]


def interfaces(engine=None):
    """{name: {"version", "also", …}} of altention/interfaces.json (C-94). PluginError when it cannot be read."""
    path = os.path.join(engine or ENGINE, "altention", "interfaces.json")
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)["interfaces"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise PluginError(alt_text.t("plugin.interfaces_file_unreadable", path=path, e=e))
    if not isinstance(found, dict) or not all(isinstance(e, dict) and isinstance(e.get("version"), int)
                                              for e in found.values()):
        raise PluginError(alt_text.t("plugin.interfaces_file_version", path=path))
    return found


def _version_ok(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def want_of(v):
    """(version, optional) of one "uses" entry: N, or {"v": N, "optional": true} (plugin.format 2)."""
    return (v.get("v"), v.get("optional") is True) if isinstance(v, dict) else (v, False)


def use_problem(name, v, offered, elsewhere=None):
    """Why the interface `name` at the version `v` asks (a "uses" entry) cannot be used where `offered` is, or ""."""
    want = want_of(v)[0]
    have = offered.get(name)
    if have is None and (elsewhere or {}).get(name):
        return text.t("plugin.uses_provider_off", name=name, provider=elsewhere[name])
    if have is None:
        return text.t("plugin.uses_missing", name=name)
    if want != have["version"] and want not in (have.get("also") or []):
        versions = text.items([str(have["version"])] + ["v%s" % x for x in have.get("also") or []])
        return text.t("plugin.uses_version_plugin", name=name, want=want, have=versions, provider=have["provider"]) \
            if have.get("provider") else text.t("plugin.uses_version", name=name, want=want, have=versions)
    return ""


def uses_problem(d, offered, elsewhere=None):
    """Why plugin.json `d` cannot run where `offered` (interfaces(), with what plugins on there offer: those carry
    "provider") is offered, or "" when it can (or says nothing in "uses"). `elsewhere`: {interface: plugin} offered
    by a plugin not on there, to name it. An optional entry never stops it (optional_off says those)."""
    out = [use_problem(name, v, offered, elsewhere) for name, v in sorted((d.get("uses") or {}).items())
           if not want_of(v)[1]]
    return text.t("text.clause_sep").join(x for x in out if x)


def missing_why(name, why, offered, elsewhere=None, unsure=None, broken=(), core=None):
    """use_problem()'s `why` for the interface `name`, said again when "the engine does not offer it" may not be so
    (C-155, as unsure_why says it for a plugin blocked): its provider's place is not known (`unsure`, provided()'s:
    this machine not on the machine list, say), or a plugin.json here cannot be read (`broken`, their names) and the
    name is not the engine's (`core`). A provider plainly off (`elsewhere`) keeps its own words."""
    if not why or name in offered or name in (elsewhere or {}):
        return why
    if name in (unsure or {}):
        return text.t("plugin.uses_provider_unknown", name=name, provider=unsure[name][0], why=unsure[name][1])
    if broken and name not in (core or {}):
        return text.t("plugin.uses_maybe_broken", name=name, plugins=text.items(sorted(broken)))
    return why


def broken_names(rows):
    """The plugins in `rows` (on_this_machine's) whose plugin.json could not be read."""
    return [r[0] for r in rows if r[2] is None]


def optional_off(d, offered, elsewhere=None, unsure=None, broken=(), core=None):
    """{interface: why} of plugin.json `d`'s optional "uses" that cannot be used where `offered` is (missing_why
    for the rest of the arguments)."""
    out = {}
    for name, v in sorted((d.get("uses") or {}).items()):
        if want_of(v)[1]:
            why = missing_why(name, use_problem(name, v, offered, elsewhere), offered, elsewhere, unsure, broken, core)
            if why:
                out[name] = why
    return out


def optional_lines(rows, engine=None):
    """[(plugin, words)]: each optional use of a plugin on in `rows` (on_this_machine's) that cannot be used now, and
    why (plugin.format 2): plugins.py list and doctor say these, as no fault."""
    users = [r for r in rows if r[3] == "on" and r[2] and any(want_of(v)[1] for v in (r[2].get("uses") or {}).values())]
    if not users:
        return []
    try:
        core = interfaces(engine)
    except PluginError:
        return []
    mine, elsewhere, unsure, _ = provided(rows, core)
    offered, broken = dict(core, **mine), broken_names(rows)
    return [(r[0], text.t("plugin.optional_off", name=n, why=why))
            for r in users for n, why in optional_off(r[2], offered, elsewhere, unsure, broken, core).items()]


def uses_now(name, machine=None, engine=None, root=None):
    """`altention plugins uses NAME` (plugin.format 2): (where the plugin is here, {interface: {"ok", "optional",
    "why"?}}) worked out now from the settings and the plugins on here, so a long-running program learns that an
    optional one came or went. None when there is no such plugin; PluginError when interfaces.json cannot be read."""
    rows, _ = on_this_machine(machine, engine, root)
    row = next((r for r in rows if r[0] == name), None)
    if row is None or row[2] is None:
        return None
    core = interfaces(engine)
    mine, elsewhere, unsure, _ = provided(rows, core)
    offered, broken = dict(core, **mine), broken_names(rows)
    out = {}
    for n, v in sorted((row[2].get("uses") or {}).items()):
        why = missing_why(n, use_problem(n, v, offered, elsewhere), offered, elsewhere, unsure, broken, core)
        out[n] = dict({"ok": not why, "optional": want_of(v)[1]}, **({"why": why} if why else {}))
    return row[3], out


def machines_for(name, entry, d):
    """The machines on the list the plugin of plugin.json `d` runs on, with the instance's `entry` for it: every
    machine but those turned off ("disabled_on"; "on" when it names some) for "all"; "on", else the bot's, for
    "one". [] when the machine list cannot be read (doctor says why). (ops/plugins.py's until C-77 G3a)"""
    from . import plugin_update  # it imports this module
    try:
        names = sorted(config.machines())
        if d.get("machines", "all") == "all":
            return [m for m in names if plugin_update.wanted_here(name, entry, m)]
        on = _names(entry.get("on")) or [config.bot_machine()[0]] + sorted(also_standby(d))
    except config.ConfigError:
        return []
    off = _names(entry.get("disabled_on"))
    return [m for m in on if m and m in names and m not in off]


def users_elsewhere(d, name="", entry=None):
    """machines_for() but this machine: the others to bring in line (add writes no "on" or "disabled_on")."""
    try:
        here = config.this_machine()
    except config.ConfigError:
        return []
    return [m for m in machines_for(name, entry or {}, d) if m != here]


def blocked_why(d, offered, elsewhere=None):
    """The reason plugin.json `d` is blocked, or "": the engine's words when it lacks something, the provider's when
    only plugins not on here are missing."""
    problem = uses_problem(d, offered, elsewhere)
    if not problem:
        return ""
    failing = [n for n, v in sorted((d.get("uses") or {}).items()) if uses_problem({"uses": {n: v}}, offered)]
    if not all(n in (elsewhere or {}) or (offered.get(n) or {}).get("provider") for n in failing):
        return text.t("plugin.blocked", problem=problem)
    if any(n in (elsewhere or {}) and n not in offered for n in failing):  # a provider plainly not on here
        return text.t("plugin.blocked_provider", problem=problem)
    first = failing[0]  # every provider is on: only versions differ (#code-review-2 of 0e39bb6)
    return text.t("plugin.blocked_provider_version", problem=problem, provider=offered[first]["provider"],
                  want=want_of(d["uses"][first])[0])


def blocked_by_engine(why):
    """Whether a blocked plugin's reason (on_this_machine) is the engine lacking something, rather than a plugin
    that offers what it uses being off or older: plugins.py show words the two apart."""
    return why.startswith(text.t("plugin.blocked", problem="\0").split("\0")[0])


def provided(rows, core):
    """({interface: entry with "provider"} offered by the plugins on in `rows`, {interface: plugin} declared by
    plugins plainly not on (off, disabled, blocked, draft), {interface: (plugin, why)} declared by plugins whose
    place is unknown, [problem]): a name the engine (`core`) or an earlier plugin (by name) offers is not taken."""
    on, elsewhere, unsure, problems = {}, {}, {}, []
    for n, _f, d, where, why in sorted(rows, key=lambda r: r[0]):
        for name, e in sorted(((d or {}).get("interfaces") or {}).items()):
            if name in core:
                problems.append(text.t("plugin.interface_clash_engine", plugin=n, name=name))
            elif name in on:
                problems.append(text.t("plugin.interface_clash_plugin", plugin=n, name=name, other=on[name]["provider"]))
            elif where == "on":
                on[name] = dict(e, provider=n)
            elif where == "unknown":
                unsure.setdefault(name, (n, why))
            else:
                elsewhere.setdefault(name, n)
    return on, elsewhere, unsure, problems


def unsure_why(d, offered, core, unsure, broken):
    """Why plugin.json `d`'s place cannot be told although it is on (#code-review of 0e39bb6), or "": an interface
    it uses that is missing here is declared by a plugin whose place is unknown, or is not the engine's while some
    plugin.json here cannot be read (it may be that one's). Taking its things away then would act on a guess."""
    for name, want in sorted((d.get("uses") or {}).items()):
        if not uses_problem({"uses": {name: want}}, offered):
            continue
        if name in unsure:
            return text.t("plugin.uses_provider_unknown", name=name, provider=unsure[name][0], why=unsure[name][1])
        if broken and name not in core:
            return text.t("plugin.uses_maybe_broken", name=name, plugins=text.items(sorted(broken)))
    return ""


def offered_here(machine=None, engine=None, root=None):
    """The engine's interfaces with those of the plugins on `machine` (this one). PluginError when the engine's list
    cannot be read."""
    core = interfaces(engine)
    rows, _ = on_this_machine(machine, engine, root)
    return dict(core, **provided(rows, core)[0])


def check_name(name):
    """Whether `name` may name a plugin (and its folder under <root>/plugins)."""
    return isinstance(name, str) and re.match(r"^[a-z][a-z0-9-]*$", name) is not None


def forbidden_run(item):
    """Whether a schedule item (plugin.json or a schedule file) runs the sync or the engine update and is not marked
    "scheduler": false (kept in its own cron line). The scheduler refuses such an item too."""
    run = (item.get("do") or {}).get("run") if isinstance(item, dict) else None
    return isinstance(run, str) and bool(SYNC_RUN.search(run)) and item.get("scheduler", True) is not False


def load(path, core=False):
    """One plugin.json, checked. PluginError if it cannot be read or is not usable."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except OSError as e:
        raise PluginError(alt_text.t("plugin.file_unreadable", path=path, e=e))
    except ValueError as e:
        raise PluginError(alt_text.t("plugin.file_not_json", path=path, e=e))
    return check(d, path, core)


EXTERNAL = "plugins"  # <root>/plugins: external plugins (C-61)
_READ = object()


def external(folder, root=None):
    """Whether `folder` is an external plugin's: right under <root>/plugins (links followed)."""
    return os.path.dirname(os.path.realpath(folder)) == os.path.realpath(os.path.join(root or config.root(), EXTERNAL))


def source_of(entry):
    """(declared, problem) for an external plugin's instance entry (C-61 E1): declared when it says "source" (with
    "version") or "local": true; problem, when it says one of them but not usably (then its place is unknown). An
    entry without either (or none at all) is not declared: a draft."""
    if not isinstance(entry, dict) or not any(k in entry for k in ("source", "version", "local")):
        return False, None
    if "local" in entry:
        if entry["local"] is not True:
            return True, alt_text.t("plugin.source_local_kind")
        if "source" in entry or "version" in entry:
            return True, alt_text.t("plugin.source_local_or")
        return True, None
    if not (isinstance(entry.get("source"), str) and entry["source"].strip()):
        return True, alt_text.t("plugin.source_url")
    version = entry.get("version")
    if not (isinstance(version, str) and version.strip()) or any(c.isspace() for c in version):
        return True, alt_text.t("plugin.source_version")
    return True, None


def _instance_settings(instance):
    """The settings of `instance` (as candidates() takes it: None the configured one, "" none) for telling drafts:
    None when they cannot be told (no instance, or its plugins.json unreadable), {} without a plugins.json."""
    if instance is None:
        try:
            return config.settings()
        except Exception:
            return None
    if not instance:
        return None
    path = os.path.join(instance, "plugins.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def discover(engine=None, instance=None, root=None, broken=None, drafts=None, settings=_READ):
    """([(name, folder, plugin.json as a dict)], [problem]) for every plugin found. A bad file is a problem, not
    an exception; two plugins of the same name: the first found is kept (engine before external before local).
    `broken`, a list if given, receives (name, folder) of each file that could not be read (named after its folder;
    "core" for the core's). An external plugin the instance's settings (`settings`, read from `instance` when not
    given) do not declare is a draft: left out, and put in `drafts` as (name, folder, dict) when that is a list.
    Settings that cannot be read draft nothing (each plugin's place is unknown then, placement())."""
    if settings is _READ:
        settings = _instance_settings(instance)
    plugins, problems, names = [], [], {}
    core_file = os.path.realpath(os.path.join(engine or ENGINE, "altention", "core.plugin.json"))
    for path in candidates(engine, instance, root):
        try:
            d = load(path, os.path.realpath(path) == core_file)
        except PluginError as e:
            problems.append(str(e))
            if broken is not None:
                folder = os.path.dirname(os.path.realpath(path))
                broken.append(("core" if os.path.realpath(path) == core_file else os.path.basename(folder), folder))
            continue
        folder = os.path.dirname(os.path.realpath(path))
        if settings is not None and external(folder, root):
            entry = instance_entry(d["name"], settings)
            if entry is not None and not source_of(entry)[0]:
                if drafts is not None:
                    drafts.append((d["name"], folder, d))
                continue
        if d["name"] in names:
            problems.append(alt_text.t("plugin.name_twice", path=path, name=d["name"], first=names[d["name"]]))
            continue
        names[d["name"]] = path
        plugins.append((d["name"], os.path.dirname(os.path.realpath(path)), d))
    return plugins, problems


def instance_entry(name, settings):
    """The instance's "plugins.<name>" block: {} if there is none, None if it is there but not an object (or
    "plugins" itself is not one): unreadable, which makes the plugin's place unknown."""
    if not isinstance(settings, dict):
        return None
    block = settings.get("plugins", {})
    if not isinstance(block, dict):
        return None
    entry = block.get(name, {})
    return entry if isinstance(entry, dict) else None


# C-37: the instance may override a plugin's schedules (plugins.<name>.schedules) and, of the core's own cron lines,
# only these (core.schedules); the sync and the engine update follow in a batch of their own (manager 2026-10-17)
CORE_OVERRIDABLE = ("watch", "sync", "engine-update", "standby-watch", "healthchecks")  # (C-163: the standby's watch may be off)
CORE_ALWAYS_ON = ("sync", "engine-update")  # the way fixes reach a machine: their time may change, they never go
OVERRIDE_KEYS = ("when", "enabled", "timezone")
DAY_NAMES = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def schedule_when_words(when, timezone=None):
    """Describe a recurring schedule for the plugin list and update card, or return None for other forms."""
    if not isinstance(when, dict):
        return None
    if "every" in when:
        interval = when["every"]
        match = re.match(r"^(\d+)([mh])$", str(interval))
        if match:
            key = "plugins.schedule_every_" + match.group(2)
            words = alt_text.tn(key, int(match.group(1)))
        else:
            words = alt_text.t("plugins.schedule_every", every=interval)
        return words + (alt_text.t("plugins.schedule_offset") if when.get("offset") == "machine" else "")
    if "at" in when:
        days = when.get("days", "daily")
        if days in ("daily", None):
            words = "%s %s" % (alt_text.t("plugins.schedule_daily"), when["at"])
        else:
            names = [alt_text.t("plugins.day_" + d) if d in DAY_NAMES else str(d) for d in days]
            words = alt_text.t("plugins.schedule_weekly_at", days=alt_text.items(names), at=when["at"])
        return words + (alt_text.t("plugins.schedule_machine_tz") if timezone == "machine" else "")
    return None


def _span_minutes(text):
    m = re.match(r"^([1-9][0-9]*)([mh])$", text) if isinstance(text, str) else None
    return None if m is None else int(m.group(1)) * (60 if m.group(2) == "h" else 1)


def when_problem(when, core=False):
    """Why an instance's "when" cannot be used, or "" (C-37). Only what a cron line can say: "at" HH:MM with "days"
    ("daily" or a list of sun..sat), or "every" (minutes dividing an hour, or hours dividing a day) with "offset"
    ("machine" or a length shorter than every); the core's lines also take "after"; never "once"."""
    if not isinstance(when, dict):
        return alt_text.t("plugin.when_kind")
    allowed = {"at", "days", "every", "offset"} | ({"after"} if core else set())
    odd = sorted(k for k in when if k not in allowed)
    if odd:
        return alt_text.t("plugin.when_odd", odd=text.items(odd), allowed=text.items(sorted(allowed)))
    if core and "every" not in when:
        return alt_text.t("plugin.when_core_every")
    if ("at" in when) == ("every" in when):
        return alt_text.t("plugin.when_one")
    if "at" in when:
        if "offset" in when or "after" in when:
            return alt_text.t("plugin.when_at_offset")
        if not (isinstance(when["at"], str) and re.match(r"^([01]\d|2[0-3]):[0-5]\d$", when["at"])):
            return alt_text.t("plugin.when_at_format", at=when["at"])
        days = when.get("days", "daily")
        if days != "daily" and not (isinstance(days, list) and days and all(d in DAY_NAMES for d in days)
                                    and len(set(days)) == len(days)):
            return alt_text.t("plugin.when_days")
        return ""
    if "days" in when:
        return alt_text.t("plugin.when_every_days")
    every = _span_minutes(when["every"])
    if every is None:
        return alt_text.t("plugin.when_every_format", every=when["every"])
    if not ((every < 60 and 60 % every == 0) or (every % 60 == 0 and 1440 % every == 0)):
        return alt_text.t("plugin.when_every_cron", every=when["every"])
    off = when.get("offset")
    if off is not None and off != "machine":
        m = _span_minutes(off) if off != "0m" else 0
        if m is None or m >= every:
            return alt_text.t("plugin.when_offset")
    if "after" in when and _span_minutes(when["after"]) is None:
        return alt_text.t("plugin.when_after")
    return ""


def schedule_overrides(name, settings):
    """({item name: the instance's override}, problem or None): plugins.<name>.schedules, core.schedules for the core.
    {} when there are none; (None, why) when the block is there but not an object (every item is then unknown)."""
    if not isinstance(settings, dict):
        return {}, None
    if name == "core":
        block, where = settings.get("core", {}), "core"
        block = block if isinstance(block, dict) else {}
    else:
        block, where = instance_entry(name, settings), "plugins.%s" % name
        if block is None:
            return None, alt_text.t("plugin.where_not_object", where=where)
    found = block.get("schedules", {})
    if not isinstance(found, dict):
        return None, alt_text.t("plugin.schedules_kind", where=where)
    return found, None


def with_sync_interval(found, settings, base):
    """(overrides, {item: label}): the instance's sync.interval (written by `instance.py init`, said by its README) as
    the short way of core.schedules.sync's every, the rest of the core's when kept (C-37 C). core.schedules.sync, when
    written, comes first; an interval equal to the core's own is no override."""
    block = settings.get("sync") if isinstance(settings, dict) else None
    if not isinstance(block, dict) or "interval" not in block or "sync" in (found or {}):
        return found, {}
    own = next((s.get("when") for s in base if isinstance(s, dict) and s.get("name") == "sync"), None)
    if not isinstance(own, dict) or block["interval"] == own.get("every"):
        return found, {}
    found = dict(found or {})
    found["sync"] = {"when": dict(own, every=block["interval"])}
    return found, {"sync": "sync.interval"}


def effective_schedules(name, d, settings):
    """([item], [problem]): a plugin's schedules (the core's cron lines for the core) with the instance's overrides
    put in (C-37), the one reading of them (apply, plan, the scheduler). Each item is a copy, with "source":
    "instance" when the instance changed its when, enabled or timezone, else "plugin"; an override that cannot be
    used makes its item {"unknown": why}: not compared and its installed line never touched, never quietly the
    plugin.json's time instead. A name that matches no item, or a core line not open to overriding, is a problem
    (said by plan and doctor), and changes nothing."""
    core = name == "core"
    base = (d or {}).get("cron" if core else "schedules", []) if isinstance(d, dict) else []
    found, bad = schedule_overrides(name, settings)
    where = "core.schedules" if core else "plugins.%s.schedules" % name
    items, problems = [], []
    names = [s.get("name") for s in base if isinstance(s, dict)]
    labels = {}
    if core and not bad:
        found, labels = with_sync_interval(found, settings, base)
    for s in base:
        item = dict(s, source="plugin")
        if bad:
            if not core or s.get("name") in CORE_OVERRIDABLE:
                item["unknown"] = bad
            items.append(item)
            continue
        o = found.get(s.get("name")) if found else None
        if o is None or (core and s.get("name") not in CORE_OVERRIDABLE):
            items.append(item)
            continue
        label = labels.get(s.get("name")) or "%s.%s" % (where, s.get("name"))
        why = ""
        if not isinstance(o, dict):
            why = alt_text.t("plugin.override_kind")
        else:
            odd = sorted(k for k in o if k not in OVERRIDE_KEYS)
            if odd:
                why = alt_text.t("plugin.override_odd", odd=text.items(odd),
                                 allowed=text.items(OVERRIDE_KEYS if not core else ("when", "enabled")))
            elif core and "timezone" in o:
                why = alt_text.t("plugin.override_core_timezone")
            elif "enabled" in o and not isinstance(o["enabled"], bool):
                why = alt_text.t("plugin.override_enabled_kind")
            elif core and o.get("enabled") is False and s.get("name") in CORE_ALWAYS_ON:
                why = alt_text.t("plugin.override_always_on")
            elif "timezone" in o and o["timezone"] not in ("machine", None):
                why = alt_text.t("plugin.override_timezone")
            elif "when" in o:
                why = when_problem(o["when"], core)
        if why:
            item["unknown"] = alt_text.t("plugin.label_why", label=label, why=why)
        else:
            if s.get("name") in labels:
                item["from"] = labels[s.get("name")]  # where it came from, when not under its own schedules (sync.interval)
            if "when" in o:
                item["when"] = o["when"]
            if "enabled" in o:
                item["enabled"] = o["enabled"]
            if "timezone" in o:
                if o["timezone"] is None:
                    item.pop("timezone", None)
                else:
                    item["timezone"] = o["timezone"]
            item["source"] = "instance"
        items.append(item)
    for key in sorted(k for k in (found or {}) if k not in labels):
        if key not in names:
            has = [n for n in names if isinstance(n, str) and (not core or n in CORE_OVERRIDABLE)]
            problems.append(alt_text.t("plugin.schedule_name_unknown", where=where, field=key, name=name,
                                       names=text.items(has) or text.t("plugin.none")))
        elif core and key not in CORE_OVERRIDABLE:
            problems.append(alt_text.t("plugin.schedule_core_closed", where=where, field=key,
                                       allowed=text.items(CORE_OVERRIDABLE)))
    return items, problems


def _names(value):
    if isinstance(value, str):
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def placement(name, d, machine, settings, bot, known=None):
    """Where plugin `name` stands on `machine`: "on"; "off" (not its machine); "disabled" (turned off there on
    purpose); "unknown" (what decides it could not be read: `settings` or `bot` is None because the instance's
    settings or the machine list are broken, or "on" names a machine not in `known`, the machine list's names, or
    `machine` itself is not in a list that was read: a machine that does not know its own name must never take its
    lines for another's). The core is always "on"."""
    if name == "core":
        return "on"
    if settings is None:
        return "unknown"
    if known is not None and machine not in known:
        return "unknown"  # not "off": its singles' lines would be removed for a name it merely failed to work out
    entry = instance_entry(name, settings)
    if entry is None:
        return "unknown"
    for key in ("on", "disabled_on"):  # there, but no machine names in it: a mistake, not "not written"
        if key in entry and not _names(entry[key]):
            return "unknown"
    if machine in _names(entry.get("disabled_on")):
        return "disabled"
    if d.get("machines", "all") == "all":
        return "on"
    where = _names(entry.get("on"))
    if where:
        if known is not None and any(w not in known for w in where):
            return "unknown"  # a typo would otherwise switch it off everywhere without a word
        return "on" if machine in where else "off"
    if not bot:
        return "unknown"
    return "on" if machine == bot or machine in also_standby(d) else "off"


def also_standby(d):
    """The standby machines a "machines": "one" plugin also runs on unless the instance's "on" says where: every
    standby machine (standby_machines()) for one whose plugin.json says "standby": true (C-181), none else."""
    return standby_machines() if isinstance(d, dict) and d.get("standby") is True else set()


def why_unknown(name, settings, bot, known, machine=None):
    """The reason a plugin's place came out unknown, for plan and doctor to say (settings and bot as given to
    placement())."""
    if settings is None:
        return alt_text.t("plugin.settings_unreadable")
    if known is not None and machine is not None and machine not in known:
        return alt_text.t("plugin.machine_unlisted", machine=machine)
    entry = instance_entry(name, settings)
    if entry is None:
        return alt_text.t("plugin.entry_not_object", name=name)
    for key in ("on", "disabled_on"):
        if key in entry and not _names(entry[key]):
            return alt_text.t("plugin.entry_machines_kind", name=name, field=key)
    where = _names(entry.get("on"))
    if where and known is not None and any(w not in known for w in where):
        return alt_text.t("plugin.on_unlisted", name=name, machines=text.items(w for w in where if w not in known))
    if not bot:
        return alt_text.t("plugin.bot_unknown")
    return alt_text.t("plugin.reason_unknown")


def this_machine(problems):
    """This machine's name, even when the machine list is broken (then the stated name or the hostname, and why
    in `problems`): the self-repair and the sync call without a name and must still get unknowns, not an error."""
    try:
        return config.this_machine()
    except Exception as e:
        problems.append(alt_text.t("plugin.own_name_unknown", e=e, fallback=config.stated_name() or config.hostname()))
        return config.stated_name() or config.hostname()


def on_this_machine(machine=None, engine=None, root=None):
    """([(name, folder, dict or None, placement, reason)], [problem]) for every plugin, with where it stands on
    `machine` (default: this one); a plugin "on" here whose "uses" this engine does not offer is "blocked", the reason
    saying which (C-94); an external plugin the instance does not declare is listed last, as "draft"
    (C-61 E1: never installed or scheduled, and its marked lines are taken away like an off one's), one whose
    source is written unusably as "unknown". Anything unreadable is a problem, the plugins it decides are "unknown" with the
    reason, and a plugin.json that cannot be read is listed as unknown with dict None. Never raises for a broken
    setting or machine list."""
    problems = []
    try:
        inst = config.instance_dir()
    except Exception as e:  # a pointer to a folder that is not there
        inst = None
        problems.append(alt_text.t("plugin.instance_place_unreadable", e=e))
    if not inst:
        settings = None  # not joined yet, or the folder is away for now: its settings are not "none"
        problems.append(alt_text.t("plugin.no_instance"))
    else:
        try:
            settings = config.settings()
        except Exception as e:  # config.ConfigError: the file is there but broken
            settings = None
            problems.append(Problem(alt_text.t("plugin.settings_unread_unknown", e=e), "settings-unread"))
    try:
        bot = config.bot_machine()[0]  # (name, machine, here)
        known = set(config.inventory().get("machines") or {}) or None
    except Exception as e:
        bot = known = None
        problems.append(alt_text.t("plugin.machines_unread_unknown", e=e))
    machine = machine or this_machine(problems)
    broken, drafts = [], []
    plugins, found = discover(engine, inst or "", root, broken, drafts, settings)
    problems += found
    out = []
    for n, f, d in plugins:
        _, bad = source_of(instance_entry(n, settings)) if settings is not None and external(f, root) else (True, None)
        if bad:
            out.append((n, f, d, "unknown", Problem(alt_text.t("plugin.source_unusable", n=n, bad=bad), "source-unusable")))
            continue
        where = placement(n, d, machine, settings, bot, known)
        out.append([n, f, d, where, why_unknown(n, settings, bot, known, machine) if where == "unknown" else ""])
    users = [r for r in out if r[3] == "on" and r[0] != "core" and r[2].get("uses")]
    if users:
        try:
            core = interfaces(engine)
        except PluginError as e:
            core = None
            for r in users:
                r[3], r[4] = "unknown", text.t("plugin.interfaces_unreadable", error=e)
        while core is not None:  # a plugin blocked (or unknown) offers nothing: again until no other one goes with it
            mine, elsewhere, unsure, clash = provided(out + [(n, f, d, "draft", "") for n, f, d in drafts], core)
            offered, more = dict(core, **mine), False
            for r in (r for r in users if r[3] == "on"):
                why = unsure_why(r[2], offered, core, unsure, [n for n, _f in broken])
                if why:  # never blocked on a guess: unknown, nothing added or removed
                    r[3], r[4], more = "unknown", why, True
                    continue
                why = blocked_why(r[2], offered, elsewhere)
                if why:
                    r[3], r[4], more = "blocked", why, True
            if not more:
                problems += clash
                break
    else:
        try:
            problems += provided(out, interfaces(engine))[3]
        except PluginError:
            pass
    out = [tuple(r) for r in out]
    out += [(n, f, None, "unknown", alt_text.t("plugin.json_unreadable")) for n, f in broken]
    out += [(n, f, d, "draft", draft_why(n)) for n, f, d in drafts]
    return out, problems


def external_notes(rows, settings, root=None):
    """[(name, words)] about the external plugins (C-61 E1): one declared in the instance with no folder here (E2's
    install clones it), and one whose folder is not named as its plugin.json's "name" (for example a plugin named draw in plugins/sketch)."""
    out, here = [], set()
    for n, f, d, where, _ in rows:
        if d is None or not external(f, root):
            continue
        here.add(n)
        out += [(n, said) for said in language_notes(d)]
        if os.path.basename(os.path.realpath(f)) != n:
            out.append((n, alt_text.t("plugin.folder_name", folder=os.path.basename(os.path.realpath(f)), n=n)))
    block = settings.get("plugins") if isinstance(settings, dict) else None
    for n, entry in sorted(block.items()) if isinstance(block, dict) else []:
        if n not in here and source_of(entry) == (True, None):
            said = "local" if entry.get("local") else "%s %s" % (entry["source"], entry["version"])
            out.append((n, alt_text.t("plugin.declared_missing", n=n, said=said,
                                      folder=os.path.join(root or config.root(), EXTERNAL, n))))
    return out


def draft_why(name):
    """Why the external plugin `name` is a draft (on_this_machine's reason for it)."""
    return alt_text.t("plugin.draft_why", name=name)


def skill_owners(rows, engine=None):
    """{folder name under <engine>/skills: the plugin whose plugin.json lists it in "skills"} (paths relative to
    the plugin's own folder), from on_this_machine()'s rows. A skill no plugin lists belongs to none."""
    top = os.path.realpath(os.path.join(engine or ENGINE, "skills"))
    out = {}
    for n, folder, d, _where, _why in rows:
        for sk in (d or {}).get("skills", []) if isinstance(d, dict) else []:
            path = sk.get("path") if isinstance(sk, dict) else None
            if isinstance(path, str):
                real = os.path.realpath(os.path.join(folder, path))
                if os.path.dirname(real) == top:
                    out[os.path.basename(real)] = n
    return out


def skills_off(machine=None, engine=None):
    """The skills under <engine>/skills whose plugin is turned off on `machine` (default: this one) on purpose
    ("disabled": its disabled_on names it), or blocked (its "uses" not offered: C-94). Only what the settings plainly
    say: unknown is not off (skills_unsure has those). Never raises."""
    try:
        rows, _ = on_this_machine(machine, engine)
    except Exception:
        return set()
    where = dict((r[0], r[3]) for r in rows)
    return set(sk for sk, owner in skill_owners(rows, engine).items() if where.get(owner) in ("disabled", "blocked"))


def skills_unsure(machine=None, engine=None):
    """The skills under <engine>/skills whose plugin's place on `machine` is "unknown" (settings or a machine list
    that cannot be read): it may be turned off there, so such a skill is neither linked nor taken away (C-11), and
    not missing. All of them when the plugins cannot be told at all. Never raises."""
    try:
        rows, _ = on_this_machine(machine, engine)
    except Exception:
        folder = os.path.join(engine or ENGINE, "skills")
        try:
            return set(d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d)))
        except OSError:
            return set()
    where = dict((r[0], r[3]) for r in rows)
    return set(sk for sk, owner in skill_owners(rows, engine).items() if where.get(owner) == "unknown")


LOCAL_ONLY = ".local-only"  # in a skill's folder: linked only into one working folder (install.py: setup), never ~/.claude/skills


def link_skills(engine=None, add_only=False):
    """~/.claude/skills/<name> linked to each skill folder under <engine>/skills, except those whose plugin is
    turned off here (skills_off). {"names", "off", "made", "removed", "taken", "kept", "waiting"}: made = links made
    or pointed again, removed = links of a turned-off plugin taken away (only a link resolving to this engine's own
    folder), taken = a file or folder under a name we need, kept = something under a turned-off name that is not
    our link (both left alone), waiting = skills with no link that were not made because their plugin's place here
    is unknown, why = {skill: the reason its place is unknown} for every such skill. add_only (the sync's round, after an update brought a new skill): only links that are missing are
    made; nothing is taken away or pointed elsewhere (a broken link stays broken). A plugin's skill is neither
    linked nor taken away when that plugin's place here is unknown, as with settings that cannot be read (a
    turned-off plugin must not get its skill back by a comma too many: C-11); a link it already has is still
    pointed at this engine (install.sh), and a skill no plugin owns (tour) is linked. install.sh does the rest.
    External plugins' skills (C-61 E2: plugin.json "skills", a path in the plugin's folder) the same way: linked
    while the plugin is on or off here, taken away (only our link to that folder) when it is disabled or a draft,
    left alone when unknown; "external" lists them, "clash" (skill, plugin) one whose name an engine skill has
    (any folder under <engine>/skills, the local-only ones of #setup too: an external "update" took #setup's
    update skill, #code-review-2 of 59cb60c): the engine's stays, the plugin's is not linked; "outside" (skill,
    plugin) one whose path leaves the plugin's folder: not linked."""
    engine = engine or ENGINE
    home_skills = os.path.expanduser("~/.claude/skills")
    folder = os.path.join(engine, "skills")
    names = sorted(d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d))
                   and not os.path.exists(os.path.join(folder, d, LOCAL_ONLY))) if os.path.isdir(folder) else []
    out = {"names": names, "off": set(), "made": [], "removed": [], "taken": [], "kept": [], "waiting": [], "why": {},
           "external": [], "clash": [], "outside": []}
    engine_names = set(d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d))) if os.path.isdir(folder) else set()
    try:
        rows, _ = on_this_machine(None, engine)
    except Exception as e:
        rows = None
        out["why"] = dict((n, alt_text.t("plugin.plugins_unreadable", name=type(e).__name__, e=e)) for n in names)
    if rows is None:  # nothing can be told: every skill waits
        unsure = set(names)
    else:
        where = dict((r[0], r[3]) for r in rows)
        why = dict((r[0], r[4]) for r in rows)
        owners = skill_owners(rows, engine)
        out["off"] = set(sk for sk, owner in owners.items() if where.get(owner) in ("disabled", "blocked"))
        unsure = set(sk for sk, owner in owners.items() if where.get(owner) == "unknown")
        out["why"] = dict((sk, why.get(owners[sk]) or alt_text.t("plugin.reason_unknown")) for sk in unsure)
    for name in names:
        src, link = os.path.join(folder, name), os.path.join(home_skills, name)
        if name in out["off"]:
            if add_only:
                continue
            if os.path.islink(link) and os.path.realpath(link) == os.path.realpath(src):
                os.remove(link)
                out["removed"].append(name)
            elif os.path.lexists(link):
                out["kept"].append(link)
            continue
        if os.path.islink(link):
            if not add_only and os.readlink(link) != src:
                os.remove(link)
                os.symlink(src, link)
                out["made"].append(name)
        elif name in unsure:
            if not os.path.lexists(link):
                out["waiting"].append(name)
        elif os.path.lexists(link):
            out["taken"].append(link)
        else:
            os.makedirs(home_skills, exist_ok=True)
            os.symlink(src, link)
            out["made"].append(name)
    for owner, top, d, where, _ in rows or []:
        if d is None or not external(top):
            continue
        for sk in d.get("skills", []):
            name, src = sk.get("name"), os.path.realpath(os.path.join(top, sk.get("path", "")))
            if not isinstance(name, str) or re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", name) is None:
                continue
            if src != os.path.realpath(top) and not src.startswith(os.path.realpath(top) + os.sep):  # "" or "." is the folder
                if where in ("on", "off"):
                    out["outside"].append((name, owner))
                continue
            link = os.path.join(home_skills, name)
            if where in ("disabled", "draft", "blocked"):
                if not add_only and os.path.islink(link) and os.path.realpath(link) == src:
                    os.remove(link)
                    out["removed"].append(name)
                continue
            if where not in ("on", "off") or not os.path.isdir(src):
                continue
            if name in engine_names:
                out["clash"].append((name, owner))
                continue
            out["external"].append(name)
            if os.path.islink(link):
                if not add_only and os.path.realpath(link) != src:
                    os.remove(link)
                    os.symlink(src, link)
                    out["made"].append(name)
            elif os.path.lexists(link):
                out["taken"].append(link)
            else:
                os.makedirs(home_skills, exist_ok=True)
                os.symlink(src, link)
                out["made"].append(name)
    return out


def step_here(step, machine, plugin_on, bot=None, sources=()):
    """Whether one step (a setup step, a secret, a cron line) applies on `machine`, by its "on": "all" (or none),
    "one" (where the plugin itself runs: `plugin_on`), "bot", "sources" (the instance's list for this plugin),
    "standby" (a machine with the standby role: standby_machines(), C-163), machine names; a list means any of
    them."""
    words = _names(step.get("on", "all")) or ["all"]
    return ("all" in words or ("one" in words and plugin_on) or ("bot" in words and machine == bot)
            or ("sources" in words and machine in sources) or machine in words
            or ("standby" in words and machine in standby_machines()))


def unknown_on(step, known):
    """The words in a step's "on" that are neither ON_WORDS nor a machine in `known` (a typo like "sourcs" would
    otherwise be taken for a machine name and quietly never run). For plan and doctor to report."""
    return [w for w in _names(step.get("on", "all")) if w not in ON_WORDS and w not in (known or ())]


def schedule_files(d, folder, settings):
    """The schedule files a plugin.json names, ~ expanded: "schedule_files" is a list of paths, or text (a path,
    or "{setting:x.y}" for a setting that is a path or a list of them; spaces around it do not count). Not
    there, or a setting not set: none. A plugin's own default file (default_schedule_file) is always one of them,
    first, whatever the setting lists (manager 2026-10-17: the secretary's file is never left out, and its
    briefings never go into a file another channel keeps). The one reading, for apply (which makes missing ones),
    the scheduler and remind. PluginError when it is something else."""
    value = (d or {}).get("schedule_files")
    if isinstance(value, str):
        m = TOKEN.fullmatch(value.strip())
        if m and m.group(1).startswith("setting:"):
            node = settings or {}
            for part in m.group(1)[len("setting:"):].split("."):
                node = node.get(part) if isinstance(node, dict) else None
            value = node
        else:
            value = [expand(value.strip(), folder, settings)]
    default = default_schedule_file(d, folder, settings)
    if value is None:
        return [default] if default else []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise PluginError(alt_text.t("plugin.schedule_files_kind", value=json.dumps(value, ensure_ascii=False)[:80]))
    listed = [os.path.expanduser(v.strip()) for v in value]
    if default is None:
        return listed
    same = os.path.realpath(default)
    return [default] + [p for p in listed if os.path.realpath(p) != same]


def default_schedule_file(d, folder, settings):
    """The schedule file a plugin.json's "schedule_files_default" names ({data} and the like filled in), when its
    "schedule_files" is a {setting:…}: the plugin's own file, read whether the setting is set or not (schedule_files
    puts it first); None when it names none. planner's reminders need nothing set on a new install (owner's install
    2026-10-15), and the secretary's briefings always live in it (manager 2026-10-17)."""
    value, default = (d or {}).get("schedule_files"), (d or {}).get("schedule_files_default")
    if not isinstance(default, str) or not default.strip() or not isinstance(value, str):
        return None
    m = TOKEN.fullmatch(value.strip())
    if not m or not m.group(1).startswith("setting:"):
        return None
    return os.path.expanduser(expand(default.strip(), folder, settings))


def expand(text, folder=None, settings=None):
    """`text` with {engine}, {plugin}, {python}, {claude}, {instance}, {data}, {root}, {setting:a.b} filled in and a
    leading ~ expanded (worked out now, never at import). A setting that is a list of strings becomes them
    shell-quoted, ~ expanded, separated by spaces (schedule files on a command line); any other non-string, JSON.
    An unknown or unset setting is a PluginError."""
    def value(m):
        key = m.group(1)
        if key == "engine":
            return os.path.realpath(ENGINE)
        if key == "plugin":
            if not folder:
                raise PluginError(alt_text.t("plugin.token_plugin"))
            return folder
        if key == "python":  # the system's, not whatever a venv in the caller's PATH puts first (cron would differ)
            return "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else (shutil.which("python3") or "python3")
        if key == "claude":
            local = os.path.expanduser("~/.local/bin/claude")
            return local if os.path.exists(local) else (shutil.which("claude") or local)
        if key == "instance":
            inst = config.instance_dir()
            if not inst:
                raise PluginError(alt_text.t("plugin.token_instance"))
            return inst
        if key == "data":
            return os.environ.get("ALT_DATA") or os.path.join(config.root(), "data")
        if key == "root":
            return config.root()
        path = key.split(":", 1)[1]
        node = config.settings() if settings is None else settings
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise PluginError(alt_text.t("plugin.token_setting", path=path))
            node = node[part]
        if isinstance(node, str):
            return node
        if isinstance(node, list) and all(isinstance(x, str) for x in node):  # paths for a command line ([]: none)
            return " ".join(shlex.quote(os.path.expanduser(x)) for x in node)
        return json.dumps(node, ensure_ascii=False)
    out = TOKEN.sub(value, text)
    return os.path.expanduser(out) if out.startswith("~") else out
