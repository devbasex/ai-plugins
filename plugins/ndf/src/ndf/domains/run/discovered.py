"""課題発見（`ndf discover`。#6576）が起票した Issue の見分け方と、`ndf run --report` と人への知らせの観点ごとの数（#6602）。

起票する側（`domains.queue.discover_run`）と数える側（`ndf run --report`）が同じ観点の名前・ラベル・本文の見出しを使うよう、ここに置く。
ラベルで数えるのは、題の言い換えや棚卸しの改題で数えられなくならないためである。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf import identity
from ndf.domains.backlog import issues_gh

if TYPE_CHECKING:
    from ndf.adapters.github import GitHub

# 観点 → 名前（Skill `issue-discovery` の `references/<観点>.md` が観点ごとの基準を持つ）
ASPECTS = {"design": "設計", "bug": "不具合", "nonfunctional": "非機能", "development": "開発"}
# 起票した Issue のラベル
LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: discovered"
# 起票した Issue の本文の、課題発見の章の見出し（観点の名前を埋める）
HEADING = "## 課題発見（ndf discover。観点: {name}）"
_HEADING = re.compile(re.escape(HEADING).replace(re.escape("{name}"), r"(\S+?)"))
# 人への知らせの、状態の名前
STATE_NAMES = {issues_gh.COMPLETED: "直った", issues_gh.NOT_PLANNED: "やらない", issues_gh.OPEN: "開いている"}


def read_counts(hub: GitHub) -> list[dict[str, Any]]:
    """ラベル `LABEL` の Issue（開いた・閉じたの全部）を読み、観点ごとの数と割合（`discovered_counts`）にする。読めなければ GitHub の例外。"""
    return discovered_counts(hub.pages(f"/repos/{hub.repo}/issues", {"state": "all", "labels": LABEL}))


def counts_line(counts: Sequence[Mapping[str, Any]]) -> str:
    """観点ごとの数と割合（`discovered_counts`）の、人への知らせの 1 行。起票の無い観点は数だけにする。"""
    parts = []
    for row in counts:
        rates = "・".join(f"{STATE_NAMES[s]} {row[s]}（{row[f'{s}_rate']:.0%}）" for s in issues_gh.STATES) if row["total"] else ""
        parts.append(f"{row['name']} {row['total']} 件" + (f"（{rates}）" if rates else ""))
    return f"課題発見が起票した Issue: {' / '.join(parts)}"


def discovered_counts(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """ラベル `LABEL` の Issue の行（REST の形）を、観点ごとの完了で閉じた・「やらない」で閉じた・開いている数と、`total` に対する割合にする。
    観点は本文の課題発見の章の見出しで見分け、見分けられない行は数えない。「やらない」（not planned）のほかの閉じ方は完了に数える。"""
    names = {name: key for key, name in ASPECTS.items()}
    counts = {key: Counter[str]() for key in ASPECTS}
    for row in rows:
        found = _HEADING.search(row["body"]) if row["body"] else None
        if found is None or found[1] not in names:
            continue
        counts[names[found[1]]][issues_gh.closed_state(row)] += 1
    out = []
    for key, got in counts.items():
        total = sum(got.values())
        shown: dict[str, Any] = {"aspect": key, "name": ASPECTS[key], "total": total}
        for state in issues_gh.STATES:
            shown[state] = got[state]
            shown[f"{state}_rate"] = round(got[state] / total, 3) if total else None
        out.append(shown)
    return out
