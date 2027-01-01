"""提案の台帳（#7960）: どの PC からも同じに読め、読んだときのままのときだけ書け、状態の記録は足すだけで消えない。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import git_sandbox
import pytest
from ndf.domains.queue import proposal_ledger as pl

ASKED = {"state": pl.State.ASKED, "at": "2026-12-30T00:00:00+00:00", "reason": None}
DECLINED = {"state": pl.State.DECLINED, "at": "2026-12-31T00:00:00+00:00", "reason": "使う人がいる"}
ONE = pl.Proposal("p1", "remove|画面", "画面を消す", "remove", {"head": "減っていく"}, {"metric": "usd_median"}, [ASKED])


@pytest.fixture
def clones(tmp_path: Path) -> tuple[Path, Path]:
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    for name in ("one", "two"):
        git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", name)
    return tmp_path / "one", tmp_path / "two"


def test_片方の_PC_が足した状態を_もう片方が読む(clones: tuple[Path, Path]) -> None:
    one, two = clones
    assert pl.read_ledger(one) == pl.Ledger()
    first = pl.write_ledger(one, pl.Ledger(), [ONE])
    assert first is not None and pl.read_ledger(two) == first
    second = pl.write_ledger(two, first, [replace(ONE, events=[ASKED, DECLINED])])
    assert pl.read_ledger(one) == second
    (declined,) = pl.read_ledger(one).in_state(pl.State.DECLINED)
    assert (declined.reason, declined.events[0]) == ("使う人がいる", ASKED)


def test_同じ提案の台帳を読んだ_2_つのうち_書けるのは_1_つだけ(clones: tuple[Path, Path]) -> None:
    one, two = clones
    seen = pl.read_ledger(two)
    assert pl.write_ledger(one, seen, [ONE]) is not None
    assert pl.write_ledger(two, seen, [replace(ONE, id="p2")]) is None
    assert [p.id for p in pl.read_ledger(two).proposals] == ["p1"]


@pytest.mark.parametrize("rows", [[], [replace(ONE, events=[DECLINED])], [replace(ONE, events=[])]])
def test_提案か状態の記録を消すか変える書き込みを断る(clones: tuple[Path, Path], rows: list[pl.Proposal]) -> None:
    with pytest.raises(ValueError, match="p1"):
        pl.write_ledger(clones[0], pl.Ledger("c1", (ONE,)), rows)
