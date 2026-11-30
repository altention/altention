#!/usr/bin/env bash
# 只在「用量統計」那台機器上執行（由 install.sh 叫）：裝好 node + ccusage 和畫圖用的 matplotlib。cron 由 plugins.py apply 照 plugin.json 寫。
# 沒設 plugins.usage.sources 時只統計這台；在那裡列出的其他機器，也要各在那台跑一次 usage/install-node.sh。
set -euo pipefail
SAY="$(cd "$(dirname "$0")/.." && pwd)/altention/say.py"  # a sentence of the tables, in the installation's language; when python3 itself fails, the key and its fields as they are (nothing installs then anyway)
say() { python3 "$SAY" "$@" 2>/dev/null || echo "$*"; }
[ $# = 0 ] || { say steps.unknown_arg arg="$1"; exit 2; }
trap 'rc=$?; [ "$rc" = 0 ] && echo "ALT-STEP-OK usage"; exit $rc' EXIT  # install.sh looks for it: this script, not a stand-in, ran
# only this machine's engine may install (a worktree or a second clone would add every line again, start a
# second bot): altention/engine_id.py says so with ALT-ENGINE-OK, anything else (or a python3 that says nothing) stops
EID="$(python3 "$(cd "$(dirname "$0")/.." && pwd)/altention/engine_id.py" 2>&1)" || true
case "$EID" in "ALT-ENGINE-OK "*) ;; *) say steps.not_this_engine why="${EID:-$(say steps.engine_unknown)}"; exit 1 ;; esac
HERE="$(cd "$(dirname "$0")" && pwd)"
"$HERE/install-node.sh" | sed 's/^/  /'
V="$HOME/.local/share/usage/venv"  # matplotlib for the charts
mkdir -p "$HOME/.local/share/usage" && chmod 700 "$HOME/.local/share/usage"  # private in plugin.json
if [ ! -x "$V/bin/python" ]; then python3 -m venv "$V"; fi
"$V/bin/python" -c "import matplotlib" 2>/dev/null || "$V/bin/pip" install -q matplotlib
mkdir -p "$HOME/.cache"
say --plugin "$HERE" usage.install_ready
