"""費用の見張り（#7275）の起票とコメントの文から、額・アカウント・資源の識別子を伏せる。文は公開の Issue に載る。

AI の回答や測った根拠に混じっても残らないよう、書き込む直前に `without_identifiers` を 1 回通す。形で見分けられない名前（登録したアカウントの
名前・マシンの名前）は `names` で、測る側が知っている資源の名前は `resources` で渡す。割合・件数・GitHub の Issue と PR の番号・ファイルの場所は残す。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ndf.adapters.run_log import redact_output

AMOUNT, ACCOUNT, RESOURCE = "（伏せた額）", "（伏せたアカウント）", "（伏せた識別子）"
_NUMBER = r"\d[\d,.]*"
_CODES = r"USD|JPY|EUR|GBP"
# 上から順に伏せる（資源の識別子の中のアカウントの番号を、先に分けて伏せない）
_RULES = tuple(
    (re.compile(pattern, re.IGNORECASE | re.ASCII), shown)
    for pattern, shown in (
        (r"\barn:[\w-]+:[^\s`'\"）)、。]+", RESOURCE),
        (r"\b(?:https?|s3|gs|postgres(?:ql)?|mysql|redis)://(?!github\.com/)[^\s`'\"）)、。]+", RESOURCE),
        (r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", ACCOUNT),
        (
            r"\b[\w.-]+\.(?:amazonaws\.com|googleapis\.com|gserviceaccount\.com|run\.app|azure\.com|windows\.net|cloudfront\.net)\b",
            RESOURCE,
        ),
        (r"\bprojects/[\w-]+(?:/[\w.-]+)*", RESOURCE),
        (r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", RESOURCE),
        (r"\b[a-z]{1,8}-(?=[0-9a-f]*\d)[0-9a-f]{8,17}\b", RESOURCE),
        (r"\b\d{1,3}(?:\.\d{1,3}){3}\b", RESOURCE),
        (r"(?<![\w#-])(?:\d{12}|\d{4}-\d{4}-\d{4})(?![\w-])", ACCOUNT),
        (rf"(?:US)?[$＄¥￥€£]\s?{_NUMBER}(?:\s?[万億KM](?![\w]))?", AMOUNT),
        (rf"\b(?:{_CODES})\s?{_NUMBER}", AMOUNT),
        (rf"{_NUMBER}\s?[万億]?\s?(?:(?:{_CODES})\b|円|ドル|ユーロ)", AMOUNT),
    )
)


def without_identifiers(text: str, names: Iterable[str] = (), resources: Iterable[str] = ()) -> str:
    """`text` の秘密・額・アカウント・資源の識別子を伏せた文。`names` と `resources` は、形で見分けられないアカウントとマシンの名前・資源の名前。"""
    text = redact_output(text)
    hidden = {**dict.fromkeys(names, ACCOUNT), **dict.fromkeys(resources, RESOURCE)}
    for name in sorted(filter(None, hidden), key=len, reverse=True):
        text = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", hidden[name], text, flags=re.ASCII)
    for pattern, shown in _RULES:
        text = pattern.sub(shown, text)
    return text
