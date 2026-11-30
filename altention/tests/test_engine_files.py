"""altention.testing.engine_files(): the engine's files where it is not a git checkout leave out what .gitignore
does (#code-review on a3286a2d: an engine in use, walked, gave 3284 lines of dcbot/state*)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import os
import shutil
import tempfile
import unittest


class EngineFiles(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()  # not a git checkout: git ls-files fails there
        self.addCleanup(shutil.rmtree, self.root, True)

    def put(self, rel, text="x\n"):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_what_gitignore_leaves_out_is_left_out(self):
        self.put(".gitignore", "# a comment\n__pycache__/\n*.pyc\n/memory\n/docs/refactor\n!kept.pyc\n")
        self.put("dcbot/.gitignore", "state/\n.env\n")
        self.put("dcbot/state-standby/.gitignore", "*\n")
        for rel in ("altention/a.py", "dcbot/bot/main.py", "docs/compat.json", "memory_notes.md", "dcbot/statefile.py"):
            self.put(rel)
        for rel in ("altention/a.pyc", "altention/__pycache__/a.cpython.pyc", "memory/x.md", "docs/refactor/plan.md",
                    "dcbot/state/channels.json", "dcbot/bot/state/old.json", "dcbot/.env", "dcbot/state-standby/c.json",
                    ".git/HEAD", "dcbot/.venv/lib/x.py", "node_modules/m/index.js"):
            self.put(rel)
        self.assertEqual(sorted(_testing.engine_files(self.root)),
                         [".gitignore", "altention/a.py", "dcbot/.gitignore", "dcbot/bot/main.py", "dcbot/statefile.py",
                          "docs/compat.json", "memory_notes.md"])

    def test_a_folder_rule_leaves_a_file_of_that_name(self):
        self.put(".gitignore", "build/\n")
        self.put("build", "a file, not a folder\n")
        self.put("sub/build/out.o")
        self.assertEqual(sorted(_testing.engine_files(self.root)), [".gitignore", "build"])


if __name__ == "__main__":
    unittest.main()
