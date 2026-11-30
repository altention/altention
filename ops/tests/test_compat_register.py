"""The public version carries no compatibility code that is not registered (docs/compat.json, after-release), by
the same rule ops/release.py check applies: every COMPAT comment (# or //, then COMPAT and a colon) outside .md
files, matched by file and the text after the colon."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import json
import os
import re
import unittest

ENGINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LINE = re.compile(r"(?:#|//)\s*COMPAT:(.*)$")


def grep(pattern, excluded):
    """(path, line) for each line matching pattern, in the files git tracks; where the tree is not a git checkout (a
    git archive, a tarball: manager 11-30, after dd41145f went untested that way) every text file under ENGINE,
    found by walking it, less what its .gitignore files leave out (_testing.engine_files). excluded(path) leaves a file out (path relative to ENGINE, with /)."""
    paths = _testing.engine_files(ENGINE)
    found = []
    for path in paths:
        full = os.path.join(ENGINE, path)
        if excluded(path) or os.path.islink(full) or not os.path.isfile(full):
            continue
        with open(full, "rb") as f:
            data = f.read()
        if b"\0" in data:  # binary (as git grep -I)
            continue
        found += [(path, l) for l in data.decode("utf-8", "replace").splitlines() if pattern.search(l)]
    return found


class Register(unittest.TestCase):
    def comments(self):
        return {(path, LINE.search(l).group(1).strip()) for path, l in grep(LINE, lambda p: p.endswith(".md"))}

    def test_every_comment_is_registered_after_release(self):
        with open(os.path.join(ENGINE, "docs", "compat.json"), encoding="utf-8") as f:
            entries = json.load(f)
        self.assertIsInstance(entries, list)
        for e in entries:
            self.assertTrue(all(isinstance(e.get(k), str) and e[k] for k in ("file", "text", "status", "why")), e)
            self.assertEqual(e["status"], "after-release", e)
        registered = {(e["file"], e["text"]) for e in entries}
        found = self.comments()
        self.assertEqual(sorted(found - registered), [], "COMPAT comments not in docs/compat.json")
        self.assertEqual(sorted(registered - found), [], "entries whose comment is gone: take them out")

    def test_no_old_engine_place_or_command_names_in_the_code(self):
        old = re.compile(r"~/agent-home|bin/dc(post|read|notify)|~/agent-logs|~/pm-work|chatlog/host")

        def excluded(p):
            return ("/tests/" in p or p.startswith("tests/") or
                    p in (".gitignore", "docs/compat.json", "CHANGELOG.md") or p.startswith("docs/refactor/"))
        self.assertEqual([path + ":" + l for path, l in grep(old, excluded) if not LINE.search(l)], [],
                         "registered ones aside")


if __name__ == "__main__":
    unittest.main()
