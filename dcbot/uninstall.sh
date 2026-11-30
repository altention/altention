#!/usr/bin/env bash
# 停止機器人（搬到別台機器時，由 ops/apply.py 在舊機器上呼叫）。cron 那兩行之後由 plugins.py apply 拿掉；
# 全域 hook 每台都要，不拿。
SAY="$(cd "$(dirname "$0")/.." && pwd)/altention/say.py"  # a sentence of the tables, in the installation's language; when python3 itself fails, the key and its fields as they are (nothing installs then anyway)
say() { python3 "$SAY" "$@" 2>/dev/null || echo "$*"; }
[ $# = 0 ] || { say steps.unknown_arg arg="$1"; exit 2; }
trap 'rc=$?; [ "$rc" = 0 ] && echo "ALT-STEP-OK dcbot-uninstall"; exit $rc' EXIT  # ops/apply.py looks for it: this script, not a stand-in, ran
# only this machine's engine may install (a worktree or a second clone would add every line again, start a
# second bot): altention/engine_id.py says so with ALT-ENGINE-OK, anything else (or a python3 that says nothing) stops
EID="$(python3 "$(cd "$(dirname "$0")/.." && pwd)/altention/engine_id.py" 2>&1)" || true
case "$EID" in "ALT-ENGINE-OK "*) ;; *) say steps.not_this_engine why="${EID:-$(say steps.engine_unknown)}"; exit 1 ;; esac
cd "$(dirname "$0")"
# state/stop 裡寫明是搬走時放的：機器人之後搬回來，apply 認得這種 stop 才會刪掉並啟動（人手動放的空檔不動）
mkdir -p state && printf 'uninstalled by apply %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" > state/stop || { say dcinstall.stop_write_failed; exit 1; }
for f in state/bot.pid state/supervisor.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null || true; done
say dcinstall.uninstalled
