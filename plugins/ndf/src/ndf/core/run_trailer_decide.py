"""スプリント PR の「通した工程」に書く実行の行を組み立て、読む（#4735 の決定 2・決定 4。詳細設計の「進捗記録・クリーンアップの記録」）。

行は対象の Issue・確認の表（要求仕様書 1 本につき 1 行）・実行を指す値・モードの 4 種類である。書いたのは 11 系の
工程で、12 系はリリースの対応の記録が、前に書かれた行を読むだけである。判断だけで、I/O を持たない。

```text
対象の Issue: #7 #9
確認の表: #7 issues/7/requirements.md
確認の表: #9 issues/9/requirements.md
実行: 5d1c9e0a44b7
モード: standard
```

Redmine のチケットを管理するリポジトリでは、番号を `#R<番号>` か前の形の `redmine#<番号>` で読む（引数 `prefix`。#5418 の受け入れ条件 21・#7145）。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf.core import tracker

# 「通した工程」のセクションの見出し
HEADING = "## 通した工程"
# 行の語。`parse_trailer` がここを読む
TRAILER_WORDS = ("対象の Issue", "確認の表", "実行", "モード")
ISSUES, TABLE, RUN, MODE = TRAILER_WORDS
_LINE = re.compile(rf"^({'|'.join(map(re.escape, TRAILER_WORDS))}): ?(.*)$")


def _number(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^{tracker.ref_forms(prefix)}([1-9][0-9]*)$")


def _table(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^{tracker.ref_forms(prefix)}([1-9][0-9]*) (\S+)$")


class Trailer(NamedTuple):
    """「通した工程」の実行の行。`tables` は確認の表を持つ Issue と要求仕様書のパスの組。"""

    issues: tuple[int, ...]
    tables: tuple[tuple[int, str], ...]
    run: str
    mode: str


def _section_lines(body: str) -> list[str]:
    """本文の「通した工程」のセクションの行（見出しの次から、次の見出しかコメントの行の前まで）。無ければ空。"""
    lines = body.splitlines()
    if HEADING not in lines:
        return []
    rest = lines[lines.index(HEADING) + 1 :]
    end = next((i for i, line in enumerate(rest) if line.startswith(("## ", "<!--"))), len(rest))
    return rest[:end]


def parse_trailer(body: str, prefix: str = "") -> Optional[Trailer]:
    """PR の本文の「通した工程」から実行の行を読む。対象の Issue・実行・モードの行が無いか、値の形が違えば None。

    番号は `prefix` の種類の形（`tracker.ref_forms`）だけを読む。"""
    found: dict[str, list[str]] = {word: [] for word in TRAILER_WORDS}
    for line in _section_lines(body):
        m = _LINE.match(line)
        if m:
            found[m.group(1)].append(m.group(2).strip())
    if any(len(found[word]) != 1 for word in (ISSUES, RUN, MODE)):
        return None
    number, table = _number(prefix), _table(prefix)
    numbers = [number.match(x) for x in found[ISSUES][0].split()]
    tables = [table.match(x) for x in found[TABLE]]
    if not numbers or not all(numbers) or not all(tables) or not found[RUN][0]:
        return None
    return Trailer(
        tuple(int(m.group(1)) for m in numbers if m),
        tuple((int(m.group(1)), m.group(2)) for m in tables if m),
        found[RUN][0],
        found[MODE][0],
    )
