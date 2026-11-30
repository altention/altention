#!/usr/bin/env bash
# 只在「進度」那台機器上執行（由 install.sh 叫）：確認找得到 claude、準備狀態資料夾。cron 由 plugins.py apply 照 plugin.json 寫。
set -euo pipefail
SAY="$(cd "$(dirname "$0")/.." && pwd)/altention/say.py"  # a sentence of the tables, in the installation's language; when python3 itself fails, the key and its fields as they are (nothing installs then anyway)
say() { python3 "$SAY" "$@" 2>/dev/null || echo "$*"; }
[ $# = 0 ] || { say steps.unknown_arg arg="$1"; exit 2; }
trap 'rc=$?; [ "$rc" = 0 ] && echo "ALT-STEP-OK progress"; exit $rc' EXIT  # install.sh looks for it: this script, not a stand-in, ran
# only this machine's engine may install (a worktree or a second clone would add every line again, start a
# second bot): altention/engine_id.py says so with ALT-ENGINE-OK, anything else (or a python3 that says nothing) stops
EID="$(python3 "$(cd "$(dirname "$0")/.." && pwd)/altention/engine_id.py" 2>&1)" || true
case "$EID" in "ALT-ENGINE-OK "*) ;; *) say steps.not_this_engine why="${EID:-$(say steps.engine_unknown)}"; exit 1 ;; esac
HERE="$(cd "$(dirname "$0")" && pwd)"
CLAUDE_BIN="$(command -v claude || echo "$HOME/.local/bin/claude")"
[ -x "$CLAUDE_BIN" ] || { say --plugin "$HERE" progress.install_no_claude; exit 1; }
mkdir -p "$HOME/.cache/progress"
say --plugin "$HERE" progress.install_ready claude="$CLAUDE_BIN"
