"""サブリポジトリの巡回の記録（#7256）: 同じサブリポジトリを持つ 2 つの計画が前回の時期を共有し、同じ巡回を重ねない。

保存先は bare のリポジトリで、2 つの計画はそれぞれの clone で表す。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import git_sandbox
import pytest
from ndf.domains.queue import patrol_record
from ndf.domains.run import ref_notes

T0 = datetime(2026, 12, 26, tzinfo=timezone.utc)
KIND = "discover"


@pytest.fixture
def clones(tmp_path: Path) -> tuple[Path, Path]:
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    for name in ("one", "two"):
        git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", name)
    return tmp_path / "one", tmp_path / "two"


def test_同じ記録を読んだ_2_つの計画のうち_始められるのは_1_つだけ(clones: tuple[Path, Path]) -> None:
    one, two = clones
    seen_one, seen_two = patrol_record.read_patrol(one, KIND), patrol_record.read_patrol(two, KIND)
    assert seen_one is None and seen_two is None
    mine = patrol_record.claim_patrol(one, KIND, seen_one, 60, T0)
    assert mine is not None
    assert patrol_record.claim_patrol(two, KIND, seen_two, 60, T0) is None
    assert patrol_record.read_patrol(two, KIND) == mine and mine.at == T0.isoformat()  # 前回の時期は両方から同じに読める
    assert patrol_record.read_patrol(two, "health") is None  # ほかの種類は別に数える


def test_流している間は始められず_終われば見たコミットを引き継いで始められる(clones: tuple[Path, Path]) -> None:
    one, two = clones
    mine = patrol_record.claim_patrol(one, KIND, None, 60, T0)
    assert mine is not None
    assert patrol_record.claim_patrol(two, KIND, patrol_record.read_patrol(two, KIND), 60, T0 + timedelta(seconds=59)) is None
    patrol_record.end_patrol(one, KIND, mine, "c1")
    again = patrol_record.claim_patrol(two, KIND, patrol_record.read_patrol(two, KIND), 60, T0 + timedelta(seconds=59))
    assert again is not None and again.commit == "c1"
    patrol_record.end_patrol(two, KIND, again)  # 失敗した巡回は、前に見たコミットを残す
    after = patrol_record.read_patrol(one, KIND)
    assert after is not None and (after.commit, after.at, after.until) == ("c1", again.at, None)


def test_落ちた巡回は期限が過ぎれば始められ_遅れて終わった巡回は新しい記録を消さない(clones: tuple[Path, Path]) -> None:
    one, two = clones
    mine = patrol_record.claim_patrol(one, KIND, None, 60, T0)
    assert mine is not None
    taken = patrol_record.claim_patrol(two, KIND, patrol_record.read_patrol(two, KIND), 60, T0 + timedelta(seconds=60))
    assert taken is not None
    patrol_record.end_patrol(one, KIND, mine, "old")
    assert patrol_record.read_patrol(one, KIND) == taken


def test_書けない理由がほかの計画でなければ_始めたことにせず理由を知らせる(clones: tuple[Path, Path], tmp_path: Path) -> None:
    hook = tmp_path / "origin.git/hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(ref_notes.NoteError, match="書けない"):
        patrol_record.claim_patrol(clones[0], KIND, None, 60, T0)
