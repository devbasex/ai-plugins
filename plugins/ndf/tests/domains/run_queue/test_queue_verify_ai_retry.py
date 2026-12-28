"""確かめのサイクルの AI 呼び出し（仕分けと、利用の記録の突き合わせ）が続けて失敗したとき（#7491）: 失敗の回数・理由・次に呼んでよい時刻を
計画に残して間隔を延ばし、上限の回数でやめて 1 回だけ知らせ、材料が変わるか成功すれば数え直す。時計と AI は偽物に差し替える。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.contracts import limits
from ndf.domains.queue import notices, shape, verify_cycle, verify_plan, verify_retry
from ndf.domains.queue.verify_retry import MATCHING, SORTING

from .test_queue_plan import MAIN
from .test_queue_verify import RESTART, Issues, _body, _waits
from .test_queue_verify_usage import CONTINUES, STOP_AND_RESUME, UsageWorld, _log

ATTEMPTS = int(limits.value(verify_retry.LIMIT, "attempts"))
REST = timedelta(seconds=limits.value("queue.rest", "interval"))
LONG = timedelta(days=30)
KINDS = pytest.mark.parametrize("kind", [SORTING, MATCHING])


class Cycles(UsageWorld):
    """`failing` の種類の AI 呼び出しが失敗する外の口と、手で進める時計を持つ計画。"""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch, *failing: str) -> None:
        self.bodies = {101: _body(CONTINUES)}
        super().__init__(folder, Issues(self.bodies))
        self.failing, self.unanswered = set(failing), False
        self.now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        self.state = shape.initial()
        self.entry = self.state["repos"][MAIN] = {**shape.new_entry(), shape.WAITS: _waits(self.bodies)}
        _log(folder, "w1", STOP_AND_RESUME[:1])
        monkeypatch.setattr(verify_cycle, "_cycle_time", lambda: self.now)

    def sort_rows(self, main: str, rows: Sequence[Mapping[str, Any]], environments: Any) -> dict[str, dict[str, Any]]:
        answers = super().sort_rows(main, rows, environments)
        if SORTING in self.failing:
            raise RuntimeError("仕分けの AI が失敗した")
        return {} if self.unanswered else answers

    def match_usage(self, *args: Any) -> Any:
        self.fail_ai = MATCHING in self.failing
        return super().match_usage(*args)

    def issue_closed(self, main: str, number: int) -> bool:
        return False

    def cycle(self, after: timedelta = timedelta()) -> None:
        """`after` だけ時計を進めて 1 周流す。"""
        self.now += after
        verify_cycle.observe_verify(self, MAIN, self.entry)  # type: ignore[arg-type]
        notices.notify_people(self, self.state, None)  # type: ignore[arg-type]

    def calls_of(self, kind: str) -> int:
        return self.sorted_calls if kind == SORTING else len(self.matched)

    def failure(self, kind: str) -> dict[str, Any]:
        found: dict[str, Any] = self.entry[shape.VERIFY]["ai_failures"][kind]
        return found

    def wait(self, kind: str) -> timedelta:
        """次に呼んでよい時刻までの間隔。"""
        return datetime.fromisoformat(self.failure(kind)["next_at"]) - self.now

    def change_material(self, kind: str) -> None:
        """仕分けは行を、突き合わせは記録を 1 件足す。"""
        if kind == SORTING:
            self.bodies[102] = _body(RESTART)
            self.entry[shape.WAITS] = _waits(self.bodies)
        else:
            _log(self.state_dir, "w1", STOP_AND_RESUME[1:2])

    def fail_until_stopped(self, kind: str) -> None:
        self.cycle()
        for _ in range(ATTEMPTS - 1):
            self.cycle(self.wait(kind))


@KINDS
def test_失敗の回数と理由と次に呼んでよい時刻が計画に残り_その時刻まで呼ばず_失敗するたびに間隔が延びる(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Cycles(tmp_path, monkeypatch, kind)
    world.cycle()
    waits = []
    for count in range(1, ATTEMPTS):
        assert world.failure(kind)["count"] == world.calls_of(kind) == count
        assert "AI が失敗した" in world.failure(kind)["reason"]
        waits.append(world.wait(kind))
        world.cycle(waits[-1] - timedelta(seconds=1))
        assert world.calls_of(kind) == count
        world.cycle(timedelta(seconds=1))
        assert world.calls_of(kind) == count + 1
    assert waits == sorted(set(waits)) and waits[0] > REST


@KINDS
def test_上限の回数で呼ぶのをやめて理由を_1_回だけ知らせ_材料が変わると再び呼ぶ(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Cycles(tmp_path, monkeypatch, kind)
    world.fail_until_stopped(kind)
    for _ in range(3):
        world.cycle(LONG)
    assert world.calls_of(kind) == world.failure(kind)["count"] == ATTEMPTS
    [(told_kind, told)] = world.notices
    assert told_kind == "failure" and "AI が失敗した" in told
    world.change_material(kind)
    world.cycle()
    assert world.calls_of(kind) == ATTEMPTS + 1 and world.failure(kind)["count"] == 1


@KINDS
def test_上限の前は材料が変わっても次に呼んでよい時刻まで待ち_変わった材料の失敗は_1_回目から数える(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Cycles(tmp_path, monkeypatch, kind)
    world.cycle()
    world.cycle(world.wait(kind))
    world.change_material(kind)
    world.cycle(REST)
    assert world.calls_of(kind) == 2
    world.cycle(world.wait(kind))
    assert world.calls_of(kind) == 3 and world.failure(kind)["count"] == 1


@KINDS
def test_成功すると失敗の回数が_0_に戻り_その後の失敗は_1_回目として数える(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Cycles(tmp_path, monkeypatch, kind)
    world.cycle()
    world.cycle(world.wait(kind))
    assert world.failure(kind)["count"] == 2
    world.failing.clear()
    world.cycle(world.wait(kind))
    assert world.calls_of(kind) == 3 and world.failure(kind) == verify_retry.first_failures()[kind]
    world.failing.add(kind)
    world.change_material(kind)
    world.cycle()
    assert world.calls_of(kind) == 4 and world.failure(kind)["count"] == 1


def test_仕分けの回答に渡した行が_1_つも無ければ失敗として数える(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Cycles(tmp_path, monkeypatch)
    world.unanswered = True
    world.cycle()
    world.cycle(REST)
    assert world.calls_of(SORTING) == world.failure(SORTING)["count"] == 1


def test_回答に無い行と元の_Issue_へ書けなかった行は_仕分けを残さず_ほかの行の仕分けは残す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 現状固定（#7499）: 構造を直す前の出力をそのまま期待値にした
    world = Cycles(tmp_path, monkeypatch)
    world.bodies |= {102: _body(RESTART), 103: _body(RESTART), 104: _body(RESTART)}
    world.entry[shape.WAITS] = _waits(world.bodies)
    applied: list[int] = []

    def sort_rows(_main: str, rows: Sequence[Mapping[str, Any]], _environments: Any) -> dict[str, dict[str, Any]]:
        sorts = {101: verify_plan.VERIFIABLE, 102: verify_plan.PEOPLE, 104: verify_plan.PEOPLE}
        return {verify_plan.line_key(r): {"sort": sorts[r["issue"]], "reason": "根拠"} for r in rows if r["issue"] in sorts}

    def apply_sort(_main: str, row: Mapping[str, Any], _sorted: Mapping[str, Any]) -> dict[str, Any]:
        applied.append(row["issue"])
        if row["issue"] == 102:
            raise RuntimeError("書けない")
        return {"filed": None}

    monkeypatch.setattr(world, "sort_rows", sort_rows)
    monkeypatch.setattr(world, "apply_sort", apply_sort)
    world.cycle()
    rows = {verify_plan.line_key(r): r["issue"] for r in verify_plan.checkable_rows(world.entry[shape.WAITS])}
    kept = {rows[key]: found["sort"] for key, found in world.entry[shape.VERIFY]["sorts"].items()}
    assert kept == {101: verify_plan.VERIFIABLE, 104: verify_plan.PEOPLE}
    assert applied == [102, 104]
    assert "#102 の仕分けを書けない: RuntimeError: 書けない" in capsys.readouterr().err


def test_材料を変えずに周の間隔で_10_周流すと_どちらの_AI_も_2_回しか呼ばない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Cycles(tmp_path, monkeypatch, SORTING, MATCHING)
    for _ in range(10):
        world.cycle(REST)
    assert (world.calls_of(SORTING), world.calls_of(MATCHING)) == (2, 2)
