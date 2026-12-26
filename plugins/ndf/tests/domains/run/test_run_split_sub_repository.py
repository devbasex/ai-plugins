"""サブリポジトリ（個人設定 `queue.sub_repository`）で分けた残りの Issue は、元の Issue の必要な理由を写し、流してよい範囲へ入る（#7104）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.domains.run import need_reason, start_conditions

from .test_run_split_waiters import FIRST, LAST, Splits, _split

NEEDS = "必要な理由: devbasex/nd-factory#2194"


def _local(repo: Path, **queue: object) -> None:
    (repo / ".ndf/settings.local.json").write_text(json.dumps({"version": 1, "queue": queue}), encoding="utf-8")


@pytest.mark.parametrize(("origin", "reason"), [(NEEDS, "devbasex/nd-factory#2194"), ("理由の行が無い", "要望（流した #7 から）")])
def test_サブで分けた残りは_元の理由を写し_範囲のラベルが付く(repo: Path, origin: str, reason: str) -> None:
    _local(repo, sub_repository=True, scope="label:needs")
    outside = Splits(repo)
    outside.hub.rows["o/r", 7]["body"] = origin
    _split(repo, outside)
    for number in (FIRST, LAST):
        row = outside.hub.rows["o/r", number]
        assert need_reason.reason_of(row["body"]) == reason and "needs" in row["labels"]
        assert start_conditions.read_conditions(row["body"])  # 着手の条件の章と並ぶ


def test_サブでなければ_範囲を決めていても理由もラベルも付けない(repo: Path) -> None:
    _local(repo, scope="label:needs")
    outside = Splits(repo)
    outside.hub.rows["o/r", 7]["body"] = NEEDS
    _split(repo, outside)
    row = outside.hub.rows["o/r", FIRST]
    assert need_reason.reason_of(row["body"]) is None and "needs" not in row["labels"]
