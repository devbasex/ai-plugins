"""`ndf run` が作った開いている PR の上限（#6979）: 上限に達したリポジトリでは、キューから新しい Issue を始めない。

マージの工程で CI とマージを待つ `ndf run` はスロットを返すので（#6641）、スロットの数だけではマージが詰まっても新しい実装が始まり、
開いている PR が増えて互いに衝突する。そこで GitHub の開いている PR を数え、リポジトリの設定の `queue.open_pulls`（既定 6）に達したら、
キューから新しい Issue を始めない。このマシンで流していてまだ PR を出していない `ndf run` も上限に数える。GitHub から数えるのは:

- head が `run/<Issue の番号>` の、このリポジトリの開いている PR。どのマシンの `ndf run` が作ったものも GitHub から読むので数える
- CI・マージ・衝突の解消を待つものを含む
- 人の承認だけを待つ PR（`ndf run` が下書きにしたマーカーのラベル `ndf: drafted` のある下書き。#6300・#6361）は数えない。
  数えると、承認が遅れたときに開発全体が止まる

上限の間も、空いたスロットは衝突の解消と CI の失敗の直しに先に渡し（`starts.GIVE_SLOT`）、デフォルトブランチを直す Issue と
人が急ぎと指定した Issue（`merge-first`）は始める（`starts.plan_starts`）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from ndf.domains.run.issues import DRAFTED_LABEL

# リポジトリの設定（`queue`）のキーと、計画のリポジトリの項目（`{"limit": 上限, "pulls": [{"pr", "issue"}]}`。まだ読めていなければ None）
KEY = "open_pulls"
# `ndf run` の作業ブランチ（`steps.prepare`）
_BRANCH = re.compile(r"^run/(\d+)$")


def run_pulls(rows: Iterable[Mapping[str, Any]], repo: str) -> list[dict[str, int]]:
    """GitHub の REST の開いている PR の行 `rows` のうち、上限に数えるもの（PR と Issue の番号。PR の番号の順）。`repo` は `owner/name`。"""
    out = []
    for row in rows:
        head = row["head"]
        got = _BRANCH.match(str(head["ref"]))
        # 版上げ・人のブランチ・消えたフォーク・フォークは数えない
        if got is None or head["repo"] is None or head["repo"]["full_name"] != repo:
            continue
        if row["draft"] and DRAFTED_LABEL in {label["name"] for label in row["labels"]}:  # 人の承認だけを待つ
            continue
        out.append({"pr": int(row["number"]), "issue": int(got[1])})
    return sorted(out, key=lambda p: p["pr"])


class OpenPullsOps:
    """開いている PR の上限の外の口（`world.World` が持つ）。"""

    def open_pulls(self: Any, main: str) -> dict[str, Any]:
        """`ndf run` が作った開いている PR（ほかのマシンのものを含む）と、リポジトリの設定の上限（計画の項目 `KEY` の形）。"""
        hub = self._hub(main)
        rows = hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"})
        return {"limit": int(self.limits(main)[KEY]), "pulls": run_pulls(rows, hub.repo)}


def room(entry: Mapping[str, Any]) -> Optional[int]:
    """リポジトリのキューから、あと何件の新しい Issue を始めてよいか。上限から開いている PR と、このマシンで流していてまだ PR の無い
    `ndf run` を引く（始めたばかりの実行の PR を数え漏らして上限を超えない）。まだ読めていなければ None（止めない）。"""
    found = entry.get(KEY)
    if found is None:
        return None
    with_pull = {p["issue"] for p in found["pulls"]}
    return int(found["limit"]) - len(found["pulls"]) - len([n for n in entry["running"] if n not in with_pull])


def full(entry: Mapping[str, Any]) -> bool:
    """リポジトリの開いている PR が上限に達し、キューから新しい Issue を始めないか（`room` が 0 以下）。"""
    left = room(entry)
    return left is not None and left <= 0
