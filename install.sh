#!/usr/bin/env bash
# 安裝總入口（階段 3a.9）：不互動，答案全部來自實例設定，每一步可以重跑。
#   ./install.sh            這台需要的全部（實例、連結、各插件的程式、排程和 hook）
#   ./install.sh --links    只做輕的部分（skill 連結、altention 指令、全域說明、記憶）
#   ./install.sh discord    接 Discord：在自己的終端機貼上機器人的 token（只從鍵盤讀，不經過 Claude），其他的自己查；
#                           寫好就接著跑 ./install.sh 的全部
# 每一步一行「狀態 代號 說明」；結束碼 0 成功、1 失敗、2 要你動手（todo 那幾行寫了做什麼）。
# 新機器：git clone <repo> ~/altention/engine（或把壓縮檔解到那裡），再跑 ~/altention/engine/install.sh discord（寫好 token 就接著安裝）
# 這裡只找 python3 和 git，其餘都在 ops/install.py。
HERE="$(cd "$(dirname "$0")" && pwd)"
# The two fail lines below come before a Python is known, so no table can be read: their words are here, in the
# language the system's locale says, chosen as ops/install.py guesses a new instance's (LC_ALL, LC_MESSAGES, LANG;
# ja, zh, anything else English). Their codes core.python and core.git say what is missing in any language.
LOC="${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}"
PY="$(command -v python3 2>/dev/null)"
V="$([ -n "$PY" ] && "$PY" -c 'import sys; print("ALT-PY %d %d" % sys.version_info[:2])' 2>/dev/null)"
case "$V" in
  "ALT-PY 3 "[89]|"ALT-PY 3 "[1-9][0-9]) ;;
  *) case "$LOC" in
       ja*) echo "fail core.python Python 3.8 以上が見つかりません（python3：${PY:-なし}${V:+、応答 $V}）。Python 3.8 以上をインストールしてから再実行してください" ;;  # i18n: keep (no Python yet)
       zh*) echo "fail core.python 找不到 Python 3.8 以上（python3 是 ${PY:-沒有}${V:+，回答 $V}）：先安裝 Python 3.8 以上再重跑" ;;  # i18n: keep (no Python yet)
       *) echo "fail core.python Python 3.8 or later was not found (python3: ${PY:-none}${V:+, said $V}): install Python 3.8 or later, then run it again" ;;
     esac; exit 1 ;;
esac
case "$(git --version 2>/dev/null)" in
  "git version "*) ;;
  *) case "$LOC" in
       ja*) echo "fail core.git git が見つかりません。git をインストールしてから再実行してください" ;;  # i18n: keep (no Python yet)
       zh*) echo "fail core.git 找不到 git：先安裝 git 再重跑" ;;  # i18n: keep (no Python yet)
       *) echo "fail core.git git was not found: install git, then run it again" ;;
     esac; exit 1 ;;
esac
exec "$PY" "$HERE/ops/install.py" "$@"
