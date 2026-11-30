#!/usr/bin/env python3
"""One sentence of the tables of words, in the installation's language, for a shell script (i18n stage 3: the
install scripts, which have no Python of their own to call text.t() from).

  python3 altention/say.py KEY [name=value …]                  the engine's table (altention/locale)
  python3 altention/say.py --plugin FOLDER KEY [name=value …]  a plugin's own (FOLDER/locale/<language>.json)

The words are printed on one line, the fields filled in; a key no table has is printed as it is, as text.t() does.
Standard library only, Python 3.8."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from altention import text  # noqa: E402


def main(argv):
    words = text
    if argv[:1] == ["--plugin"] and len(argv) > 1:
        folder = os.path.realpath(argv[1])
        words, argv = text.for_plugin(os.path.basename(folder), folder), argv[2:]
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    fields = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
    print(words.t(argv[0], **fields))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
