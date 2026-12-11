"""変更要求の回数（状態の `gate_rejections` と `--gate-rejections`）の読み取りと、それを使う 2 つの呼び手の振る舞い
（I-001 の前に固定する）。`drive._plan` は計画の予備延長枠・状態への書き込み・名前のある区分の持ち越しを、
`drive_reuse.exhausted` は止まった区分の結果を返すか（HEAD を読む前の比較を含む）と、当て直した計画の予備延長枠を見る。
状態の値が整数でなければ（文字列・None・bool・小数）0 として数える。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.domains.crossreview import drive, drive_reuse, drive_tests, scope_decide
from ndf.domains.crossreview import rounds_decide as rd

CR = rd.CHANGES_REQUIRED
ABSENT = object()  # 状態に `gate_rejections` を置かない
NOT_INT = ["2", None, 2.5, True]


class _Journal:
    def pending(self, handed: Any) -> tuple[list, list]:
        return [], []


def _cfg(gate: int, reserve: int = 1, pool: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        round_pool=pool,
        max_rounds=1,
        extension_rounds=reserve,
        gate_rejections=gate,
        handed=(),
        settings=SimpleNamespace(limits_ignored=False),
    )


def _data(recorded: Any, rounds: Optional[list] = None) -> dict[str, Any]:
    data: dict[str, Any] = {"rounds": list(rounds or [])}
    if recorded is not ABSENT:
        data[rd.GATE_REJECTIONS] = recorded
    return data


@pytest.fixture
def saved(monkeypatch) -> list[dict[str, Any]]:
    """`_save` の呼び出しで、その時点の状態の写しを残す。前回の結果は返さない。"""
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(drive, "_save", lambda run: seen.append(dict(run.data)))
    monkeypatch.setattr(drive, "_reusable", lambda run: (False, False))
    return seen


def _plan(gate: int, recorded: Any, pool: str = "", reserve: int = 1) -> tuple[rd.RoundPlan, drive._Run]:
    run = drive._Run(
        cfg=_cfg(gate, reserve, pool), g=None, ref=None, data=_data(recorded), journal=_Journal(), warnings=[], process=[], history=[]
    )  # type: ignore[arg-type]
    return drive._plan(run), run


# --- drive._plan ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gate", "recorded", "rejections"),
    [(0, ABSENT, 0), (2, ABSENT, 2), (1, 3, 3), (3, 1, 3), (0, 0, 0), (2, 2, 2)],
)
def test_plan_counts_the_larger_of_the_option_and_the_record(saved: list, gate: int, recorded: Any, rejections: int) -> None:
    plan, run = _plan(gate, recorded, reserve=2)
    assert (plan.rejections, plan.reserve, plan.normal) == (rejections, 2 + rejections, 1)
    assert run.rejections is None


@pytest.mark.parametrize(("gate", "recorded"), [(2, ABSENT), (3, 1), (1, "5"), (1, None)])
def test_plan_writes_the_count_when_it_differs_from_the_record(saved: list, gate: int, recorded: Any) -> None:
    _, run = _plan(gate, recorded)
    assert run.data[rd.GATE_REJECTIONS] == gate
    assert [d[rd.GATE_REJECTIONS] for d in saved] == [gate]


@pytest.mark.parametrize(("gate", "recorded"), [(0, ABSENT), (1, 3), (2, 2), (0, 0)])
def test_plan_does_not_save_an_unchanged_or_zero_count(saved: list, gate: int, recorded: Any) -> None:
    _, run = _plan(gate, recorded)
    assert saved == []
    assert run.data.get(rd.GATE_REJECTIONS, ABSENT) == recorded


@pytest.mark.parametrize("recorded", NOT_INT)
def test_plan_reads_a_record_that_is_not_an_integer_as_zero(saved: list, recorded: Any) -> None:
    plan, run = _plan(0, recorded)
    assert (plan.rejections, plan.reserve) == (0, 1)
    assert saved == [] and run.data[rd.GATE_REJECTIONS] is recorded


@pytest.mark.parametrize(
    ("gate", "recorded", "carried"), [(2, ABSENT, 2), (2, 1, 2), (2, "5", 2), (2, 2, None), (1, 3, None), (0, ABSENT, None)]
)
def test_plan_in_a_named_pool_carries_a_new_count_without_writing(saved: list, gate: int, recorded: Any, carried: Optional[int]) -> None:
    """名前のある区分は予備延長枠へ足さず、状態へも書かない。増えた回数だけを新しいラウンドと一緒に書くために持つ（#5108 の決定 2）。"""
    plan, run = _plan(gate, recorded, pool="p1")
    assert (plan.rejections, plan.reserve) == (0, 1)
    assert saved == [] and run.data.get(rd.GATE_REJECTIONS, ABSENT) == recorded
    assert run.rejections == carried


def test_plan_after_a_rejection_on_recorded_rounds_starts_rejected(saved: list) -> None:
    rounds = [{"round": 1, "verdict": CR, rd.KIND: rd.NORMAL, rd.LAST: True, "head": "h1"}]
    run = drive._Run(cfg=_cfg(2), g=None, ref=None, data=_data(1, rounds), journal=_Journal(), warnings=[], process=[], history=[])  # type: ignore[arg-type]
    assert drive._plan(run).start is rd.Start.REJECTED
    run.data[rd.GATE_REJECTIONS] = "9"  # 整数でない記録は 0 なので、2 回は増えたとみなす
    assert drive._plan(run).start is rd.Start.REJECTED
    run.data[rd.GATE_REJECTIONS] = 2
    assert drive._plan(run).start is not rd.Start.REJECTED


# --- drive_reuse.exhausted -----------------------------------------------------------------------------------

# 区分 stopped で通常 1・延長 1 を使い切って止まった記録（修正はコミットを進めていない）
UNMOVED = {"commit": "h1", "advanced": False}


def _rows(stopped: str) -> list[dict[str, Any]]:
    common = {"verdict": CR, rd.LAST: True, rd.POOL: stopped}
    return [
        {"round": 1, rd.KIND: rd.NORMAL, "head": "h1", "fix": dict(UNMOVED), **common},
        {"round": 2, rd.KIND: rd.EXTENSION, rd.EXTENDED: rd.CRITICAL_FIXED, "head": "h1", "fix": dict(UNMOVED), **common},
    ]


class _Git:
    def __init__(self) -> None:
        self.reads = 0

    def rev_parse(self, ref: str) -> str:
        self.reads += 1
        return "h1"


def _exhausted(monkeypatch, gate: int, recorded: Any, stopped: str = "pa") -> tuple[Optional[drive_reuse.Exhausted], SimpleNamespace]:
    monkeypatch.setattr(drive_tests, "test_settings", lambda run: "d0")
    monkeypatch.setattr(scope_decide, "same_conditions", lambda *a, **k: True)
    run = SimpleNamespace(cfg=_cfg(gate), data=_data(recorded, _rows(stopped)), journal=_Journal(), g=_Git(), warnings=[])
    return drive_reuse.exhausted(run, "pb", None, lambda head: None), run


@pytest.mark.parametrize(("gate", "recorded"), [(0, ABSENT), (0, 0), (1, 1), (1, 3), (0, "2"), (0, None)])
def test_exhausted_returns_the_stop_when_no_rejection_is_new(monkeypatch, gate: int, recorded: Any) -> None:
    spent, run = _exhausted(monkeypatch, gate, recorded)
    assert spent is not None and spent.pool == "pa" and spent.head == "h1"
    assert (spent.plan.rejections, spent.plan.reserve) == (0, 1)
    assert run.g.reads == 1 and run.warnings == []
    assert run.data.get(rd.GATE_REJECTIONS, ABSENT) == recorded  # 状態へは書かない


@pytest.mark.parametrize(("gate", "recorded"), [(1, ABSENT), (2, 1), (1, "5"), (1, None), (1, 2.5), (1, True)])
def test_exhausted_runs_again_on_a_new_rejection_before_reading_the_head(monkeypatch, gate: int, recorded: Any) -> None:
    """整数でない記録は 0 なので、`--gate-rejections` が 1 以上なら増えたとみなす。"""
    spent, run = _exhausted(monkeypatch, gate, recorded)
    assert spent is None and run.g.reads == 0 and run.warnings == []


@pytest.mark.parametrize(("gate", "recorded", "reserve"), [(0, ABSENT, 1), (0, "3", 1), (0, None, 1)])
def test_exhausted_in_an_unnamed_stopped_pool_counts_the_record_in_the_reserve(monkeypatch, gate: int, recorded: Any, reserve: int) -> None:
    """止まった区分の名前が空のときは、当て直した計画に変更要求の回数を足す（整数でない記録は 0）。"""
    spent, _ = _exhausted(monkeypatch, gate, recorded, stopped="")
    assert spent is not None and (spent.plan.rejections, spent.plan.reserve) == (0, reserve)


@pytest.mark.parametrize("recorded", [1, 3])
def test_exhausted_in_an_unnamed_stopped_pool_with_a_recorded_rejection_has_a_round_left(monkeypatch, recorded: int) -> None:
    """記録した変更要求の分だけ予備延長枠が増えて次のラウンドが残るので、HEAD を読まずに回し直す（`spent_plan` が None）。"""
    spent, run = _exhausted(monkeypatch, 0, recorded, stopped="")
    assert spent is None and run.g.reads == 0 and run.warnings == []
    assert run.data[rd.GATE_REJECTIONS] == recorded
