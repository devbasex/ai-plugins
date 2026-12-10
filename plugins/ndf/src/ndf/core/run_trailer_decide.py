"""スプリント PR の「通した工程」に書く実行の行を組み立て、読む（#4735 の決定 2・決定 4。詳細設計の「進捗記録・クリーンアップの記録」）。

行は対象の Issue・確認の表（要求仕様書 1 本につき 1 行）・実行を指す値・モードの 4 種類である。書くのは `ndf.progress.records`、
読むのはリリースの対応の記録で、層の決まりからどちらも読める `core` に形と語を置く。判断だけで、I/O を持たない。

```text
対象の Issue: #7 #9
確認の表: #7 issues/7/requirements.md
確認の表: #9 issues/9/requirements.md
実行: 5d1c9e0a44b7
モード: standard
```

Redmine のチケットを管理するリポジトリでは、番号を `redmine#<番号>` で書いて読む（引数 `prefix`。#5418 の受け入れ条件 21）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple, Optional

# 「通した工程」のセクションの見出し（`ndf.progress.records.PR_SECTION` もここを読む）
HEADING = "## 通した工程"
# 行の語。`run_lines` と `parse_trailer` がここを読む
TRAILER_WORDS = ("対象の Issue", "確認の表", "実行", "モード")
ISSUES, TABLE, RUN, MODE = TRAILER_WORDS
_LINE = re.compile(rf"^({'|'.join(map(re.escape, TRAILER_WORDS))}): ?(.*)$")


def _number(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(prefix)}#([1-9][0-9]*)$")


def _table(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(prefix)}#([1-9][0-9]*) (\S+)$")


class Trailer(NamedTuple):
    """「通した工程」の実行の行。`tables` は確認の表を持つ Issue と要求仕様書のパスの組。"""

    issues: tuple[int, ...]
    tables: tuple[tuple[int, str], ...]
    run: str
    mode: str


def run_lines(issues: Sequence[int], tables: Sequence[tuple[int, str]], run: str, mode: str, prefix: str = "") -> str:
    """「通した工程」の工程の行の前に置く、対象の Issue・確認の表・実行・モードの行（改行でつなぐ。末尾に改行を付けない）。

    番号は `{prefix}#<番号>` で書く（`redmine` なら `redmine#7`）。"""
    lines = [f"{ISSUES}: {' '.join(f'{prefix}#{n}' for n in issues)}"]
    lines += [f"{TABLE}: {prefix}#{issue} {path}" for issue, path in tables]
    lines += [f"{RUN}: {run}", f"{MODE}: {mode}"]
    return "\n".join(lines)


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

    番号は `run_lines` に渡したのと同じ `prefix` の形（`{prefix}#<番号>`）だけを読む。"""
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
