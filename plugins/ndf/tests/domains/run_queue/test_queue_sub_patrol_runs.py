"""メインリポジトリの設定（`queue.sub_patrols`）で決まるサブリポジトリの、課題発見と負債の測り（#7270）。

設定と、ほかの計画と共有する記録は、一時の git の本物を読み書きする（`SubPatrolOps`）。計画ごとに clone と記録の保存先を分け、
課題発見と測りの子プロセスだけを偽物にする。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import sub_repository
from ndf.domains.queue import debt_patrol, discover, filed, observe, patrol_record, patrol_rules, shape
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.sub_patrol_world import SubPatrolOps
from ndf.domains.queue.sub_patrols import DEBT, DISCOVER, SAME_AS_MAIN
from ndf.domains.run import debt, need_reason
from ndf.domains.run.debt_audit import Ledger

from .test_queue_sub_patrols import TOOL, Places, places  # noqa: F401 fixture も持ち込む
from .test_queue_sub_reason import LABEL, Sub

LIB = "example/lib"
DAY = 24 * 3600
GROWTH = {"merged_pulls": 0, "audit_days": 0}  # 日数だけで増えを測る


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


class Planned(SubPatrolOps, Sub):
    """1 つの計画の外の口。課題発見と測りは起動を記録し、`end` で終わる。サブリポジトリの個人設定は `sub`。"""

    def __init__(self, folder: Path, sub: bool = True) -> None:
        super().__init__(sub=sub)
        self.folder, self.started, self.active = folder, list[str](), False
        self.filed: list[int] = []

    def _run_folder(self, main: str) -> Path:
        return self.folder / Path(main).name

    def _issues(self, main: str) -> Any:
        return self

    def _begin(self, what: str) -> None:
        self.started.append(what)
        self.active = True

    def discovering(self, main: str) -> bool:
        return self.active

    debt_running = discovering

    def discover(self, main: str) -> None:
        self._begin(DISCOVER)

    def debt_patrol(self, main: str, trigger: str) -> None:
        self._begin(DEBT)
        debt.write_measured(self._run_folder(main), "c2", debt.PATROLLED, "")  # 測りの子プロセスが残す記録

    def debt_audit(self, main: str, trigger: str) -> None:
        self._begin(debt_patrol.SHARED_AUDIT)

    def discover_record(self, main: str) -> dict[str, Any]:
        return {"at": None, "empty": 0}

    def discover_timing(self, main: str) -> discover.Timing:
        return discover.Timing(3, 7 * DAY, 0)

    def debt_timing(self, main: str) -> debt_patrol.Timing:
        return debt_patrol.Timing(0, 1)

    def discover_result(self, main: str) -> dict[str, Any]:
        return {"filed": self.filed, "dropped": [], "private": 0, "error": None, "summary": "調べた"}

    def debt_result(self, main: str) -> dict[str, Any]:
        return {"filed": [f"https://github.com/o/r/issues/{n}" for n in self.filed], "head": "c2", "error": None, "summary": "測った"}

    def debt_record(self, main: str) -> Optional[dict[str, Any]]:
        return debt.read_measured(self._run_folder(main))

    def debt_audit_record(self, main: str) -> Optional[Ledger]:
        return None

    def debt_lines(self, main: str, since: str) -> int:
        return 5

    def head(self, main: str) -> str:
        return "c2"


class Plan:
    """計画 1 つ: メインと、サブリポジトリの clone を持ち、`turn` で課題発見と負債の測りの 1 周を流す。"""

    def __init__(self, root: Path, name: str, mains: list[Path], subs: Mapping[str, Path], sub: bool = True) -> None:
        self.world, self.state = Planned(root / f"{name}-runs", sub), shape.initial()
        for main in mains:
            self.state["repos"][str(main)] = {**shape.new_entry(), "name": f"example/{main.name}"}
        for repo, clone in subs.items():
            self.state["repos"][str(clone)] = {**shape.new_entry(), "name": repo, SCOPE: LABEL}

    def observe(self, clone: Path) -> dict[str, Any]:
        world, entry = self.world, self.state["repos"][str(clone)]
        patrol_rules.note_sub_rule(world, self.state, str(clone), entry)  # type: ignore[arg-type]
        debt_patrol.observe_debt(world, self.state, str(clone), entry)  # type: ignore[arg-type]
        discover.observe_discover(world, self.state, str(clone), entry)  # type: ignore[arg-type]
        filed.put_filed(world, self.state, str(clone), entry)  # type: ignore[arg-type]
        return entry  # type: ignore[no-any-return]

    def start_discover(self, clone: Path, ready: int = 9) -> None:
        entry = self.state["repos"][str(clone)]
        if discover.discover_startable(str(clone), entry, self.world, ready):  # type: ignore[arg-type]
            failed = discover.launch_discover(self.world, str(clone), discover.seen_commit(entry))  # type: ignore[arg-type]
            discover.settle_discover_launch(self.state, str(clone), failed)

    def turn(self, clone: Path, ready: int = 9) -> list[str]:
        """1 周を流し、終わるまで続けて、この周に始まったものを返す。"""
        before = len(self.world.started)
        self.observe(clone)
        self.world.active = False
        self.observe(clone)  # 測りが終わる
        self.start_discover(clone, ready)
        self.world.active = False
        self.observe(clone)  # 課題発見が終わる
        return self.world.started[before:]


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_FEATURE_SUB_PATROLS", "1")


def _past(clone: Path, kind: str, days: float, commit: Optional[str] = None) -> None:
    """共有の記録に、`days` 日前に始めて終わった巡回を書く。"""
    seen = patrol_record.read_patrol(clone, kind)
    assert patrol_record.note_patrol(clone, kind, seen, _ago(days), commit or "c1") is not None


def _set_main(main: Path, queue: Mapping[str, Any]) -> None:
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "queue": queue}), encoding="utf-8")


# --- 種類 ---


@pytest.mark.parametrize(
    ("chosen", "started"),
    [({DISCOVER: {}}, [DISCOVER]), ({DEBT: GROWTH}, [DEBT]), ({}, []), ({DISCOVER: {}, DEBT: GROWTH}, [DEBT, DISCOVER])],
)
@pytest.mark.parametrize("sub", [True, False])  # clone の個人設定 `queue.sub_repository` によらない
def test_選んだ種類だけが動く(places: Places, tmp_path: Path, chosen: Any, started: list[str], sub: bool) -> None:  # noqa: F811
    main, clone = places.repo("main", {"sub_patrols": {TOOL: chosen}}), places.repo("sub")
    assert Plan(tmp_path, "a", [main], {TOOL: clone}, sub).turn(clone) == started


def test_設定に書いていないサブリポジトリでは始まらず_フラグが_Off_なら今までどおり始まる(
    places: Places,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main, clone = places.repo("main", {"sub_patrols": {LIB: {DISCOVER: {}, DEBT: {}}}}), places.repo("sub")
    assert Plan(tmp_path, "a", [main], {TOOL: clone}, sub=False).turn(clone) == []
    monkeypatch.setenv("NDF_FEATURE_SUB_PATROLS", "0")
    assert Plan(tmp_path, "b", [main], {TOOL: clone}, sub=False).turn(clone) == [DEBT, DISCOVER]
    assert patrol_record.read_patrol(clone, DISCOVER) is None  # 共有の記録も使わない
    assert Plan(tmp_path, "c", [main], {TOOL: clone}).turn(clone) == []  # `queue.sub_repository` で止まる


# --- 頻度 ---


def _queue(days: int, **more: Any) -> dict[str, Any]:
    return {"sub_patrols": {TOOL: {DISCOVER: {"interval_seconds": days * DAY}, DEBT: {**GROWTH, "days": days}}, **more}}


def test_頻度を変えると_そのサブリポジトリの次の時期だけが変わる(places: Places, tmp_path: Path) -> None:  # noqa: F811
    lib_rule = {DISCOVER: {"interval_seconds": 9 * DAY}, DEBT: {**GROWTH, "days": 9}}
    main, tool, lib = places.repo("main", _queue(9, **{LIB: lib_rule})), places.repo("tool"), places.repo("lib")
    for clone in (tool, lib):
        for kind in (DISCOVER, DEBT):
            _past(clone, kind, 5)
    plan = Plan(tmp_path, "a", [main], {TOOL: tool, LIB: lib})
    assert (plan.turn(tool), plan.turn(lib)) == ([], [])
    _set_main(main, _queue(4, **{LIB: lib_rule}))
    assert (plan.turn(tool), plan.turn(lib)) == ([DEBT, DISCOVER], [])
    assert plan.world.sub_patrol([str(tool), str(lib)], str(main), "example/main", DISCOVER) is None  # メインは今の設定のまま


def test_メインと同じなら_メインの頻度を変えると一緒に変わる(places: Places, tmp_path: Path) -> None:  # noqa: F811
    def queue(days: int) -> dict[str, Any]:
        common = {"discover_interval_seconds": days * DAY, "debt_days": days, "debt_merged_pulls": 0, "debt_audit_days": 0}
        return {"sub_patrols": {TOOL: SAME_AS_MAIN}, **common}

    main, clone = places.repo("main", queue(9)), places.repo("sub")
    _past(clone, DISCOVER, 5)
    _past(clone, DEBT, 5)
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    assert plan.turn(clone) == []
    _set_main(main, queue(4))
    assert plan.turn(clone) == [DEBT, DISCOVER]


@pytest.mark.parametrize(("ago", "started"), [(2, []), (4, [DEBT, DISCOVER])])
def test_頻度を書いていなければ_サブリポジトリの今の既定で動く(
    places: Places,  # noqa: F811
    tmp_path: Path,
    ago: float,
    started: list[str],
) -> None:
    own = {"discover_interval_seconds": 3 * DAY, "debt_days": 3, "debt_merged_pulls": 0, "debt_audit_days": 0}
    main, clone = places.repo("main", {"sub_patrols": {TOOL: {DISCOVER: {}, DEBT: {}}}}), places.repo("sub", own)
    _past(clone, DISCOVER, ago)
    _past(clone, DEBT, ago)
    assert Plan(tmp_path, "a", [main], {TOOL: clone}).turn(clone) == started


@pytest.mark.parametrize(("rule", "started"), [({DISCOVER: {}}, []), (SAME_AS_MAIN, [DISCOVER])])
def test_待っている_Issue_が少ないだけで始まるのは_メインと同じのときだけ(
    places: Places,  # noqa: F811
    tmp_path: Path,
    rule: Any,
    started: list[str],
) -> None:
    main, clone = places.repo("main", {"sub_patrols": {TOOL: rule}, "debt_days": 0, "debt_audit_days": 0}), places.repo("sub")
    _past(clone, DISCOVER, 1)  # 最短の間隔（6 時間）は過ぎ、間隔（7 日）はまだ
    _past(clone, DEBT, 0)
    assert Plan(tmp_path, "a", [main], {TOOL: clone}).turn(clone, ready=0) == started


# --- 2 つの計画 ---


def _two(places: Places, root: Path, one: Any, two: Any) -> tuple[Plan, Path, Plan, Path]:  # noqa: F811
    first, clone = places.repo("one", {"sub_patrols": {TOOL: one}}), places.repo("sub")
    second, other = places.repo("two", {"sub_patrols": {TOOL: two}}), places.clone("sub", "sub-2")
    return Plan(root, "a", [first], {TOOL: clone}), clone, Plan(root, "b", [second], {TOOL: other}), other


def test_2_つの計画は前回の時期を共有して短い方の頻度で_1_回ずつ動く(places: Places, tmp_path: Path) -> None:  # noqa: F811
    a, one, b, two = _two(places, tmp_path, *(_queue(d)["sub_patrols"][TOOL] for d in (9, 4)))
    _past(one, DISCOVER, 5)
    _past(one, DEBT, 5)
    assert a.turn(one) == []  # 長い方はまだ
    assert b.turn(two) == [DEBT, DISCOVER]
    assert (a.turn(one), b.turn(two)) == ([], [])  # 1 回動けば、どちらも次の時期まで動かない
    shared = patrol_record.read_patrol(one, DEBT)
    assert shared is not None and (shared.commit, shared.until) == ("c2", None)
    assert (debt.read_measured(a.world._run_folder(str(one))) or {})["commit"] == "c2"  # 次の測りは、相手が測った所から始める


def test_片方だけが選んだ種類は_選んでいない計画からは始まらない(places: Places, tmp_path: Path) -> None:  # noqa: F811
    a, one, b, two = _two(places, tmp_path, {DISCOVER: {}}, {DEBT: GROWTH})
    assert (a.turn(one), b.turn(two)) == ([DISCOVER], [DEBT])


def test_同時に時期が来ても_課題発見を始めるのは_1_つの計画だけで_失敗とは扱わない(places: Places, tmp_path: Path) -> None:  # noqa: F811
    a, one, b, two = _two(places, tmp_path, {DISCOVER: {}}, {DISCOVER: {}})
    a.observe(one)
    b.observe(two)  # どちらも、まだ始まっていない同じ記録を読んだ
    a.start_discover(one)
    b.start_discover(two)
    assert (a.world.started, b.world.started) == ([DISCOVER], [])
    entry = b.state["repos"][str(two)]
    assert entry[shape.DISCOVER_RUN] is None and entry[shape.DISCOVER_LAST] is None
    b.observe(two)
    b.start_discover(two)  # 流している間も始めない
    assert b.world.started == []


@pytest.mark.parametrize("frequency", [{**GROWTH, "days": 1}, {**GROWTH, "days": 0, "audit_days": 1}])
def test_同時に時期が来ても_測るのは_1_つの計画だけ(places: Places, tmp_path: Path, frequency: Any) -> None:  # noqa: F811
    a, one, b, two = _two(places, tmp_path, {DEBT: frequency}, {DEBT: frequency})
    read = b.world.patrol_record
    stale = {kind: read(str(two), kind) for kind in (DEBT, debt_patrol.SHARED_AUDIT)}
    a.observe(one)
    assert len(a.world.started) == 1
    b.world.patrol_record = lambda _main, kind: stale[kind]  # type: ignore[method-assign,assignment]
    b.world.share_debt = lambda _main, kind: stale[kind]  # type: ignore[method-assign,assignment]
    b.observe(two)  # a が始める前に読んだ記録で決める
    assert b.world.started == []


def test_版上げの後の測定も_前回の測りとしてほかの計画と共有する(places: Places, tmp_path: Path) -> None:  # noqa: F811
    a, one, b, two = _two(places, tmp_path, {DEBT: {**GROWTH, "days": 2}}, {DEBT: {**GROWTH, "days": 2}})
    _past(one, DEBT, 5)
    debt.write_measured(a.world._run_folder(str(one)), "c9", debt.RELEASED, "")  # a の計画の版上げが今測った
    assert a.turn(one) == []
    shared = patrol_record.read_patrol(two, DEBT)
    assert shared is not None and shared.commit == "c9"
    assert b.turn(two) == []


# --- 起票した Issue を範囲へ入れる ---


@pytest.mark.parametrize("kind", [DISCOVER, DEBT])
def test_選んだ種類の巡回の起票は_必要な理由つきで範囲へ入る(places: Places, tmp_path: Path, kind: str) -> None:  # noqa: F811
    main, clone = places.repo("main", {"sub_patrols": {TOOL: {kind: GROWTH if kind == DEBT else {}}}}), places.repo("sub")
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    plan.world.filed = [77]
    plan.world.add(77)
    assert plan.turn(clone) == [kind]
    assert plan.state["repos"][str(clone)][INSIDE] == [77] == plan.world.in_scope(str(clone), LABEL).numbers
    assert need_reason.WISH in plan.world.bodies[77]


@pytest.mark.parametrize(("chosen", "inside"), [({DEBT: {}}, [88]), ({DISCOVER: {}}, [])])
@pytest.mark.parametrize("sub", [True, False])
def test_版上げの後の測定の起票は_負債を選んだサブリポジトリだけで範囲へ入る(
    places: Places,  # noqa: F811
    tmp_path: Path,
    chosen: Any,
    inside: list[int],
    sub: bool,
) -> None:
    main, clone = places.repo("main", {"sub_patrols": {TOOL: chosen}}), places.repo("sub")
    plan = Plan(tmp_path, "a", [main], {TOOL: clone}, sub)
    entry = plan.state["repos"][str(clone)]
    plan.world.add(88)
    entry[shape.RELEASE_RUN] = shape.release_row("patch", shape.RUNNING, None)
    plan.world.releasing = lambda _main: False  # type: ignore[attr-defined,method-assign]
    plan.world.release_result = lambda _main: {"state": shape.DONE, "filed": ["https://github.com/o/r/issues/88"]}  # type: ignore[attr-defined,method-assign]
    observe._observe_release(plan.world, str(clone), entry)  # type: ignore[arg-type]
    filed.put_filed(plan.world, plan.state, str(clone), entry)  # type: ignore[arg-type]
    assert entry[INSIDE] == inside


def test_計画は_版上げの後の測定が従う決まりを残す(places: Places, tmp_path: Path) -> None:  # noqa: F811
    main, clone = places.repo("main", {"sub_patrols": {TOOL: {DEBT: GROWTH}}}), places.repo("sub")
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    folder = plan.world._run_folder(str(clone))
    plan.turn(clone)
    assert sub_repository.read_rule(folder) is True
    _set_main(main, {"sub_patrols": {TOOL: {DISCOVER: {}}}})
    plan.turn(clone)
    assert sub_repository.read_rule(folder) is False
    _set_main(main, {})
    plan.turn(clone)
    assert sub_repository.read_rule(folder) is None
