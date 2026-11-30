"""progress: a reconstructed session page (chatlog.reconstruct_session) read without its note and metadata table."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import importlib.util
import os
import shutil
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "..", "..", rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


progress = load("progress_main", "progress/progress.py")
chatlog = load("chatlog_main", "chatlog/chatlog.py")


class ReconDigest(unittest.TestCase):
    """i18n 2b: the note and the first table go by their shape, whatever words chatlog wrote them in."""

    def page(self):
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, True)
        commits = [{"hash": "a" * 40, "date": "2026-11-21T01:00:00+08:00", "subject": "fix x", "stat": "1 file",
                    "claude": True}]
        items = [{"timestamp": 1795194000000, "display": "please fix x\n| a | b |\n|---|---|\n| 1 | 2 |", "project": "/p"}]
        with mock.patch.object(chatlog, "REPO", repo), \
                mock.patch.object(chatlog, "commits_between", return_value=("/p", commits)), \
                mock.patch.object(chatlog, "git_info", return_value={}):
            out = chatlog.reconstruct_session("0123456789abcdef", items, {})
        return out

    def test_the_writers_page_loses_its_note_and_table_only(self):
        d = self.page()
        with open(os.path.join(d, "README.md"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn(chatlog.RECON_NOTE.strip(), page)
        for words in (None, "English"):
            if words:  # the same page with the table's field names and the note in another language
                rows = page.split("\n")
                at = next(i for i, r in enumerate(rows) if r.startswith("|---"))
                rows[at - 1] = "| Field | Value |"
                rows[at + 1] = "| Host | box |"
                rows = ["> This conversation was cleared." if r.startswith("> ") else r for r in rows]
                with open(os.path.join(d, "README.md"), "w", encoding="utf-8") as f:
                    f.write("\n".join(rows))
            got = progress.recon_digest(d)
            self.assertNotIn("> ", got, words)
            self.assertNotIn("0123456789abcdef`", got, "the table's Session row")
            self.assertNotIn("| Host |", got)
            self.assertIn("please fix x", got)
            rows = got.split("\n")  # (whole rows: the heading, the first message on one line, has the same words)
            self.assertIn("| 1 | 2 |", rows, "a table the person typed stays")
            self.assertTrue(any(r.startswith("|") and "`aaaaaaaa`" in r and "fix x" in r for r in rows),
                            "the commits' table stays")


if __name__ == "__main__":
    unittest.main()
