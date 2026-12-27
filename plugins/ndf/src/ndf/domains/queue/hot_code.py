"""健全さの見張りの見るもののうち、コードのファイルごとに数えるもの（#7203）の材料: 直近の期間に衝突した Issue の数と、変えた PR の数。

数え方と期間は、衝突しやすい文書の切り替え（`doc_split_world`）と同じである。衝突の記録はこのマシンの clone のものだけなので、
ほかのマシンで流した Issue は数えない。次のものは数えない。

- 文書: 断片に分ける仕組み（`doc_split`）が扱う。同じ文書を 2 つの見張りで起票しない
- 設定の `workflow.regenerate` のコマンドで作り直すファイル: 衝突しても AI を呼ばずに解ける
- ベースブランチの先頭に無いファイル: もう直せない
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

from ndf.adapters import git_untracked
from ndf.contracts import facts, limits
from ndf.core import json_pointer, places
from ndf.domains.queue import debt_run, doc_split_world
from ndf.domains.queue.health import MOST_PARTS, Asked, Reading, named_lines
from ndf.domains.release.record_decide import glob_matches
from ndf.domains.run import destination, lock, record, regenerate

# 文書の拡張子（`doc_split_world` が選ぶ文書）
DOCUMENT = ".md"


class HotCode(NamedTuple):
    """コードのファイルごとの、直近の期間に衝突した Issue の数と、変えた PR の数。"""

    conflicts: Counter[str]
    pulls: Counter[str]


def count_hot(main: Path) -> HotCode:
    """ベースブランチの先頭にあるコードのファイルごとに数える。"""
    base, seconds = debt_run.patrol_base(main), limits.seconds(doc_split_world.POLICY)
    made = [p for row in json_pointer.value_of(destination.project_at(main, base.head), regenerate.REGENERATE, []) for p in row["paths"]]
    endings = tuple(e for row in facts.rows("languages") for e in row["extensions"] if e != DOCUMENT)
    tracked = set(git_untracked.tracked_files(base.git, base.head))

    def only_code(counts: Mapping[str, int]) -> Counter[str]:
        return Counter(
            {p: n for p, n in counts.items() if p in tracked and p.endswith(endings) and not any(glob_matches(g, p) for g in made)}
        )

    records = record.read_all(places.resolve("ndf-run", main))
    return HotCode(
        only_code(doc_split_world.conflict_counts(records, seconds)), only_code(doc_split_world.pull_counts(base.git, base.head, seconds))
    )


def reading_of(asked: Asked, counts_of: Callable[[HotCode], Counter[str]], what: str) -> Reading:
    """数えた結果から `counts_of` で選んだ数が、境の値 `least` 以上のファイルの数。内訳には、境に届かないものも含めて多い順に並べる。"""
    hot = count_hot(asked.main)
    counts = counts_of(hot)
    order = sorted(counts, key=lambda p: (-counts[p], p))
    over = [p for p in order if counts[p] >= asked.least]
    days = limits.seconds(doc_split_world.POLICY) / doc_split_world.DAY
    return Reading(
        len(over),
        (
            f"直近 {days:g} 日。衝突はマシン {lock.machine()} の記録、変えた PR はベースブランチの履歴で数えた",
            *named_lines([f"`{p}`: 衝突した Issue {hot.conflicts[p]} 件・変えた PR {hot.pulls[p]} 本" for p in over]),
        ),
        parts={f"`{p}` {what}": counts[p] for p in order[:MOST_PARTS]},
    )
