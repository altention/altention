#!/usr/bin/env bash
# 在負責跑機器人的機器上執行（由引擎的 install.sh 叫）：機器人的程式和 venv。cron 和 hook 由 plugins.py apply 照
# altention/core.plugin.json 寫。可重複執行。
set -euo pipefail
SAY="$(cd "$(dirname "$0")/.." && pwd)/altention/say.py"  # a sentence of the tables, in the installation's language; when python3 itself fails, the key and its fields as they are (nothing installs then anyway)
say() { python3 "$SAY" "$@" 2>/dev/null || echo "$*"; }
[ $# = 0 ] || { say steps.unknown_arg arg="$1"; exit 2; }
trap 'rc=$?; [ "$rc" = 0 ] && echo "ALT-STEP-OK dcbot"; exit $rc' EXIT  # install.sh looks for it: this script, not a stand-in, ran
# only this machine's engine may install (a worktree or a second clone would add every line again, start a
# second bot): altention/engine_id.py says so with ALT-ENGINE-OK, anything else (or a python3 that says nothing) stops
EID="$(python3 "$(cd "$(dirname "$0")/.." && pwd)/altention/engine_id.py" 2>&1)" || true
case "$EID" in "ALT-ENGINE-OK "*) ;; *) say steps.not_this_engine why="${EID:-$(say steps.engine_unknown)}"; exit 1 ;; esac
cd "$(dirname "$0")"
ROOT="$(pwd)"
# venv-make: begin (dcbot/tests/test_install_venv.py runs this block on its own)
# A venv whose pip does not run is made again (--clear): a first try that failed for want of python3-venv leaves
# one with bin/python and no pip, and every later run stopped at it until .venv was removed by hand.
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  python3 -m venv --clear .venv || { say dcinstall.venv_failed; exit 1; }
fi
# venv-make: end
.venv/bin/python -m pip install -q --upgrade pip >/dev/null
.venv/bin/python -m pip install -q -r requirements.txt
mkdir -p state && chmod 700 state  # what the bot keeps (channels, questions, logs): its owner's only (doctor: core.private-dirs)
# stop-flag: begin (ops/tests/test_apply.py runs this block on its own)
STOPPED=0
if [ -f state/stop ] && case "$(head -c 200 state/stop 2>/dev/null)" in "uninstalled by apply"*) true ;; *) false ;; esac; then
  rm -f state/stop  # left by uninstall.sh when the bot moved away: it has moved back
elif [ -e state/stop ]; then
  STOPPED=1  # someone stopped it (SUPERVISOR-RESCUE.md): never started behind their back
  say dcinstall.stopped
  echo "ALT-DCBOT-STOPPED"  # for ops/install.py (i18n 2b: never the words above)
fi
# stop-flag: end
TOKENF="$HOME/.config/altention/secrets/core/discord-token"  # C-110: the bot's token (bot/envfile.py)
ENVF="$HOME/.config/dcbot/env"  # COMPAT: machines whose bot settings are still in ~/.config/dcbot/env; read throughout 0.x, taken out before 1.0
HAVE_TOKEN=0
if [ -s "$TOKENF" ] || [ -s "$ENVF" ]; then HAVE_TOKEN=1; fi
if [ "$HAVE_TOKEN" = 0 ]; then
  say dcinstall.no_token path="$TOKENF" install="$(dirname "$ROOT")/install.sh"
fi
say dcinstall.installed
if [ -n "${ALT_NO_START:-}" ]; then
  say dcinstall.no_start
elif [ "$HAVE_TOKEN" = 1 ] && [ "$STOPPED" = 0 ]; then nohup /usr/bin/python3 supervisor.py >> state/supervisor.out 2>&1 & say dcinstall.started; fi
