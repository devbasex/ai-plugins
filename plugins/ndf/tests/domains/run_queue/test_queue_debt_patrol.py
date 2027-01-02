"""`ndf supervisor` の巡回が負債を測る（#6685）: 前に測ってからベースブランチへのマージが決めた本数に達するか、決めた日数がたち、測る範囲の
コードが変わっていれば、測りの子プロセスを 1 本起動する。終わった回が起票か追記した Issue は流してよい範囲へ入れ、判断へ渡す。契機の本数と日数は
`ndf settings` で変え、書かなければフェーズごとの既定。外の口（`World`）は偽物に差し替える。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.domains.queue import debt_patrol, events, plan, shape
from ndf.domains.queue.scope import INSIDE
from ndf.domains.run.debt_audit import Ledger
from ndf.domains.settings import write

from .test_queue_discover import set_ranks
from .test_queue_filed import _labeled
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

TIMING = debt_patrol.Timing(merged_pulls=10, days=2)
ISSUE = "https://github.com/o/r/issues/88"
FILED = {"since": "a1b2c3", "head": "0f9e8d", "exceeded": ["重複の塊が +14 個（上限 10 個）"], "filed": [ISSUE], "error": None,
         "summary": "main の a1b2c3 から 0f9e8d までの負債を測り、上限を超えた"}  # fmt: skip


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


class Patrolling(Fake):
    """負債の測りの記録・契機・マージの数・コードの変更の量を持ち、測りの起動と結果を記録する外の口。`active` の間は測りが動いている。"""

    def __init__(self, answers: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(answers or [answer() for _ in range(4)])
        self.timing, self.merged, self.changed = TIMING, 0, 5
        self.record: Optional[dict[str, Any]] = {"commit": "a1b2c3", "at": _ago(0.5), "trigger": "release", "issue": None}
        self.active, self.result = False, dict(FILED)

    def debt_timing(self, main: str) -> debt_patrol.Timing:
        return self.timing

    def debt_record(self, main: str) -> Optional[dict[str, Any]]:
        return self.record

    def debt_merged(self, main: str, at: str) -> int:
        assert self.record is not None and at == self.record["at"]  # 前に測った時刻からのマージを数える
        return self.merged

    def debt_lines(self, main: str, since: str) -> int:
        assert self.record is not None and since == self.record["commit"]  # 前に測ったコミットからの変更を見る
        return self.changed

    def touch_debt_record(self, main: str) -> None:
        assert self.record is not None
        self.record = {**self.record, "at": _ago(0)}

    def debt_running(self, main: str) -> bool:
        return self.active

    def debt_patrol(self, main: str, trigger: str) -> None:
        self.calls.append(("debt", trigger))
        self.active = True

    def debt_result(self, main: str) -> dict[str, Any]:
        return dict(self.result)

    def head(self, main: str) -> str:
        return "c1"

    def stocktaking(self, main: str) -> bool:
        return any(c[0] == "stocktake" for c in self.calls)

    def stocktake(self, main: str, since: str, ranks: Sequence[int] = ()) -> None:
        self.calls.append(("stocktake", since, tuple(ranks)))

    def launched(self) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == "debt"]


def _observe(world: Patrolling) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    return state, entry, debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]


# --- 契機 ----------------------------------


@pytest.mark.parametrize(("merged", "launched"), [(9, []), (10, [("debt", "マージ 10 本")])])
def test_バージョンを出さずにマージが決めた本数に達すると測りを起動し_届かなければ起動しない(merged: int, launched: list) -> None:
    world = Patrolling()
    world.merged = merged
    _observe(world)
    assert world.launched() == launched


@pytest.mark.parametrize(("days", "launched"), [(1.9, []), (2, [("debt", "前に測ってから 2 日")])])
def test_前に測ってから決めた日数がたつと測りを起動する(days: float, launched: list) -> None:
    world = Patrolling()
    world.record = {**(world.record or {}), "at": _ago(days)}
    _observe(world)
    assert world.launched() == launched


def test_測る範囲のコードが変わっていなければ起動せず_記録の時刻だけが進み起点のコミットは変わらない() -> None:
    world = Patrolling()
    world.record, world.changed = {"commit": "a1b2c3", "at": _ago(3), "trigger": "patrol", "issue": None}, 0  # テスト・文書だけの変更
    _observe(world)
    assert world.launched() == []
    assert world.record["commit"] == "a1b2c3"
    assert datetime.now(timezone.utc) - datetime.fromisoformat(world.record["at"]) < timedelta(minutes=1)


def test_まだ測っていなければ起点を決めるために起動する() -> None:
    world = Patrolling()
    world.record = None
    _observe(world)
    assert world.launched() == [("debt", debt_patrol.FIRST)]


def test_中断の間は契機に当たっても起動しない() -> None:
    world = Patrolling()
    world.merged = 10
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    debt_patrol.observe_debt(world, state, MAIN, entry, paused=True)  # type: ignore[arg-type]
    assert world.launched() == []


def test_流している間は_2_本目を起動しない() -> None:
    world = Patrolling()
    world.merged = 10
    state, entry, _ = _observe(world)
    debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert world.launched() == [("debt", "マージ 10 本")]


@pytest.mark.parametrize("record", [None, {"commit": "a1b2c3", "at": _ago(3), "trigger": "patrol", "issue": ""}])
def test_測りが失敗したら理由を事象に残し_周ごとに起動し直さず次の契機まで待つ(record: Optional[dict[str, Any]]) -> None:
    world = Patrolling()
    world.record = record
    state, entry, _ = _observe(world)
    world.active, world.result = False, {**FILED, "filed": [], "error": "GitHub を読めない"}
    debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert events.events_of(state)[-1]["reason"] == "GitHub を読めない"
    world.debt_merged = lambda main, at: 0  # type: ignore[method-assign]
    debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert len(world.launched()) == 1
    entry[debt_patrol.DEBT_LAST]["at"] = _ago(2)  # 失敗から決めた日数がたった
    debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert len(world.launched()) == 2


# --- 計画の周 ----------------------------------


def test_計画の周でマージが決めた本数に達すると測り_超えて起票した_Issue_に範囲のラベルが付き判断へ渡る(tmp_path: Path) -> None:
    set_ranks(1)
    world = Patrolling([answer(), answer(queue=[88]), answer()])
    labels = _labeled(world)
    world.merged = 10
    first = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [("debt", "マージ 10 本")]
    assert shape.slots_used(first) == 0  # AI を呼ばないので、同時に流す数に数えない
    world.active = False  # 測りが終わり、#88 を起票した
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert labels == {88: {"nd-factory-needs"}}
    assert ("stocktake", "c1", (88,)) in world.calls  # 差分の棚卸しに順位を付けさせる
    assert 88 in entry[INSIDE]
    judged = [c for c in world.calls if c[0] == "judge"]
    assert any(ISSUE in r for r in judged[-1][1])  # 判断へ出来事として渡す
    assert 88 in entry["queue"] or 88 in entry["running"]  # 判断がほかの Issue と同じく待機へ入れる
    assert entry[debt_patrol.DEBT_LAST]["filed"] == [ISSUE]


def test_範囲を決めていなければラベルを付けず_計画の範囲の中に足す() -> None:
    world = Patrolling()
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[debt_patrol.DEBT_RUN] = {"at": _ago(0), "trigger": "マージ 10 本"}
    happened = debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]
    plan.filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert happened and entry[INSIDE] == [88]


# --- 設定とフェーズの既定 ----------------------------------


def _main(tmp_path: Path, phase: Optional[str]) -> str:
    """フェーズ `phase`（None は書かない）のメインディレクトリ。"""
    git_sandbox.sh(tmp_path, "init", "-q")
    (tmp_path / ".ndf").mkdir(exist_ok=True)
    project = {"version": 1, **({"phase": phase} if phase else {})}
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps(project), encoding="utf-8")
    return str(tmp_path)


@pytest.mark.parametrize(
    ("phase", "want"),
    [("initial", (10, 2.0)), ("early", (20, 3.0)), ("production", (20, 7.0)), (None, (20, 7.0))],
)
def test_書かなければフェーズごとの既定が効く(tmp_path: Path, phase: Optional[str], want: tuple[int, float]) -> None:
    timing = debt_patrol.timing_of(_main(tmp_path, phase), {})
    assert (timing.merged_pulls, timing.days) == want


def test_ndf_settings_で契機の本数と日数を変えられ_0_でその契機が止まる(tmp_path: Path) -> None:
    main = _main(tmp_path, "initial")
    assert write.set_value(Path(main), "queue.debt_merged_pulls", "5", "repo")["status"] == "ok"
    assert write.set_value(Path(main), "queue.debt_days", "0", "repo")["status"] == "ok"
    timing = debt_patrol.timing_of(main, {})
    assert (timing.merged_pulls, timing.days) == (5, 0.0)
    since = _ago(30)
    assert debt_patrol.due_trigger(timing, since, lambda at: 5, datetime.now(timezone.utc)) == "マージ 5 本"
    assert debt_patrol.due_trigger(timing, since, lambda at: 4, datetime.now(timezone.utc)) is None  # 30 日たっても日数の契機は止めた
    off = debt_patrol.Timing(0, 0)
    assert debt_patrol.due_trigger(off, None, lambda at: 99, datetime.now(timezone.utc)) is None  # 両方 0 なら巡回で測らない


# --- 全体の測り（#6153） ----------------------------------


class Auditing(Patrolling):
    """全体の測りの記録を持ち、`ended` の Issue が閉じている外の口。増えの測りの契機には当たらない。"""

    def __init__(self) -> None:
        super().__init__()
        self.timing = debt_patrol.Timing(merged_pulls=10, days=0, audit_days=7)
        self.changed = 0  # 前に測ってからコードの差分も無い
        self.ledger: Optional[Ledger] = Ledger(at=_ago(1))
        self.ended: set[int] = set()

    def debt_audit_record(self, main: str) -> Optional[Ledger]:
        return self.ledger

    def debt_issue_ended(self, main: str, number: int) -> bool:
        return number in self.ended

    def debt_audit(self, main: str, trigger: str) -> None:
        self.calls.append(("audit", trigger))
        self.active = True

    def audited(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "audit"]


@pytest.mark.parametrize(("days", "launched"), [(6.9, []), (7, ["全体を前に測ってから 7 日"])])
def test_マージが契機の本数に届かず差分が無くても_間隔に達すれば全体を測る(days: float, launched: list[str]) -> None:
    world = Auditing()
    world.merged, world.ledger = 9, Ledger(at=_ago(days))
    _observe(world)
    assert world.audited() == launched and world.launched() == []


def test_全体をまだ測っていなければ測り_間隔が_0_なら測らない() -> None:
    world = Auditing()
    world.ledger = None
    _observe(world)
    assert world.audited() == [debt_patrol.FIRST_AUDIT]
    off = Auditing()
    off.ledger, off.timing = None, debt_patrol.Timing(10, 0, 0)
    _observe(off)
    assert off.audited() == []


def test_待っている_Issue_が終わると間隔を待たずに続きを測る() -> None:
    world = Auditing()
    world.ledger = Ledger(at=_ago(1), issue=88)
    _observe(world)
    assert world.audited() == []
    world.ended = {88}
    _observe(world)
    assert world.audited() == ["負債の Issue が終わった"]


def test_全体の測りが失敗したら_周ごとに起動し直さず次の間隔まで待つ() -> None:
    world = Auditing()
    world.ledger, world.ended = Ledger(at=_ago(1), issue=88), {88}
    state, entry, _ = _observe(world)
    world.active, world.result = False, {**FILED, "filed": [], "error": "GitHub を読めない"}
    for _ in range(3):
        debt_patrol.observe_debt(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert len(world.audited()) == 1 and entry[debt_patrol.AUDIT_LAST]["error"] == "GitHub を読めない"


@pytest.mark.parametrize(("phase", "days"), [("initial", 1), ("early", 3), ("production", 7), (None, 7)])
def test_全体の測りの間隔はフェーズごとの既定で_設定で変えられる(tmp_path: Path, phase: Optional[str], days: float) -> None:
    main = _main(tmp_path, phase)
    assert debt_patrol.timing_of(main, {}).audit_days == days
    assert write.set_value(Path(main), "queue.debt_audit_days", "0", "repo")["status"] == "ok"
    assert debt_patrol.timing_of(main, {}).audit_days == 0
