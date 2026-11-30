"""Reading folders and files for the file browser (bot/files.py), here or on another machine (dcremote files).

Standard library only, Python 3.8 is enough: tools/dcremote imports it on the other machines. One entry point,
`op(request) -> result`, both JSON:
  {"op": "list", "path", "hidden"}            a folder: entries (folders first), git branch and marks
  {"op": "read", "path", "start", "count"}    lines [start, start+count) of a text file, or what kind of file it is
  {"op": "raw", "path"}                       the whole file, base64 (images, attachments; up to RAW_MAX bytes)
  {"op": "raw", "path", "offset", "length",   a part of it (C-90): `length` bytes (at most PART_MAX) from `offset`, with
   "same"}                                    the whole file's size, mtime and id and whether it ends there; `same`, the
                                              {"id", "mtime", "size"} of the part before: a file replaced or changed
                                              since is refused ("changed": true), never read half old, half new
  {"op": "find", "root", "query", "hidden"}   files and folders under root whose path matches the query, best first
  {"op": "resolve", "cwd", "paths"}           which of these paths (relative to cwd) exist: [[given, absolute, is folder]]
Every result has "v" (V: the interface's version, dcremote.files in altention/interfaces.json; an engine of before C-90
gives none, and reads no parts) and "error" when it failed; since V 2 (C-117 2a) an error a program acts on also has
"code": "file.not_found", "folder.not_found" or "file.too_big" (the words follow the installation's language). Secrets are never shown, not even their names (blocked()): nor anything
under /proc, /sys or /dev (the environment and command line of every process of this user are read there, tokens
among them; found by a review on 2026-10-21). Files are read only when they are regular files (open_regular()): no
FIFO, device or socket, which could hang the read or never end.
"""
import base64
import fnmatch
import io
import os
import stat
import subprocess

try:
    from . import wordscore
except ImportError:  # loaded by its path on its own (files.guard, docs/plugins/interfaces.md): its sibling the same way
    import importlib.util as _util
    _spec = _util.spec_from_file_location("_filecore_wordscore", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                              "wordscore.py"))
    wordscore = _util.module_from_spec(_spec)
    _spec.loader.exec_module(wordscore)

RAW_MAX = 8 * 1024 * 1024
PART_MAX = 512 * 1024  # bytes in one part of raw() (C-90): base64 over SSH and in JSON, a third more
V = 2  # what every result says it is (dcremote.files); 2: "code" on the errors a program acts on (C-117 2a)
FIND_LIMIT = 25
WALK_LIMIT = 50000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".cache", ".tox"}
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
# Folders under home that hold tokens and keys, and file names that usually do
BLOCKED_DIRS = [".config", ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".password-store", ".local/share/keyrings",
                ".claude/.credentials.json", ".claude.json", ".copilot", ".netrc", ".git-credentials", ".pypirc", ".npmrc"]
SYSTEM_TREES = ["/proc", "/sys", "/dev"]  # whole trees, the folders themselves too (after realpath)
BLOCKED_NAMES = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*", "id_dsa*",
                 "*credentials*", "*.keystore", ".netrc", ".git-credentials", "secrets.*", "*token*.json", "*.kdbx",
                 ".*history", ".*_history", ".npmrc", ".pypirc", ".viminfo"]


def home():
    return os.path.expanduser("~")


def full(path, cwd=None):
    """An absolute, resolved path ("~" and relative paths allowed)."""
    path = os.path.expanduser(path or "~")
    if not os.path.isabs(path):
        path = os.path.join(os.path.expanduser(cwd or "~"), path)
    return os.path.realpath(path)


def blocked(path):
    """Is this a secret (or inside a folder of secrets)? Checked on the resolved path, so links do not get round it."""
    real = os.path.realpath(path)
    for top in SYSTEM_TREES:
        if real == top or real.startswith(top + os.sep):
            return True
    h = os.path.realpath(home())
    for d in BLOCKED_DIRS:
        top = os.path.join(h, d)
        if real == top or real.startswith(top + os.sep):
            return True
    for part in real.split(os.sep):
        if part and any(fnmatch.fnmatch(part.lower(), pat) for pat in BLOCKED_NAMES):
            return True
    return False


class NotRegular(OSError):
    """What open_regular() refuses: not a regular file, or found to be a blocked one once open."""


def open_regular(path):
    """`path` (resolved and checked by blocked() already) opened for reading in binary, or NotRegular / OSError.
    O_NONBLOCK: a FIFO put there since is opened without waiting for a writer, and then refused by its type;
    O_NOFOLLOW: nor a link put in place of the file. On Linux the open file's own path (/proc/self/fd) is checked by
    blocked() again: a folder on the way swapped for a link since the check gets nowhere."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotRegular(wordscore.t("filecore.not_regular"))
        try:
            there = os.readlink("/proc/self/fd/%d" % fd)
        except OSError:
            there = None  # no /proc (macOS): the check before the open stands
        if there is not None and blocked(there):
            raise NotRegular(wordscore.t("filecore.blocked_file_short"))
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def git_info(path):
    """{"branch", "dirty", "marks": {entry name: "M" / "?" / "A" / "D"}} for a folder in a git repository, else {}."""
    try:
        r = subprocess.run(["git", "-C", path, "status", "--porcelain=v1", "-b", "-z", "--", "."],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        top = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, universal_newlines=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    if r.returncode != 0 or top.returncode != 0:
        return {}
    root = os.path.realpath(top.stdout.strip())
    here = os.path.relpath(os.path.realpath(path), root)
    here = "" if here == "." else here + "/"
    out = {"branch": "", "dirty": 0, "marks": {}}
    items = r.stdout.decode("utf-8", "replace").split("\0")
    skip = False
    for item in items:
        if skip:  # the old name of a rename
            skip = False
            continue
        if item.startswith("## "):
            out["branch"] = item[3:].split("...")[0]
            continue
        if len(item) < 4:
            continue
        code, name = item[:2], item[3:]
        if code[0] == "R":
            skip = True
        out["dirty"] += 1
        if not name.startswith(here):
            continue
        first = name[len(here):].split("/")[0]
        mark = "?" if code == "??" else ("A" if "A" in code else "D" if "D" in code else "M")
        out["marks"].setdefault(first, mark)
    return out


def list_dir(path, hidden=False):
    path = full(path)
    if blocked(path):
        return {"error": wordscore.t("filecore.blocked_place")}
    if not os.path.isdir(path):
        return {"error": wordscore.t("filecore.folder_not_found", path=path), "code": "folder.not_found"}
    try:
        names = os.listdir(path)
    except OSError as e:
        return {"error": wordscore.t("filecore.cannot_read", error=e.strerror)}
    entries = []
    for n in names:
        if n.startswith(".") and not hidden:
            continue
        p = os.path.join(path, n)
        if blocked(p):
            continue
        try:
            is_dir = os.path.isdir(p)
            size = 0 if is_dir else os.path.getsize(p)
        except OSError:
            continue
        e = {"n": n, "d": is_dir, "s": size}
        if is_dir:
            try:
                e["c"] = sum(1 for x in os.listdir(p) if hidden or not x.startswith("."))
            except OSError:
                e["c"] = None
        entries.append(e)
    entries.sort(key=lambda e: (not e["d"], e["n"].lower()))
    return {"path": path, "home": home(), "entries": entries, "git": git_info(path),
            "hidden": sum(1 for n in names if n.startswith("."))}


def kind_of(path):
    if os.path.splitext(path)[1].lower() in IMAGES:
        return "image"
    try:
        with open_regular(path) as f:
            head = f.read(8192)
    except OSError:
        return "unreadable"
    if b"\0" in head:
        return "binary"
    return "text"


def read(path, start=1, count=60):
    path = full(path)
    if blocked(path):
        return {"error": wordscore.t("filecore.blocked_file")}
    if os.path.isdir(path):
        return {"error": wordscore.t("filecore.is_folder"), "dir": True, "path": path}
    if not os.path.isfile(path):
        return missing(path)
    size = os.path.getsize(path)
    kind = kind_of(path)
    out = {"path": path, "home": home(), "size": size, "kind": kind}
    if kind != "text":
        return out
    start, lines, total = max(1, int(start or 1)), [], 0
    try:
        with io.TextIOWrapper(open_regular(path), encoding="utf-8", errors="replace") as f:
            for total, line in enumerate(f, 1):
                if start <= total < start + count:
                    lines.append(line.rstrip("\n").rstrip("\r"))
                elif total >= start + count and size > 50 * 1024 * 1024:
                    total = None  # too big to count all of it
                    break
    except OSError as e:
        return {"error": wordscore.t("filecore.cannot_read", error=e.strerror or e)}
    if total is not None and start > max(total, 1):  # past the end: show the last lines instead
        return read(path, max(1, total - count + 1), count)
    out.update({"start": start, "lines": lines, "total": total})
    return out


def identity(st):
    """What tells one file from another, and from itself changed: (id, mtime, size) of an fstat."""
    return "%d:%d" % (st.st_dev, st.st_ino), st.st_mtime_ns, st.st_size


def raw_part(path, offset, length, same=None):
    """Bytes [offset, offset+length) of a file (C-90), every part checked as a whole read is (blocked(), a regular
    file, open_regular()'s look at what was opened). `same`: what the part before said of the file ({"id", "mtime",
    "size"}): if it is not that file as it was then, nothing is read ("changed")."""
    try:
        offset = 0 if offset is None else int(offset)
        length = PART_MAX if length is None else int(length)
    except (TypeError, ValueError):
        return {"error": wordscore.t("filecore.offset_not_int")}
    if offset < 0 or length < 0:
        return {"error": wordscore.t("filecore.offset_negative")}
    length = min(length, PART_MAX)
    path = full(path)
    if blocked(path):
        return {"error": wordscore.t("filecore.blocked_file")}
    if not os.path.isfile(path):
        return missing(path)
    try:
        with open_regular(path) as f:
            fid, mtime, size = identity(os.fstat(f.fileno()))
            now = {"id": fid, "mtime": mtime, "size": size}
            if isinstance(same, dict) and any(same.get(k) != v for k, v in now.items()):
                return dict(now, error=wordscore.t("filecore.changed_while_reading"), changed=True)
            f.seek(offset)
            data = f.read(length)
    except OSError as e:
        return {"error": wordscore.t("filecore.cannot_read", error=e.strerror or e)}
    return dict(now, path=path, name=os.path.basename(path), offset=offset, length=len(data),
                end=offset + len(data) >= size, b64=base64.b64encode(data).decode())


def raw(path):
    path = full(path)
    if blocked(path):
        return {"error": wordscore.t("filecore.blocked_file")}
    if not os.path.isfile(path):
        return missing(path)
    size = os.path.getsize(path)
    if size > RAW_MAX:
        return {"error": wordscore.t("filecore.too_big_size", size=human(size)), "size": size, "code": "file.too_big"}
    try:
        with open_regular(path) as f:
            data = f.read(RAW_MAX + 1)
    except OSError as e:
        return {"error": wordscore.t("filecore.cannot_read", error=e.strerror or e)}
    if len(data) > RAW_MAX:  # grown since it was measured
        return {"error": wordscore.t("filecore.too_big"), "size": len(data), "code": "file.too_big"}
    return {"path": path, "name": os.path.basename(path), "size": len(data), "b64": base64.b64encode(data).decode()}


def candidates(root, hidden=False):
    """Paths under root, relative: the git repository's files when root is in one (fast, skips what is
    ignored), otherwise a walk that leaves out the usual heavy folders. Folders are listed with a trailing "/"."""
    files = None
    try:
        r = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard", "-z"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=10)
        if r.returncode == 0:
            files = [f for f in r.stdout.decode("utf-8", "replace").split("\0") if f][:WALK_LIMIT]
    except (OSError, subprocess.SubprocessError):
        pass
    if files is None:
        files = []
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and (hidden or not d.startswith("."))]
            rel = os.path.relpath(dirpath, root)
            for n in names:
                if hidden or not n.startswith("."):
                    files.append(n if rel == "." else os.path.join(rel, n))
            if len(files) > WALK_LIMIT:
                break
    folders = set()
    for f in files:
        parts = f.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            folders.add("/".join(parts[:i]) + "/")
    return files + sorted(folders)


def subsequence(needle, hay):
    it = iter(hay)
    return all(c in it for c in needle)


def score(path, tokens):
    """Lower is better; None if some token does not match."""
    low = path.lower()
    base = os.path.basename(low.rstrip("/"))
    total = 0.0
    for t in tokens:
        if t in base:
            total += 0 if base.startswith(t) else 0.5
        elif t in low:
            total += 2
        elif subsequence(t, base):
            total += 3
        elif subsequence(t, low):
            total += 5
        else:
            return None
    return total + len(path) / 200.0


def find(root, query, hidden=False):
    root = full(root)
    if blocked(root) or not os.path.isdir(root):
        return {"error": wordscore.t("filecore.folder_not_found", path=root), "code": "folder.not_found"}
    tokens = [t for t in (query or "").lower().split() if t]
    if not tokens:
        return {"root": root, "matches": []}
    scored = []
    for p in candidates(root, hidden):
        s = score(p, tokens)
        if s is not None and not blocked(os.path.join(root, p)):
            scored.append((s, p))
    scored.sort()
    return {"root": root, "home": home(), "matches": [p for _, p in scored[:FIND_LIMIT]], "query": query}


def resolve(cwd, paths):
    found = []
    for given in paths or []:
        p = full(given, cwd)
        if os.path.exists(p) and not blocked(p):
            found.append([given, p, os.path.isdir(p)])
    return {"found": found}


def missing(path):
    """The error for a path that is not a regular file one can read: not there (coded), or something else."""
    if not os.path.exists(path):
        return {"error": wordscore.t("filecore.file_not_found", path=path), "code": "file.not_found"}
    return {"error": wordscore.t("filecore.not_regular_view")}


def human(n):
    for unit in ("B", "K", "M", "G"):
        if n < 1024 or unit == "G":
            return ("%d%s" % (n, unit)) if unit == "B" or n >= 100 else ("%.1f%s" % (n, unit))
        n /= 1024.0
    return str(n)


def op(req):
    """`req` done, its result saying which version of the interface answered (V)."""
    out = _op(req)
    if isinstance(out, dict):
        out.setdefault("v", V)
    return out


def _op(req):
    try:
        what = req.get("op")
        if what == "list":
            return list_dir(req.get("path"), req.get("hidden", False))
        if what == "read":
            return read(req.get("path"), req.get("start", 1), req.get("count", 60))
        if what == "raw":
            if req.get("offset") is not None or req.get("length") is not None:
                return raw_part(req.get("path"), req.get("offset", 0), req.get("length", PART_MAX), req.get("same"))
            return raw(req.get("path"))
        if what == "find":
            return find(req.get("root"), req.get("query"), req.get("hidden", False))
        if what == "resolve":
            return resolve(req.get("cwd"), req.get("paths"))
        return {"error": wordscore.t("filecore.unknown_op", what=what)}
    except Exception as e:  # a browser click should answer, not crash
        return {"error": wordscore.t("filecore.went_wrong", error=e)}
