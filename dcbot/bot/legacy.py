"""The words of the bot's frames as versions before v0.8.0 wrote them (zh-TW), kept so that what they posted reads
back after the language or the table's words change (C-117 2a; instance docs/refactor/i18n-design.md, section A).
Only frames.py reads them, to know a message: never said to anybody. Frozen: a later change of wording goes into
the table of words (altention/locale/<language>/dcbot.json, "dcbot.frames.*"), never here; these go when no
message an old version wrote is to be read any more."""

UNKNOWN_COMMAND = "不認得"  # i18n: keep (how a dcremote of before v0.8.0 refuses a command it does not have: exit 1
# and "dcremote：不認得 <command>"; remote.unknown_command() reads it)

TYPED = {  # words the owner typed after a command before v0.8.0 ("!talklimit 關"): still taken (design D)
    "off": "關",  # i18n: keep
    "on": "開",  # i18n: keep
    "default": "預設",  # i18n: keep
}

FRAMES = {
    "from": "來自 {sender}",  # i18n: keep
    "part": "（{i}/{n}）",  # i18n: keep
    "updated": "更新於 {stamp}",  # i18n: keep
    "typed": "終端機那邊輸入",  # i18n: keep
    "you": "你",  # i18n: keep
    "too_long": "…（這一輪太長，後面還有 {n} 項沒有傳回來）",  # i18n: keep
    "more": "…（還有 {n} 字，對這則按 📋 接著看）",  # i18n: keep
    "working": "處理中…（{n} 秒）",  # i18n: keep
    "seconds": "{n} 秒",  # i18n: keep
    "background": "背景工作 {n} 個進行中",  # i18n: keep
    "archived": "📦 原分類：{category} · 封存於 {day}",  # i18n: keep
    "no_category": "（沒有分類）",  # i18n: keep
    "unknown_category": "（不明）",  # i18n: keep
}
