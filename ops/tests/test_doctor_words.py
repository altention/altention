"""v0.8.0 C-117 3f: doctor says its records in the installation's language (altention/locale/*/doctor.json); zh-TW as
before (test_doctor's own lines)."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import json
import re
import unittest
from unittest import mock

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import doctor  # noqa: E402
import test_doctor  # noqa: E402
from altention import text as alt_text  # noqa: E402

CJK = re.compile(r"[　-鿿＀-￯]")


def troubled():
    """A machine with many things wrong at once, every word in it written by doctor (no Chinese in the data)."""
    return test_doctor.healthy(
        instance="/home/alice/inst", engine_paths={"knowledge": "folder", "memory": "missing", "docs/refactor": "link"},
        tmp_inodes=95, tmp_space=91, events_bad=3, bot_heartbeat_age=None, open_dirs=["~/.ssh", "~/.cache"],
        global_md=False, global_md_state="edited", global_edited=["a.md"], kept_twice=["skills/council/data/x.json", "y.md"],
        progress_errors=2, chatlog_error="boom", cron_progress=False, cron_progress_paused=True, progress_running=True,
        deps_pending={"head": "0123456789abcdef", "why": "pip failed"},
        stepped_back={"since": 1000.5, "target": "0123456789ab", "venv": "mixed"}, now=200000.5,
        update_blocked={"hash": "abcdef1234567", "why": "check refused", "since": 1000.5},
        timezone={"name": "Asia/Taipei", "source": "setting"})


class Records(test_doctor.Records):
    """Only the runner of test_doctor.Records; its own tests are not run twice here."""


for _name in [n for n in dir(test_doctor.Records) if n.startswith("test_")]:
    setattr(Records, _name, None)


class Words(unittest.TestCase):
    def said(self, lang, argv=("--json",)):
        runner = Records("run_doctor")
        with mock.patch.object(alt_text, "lang", lambda: lang):
            return runner.run_doctor({"host-a": troubled(), "host-b": None}, list(argv))

    def test_english_records_have_no_chinese(self):
        code, out = self.said("en")
        recs = json.loads(out)
        self.assertGreater(len([r for r in recs if r["status"] != "ok"]), 10, "many checks said something")
        for r in recs:
            for field in ("msg", "fix"):
                self.assertIsNone(CJK.search(r[field] or ""), (r["id"], r[field]))

    def test_english_table_has_no_chinese(self):
        code, out = self.said("en", ())
        self.assertIsNone(CJK.search(out), out)
        self.assertIn("Problems:", out)

    def test_japanese_has_every_english_word(self):
        en, ja = alt_text.table("en", "doctor"), alt_text.table("ja", "doctor")
        self.assertEqual(sorted(set(en) - set(ja)), [])
        for key, words in en.items():
            self.assertIsNone(CJK.search(words), key)

    def test_zh_tw_as_before(self):
        code, out = self.said("zh-TW")
        got = {r["id"]: r for r in json.loads(out) if r["machine"] == "host-a"}
        self.assertIn("是一般資料夾", got["instance.engine-link.knowledge"]["msg"])
        self.assertIn("新版 0123456789ab 要的套件一直裝不上", got["dcbot.stepped-back"]["msg"])
        self.assertIn("（套件是新舊混合的，舊版重啟時可能起不來）", got["dcbot.stepped-back"]["msg"])
        self.assertEqual(doctor.stamp("x"), "時間不明")
        with mock.patch.object(alt_text, "lang", lambda: "en"):
            self.assertEqual(doctor.stamp("x"), "time not known")


if __name__ == "__main__":
    unittest.main()
