#!/usr/bin/env python3
"""ほかのリポジトリで NDF がどう使われたかを、GitHub の検索の件数で数える（#8192）。

    python3 scripts/count-outside-usage.py <owner/repo>...

`.ndf/project.json` の `materials.needs.usage` から、`ndf discover --aspect vision` が材料を集めるたびに呼ぶ。期間は環境変数
`NDF_USAGE_DAYS`（無ければ 90）日で、その間に作られた PR と Issue を数える。

**読むだけで、件数しか受け取らない。** 題・本文・利用者の名前は `gh` の出力の時点で落とす。1 つでも数えられなければ、
欠けた表を出さずに落ちる（足りない材料として提案に載る）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

DEFAULT_DAYS = 90
# 数えるもの → GitHub の検索の絞り。`ndf run` の作業ブランチは `run/<番号>`、不具合は ai-plugins のラベル `<リポジトリ名>-needs` で見分ける
COUNTS = {
    "進めた PR": "repo:{repo} is:pr head:run/",
    "うちマージ済み": "repo:{repo} is:pr is:merged head:run/",
    "止まった Issue": 'repo:{repo} is:issue label:"ndf: waiting"',
    "うち今も開いている": 'repo:{repo} is:issue is:open label:"ndf: waiting"',
    "NDF への不具合": "repo:devbasex/ai-plugins is:issue label:bug label:{name}-needs",
}


def count(query: str) -> int:
    """検索 `query` に当たる件数。検索が途中で打ち切られた件数は使わない。"""
    argv = ["gh", "api", "-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=1"]
    argv += ["--jq", 'if .incomplete_results then error("検索が途中で打ち切られた") else .total_count end']
    return int(subprocess.run(argv, stdout=subprocess.PIPE, text=True, check=True).stdout)


def main(repos: list[str]) -> int:
    if not repos:
        print("数えるリポジトリ（owner/repo）を 1 つ以上渡す", file=sys.stderr)
        return 2
    days = int(os.environ.get("NDF_USAGE_DAYS") or DEFAULT_DAYS)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows = [
            [repo, *(str(count(f"{query.format(repo=repo, name=repo.split('/')[-1])} created:>={since}")) for query in COUNTS.values())]
            for repo in repos
        ]
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"GitHub の件数を数えられない: {exc}", file=sys.stderr)
        return 1
    print(
        f"{since} から（直近 {days} 日）に作られた件数。止まった Issue は、人の回答か条件を待つラベルが今も付くもので、外れたものは含まない"
    )
    print(f"| リポジトリ | {' | '.join(COUNTS)} |\n| --- |{' ---: |' * len(COUNTS)}")
    for row in rows:
        print(f"| {' | '.join(row)} |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
