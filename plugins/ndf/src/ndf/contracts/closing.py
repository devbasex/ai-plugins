"""GitHub の closing keywords の形（課題を閉じるキーワードと指し先）。

adapters（本文の課題の読み取り）と判断のモジュール（版上げの PR の変更点から閉じる行を外す。#4882）の両方が読むので、
最下層の contracts に置く。
"""

from __future__ import annotations

import re
from collections.abc import Callable

# GitHub の closing keywords（https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue）。
# 形は旧実装 plugins/ndf/scripts/lib/closing.py の CLOSING と同じ。語の後ろの `:` と空白は省いてよく（`Fix:#12`）、
# 指し先は `#番号`・`<所有者>/<リポジトリ>#番号`・課題の URL（`https://github.com/<所有者>/<リポジトリ>/issues/<番号>`）
CLOSING = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s*"
    r"(https?://github\.com/[\w.-]+/[\w.-]+/issues/\d+|[\w.-]+/[\w.-]+#\d+|#\d+)",
    re.IGNORECASE,
)

# Redmine のチケットの番号の前に置く記号。`#` の後が数字でないので、GitHub は参照（closing keywords の指し先も）と読まない（#7145）
TICKET_MARK = "#R"


def defuse(text: str, kept: Callable[[str], bool] = lambda ref: False) -> str:
    """closing keywords の語を外して参照だけを残す（`Fixes #12` → `#12`）。指し先 `kept(ref)` が真の組は残す。

    外した後に新しく語と参照が並ぶこと（`fix Fixes #1`）があるので、変わらなくなるまで繰り返す。"""
    while (got := CLOSING.sub(lambda m: m.group(0) if kept(m.group(1)) else m.group(1), text)) != text:
        text = got
    return text
