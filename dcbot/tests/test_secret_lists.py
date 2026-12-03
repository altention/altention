"""C-244: the lists of secret paths written out more than once are kept in step with the one list, altention/secrets.py
(DEFAULT). Each other copy is held against it entry by entry, so an entry added to DEFAULT that a copy does not follow
fails here (v0.9.0 B2 f2a9a501: the guard's fallback missed the glob forms of ~/.ssh; fixed in 6e47975b).

The copies, and why each is written apart:
- (dcbot/tools/dchook FALLBACK is v0.9.0 B2's: on the v0.8.1 release branch the guard has no list of its own, so its
  tests are left out here.)
- altention/secret_store.py FOLDER: where plugins' secrets are written; DEFAULT must cover it.
- altention/config.py BOT_TOKEN, BOT_OLD_SETTINGS and dcbot/bot/envfile.py STORE, OLD: the bot's token and settings.
- dcbot/bot/main.py: the bot's instructions to its Claude name the secret folders in words.
An installation's own additions (core.secret_paths) cannot be in FALLBACK: reading them needs altention, the import the
fallback stands in for (its comment says so); the main list covers them, tested in altention's secrets tests."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import os
import re
import unittest
from tests import tmuxguard  # noqa: F401,E402  (no test reaches a real tmux server)

import bot  # noqa: F401  (first: it puts the engine's folder on the path)
from altention import config as alt_config
from altention import secret_store, secrets
from bot import envfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def is_main(path):
    """Does the main list alone (DEFAULT, not an installation's additions) take `path` in?"""
    home = os.path.expanduser("~")
    return secrets.is_secret(path, [home + p[1:] for p in secrets.DEFAULT])


class Copies(unittest.TestCase):
    def secret(self, path):
        return is_main(path)

    def test_the_plugins_secret_folder_is_in_the_main_list(self):
        self.assertTrue(self.secret(secret_store.FOLDER + "/some-plugin/token"))
        self.assertTrue(self.secret(secret_store.FOLDER + "/core/discord-token"))

    def test_the_bots_token_and_settings_are_in_the_main_list(self):
        for path in (alt_config.BOT_TOKEN, alt_config.BOT_OLD_SETTINGS, envfile.OLD, envfile.STORE + "/discord-token"):
            self.assertTrue(self.secret(path), path)

    def test_the_folders_the_bots_instructions_name_are_the_main_lists(self):
        """main.py tells its Claude in words which folders never to read: each named is in the main list, and each
        folder of the main list outside ~/.ssh is named (~/.ssh is the user's own, not the bot's: the guard keeps it)."""
        with open(os.path.join(ROOT, "bot", "main.py"), encoding="utf-8") as f:
            line, = [ln for ln in f if ln.startswith("- Never read, print or change anything in ")]
        named = re.findall(r"~/[\w./-]+/", line)
        self.assertTrue(named, line)
        for folder in named:
            self.assertTrue(self.secret(folder + "x"), folder)
        for pattern in secrets.DEFAULT:
            if pattern.startswith("~/.ssh/"):
                continue
            folder = pattern.split("*")[0]
            self.assertIn(folder, named, "%s is in the main list but not in main.py's words to its Claude" % pattern)


if __name__ == "__main__":
    unittest.main()
