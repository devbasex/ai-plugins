"""計画の状態に出す、サブリポジトリごとの巡回の種類・頻度・次の時期（#7272）。

設定と、ほかの計画と共有する記録は、一時の git の本物を読み書きし、計画の状態は `ndf supervisor --status` と同じ口で読む。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import debt_patrol, doc_patrol_run, patrol_times, plan, status
from ndf.domains.queue.sub_patrols import DEBT, DEPENDENCIES, DISCOVER, DOCS, HEALTH, SAME_AS_MAIN, STOCKTAKE
from ndf.domains.run import debt
from ndf.domains.run.debt_audit import Ledger

from .test_queue_sub_patrol_kinds import CATALOG, DAY, ITEM, LIB, Plan, Planned, _past, _put
from .test_queue_sub_patrols import TOOL, Places, places  # noqa: F401 fixture も持ち込む

MERGED = 12


class Timed(Planned):
    """時期を読む口まで持つ計画の外の口。前に測ってからマージした PR は `MERGED` 本。"""

    def discover_record(self, main: str) -> dict[str, Any]:
        return {"at": None, "empty": 0}

    def debt_record(self, main: str) -> Optional[dict[str, Any]]:
        return debt.read_measured(self._run_folder(main))

    def debt_audit_record(self, main: str) -> Optional[Ledger]:
        return None

    def debt_merged(self, main: str, at: str) -> int:
        return MERGED


def _planned(root: Path, main: Path, subs: dict[str, Path], lines: int = 0) -> Plan:
    made = Plan(root, "a", [main], subs)
    made.world = Timed(root / "a-runs")
    made.world.changed = lines
    return made


def _status(made: Plan, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[dict[str, Any], str]:
    """1 周の終わりの写しの後に、計画の状態で読めるリポジトリ → 巡回と、要約の文。"""
    for main, entry in made.state["repos"].items():
        patrol_times.note_patrol_times(made.world, made.state, main, entry)  # type: ignore[arg-type]
    monkeypatch.setattr(plan, "last_cycle", lambda folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, made.state))
    got = status.state_result("supervisor", tmp_path, None)
    return {row["repo"]: row[patrol_times.KEY] for row in got["metrics"]["repos"]}, got["summary"]


def _triggers(found: Any) -> dict[str, dict[str, Any]]:
    """巡回の種類 → 契機 → 次の時期。"""
    assert found["error"] is None
    return {row["kind"]: {t["trigger"]: t for t in row["triggers"]} for row in found["patrols"]}


def _days_left(trigger: dict[str, Any]) -> int:
    assert trigger["left"] is None
    return round((datetime.fromisoformat(trigger["at"]) - datetime.now(timezone.utc)) / timedelta(days=1))


def test_計画の状態に_種類と頻度と_時間なら日時_量なら残りの量が出る(
    places: Places,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    every = {"interval_seconds": 7 * DAY}
    debts = {"merged_pulls": 30, "days": 14, "audit_days": 60}
    chosen = {DISCOVER: every, DEBT: debts, HEALTH: every, STOCKTAKE: every, DOCS: {"changed_lines": 500}}
    main, tool, lib = places.repo("main", {"sub_patrols": {TOOL: chosen, LIB: {DISCOVER: {}}}}), places.repo("tool"), places.repo("lib")
    _put(tool, project=CATALOG)
    _past(tool, 3, DISCOVER, DEBT, debt_patrol.SHARED_AUDIT, HEALTH, STOCKTAKE, DOCS)
    made = _planned(tmp_path, main, {TOOL: tool, LIB: lib}, lines=120)
    made.world.share_docs(str(tool))
    found, said = _status(made, monkeypatch, tmp_path)

    got = _triggers(found[str(tool)])
    assert list(got) == [DISCOVER, DEBT, HEALTH, STOCKTAKE, DOCS]
    assert {k: (got[k]["interval_seconds"]["every"], _days_left(got[k]["interval_seconds"])) for k in (DISCOVER, HEALTH, STOCKTAKE)} == {
        DISCOVER: (7 * DAY, 4),
        HEALTH: (7 * DAY, 4),
        STOCKTAKE: (7 * DAY, 4),
    }
    assert (got[DEBT]["days"]["every"], _days_left(got[DEBT]["days"]), _days_left(got[DEBT]["audit_days"])) == (14, 11, 57)
    amounts = (got[DEBT]["merged_pulls"], got[DOCS]["changed_lines"])
    assert [(t["every"], t["left"], t["at"]) for t in amounts] == [(30, 30 - MERGED, None), (500, 380, None)]
    assert list(_triggers(found[str(lib)])) == [DISCOVER] and found[str(main)] is None
    assert (
        "課題発見 7 日ごと（次は " in said and "マージ 30 本ごと（あと 18 本）" in said and "コードの変更 500 行ごと（あと 380 行）" in said
    )


@pytest.mark.parametrize(
    ("chosen", "sub_on", "main_on", "is_shown"),
    [
        ({DEPENDENCIES: {}}, True, False, True),
        (SAME_AS_MAIN, True, True, True),
        ({DISCOVER: {}}, True, True, False),
        ({DEPENDENCIES: {}}, False, True, False),
        (SAME_AS_MAIN, True, False, False),
    ],
)
def test_自身の依存を見るサブリポジトリだけに_依存の巡回の頻度と次の時期が出る(
    places: Places,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chosen: Any,
    sub_on: bool,
    main_on: bool,
    is_shown: bool,
) -> None:
    main = places.repo("main", {"dependencies": main_on, "sub_patrols": {TOOL: chosen}})
    tool = places.repo("tool", {"dependencies": sub_on})
    made = _planned(tmp_path, main, {TOOL: tool})
    looked = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)
    made.state["repos"][str(tool)][DEPENDENCIES] = {"at": looked.isoformat(), "owners": {}, "tell": [], "error": None}
    found, said = _status(made, monkeypatch, tmp_path)
    got = _triggers(found[str(tool)])
    assert (DEPENDENCIES in got) is is_shown and ("依存の巡回 6 時間ごと（次は " in said) is is_shown
    if is_shown:
        [trigger] = got[DEPENDENCIES].values()
        assert (trigger["every"], datetime.fromisoformat(trigger["at"])) == (6 * 3600, looked + timedelta(hours=6))


def test_メインに設定が無ければ一覧を出さない(places: Places, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    main, tool = places.repo("main"), places.repo("tool")
    found, said = _status(_planned(tmp_path, main, {TOOL: tool}), monkeypatch, tmp_path)
    assert set(found.values()) == {None} and "巡回:" not in said


def test_まだ巡回していない種類は_時期が来ていると出る(places: Places, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    main, tool = places.repo("main", {"sub_patrols": {TOOL: {DISCOVER: {}, DEBT: {"merged_pulls": 30}}}}), places.repo("tool")
    found, said = _status(_planned(tmp_path, main, {TOOL: tool}), monkeypatch, tmp_path)
    got = _triggers(found[str(tool)])
    assert _days_left(got[DISCOVER]["interval_seconds"]) == 0 and got[DEBT]["merged_pulls"]["left"] == 0
    assert "マージ 30 本ごと（時期が来ている）" in said


def test_自分の間隔を持つ見るものは_別の契機で出る(places: Places, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    main, tool = places.repo("main", {"sub_patrols": {TOOL: {HEALTH: {"interval_seconds": 2 * DAY}}}}), places.repo("tool")
    _put(tool, project={"workflow": {"health": {"items": {ITEM: {"every_hours": 24 * 9}}}}})
    _past(tool, 1, HEALTH, f"{HEALTH}-{ITEM}")
    found, _said = _status(_planned(tmp_path, main, {TOOL: tool}), monkeypatch, tmp_path)
    got = _triggers(found[str(tool)])[HEALTH]
    assert {name: _days_left(t) for name, t in got.items()} == {"interval_seconds": 1, ITEM: 8}


def test_文書の目次の設定が無ければ_巡回しない理由を出す(places: Places, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    main, tool = places.repo("main", {"sub_patrols": {TOOL: {DOCS: {}}}}), places.repo("tool")
    found, _said = _status(_planned(tmp_path, main, {TOOL: tool}), monkeypatch, tmp_path)
    row = found[str(tool)]["patrols"][0]
    assert row["triggers"] == [] and "workflow.doc_patrol" in row["note"]


def test_文書の最短の間隔の間は_いつまで始まらないかを出す(places: Places, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    main, tool = places.repo("main", {"sub_patrols": {TOOL: {DOCS: {"changed_lines": 10}}}}), places.repo("tool")
    _put(tool, project={"workflow": {"doc_patrol": {"catalog": "c.json", "min_days": 5}}})
    _past(tool, 3, DOCS)
    made = _planned(tmp_path, main, {TOOL: tool}, lines=20)
    made.world.share_docs(str(tool))
    assert doc_patrol_run.read_patrolled(made.world._run_folder(str(tool))) is not None
    found, _said = _status(made, monkeypatch, tmp_path)
    row = found[str(tool)]["patrols"][0]
    assert row["triggers"][0]["left"] == 0 and "最短の間隔" in row["note"]


def test_誤った設定と_1_つの種類の読み取りの失敗は_理由を出して続ける(
    places: Places,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main, tool = places.repo("main", {"sub_patrols": {TOOL: {DISCOVER: {}, DEBT: {}}}}), places.repo("tool")
    made = _planned(tmp_path, main, {TOOL: tool})

    def broken(_main: str) -> Any:
        raise OSError("読めない")

    monkeypatch.setattr(made.world, "debt_record", broken)
    found, _said = _status(made, monkeypatch, tmp_path)
    rows = {row["kind"]: row for row in found[str(tool)]["patrols"]}
    assert rows[DISCOVER]["note"] is None and rows[DISCOVER]["triggers"] and "読めない" in rows[DEBT]["note"]

    _put(main, {"sub_patrols": {TOOL: {"unknown": {}}}})
    found, said = _status(made, monkeypatch, tmp_path)
    assert found[str(tool)]["patrols"] == [] and "unknown" in found[str(tool)]["error"] and "unknown" in said
