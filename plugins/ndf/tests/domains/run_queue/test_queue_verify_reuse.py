"""`ndf supervisor` の確かめの Issue の使い回し（#6923）: 計画の記録にある確かめの Issue（流している・待つステップ・流し直しを待つ）は
使い回さず、新しい行は別の番号の確かめの Issue に入る。前のバージョンが重ねた同じ番号の記録は、読み取りの周で 1 番号 1 件に畳む。
外の口は、開いている同じ題の Issue を返す GitHub の起票を真似た偽物に差し替える。"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from ndf.domains.queue import shape, verify_cycle
from ndf.domains.run import start_conditions as sc

from .test_queue_plan import MAIN, _close  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import RESTART, STATUS, _body
from .test_queue_verify_cycle import Verifying, _entry, _run

REMEASURE = "check: trial-session: 再開した後の記録に、止まった時刻が残ることを見る"


class Reusing(Verifying):
    """起票は、開いている同じ環境の確かめの Issue のうち `busy` に無いものを使い回し（本文の行を書き直す）、無ければ新しく起票する。
    `bodies` は確かめの Issue の番号 → 本文の確かめる行。"""

    def __init__(self, bodies: Mapping[int, Sequence[str]]) -> None:
        super().__init__()
        self.bodies = {n: [{"issue": 101, "text": t} for t in texts] for n, texts in bodies.items()}

    def file_verify(self, main: str, environment: str, rows: Sequence[Mapping[str, Any]], busy: Collection[int] = ()) -> int:
        number = next((n for n in self.bodies if n not in busy), None)
        if number is None:
            self.filed += 1
            number = self.filed
        self.bodies[number] = [{"issue": r["issue"], "text": r["text"]} for r in rows]
        self.calls.append(("file_verify", environment, tuple(r["text"] for r in rows), number))
        return number

    def verify_rows(self, main: str, number: int) -> list[dict[str, Any]]:
        return self.bodies[number]


def _waits(entry: dict[str, Any], *texts: str) -> None:
    entry[shape.WAITS] = [{"issue": 101, "updated_at": "t", "progress": None, "awaiting": sc.read_conditions(_body(*texts))}]
    for c in entry[shape.WAITS][0]["awaiting"]:
        c["met"] = False


def _rows(*texts: str) -> list[dict[str, Any]]:
    return [{"issue": 101, "text": t, "environment": "trial-session", "what": t} for t in texts]


def _numbers(entry: Mapping[str, Any]) -> list[int]:
    return [r["issue"] for r in verify_cycle.verify_of(entry)["runs"]]


def _body_texts(world: Reusing, number: int) -> list[str]:
    return [r["text"] for r in world.bodies[number]]


def test_同じ環境の確かめが流れている間と待つステップの間に見つかった行は_別の番号の確かめの_Issue_に入る() -> None:
    for state in (shape.RUNNING, shape.WAITING):
        world = Reusing({1861: [RESTART]})
        world.active = {1861} if state == shape.RUNNING else set()
        entry = _entry([{**_run(1861, "trial-session", state, "2026-12-22T01:00:00+00:00"), "rows": _rows(RESTART)}])
        _waits(entry, RESTART, STATUS)
        for _ in range(2):  # 周を重ねても同じ番号の記録を足さない
            verify_cycle.observe_verify(world, MAIN, entry)
        assert _numbers(entry) == [1861, 201]
        assert _body_texts(world, 1861) == [RESTART] and _body_texts(world, 201) == [STATUS]  # 流している Issue の本文は書き換えない


def test_計画の記録に無い開いた確かめの_Issue_を使い回すと_本文の確かめる行が計画の記録の行と一致する() -> None:
    world = Reusing({1861: [RESTART]})  # 計画を作り直した後に残る、開いた確かめの Issue
    entry = _entry([])
    _waits(entry, STATUS)
    verify_cycle.observe_verify(world, MAIN, entry)
    (run,) = verify_cycle.verify_of(entry)["runs"]
    assert run["issue"] == 1861 and _body_texts(world, 1861) == [r["text"] for r in run["rows"]] == [STATUS]


def test_前のバージョンが重ねた同じ番号の記録は_1_番号_1_件に畳み_本文に無い行は新しい確かめの_Issue_に入る() -> None:
    world = Reusing({1861: [RESTART]})
    world.active = {1861}
    doubled = [
        {**_run(1861, "trial-session", shape.RUNNING), "rows": _rows(RESTART)},
        {**_run(1861, "trial-session", shape.RUNNING), "rows": _rows(STATUS)},
        {**_run(1861, "trial-session", verify_cycle.QUEUED), "rows": _rows(REMEASURE)},
    ]
    entry = _entry(doubled)
    _waits(entry, RESTART, STATUS, REMEASURE)
    verify_cycle.observe_verify(world, MAIN, entry)
    runs = verify_cycle.verify_of(entry)["runs"]
    assert [(r["issue"], r["state"], [x["text"] for x in r["rows"]]) for r in runs] == [
        (1861, shape.RUNNING, [RESTART]),
        (201, verify_cycle.QUEUED, [STATUS, REMEASURE]),
    ]
    assert _body_texts(world, 201) == [STATUS, REMEASURE]


def test_スロットを使う_ndf_verify_の数は流している確かめの_Issue_の数と一致する() -> None:
    world = Reusing({1861: [RESTART], 1862: [RESTART]})
    world.active = {1861, 1862}
    runs = [{**_run(n, "trial-session", shape.RUNNING), "rows": _rows(RESTART)} for n in (1861, 1861, 1861, 1862, 1862)]
    entry = _entry(runs)
    _waits(entry, RESTART)
    verify_cycle.observe_verify(world, MAIN, entry)
    assert verify_cycle.running_verifies(entry) == [1861, 1862] and shape.verifying(entry) == 2


class Unreadable(Reusing):
    """確かめの Issue の本文を読めない。"""

    def verify_rows(self, main: str, number: int) -> list[dict[str, Any]]:
        raise RuntimeError("gh が落ちた")


def _texts(got: Mapping[str, Any]) -> list[tuple[int, str, list[str]]]:
    return [(r["issue"], r["state"], [x["text"] for x in r["rows"]]) for r in got["runs"]]


def test_同じ番号の記録が無ければ_畳まずに記録の並びと行のままにする() -> None:
    runs = [{**_run(n, "trial-session"), "rows": _rows(RESTART)} for n in (1861, 1862)]
    got = {"runs": list(runs)}
    verify_cycle._fold_runs(Unreadable({}), MAIN, got)
    assert got["runs"] == runs


def test_後に並ぶ記録の状態が前なら_その記録を最初の記録の位置に残し_行は本文にあるものを記録の順に残す() -> None:
    world = Reusing({1861: [STATUS, RESTART], 1862: [RESTART]})
    got = {
        "runs": [
            {**_run(1861, "trial-session", verify_cycle.QUEUED), "rows": _rows(RESTART)},
            {**_run(1862, "trial-session", verify_cycle.QUEUED), "rows": _rows(RESTART)},
            {**_run(1861, "trial-session", shape.WAITING), "rows": _rows(STATUS, REMEASURE)},
            {**_run(1861, "trial-session", shape.RUNNING), "rows": _rows(STATUS)},
        ]
    }
    verify_cycle._fold_runs(world, MAIN, got)
    assert _texts(got) == [
        (1861, shape.RUNNING, [RESTART, STATUS]),  # 本文の順でなく記録の順
        (1862, verify_cycle.QUEUED, [RESTART]),
    ]


def test_本文を読めなければ_残す記録の行のままにして警告を出す(capsys: Any) -> None:
    got = {
        "runs": [
            {**_run(1861, "trial-session", verify_cycle.QUEUED), "rows": _rows(RESTART)},
            {**_run(1861, "trial-session", shape.WAITING), "rows": _rows(STATUS)},
        ]
    }
    verify_cycle._fold_runs(Unreadable({}), MAIN, got)
    assert _texts(got) == [(1861, shape.WAITING, [STATUS])]
    assert "確かめの Issue #1861 の本文を読めない" in capsys.readouterr().err
