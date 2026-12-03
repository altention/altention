"""Claude Code's send-now hint as 2.1.335 draws it (C-256): "  ⎿  Queued · ctrl+x ctrl+s to send now", on the row
under the queued message. Before, only a row that was the hint and nothing else counted, so on 2.1.335 `!!` and
--now never pressed send-now. The screens are real captures of 2.1.335 at 120x40 and 80x24 (screens/2.1.335/extra/Q/,
each with its meta.json saying how it was taken; the folder in the banner replaced by /tmp/w)."""
import unittest

from altention.connectors.claude_code import screen
from altention.tests.connectors.claude_code import samples

VERSION = "2.1.335"
SIZES = ("120x40", "80x24")
RULE = "─" * 80


def shown(state, size, esc=False):
    return samples.extra("Q", "%s-%s" % (state, size), esc=esc, version=VERSION)


class Hint335(unittest.TestCase):
    def test_every_sample_says_how_it_was_taken(self):
        names = samples.extra_states("Q", version=VERSION)
        self.assertEqual(len(names), 4)
        for name in names:
            self.assertTrue(samples.extra_meta("Q", name, version=VERSION)["claude_code"].startswith(VERSION), name)
            self.assertIn("Queued · ctrl+x ctrl+s to send now", samples.extra("Q", name, version=VERSION), name)

    def test_the_hint_row_of_2_1_335_is_the_hint(self):
        for size in SIZES:
            for state in ("busy-queued", "busy-queued-typed"):
                self.assertTrue(screen.send_now_shown(shown(state, size)), (state, size))

    def test_the_same_words_elsewhere_are_not(self):
        """What the older rule kept out stays out with the new row: in a reply, in a queued message of the owner's,
        typed into the box, far up the screen, or with other words on the row."""
        def view(over, in_box=""):
            return "\n".join(list(over) + [RULE, "❯ " + in_box, RULE, "  ⏸ manual mode on · esc to interrupt", ""])
        row = "  ⎿  Queued · ctrl+x ctrl+s to send now"
        self.assertTrue(screen.send_now_shown(view(["❯ AAA queued one", row, "✶ Precipitating…"])))
        for over, in_box, why in ((["● It reads: ⎿  Queued · ctrl+x ctrl+s to send now", "✶ Working…"], "", "a reply quoting it"),
                                  (["❯ ⎿  Queued · ctrl+x ctrl+s to send now", "✶ Working…"], "", "the owner's own message"),
                                  ([row] + ["● a long reply, row %d" % i for i in range(12)], "", "far up the screen"),
                                  (["❯ AAA", "  ⎿  Queued · ctrl+x ctrl+s to send now later", "✶ Working…"], "", "more words after it"),
                                  (["❯ AAA", "  ⎿  Waiting · ctrl+x ctrl+s to send now", "✶ Working…"], "", "another word before it"),
                                  (["● idle"], "⎿  Queued · ctrl+x ctrl+s to send now", "typed into the box")):
            self.assertFalse(screen.send_now_shown(view(over, in_box)), why)


if __name__ == "__main__":
    unittest.main()
