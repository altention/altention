"""A Claude Code conversation's record carried to another folder or machine (C-201 2c2, /move machine and /move
folder; plan approved by the manager 11-20).

The record lies under the HOME of the machine, by the folder it was opened in: `~/.claude/projects/<folder with
every character but a letter or digit turned into "-">/<id>.jsonl`, and next to it a folder `<id>/` (subagents'
records, tool results; it may hold folders of its own). Both are packed here as a gzip tar, written as a stream
where the record is (dcremote transcript-send) and read as one where it goes (dcremote transcript-take), the bot
passing it on in small pieces: its size does not count in any process's memory (manager 11-21). (pack()/unpack(),
the same in base64 on one line, are the older dcremote transcript-out/-in, for a bot of an older version.) Before
a move: size() and free() (the room where it goes).

Unpacking: every member checked (only `<id>.jsonl` and what lies under `<id>/`, plain files and folders; no link, no
"..", no absolute path), written into a temporary folder next to the place first, each file's size compared with
the tar's, the stream read to its end (gzip checks its length and sum: one cut short is refused), then renamed
into place. A stream that breaks off, a signal to end: the temporary folder removed (one left by a process killed
outright is removed by the next unpacking of that id). The record the conversation leaves behind is never removed (the old copy kept:
the owner's choice 4, 11-17). One already there with the same id: the one being carried normally began as it (the
conversation moved away from there before), and then it is replaced; one that does not begin so is kept first as
`<id>.jsonl.before-move-<time>` (its folder as `<id>.before-move-<time>`), and said."""
import base64
import gzip
import io
import os
import re
import shutil
import tarfile
import time
from altention import text as alt_text

ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z_-]{0,99}$")  # a conversation id (a uuid), nothing a path could turn on


class Refused(Exception):
    """The record cannot be carried: why, for the card."""


def encoded(folder):
    """Claude Code's name for a folder's records (bot/where.py transcript() reads it the same way)."""
    return re.sub(r"[^A-Za-z0-9]", "-", folder)


def project_dir(folder, home=None):
    return os.path.join(home or os.path.expanduser("~"), ".claude", "projects", encoded(folder))


def check_id(sid):
    if not isinstance(sid, str) or not ID.match(sid):
        raise Refused(alt_text.t("transcripts.bad_id", sid=sid))


def pack_stream(folder, sid, out, home=None):
    """Write the record of conversation `sid` opened in `folder` to the binary stream `out`, as a gzip tar
    (`<sid>.jsonl`, and `<sid>/` with all it holds when there is one), a piece at a time. Refused (nothing written)
    when there is no record."""
    check_id(sid)
    base = project_dir(folder, home)
    record = os.path.join(base, sid + ".jsonl")
    if not os.path.isfile(record):
        raise Refused(alt_text.t("transcripts.no_record", record=record))
    gz = gzip.GzipFile(fileobj=out, mode="wb", compresslevel=3, mtime=0)  # (a record of hundreds of MB: speed first)
    with tarfile.open(fileobj=gz, mode="w|") as tar:
        tar.add(record, arcname=sid + ".jsonl", recursive=False)
        side = os.path.join(base, sid)
        if os.path.isdir(side) and not os.path.islink(side):
            for root, dirs, files in os.walk(side):
                dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(root, d)))
                rel = os.path.relpath(root, base)
                tar.add(root, arcname=rel, recursive=False)
                for name in sorted(files):
                    path = os.path.join(root, name)
                    if os.path.isfile(path) and not os.path.islink(path):
                        tar.add(path, arcname=os.path.join(rel, name), recursive=False)
    gz.close()
    out.flush()


def pack(folder, sid, home=None):
    """pack_stream() as one line of base64 (dcremote transcript-out, for a bot of an older version)."""
    buf = io.BytesIO()
    pack_stream(folder, sid, buf, home)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def size(folder, sid, home=None):
    """Bytes of what pack() would carry (the record and its folder's plain files, no link followed). Refused when
    there is no record."""
    check_id(sid)
    base = project_dir(folder, home)
    record = os.path.join(base, sid + ".jsonl")
    if not os.path.isfile(record):
        raise Refused(alt_text.t("transcripts.no_record", record=record))
    total = os.path.getsize(record)
    side = os.path.join(base, sid)
    if os.path.isdir(side) and not os.path.islink(side):
        for root, dirs, files in os.walk(side):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
            for name in files:
                path = os.path.join(root, name)
                if os.path.isfile(path) and not os.path.islink(path):
                    total += os.path.getsize(path)
    return total


def free(folder, home=None):
    """Bytes free for this user where the record of a conversation opened in `folder` would be written (the file
    system of its project folder, or of the nearest folder above it there is); None when not known."""
    path = project_dir(folder, home)
    while not os.path.isdir(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    try:
        got = os.statvfs(path)
    except (OSError, AttributeError):
        return None
    return got.f_bavail * got.f_frsize


def check(m, sid):
    """A member of the tar, refused when it is not ours."""
    name = m.name
    parts = name.split("/")
    if name.startswith("/") or ".." in parts or "" in parts[1:] or not (name == sid + ".jsonl" or parts[0] == sid):
        raise Refused(alt_text.t("transcripts.unexpected_file", name=name))
    if name == sid + ".jsonl" and not m.isfile():
        raise Refused(alt_text.t("transcripts.not_regular", name=name))
    if not (m.isfile() or m.isdir()):
        raise Refused(alt_text.t("transcripts.link_or_special", name=name))
    return m


def begins(path, new_path):
    """Does the file at `new_path` begin with all of the one at `path`?"""
    size = os.path.getsize(path)
    if os.path.getsize(new_path) < size:
        return False
    with open(path, "rb") as a, open(new_path, "rb") as b:
        while True:
            chunk = a.read(1 << 20)
            if not chunk:
                return True
            if b.read(len(chunk)) != chunk:
                return False


def unreadable(e):
    return Refused(alt_text.t("transcripts.unreadable", error=type(e).__name__))


def unwritable(path, e):
    """Refused: the record cannot be written there (no room, no right): the taker's own reason, for the card."""
    from altention import text as alt_text
    return Refused(alt_text.t("dcbot.move.cannot_write", path=path, why=getattr(e, "strerror", None) or type(e).__name__))


def unpack(data, folder, sid, home=None, now=None):
    """unpack_stream() of one line of base64 (dcremote transcript-in, for a bot of an older version)."""
    check_id(sid)
    try:
        raw = base64.b64decode((data or "").strip(), validate=True)
    except Exception as e:
        raise unreadable(e)
    return unpack_stream(io.BytesIO(raw), folder, sid, home, now)


TMP = ".move-"  # the temporary folder of an unpacking: .move-<id>-<pid>, next to the records


def stale(base, sid):
    """Remove the temporary folders of an unpacking of `sid` whose process is gone (killed outright)."""
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        rest = name[len(TMP + sid) + 1:] if name.startswith(TMP + sid + "-") else ""
        if not rest.isdigit():
            continue
        try:
            os.kill(int(rest), 0)
            continue  # (its process still runs: another unpacking's)
        except ProcessLookupError:
            pass
        except OSError:
            continue
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def unpack_stream(src, folder, sid, home=None, now=None):
    """Write the record pack_stream() writes, read from the binary stream `src`, as conversation `sid`'s in
    `folder`. {"files": how many, "kept": the name an earlier, different record of the same id was kept under, or
    None}. Refused (nothing written into place, the temporary folder removed) when the stream is not such a record,
    is cut short, or a size does not match."""
    check_id(sid)
    base = project_dir(folder, home)
    tmp = os.path.join(base, "%s%s-%d" % (TMP, sid, os.getpid()))
    try:
        os.makedirs(base, mode=0o700, exist_ok=True)
        stale(base, sid)
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp, mode=0o700)
    except OSError as e:
        raise unwritable(base, e)
    try:
        got = []
        try:
            gz = gzip.GzipFile(fileobj=src, mode="rb")
            with tarfile.open(fileobj=gz, mode="r|") as tar:
                for m in tar:
                    got.append(check(m, sid))
                    target = os.path.join(tmp, m.name)
                    if m.isdir():
                        os.makedirs(target, mode=0o700, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
                    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                        shutil.copyfileobj(tar.extractfile(m), f)  # (0600 as Claude Code writes its records)
                    if os.path.getsize(target) != m.size:
                        raise Refused(alt_text.t("transcripts.wrong_size", name=m.name, got=os.path.getsize(target), size=m.size))
            while gz.read(1 << 20):  # to the end: gzip checks its length and sum there (a stream cut short: refused)
                pass
        except Refused:
            raise
        except OSError as e:  # (gzip's BadGzipFile is an OSError too: the stream's, not the place's)
            raise unreadable(e) if isinstance(e, gzip.BadGzipFile) else unwritable(base, e)
        except Exception as e:
            raise unreadable(e)
        if not any(m.name == sid + ".jsonl" for m in got):
            raise Refused(alt_text.t("transcripts.no_jsonl", sid=sid))
        files = sum(1 for m in got if m.isfile())
        record, new_record = os.path.join(base, sid + ".jsonl"), os.path.join(tmp, sid + ".jsonl")
        kept = None
        if os.path.exists(record) and not begins(record, new_record):
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
            kept = "%s.jsonl.before-move-%s" % (sid, stamp)
            os.replace(record, os.path.join(base, kept))
            side = os.path.join(base, sid)
            if os.path.isdir(side):
                os.replace(side, os.path.join(base, "%s.before-move-%s" % (sid, stamp)))
        side_new = os.path.join(tmp, sid)
        if os.path.isdir(side_new):  # each file put in place (a file there already that is not carried stays)
            for root, dirs, names in os.walk(side_new):
                rel = os.path.relpath(root, tmp)
                os.makedirs(os.path.join(base, rel), mode=0o700, exist_ok=True)
                for name in names:
                    os.replace(os.path.join(root, name), os.path.join(base, rel, name))
        os.replace(new_record, record)  # (the record last: there, it is all there)
        return {"files": files, "kept": kept}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


SHELLS = ("bash", "zsh", "fish", "sh", "dash", "ksh", "tcsh", "csh")
WRAPPING = SHELLS + ("python", "python3", "perl", "ruby")  # what runs a wrapper script (C-201 n1)
# The variables that decide which login and settings Claude Code uses (a wrapper sets one of these: n1). Only these
# are compared: a shell exports more after it started (its rc files), which /proc/<pid>/environ of the shell lacks.
ENV_PREFIXES = ("CLAUDE", "ANTHROPIC", "AWS_", "GOOGLE_", "CLOUD_ML_", "VERTEX_")
ENV_NAMES = ("HOME", "XDG_CONFIG_HOME")


def environ(pid):
    """{name: value} (bytes) a process was started with; None when it cannot be read (not Linux, not ours)."""
    try:
        with open("/proc/%d/environ" % int(pid), "rb") as f:
            raw = f.read()
    except (OSError, TypeError, ValueError):
        return None
    out = {}
    for item in raw.split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            out[k] = v
    return out


def env_added(pid, parent):
    """The names of the variables (of ENV_PREFIXES, ENV_NAMES) Claude, process `pid`, was started with that its parent
    has not, or has with another value: what a wrapper or `FOO=1 claude` set (C-201 n1). Compared here, on the
    machine of the processes: no value leaves this function (one may be a key: manager 11-21). None when either
    cannot be read."""
    mine, theirs = environ(pid), environ(parent)
    if mine is None or theirs is None:
        return None
    out = []
    for k, v in mine.items():
        name = k.decode("utf-8", "replace")
        if (name.startswith(ENV_PREFIXES) or name in ENV_NAMES) and theirs.get(k) != v:
            out.append(name)
    return sorted(out)


def wrapper(procs, pid, root):
    """A wrapper that started Claude (process `pid`) without exec: Claude's parent is not the pane's process `root`
    but a shell or script interpreter running a file (`bash /home/u/bin/cc --model x`). [that file, the words after
    it]; None else (a parent that is the pane's shell, a `bash -c "…"`, an interactive subshell). A fact, unlike
    env_added()'s guess (manager 11-21: it comes first)."""
    row = procs.get(pid)
    parent = row[0] if row else None
    if parent is None or parent == root:
        return None
    words = (procs.get(parent) or (None, None))[1]
    if not words or os.path.basename(words[0]).lstrip("-") not in WRAPPING:
        return None
    for i, w in enumerate(words[1:], 1):
        if w.startswith("-"):
            if not w.startswith("--") and "c" in w[1:]:  # -c, -ec: a command given as words, no file to run again
                return None
            continue
        return list(words[i:]) if os.path.isabs(w) and os.path.isfile(w) else None
    return None


def probe(pane_pid):
    """What a move needs to know of a pane's processes on this machine, for dcremote `move-probe` (the bot asks its
    own process table the same way): {"shell": the pane's process is a shell, "argv": the words of the Claude under
    it or None, "daemon": a `claude daemon` of this user runs here, "wrapper": wrapper(), "env": env_added() (C-201
    n1: names only)}."""
    from altention.connectors.claude_code import process as cc_process
    shells = SHELLS
    try:
        root = int(pane_pid)
    except (TypeError, ValueError):
        root = None
    shell = False
    if root is not None:
        try:
            with open("/proc/%d/comm" % root, encoding="utf-8") as f:
                shell = f.read().strip().lstrip("-") in shells
        except OSError:
            shell = False
    procs = cc_process.table()
    argv, found = None, None
    todo, seen = ([root] if root is not None else []), set()
    while todo and argv is None:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        row = procs.get(pid)
        if row and pid != root and cc_process.claude_argv(row[1]):
            argv, found = list(row[1]), pid
            break
        todo.extend(p for p, r in procs.items() if r[0] == pid)
    wrap = wrapper(procs, found, root) if found is not None else None
    env = env_added(found, procs[found][0]) if found is not None else None
    me, daemon = os.getuid(), False
    for pid, row in procs.items():
        if cc_process.claude_argv(row[1]) and "daemon" in row[1][1:4]:
            try:
                if os.stat("/proc/%d" % pid).st_uid != me:
                    continue
            except OSError:
                pass
            daemon = True
            break
    return {"shell": shell, "argv": argv, "daemon": daemon, "wrapper": wrap, "env": env}


def login_seen(home=None):
    """Is there a Claude Code login file here (its size only, never its contents)? Not seeing one does not mean no
    login (a mac keeps it in the keychain, an API key works without it: manager 11-20): only said on the card."""
    try:
        return os.path.getsize(os.path.join(home or os.path.expanduser("~"), ".claude", ".credentials.json")) > 0
    except OSError:
        return False
