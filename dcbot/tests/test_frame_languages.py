"""C-117 2a: the frames the bot puts round what it posts are written in the installation's language and read back
in any, and in the words of versions before v0.8.0 (bot/legacy.py), whatever the language is now: a message stays
in the language it was posted in."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import unittest
from unittest import mock

from altention import text as alt_text
from bot import archive, events, frames, framewords, legacy, masking, messages, payloads, posts, process
from tests import tmuxguard  # noqa: F401  (no test reaches a real tmux server)

WRITTEN_BEFORE = {  # as versions before v0.8.0 posted them (copied from those versions' writers, not computed)
    "headed": "📨 **來自 #st-1**\nhello",
    "card": "📨 來自 #st-1（2/3）",
    "source": "-# 📨 來自 <#11>\nhello",
    "board": "📌 **頻道**\n-# 更新於 11-12 09:00\nrows",
    "typed": "⌨️ **終端機那邊輸入**\n> y",
    "you": "🧑 **你**\nhi",
    "too_long": "…（這一輪太長，後面還有 4 項沒有傳回來）",
    "working": "處理中…（12 秒）\n```\nx\n```",
    "footer": "done\n-# Bash×1 · 4 秒 · 背景工作 2 個進行中",
    "more": "abc\n…（還有 12 字，對這則按 📋 接著看）",
    "archived": "📦 原分類：開發 · 封存於 2026-11-20\nold topic",
}


def speaking(language):
    return mock.patch.dict(messages.loaded, {"lang": language, "stamp": None})


def read(content, **kw):
    return frames.of(content, by_bot=True, **kw)


class Written(unittest.TestCase):
    def frames_of(self):
        """What each writer posts, as the bot's own messages read back."""
        return {"headed": read(posts.headed("#st-1", "hello")),
                "card": read("", embeds=[{"author": c.author.name, "description": c.description}
                                         for c in posts.cards("#st-1", "x" * (posts.CARD * 2 + 5))][1:2]),
                "source": read(payloads.source_line("<#11>") + "\nhello"),
                "footer": frames.footed("done\n" + events.footer({"Bash": 1}, 4, background=2)),
                "more": bool(process.MARK.search(process.cut("y" * 50, 10))),
                "archived": archive.noted(archive.topic_with("old", {"from": {"name": "開發"}, "at": 1.8e9}))}

    def test_written_in_the_language_read_back_in_any(self):
        for language in ("zh-TW", "en"):
            with speaking(language):
                got = self.frames_of()
                head = posts.headed("#st-1", "hello")
            with speaking("en" if language == "zh-TW" else "zh-TW"):  # read where the language has changed since
                self.assertEqual((got["headed"]["kind"], got["headed"]["sender"], got["headed"]["text"]),
                                 (frames.RELAYED, "#st-1", "hello"), language)
                self.assertEqual(frames.of(head, by_bot=True)["sender"], "#st-1", language)
            self.assertEqual((got["card"]["kind"], got["card"]["sender"], got["card"]["part"]), (frames.RELAYED, "#st-1", (2, 3)),
                             language)
            self.assertEqual((got["source"]["kind"], got["source"]["sender"]), (frames.RELAYED, "<#11>"), language)
            self.assertTrue(got["footer"], language)
            self.assertTrue(got["more"], language)
            self.assertEqual(got["archived"][0], "開發", language)

    def test_en_says_it_in_english(self):
        with speaking("en"):
            self.assertEqual(posts.headed("#a", "x"), "📨 **from #a**\nx")
            self.assertEqual(payloads.source_line("#a"), "-# 📨 from #a")
            self.assertIn("4 s", events.footer({}, 4))
            self.assertIn("more characters", process.more(3))
            self.assertTrue(archive.topic_with("", {"from": {"name": "x"}, "at": 1.8e9}).startswith("📦 Category: x"))
        with speaking("zh-TW"):
            self.assertEqual(posts.headed("#a", "x"), "📨 **來自 #a**\nx", "zh-TW says it as before")
            self.assertEqual(process.more(3), "…（還有 3 字，對這則按 📋 接著看）")

    def test_a_tool_that_never_loads_the_words_reads_the_setting(self):
        with mock.patch.dict(messages.loaded, {"stamp": False, "lang": "zh-TW"}), mock.patch.object(alt_text, "lang", lambda: "en"):
            self.assertEqual(payloads.source_line("#a"), "-# 📨 from #a")


class WrittenBefore(unittest.TestCase):
    """What older versions posted reads back in every language, also when the table's zh-TW words change later."""

    def check(self):
        self.assertEqual(read(WRITTEN_BEFORE["headed"])["sender"], "#st-1")
        got = read("", embeds=[{"author": WRITTEN_BEFORE["card"], "description": "d"}])
        self.assertEqual((got["kind"], got["sender"], got["part"]), (frames.RELAYED, "#st-1", (2, 3)))
        self.assertEqual(read(WRITTEN_BEFORE["source"])["sender"], "<#11>")
        got = read(WRITTEN_BEFORE["board"])
        self.assertEqual((got["kind"], got["name"], got["updated"], got["text"]), (frames.BOARD, "頻道", "11-12 09:00", "rows"))
        self.assertEqual(read(WRITTEN_BEFORE["typed"]), {"kind": frames.TERMINAL, "text": "y"})
        for key in ("you", "too_long"):
            self.assertEqual(read(WRITTEN_BEFORE[key])["kind"], frames.PROCESS, key)
        self.assertEqual(read(WRITTEN_BEFORE["working"])["kind"], frames.BOT)
        self.assertTrue(frames.footed(WRITTEN_BEFORE["footer"]))
        self.assertEqual(frames.unfooted(WRITTEN_BEFORE["footer"]), "done")
        self.assertTrue(process.MARK.search(WRITTEN_BEFORE["more"]))
        self.assertEqual(masking.cut_mark().findall(WRITTEN_BEFORE["more"]), ["…（還有 12 字"])
        self.assertEqual(archive.noted(WRITTEN_BEFORE["archived"])[0], "開發")
        self.assertEqual(archive.topic_without(WRITTEN_BEFORE["archived"]), "old topic")
        for name in WRITTEN_BEFORE:
            self.assertNotEqual(read(WRITTEN_BEFORE[name])["kind"], frames.OWNER, name)

    def test_in_every_language(self):
        for language in alt_text.LANGUAGES:
            with speaking(language):
                self.check()

    def test_after_the_tables_words_changed(self):
        changed = {k: "⟪%s⟫" % v for k, v in alt_text.table("zh-TW", "dcbot").items() if k.startswith("dcbot.frames.")}
        tables = {("zh-TW", "dcbot"): dict(alt_text.table("zh-TW", "dcbot"), **changed), ("en", "dcbot"): {}}
        with mock.patch.dict(alt_text._tables, tables), speaking("zh-TW"):
            fresh = self.reset()
            try:
                self.assertIn("⟪", posts.headed("#a", "x"), "the table's words are written")
                self.check()
                self.assertEqual(read(posts.headed("#a", "x"))["sender"], "#a", "and its own read back")
            finally:
                fresh()

    def reset(self):
        """Forget what was compiled from the tables (again when done)."""
        def clear():
            for one in (frames.CARD, frames.HEADED, frames.BOARDED, frames.SOURCED, frames.SOURCE_WORDS, process.MARK,
                        archive.NOTE_RE):
                one._made = None
            frames.known.clear()
            masking.known.clear()
        clear()
        return clear


class Pieces(unittest.TestCase):
    def test_legacy_holds_every_frame_the_table_has(self):
        table = [k[len("dcbot.frames."):] for k in alt_text.keys("dcbot.frames.")]
        self.assertEqual(sorted(table), sorted(legacy.FRAMES))
        for code, words in legacy.FRAMES.items():
            self.assertEqual(alt_text.lookup("dcbot.frames." + code, "zh-TW"), words, "zh-TW is said as before (%s)" % code)

    def test_a_key_cut_short_before_the_line_of_every_language_is_masked(self):
        """#code-review of a8a05701: the first part of a key right before the "N more characters" line is masked
        whichever language wrote that line (and as older versions wrote it)."""
        part = "ghp_" + "a1B2" * 3  # (too short for the pattern alone)
        self.assertEqual(masking.mask("output: " + part)[1], 0)
        for language in framewords.languages():
            line = framewords.words_in(language, "more")
            if not line:
                continue
            out, n = masking.mask("output: %s\n%s" % (part, line.format(n=120)))
            self.assertEqual(n, 1, language)
            self.assertTrue(out.startswith("output: [REDACTED]\n"), (language, out))

    def test_an_archive_note_with_no_category_or_none_known_in_any_language(self):
        for language in ("zh-TW", "en"):
            with speaking(language):
                none = archive.topic_with("", {"from": None, "at": 1.8e9})
                unknown = archive.topic_with("", {"at": 1.8e9})
            with speaking("en" if language == "zh-TW" else "zh-TW"):
                self.assertIsNone(archive.noted(none)[0], language)
                self.assertIs(archive.noted(unknown)[0], archive.UNKNOWN, language)
        self.assertIsNone(archive.noted("📦 原分類：（沒有分類） · 封存於 2026-10-18")[0], "as before v0.8.0")
        self.assertIs(archive.noted("📦 原分類：（不明） · 封存於 2026-10-18")[0], archive.UNKNOWN)
        with speaking("en"):
            self.assertTrue(archive.topic_with("", {"from": None, "at": 1.8e9}).startswith("📦 Category: (no category) · "))

    def test_who_said_it_in_the_language(self):
        relayed = {"kind": frames.RELAYED, "sender": "#a", "part": (1, 2)}
        with speaking("zh-TW"):
            self.assertEqual(frames.worded(relayed, "#b"), "#a 傳到 #b 的訊息（第 1/2 張）", "as before")
            self.assertEqual(frames.worded({"kind": frames.UNKNOWN}, None), "別的頻道 的訊息（查不到是誰說的：原因不明）")
        with speaking("en"):
            self.assertEqual(frames.worded(relayed, "#b"), "a message #a sent to #b (card 1/2)")
            self.assertEqual(frames.worded({"kind": frames.REPLY}, "#b", "claude_code"), "the reply of #b's agent (claude_code)")
            for kind in (frames.INTERIM, frames.NOTICE, frames.BOARD, frames.TERMINAL, frames.PROCESS, frames.BOT,
                         frames.BOT_UNKNOWN, frames.OWNER, frames.OTHER, frames.UNKNOWN):
                self.assertNotRegex(frames.worded({"kind": kind, "updated": "1"}, "#b"), "[\u4e00-\u9fff]", kind)

    def test_a_word_of_english_is_no_seconds(self):
        self.assertFalse(frames.footed("x\n-# 10 steps later"))
        self.assertTrue(frames.footed("x\n-# 10 s · Bash×1"))

    def test_framewords_pattern_takes_fields(self):
        self.assertRegex("a 12 b", framewords.pattern("a {n} b", n=r"\d+"))


if __name__ == "__main__":
    unittest.main()
