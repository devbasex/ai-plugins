"""`ndf supervisor` の確かめの Issue と、次のバージョンの確認のまとめ へ移った行（#6961）: 確かめの Issue に入れた行が次のバージョンの確認のまとめ へ
移っても、開いている確かめの Issue を使い回して新しく起票せず、移る前の行に書いた結果は移った先の行へ写す。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ndf.domains.queue import shape, verify_cycle, verify_plan, verify_results, verify_steps
from ndf.domains.run import start_conditions as sc

from .test_queue_plan import MAIN, _close  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import CONTEXT, ENVIRONMENTS, RESTART, STATUS, Issues, _body
from .test_queue_verify_cycle import _entry, _run
from .test_queue_verify_reuse import Reusing

# 前のバージョンの確認のまとめ（行が移る前）と、次のバージョンの確認のまとめ（行が移った先）
OLD, NEW = 6833, 6935
VERIFY = 6856


class Moving(Reusing):
    """確かめの Issue の本文の行の書き換えと、移った先の行への結果の写しを覚える。"""

    def extend_verify(self, main: str, number: int, environment: str, rows: Sequence[Mapping[str, Any]]) -> None:
        self.bodies[number] = [{"issue": r["issue"], "text": r["text"]} for r in rows]

    def copy_verified(self, main: str, run: Mapping[str, Any], row: Mapping[str, Any], moved: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("copy_verified", run["issue"], row["issue"], row["text"], moved["result"], moved["issue"]))
        result = moved["result"]
        return {"result": result, "checked": result == verify_results.PASSED, "closed": False, "filed": None}


def _waits_at(entry: dict[str, Any], issue: int, *texts: str) -> None:
    entry[shape.WAITS] = [{"issue": issue, "updated_at": "t", "progress": None, "awaiting": sc.read_conditions(_body(*texts))}]
    for c in entry[shape.WAITS][0]["awaiting"]:
        c["met"] = False


def _rows_at(issue: int, *texts: str) -> list[dict[str, Any]]:
    return [{"issue": issue, "text": t, "environment": "trial-session", "what": t} for t in texts]


def _moving(state: str) -> tuple[Moving, dict[str, Any]]:
    """確かめの Issue `VERIFY` が前のバージョンの確認のまとめ の行を持ち、その行が次のバージョンの確認のまとめ へ移った後の計画。"""
    world = Moving({})
    world.bodies[VERIFY] = [{"issue": OLD, "text": RESTART}]
    world.active = {VERIFY} if state == shape.RUNNING else set()
    run = {**_run(VERIFY, "trial-session", state, "2026-12-22T01:00:00+00:00"), "rows": _rows_at(OLD, RESTART)}
    entry = _entry([run])
    _waits_at(entry, NEW, RESTART)
    return world, entry


def test_行が次のバージョンの確認のまとめへ移っても_開いている確かめの_Issue_を使い回して新しく起票しない() -> None:
    for state in (verify_cycle.QUEUED, shape.RUNNING, shape.WAITING):
        world, entry = _moving(state)
        for _ in range(2):  # 周を重ねても起票しない
            verify_cycle.observe_verify(world, MAIN, entry)
        runs = verify_cycle.verify_of(entry)["runs"]
        assert world.of("file_verify") == [], state
        assert [(r["issue"], [(x["issue"], x["text"]) for x in r["rows"]]) for r in runs] == [(VERIFY, [(NEW, RESTART)])], state
        assert world.bodies[VERIFY] == [{"issue": NEW, "text": RESTART}], state  # 次の回の ndf verify は移った先へ結果を書く


def test_移った行は仕分け直さず_前の行の仕分けを使う() -> None:
    world, entry = _moving(verify_cycle.QUEUED)
    (old,) = _rows_at(OLD, RESTART)
    sorted_ = verify_plan.settle_sort(old, {"sort": verify_plan.VERIFIABLE, "reason": "環境で見られる"}, ENVIRONMENTS)
    entry[shape.VERIFY]["sorts"] = {verify_plan.line_key(old): sorted_}
    verify_cycle.observe_verify(world, MAIN, entry)
    assert world.sorted_calls == 0
    assert list(verify_cycle.verify_of(entry)["sorts"]) == [verify_plan.line_key(_rows_at(NEW, RESTART)[0])]


def test_元の行が残っていれば_同じ文の行が別の_Issue_にあっても付け替えずに新しい確かめの_Issue_に入れる() -> None:
    world, entry = _moving(shape.RUNNING)
    entry[shape.WAITS] += [{**entry[shape.WAITS][0], "issue": OLD}]
    verify_cycle.observe_verify(world, MAIN, entry)
    runs = verify_cycle.verify_of(entry)["runs"]
    assert [(r["issue"], [x["issue"] for x in r["rows"]]) for r in runs] == [(VERIFY, [OLD]), (201, [NEW])]


def test_移る前の行に書いた確かめの結果を_移った先の確認のまとめの行へ写す() -> None:
    world, entry = _moving(shape.RUNNING)
    verify_cycle.observe_verify(world, MAIN, entry)  # 流している間に行が移った
    world.active.clear()
    ended = [{"issue": OLD, "text": RESTART, "result": verify_results.PASSED, "checked": True, "closed": False, "filed": None}]
    world.results[VERIFY] = {"state": verify_steps.FINISHED, "results": ended, "retry_at": None}
    verify_cycle.observe_verify(world, MAIN, entry)
    assert world.of("copy_verified") == [("copy_verified", VERIFY, NEW, RESTART, verify_results.PASSED, OLD)]
    assert world.of("file_verify") == []


def test_移った先の行へ写した結果は_通ればチェックを付け_写したことを確かめの結果に書く() -> None:
    issues = Issues({NEW: _body(RESTART, STATUS)})
    run = {"issue": VERIFY, "environment": "trial-session"}
    moved = {"issue": OLD, "text": RESTART, "result": verify_results.PASSED}
    got = verify_results.copy_result(issues, run, {"issue": NEW, "text": RESTART}, moved, CONTEXT)
    assert got["checked"] is True
    assert [c["checked"] for c in sc.read_conditions(issues.bodies[NEW])] == [True, False]
    assert f"#{OLD} の行で確かめた結果を写した" in sc.section_text(issues.bodies[NEW], verify_results.RESULTS)


def test_移る前の行で確かめられなかった結果を写した行は_すぐには起票し直さない() -> None:
    world, entry = _moving(shape.RUNNING)
    verify_cycle.observe_verify(world, MAIN, entry)
    world.active.clear()
    ended = [{"issue": OLD, "text": RESTART, "result": verify_results.UNVERIFIED, "checked": False, "closed": False, "filed": None}]
    world.results[VERIFY] = {"state": verify_steps.FINISHED, "results": ended, "retry_at": None}
    verify_cycle.observe_verify(world, MAIN, entry)
    assert world.of("copy_verified") == [("copy_verified", VERIFY, NEW, RESTART, verify_results.UNVERIFIED, OLD)]
    assert world.of("file_verify") == [] and verify_cycle.verify_of(entry)["runs"] == []
