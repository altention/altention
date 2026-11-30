"""The bot's own categories, known by id (v0.8.0 C-117 4c): the system category (#audit, #guide) and the archive
shelves ("<archive>", "<archive> 2"…). A category's name follows the installation's language, so the name alone no
longer says which one it is: the id the bot made or first found it with is kept in state/categories.json
({"system": id, "archive": {"1": id, "2": id}}; taken over by a standby with the rest of the state). Without a kept id
(an older installation, the file unreadable or gone, a tool outside the bot) a category is known by its name: the one
the settings give (dcbot.channels.system, ARCHIVE_CATEGORY), or the default name in the installation's language
(dcbot.category.<kind>), and never another language's: "System" or "Archive" may well be a project the owner named
(manager 11-23, #code-review). Found by its name, its id is kept from then on, with a line in the log ("found by its
name", for a wrong one to be traced). So the bot has kept the ids before the language is changed (it has run once).

Renamed when the language changes (rename()): a category known by its kept id whose name is still some language's default
(dcbot.category.<kind> of each table: a new language's table brings its name with it); one the settings name or the
owner gave stays (manager 11-02)."""
import json
import os
import re
import tempfile
import types

from altention import text as alt_text

from . import config

FILE = "categories.json"
KINDS = ("system", "archive")


def path():
    """state/categories.json; DCBOT_CATEGORIES names another file (the tests: never the running bot's)."""
    return os.environ.get("DCBOT_CATEGORIES") or os.path.join(config.STATE, FILE)


def kept():
    """What state/categories.json holds; {} when there is none or it cannot be read (then known by name)."""
    try:
        with open(path(), encoding="utf-8") as f:
            said = json.load(f)
    except (OSError, ValueError):
        return {}
    return said if isinstance(said, dict) else {}


def keep(kind, cid, n=None):
    """Keep `cid` as the system category (n None) or archive shelf n. Written whole (temp + rename); a write that fails
    is printed and the category is still known by name next time. Only a Discord id (an int) is kept."""
    if not isinstance(cid, int):
        return
    data = kept()
    data.setdefault("language", alt_text.lang())  # (the language names were first read in: by_name())
    if n is None:
        if data.get(kind) == cid:
            return
        data[kind] = cid
    else:
        shelves_ = data.get(kind) if isinstance(data.get(kind), dict) else {}
        if shelves_.get(str(n)) == cid:
            return
        shelves_[str(n)] = cid
        data[kind] = shelves_
    _write(data)


def _write(data):
    try:
        folder = os.path.dirname(path())
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".categories.")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path())
    except OSError as e:
        print("[categories] could not keep %s: %s" % (FILE, e), flush=True)


def said(kind):
    """The name the settings give the category, or None (then it is the language's)."""
    if kind == "archive":
        return (config._env.get("ARCHIVE_CATEGORY") or "").strip() or None
    return config.channel_name(kind, None)


def defaults(kind):
    """The default name of `kind` in every language, the installation's own first."""
    out = []
    for lang in [None] + list(alt_text.LANGUAGES):
        words = alt_text.lookup("dcbot.category." + kind, lang)
        if words and words not in out:
            out.append(words)
    return out


def name(kind):
    """The name the category has now: the settings', else the installation's language's default."""
    return said(kind) or defaults(kind)[0]


def names(kind):
    """The names that stand for `kind` when no id is kept: the settings', then the installation's language's default
    (not another language's: manager 11-23). Once the language changed after ids were kept, the settings' alone: the
    bot's own categories are known by their ids then, and a name in the new language ("Archive 2") may be the
    owner's project (#code-review on e072b923)."""
    out = [said(kind)] if said(kind) else []
    if not by_name():
        return out
    return out + [n for n in defaults(kind)[:1] if n not in out]


def by_name():
    """May a category be known by its language's default name: no id kept yet, or kept in this same language? Ids
    kept with no language (4c wrote none) were kept in this one: the language is not changed before this version ran
    (stage 4 plan), so it is written now."""
    data = kept()
    was = data.get("language")
    if not was and any(k in data for k in KINDS):
        data["language"] = was = alt_text.lang()
        _write(data)
    return not was or was == alt_text.lang()


def _numbered(cat_name):
    """(N, rank): N as numbered() says, rank the place in names("archive") of the name it matched (0 is first)."""
    for rank, base in enumerate(names("archive")):
        if cat_name == base:
            return 1, rank
        m = re.match(r"^%s (\d+)$" % re.escape(base), cat_name or "")
        if m and int(m.group(1)) >= 2:
            return int(m.group(1)), rank
    return None, None


def numbered(cat_name):
    """1 for a shelf named as the first, N for "<that name> N" (N ≥ 2), None for any other name."""
    return _numbered(cat_name)[0]


def found(kind, cat, n=None):
    print("[categories] found the %s category%s by its name %r: id %s kept" % (kind, "" if n is None else " %d" % n,
                                                                               cat.name, cat.id), flush=True)
    keep(kind, cat.id, n)


def system(cats):
    """The system category among `cats` (a guild's categories), or None: by the kept id, else by name (then kept)."""
    cats = list(cats or [])
    cid = kept().get("system")
    hit = next((c for c in cats if c.id == cid), None) if cid else None
    if hit is not None:
        return hit
    for n in names("system"):
        hit = next((c for c in cats if c.name == n), None)
        if hit is not None:
            found("system", hit)
            return hit
    return None


def shelf_number(cat, cats=None):
    """N when `cat` is archive shelf N (by its kept id, else by its name: then kept, unless another category is kept
    as that shelf and still there), else None."""
    if cat is None:
        return None
    shelves_ = kept().get("archive")
    shelves_ = shelves_ if isinstance(shelves_, dict) else {}
    for n, cid in shelves_.items():
        if cid == getattr(cat, "id", None) and str(n).isdigit():
            return int(n)
    n, rank = _numbered(getattr(cat, "name", None))
    if n is None:
        return None
    other = shelves_.get(str(n))
    if other and cats is not None and any(c.id == other for c in cats):
        return None  # (shelf n is another one, kept: this one only has its name)
    if rank and cats is not None and any(c is not cat and _numbered(getattr(c, "name", None))[0] == n and
                                         _numbered(c.name)[1] < rank for c in cats):
        return None  # (another one has shelf n's name before this one's: the settings' before the language's)
    if isinstance(getattr(cat, "id", None), int) and (cats is not None or not other):
        found("archive", cat, n)
    return n


def is_bots(cat):
    """Is `cat` the system category or an archive shelf, as far as the kept ids say (or by name)?"""
    data = kept()
    cid = getattr(cat, "id", None)
    shelves_ = data.get("archive") if isinstance(data.get("archive"), dict) else {}
    if cid is not None and (cid == data.get("system") or cid in shelves_.values()):
        return True
    cat_name = getattr(cat, "name", None)
    return cat_name in names("system") or numbered(cat_name) is not None


def not_project_names():
    """The names of the categories that stand for no project folder, besides the bot's own: in every language,
    dcbot.category.discord_text and discord_voice (the categories Discord itself makes in a new server, named in the
    language of the owner's Discord, not the installation's), and dcbot.category.bots (the bot's category of older
    installations, which were all zh-TW) in the installation's language and zh-TW."""
    bots = [n for n in (alt_text.lookup("dcbot.category.bots", None), alt_text.lookup("dcbot.category.bots", "zh-TW"))
            if n]
    return bots + [n for key in ("discord_text", "discord_voice") for n in defaults(key)]


def learn(guild):
    """At every start, before rename(): the system category and the shelves kept by their ids while names may still
    find them (by_name()), so they are known after a language change though no other path kept them (an installed
    bot's normal start goes through none of first_layout, new_category or dcctl: #code-review-2 on 0598fb5a)."""
    if not by_name():
        return
    cats = list(getattr(guild, "categories", []) or [])
    system(cats)
    for cat in cats:
        shelf_number(cat, cats)


async def rename(guild):
    """After the language changed (and at every start): the system category and each archive shelf whose name is still
    some language's default get this language's, unless another category has that name (said); any other name stays.
    Only categories known by their kept ids: none is found or kept by its name here. Returns the line for #audit, None when none
    was renamed. Never raises."""
    cats = list(getattr(guild, "categories", []) or [])
    data = kept()
    shelves_ = data.get("archive") if isinstance(data.get("archive"), dict) else {}
    by_id = {cid: int(n) for n, cid in shelves_.items() if str(n).isdigit()}
    todo = []
    if not said("system"):  # (only the ones known by their ids: none is kept by its name here, #code-review 11-23)
        cat = next((c for c in cats if data.get("system") and c.id == data.get("system")), None)
        if cat is not None and cat.name in defaults("system") and cat.name != name("system"):
            todo.append((cat, name("system")))
    if not said("archive"):
        bases = defaults("archive")
        for cat in cats:
            n = by_id.get(cat.id)
            if n is None:
                continue
            if not any(cat.name == (b if n == 1 else "%s %d" % (b, n)) for b in bases):
                continue
            want = name("archive") if n == 1 else "%s %d" % (name("archive"), n)
            if cat.name != want:
                todo.append((cat, want))
    out, kept_name = [], []
    for cat, want in todo:
        old = cat.name
        if any(c is not cat and c.name == want for c in cats):  # (never two of one name: #code-review-2 11-23)
            print("[categories] not renamed %r: %r is another category's name" % (old, want), flush=True)
            kept_name.append(alt_text.t("dcbot.category.not_renamed", old=old, want=want))
            continue
        try:
            await cat.edit(name=want)
            out.append((old, want))
        except Exception as e:
            print("[categories] could not rename %r to %r: %s" % (old, want, e), flush=True)
    lines = [alt_text.t("dcbot.category.renamed", changes=alt_text.items(["%s → %s" % p for p in out]))] if out else []
    return "\n".join(lines + kept_name) or None


def is_system(cat):
    """Is `cat` the system category: the kept one when an id is kept, else by its name?"""
    if cat is None:
        return False
    cid = kept().get("system")
    return getattr(cat, "id", None) == cid if cid else getattr(cat, "name", None) in names("system")


def _rows(rows):
    return [types.SimpleNamespace(id=int(r["id"]), name=r.get("name"), row=r) for r in rows or []
            if r.get("type") == 4 and str(r.get("id", "")).isdigit()]


def system_row(rows):
    """tools/dcctl's: the system category among Discord's channel list (dicts, as the API gives them), or None."""
    hit = system(_rows(rows))
    return hit.row if hit is not None else None


def is_shelf_row(parent_id, parent_name):
    """tools/dcctl's: does a channel whose category is (parent_id, parent_name) stand in an archive shelf?"""
    if not str(parent_id or "").isdigit():
        return numbered(parent_name) is not None
    return shelf_number(types.SimpleNamespace(id=int(parent_id), name=parent_name)) is not None
