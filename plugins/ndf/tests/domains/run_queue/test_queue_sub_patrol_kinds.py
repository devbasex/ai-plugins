"""メインリポジトリの設定（`queue.sub_patrols`）で決まるサブリポジトリの、健全さの見張り・棚卸し・文書の巡回（#7271）。

設定と、ほかの計画と共有する記録は、一時の git の本物を読み書きする（`SubPatrolOps`）。計画ごとに clone と記録の保存先を分け、
測りと巡回の子プロセスだけを偽物にする。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.domains.backlog import sub_scope
from ndf.domains.queue import (
    discover,
    doc_patrol,
    doc_patrol_run,
    events,
    filed,
    health,
    patrol_record,
    shape,
    stocktake,
    stocktake_pulls,
    stocktake_run,
    watch_health,
)
from ndf.domains.queue.doc_patrol_world import Changes, DocPatrolOps
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.sub_patrol_world import SubPatrolOps
from ndf.domains.queue.sub_patrols import DEBT, DISCOVER, DOCS, HEALTH, SAME_AS_MAIN, STOCKTAKE
from ndf.domains.run import need_reason
from ndf.domains.run.spend import Spend
from ndf.domains.settings import write

from .test_queue_sub_patrols import TOOL, Places, places  # noqa: F401 fixture も持ち込む
from .test_queue_sub_reason import LABEL, Sub

LIB = "example/lib"
DAY = 24 * 3600
ALL = [STOCKTAKE, HEALTH, DOCS]
CATALOG = {"workflow": {"doc_patrol": {"catalog": "c.json"}}}
ITEM = "git-cleanup"
FILED = {STOCKTAKE: 71, HEALTH: 72, DOCS: 73}


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


class Planned(SubPatrolOps, Sub):
    """1 つの計画の外の口。子プロセスは起動を記録し、`turn` が終わらせる。サブリポジトリの個人設定は `sub`、コードの変更は `lines` 行。"""

    share_docs, doc_record, doc_setting = (DocPatrolOps.share_docs, DocPatrolOps.doc_record, DocPatrolOps.doc_setting)

    def __init__(self, folder: Path, sub: bool) -> None:
        super().__init__(sub=sub)
        self.folder, self.started, self.active = folder, list[str](), set[str]()
        self.changed, self.measured, self.since = (0, list[Optional[Sequence[str]]](), list[str]())
        self.failing = False

    def _run_folder(self, main: str) -> Path:
        return self.folder / Path(main).name

    def _issues(self, main: str) -> Any:
        return self

    def _begin(self, what: str) -> None:
        self.started.append(what)
        self.active.add(what)

    def _error(self) -> Optional[str]:
        return "落ちた" if self.failing else None

    def health_running(self, main: str) -> bool:
        return HEALTH in self.active

    def doc_running(self, main: str) -> bool:
        return DOCS in self.active

    def stocktaking(self, main: str) -> bool:
        return STOCKTAKE in self.active

    def head(self, main: str) -> str:
        return str(git_sandbox.sh(Path(main), "rev-parse", "HEAD", strip=True))

    def versioned(self, main: str) -> bool:
        return False

    def health_intervals(self, main: str) -> dict[str, float]:
        return {ITEM: DAY, "repo-size": DAY}

    def health_measure(self, main: str, due: Optional[Sequence[str]] = None) -> None:
        self.measured.append(due)
        self._begin(HEALTH)

    def health_result(self, main: str) -> dict[str, Any]:
        looked = [ITEM, "repo-size"]
        row = {"id": ITEM, "item": ITEM, "label": None, "value": 300, "over": True, "bounds": [50, 200], "evidence": [], "parts": {}}
        rows = [{**row, "broken": None, "fixed": None, "error": None}]
        return {"rows": rows, "unknown": [], "max_open": 3, "error": self._error(), health.LOOKED: looked, health.TABLES: {}}

    def titled_all(self, main: str, head: str) -> dict[int, str]:
        return {}

    def file_new(self, main: str, title: str, body: str, labels: Sequence[str] = ()) -> int:
        self.add(FILED[HEALTH], body)
        return FILED[HEALTH]

    def comment(self, main: str, number: int, text: str) -> None:
        """見張りの Issue が開いている間の値。"""

    def stocktake(self, main: str, since: str, ranks: Sequence[int] = ()) -> None:
        self.since.append(since)
        self._begin(STOCKTAKE)

    def stocktake_result(self, main: str) -> dict[str, Any]:
        self.add(FILED[STOCKTAKE])
        pull = {
            "pr": 5,
            "action": stocktake_pulls.FILE,
            "assigned": False,
            "issue": FILED[STOCKTAKE],
            "reason": "続きがある",
            "error": None,
            "updated_at": "",
        }
        return {
            **stocktake_run.empty_result(self.since[-1]),
            "assigned": [],
            "assign_note": None,
            "triaged": [pull],
            "triage_note": None,
            "error": self._error(),
        }

    def doc_changes(self, main: str, since: str) -> Changes:
        return Changes(self.changed, doc_patrol_run.version_now(Path(main)))

    def doc_patrol(self, main: str, trigger: str) -> None:
        self._begin(DOCS)
        if not self.failing:  # 巡回の子プロセスが残す記録
            row = {
                "at": _ago(0),
                "commit": self.head(main),
                "version": doc_patrol_run.version_now(Path(main)),
                "trigger": trigger,
                "hidden": [],
            }
            doc_patrol_run.write_patrolled(self._run_folder(main), row)

    def doc_result(self, main: str) -> dict[str, Any]:
        self.add(FILED[DOCS], "必要な理由: 要望（利用者向けの文書を最新に保つ巡回）\n")
        filed_rows = [{"repo": TOOL, "number": FILED[DOCS]}]
        return {"at": _ago(0), "error": self._error(), "filed": filed_rows, "summary": "", **Spend().fields()}


class Plan:
    """計画 1 つ: メインと、サブリポジトリの clone を持ち、`turn` で 3 種類の巡回の 1 周を流す。"""

    def __init__(self, root: Path, name: str, mains: list[Path], subs: Mapping[str, Path], sub: bool = True) -> None:
        self.world, self.state = Planned(root / f"{name}-runs", sub), shape.initial()
        for main in mains:
            self.state["repos"][str(main)] = {**shape.new_entry(), "name": f"example/{main.name}"}
        for repo, clone in subs.items():
            self.state["repos"][str(clone)] = {**shape.new_entry(), "name": repo, SCOPE: LABEL}
            self.set_back(clone, 100)

    def entry(self, clone: Path) -> dict[str, Any]:
        return self.state["repos"][str(clone)]  # type: ignore[no-any-return]

    def set_back(self, clone: Path, days: float) -> None:
        """この計画の手元の前回の時期を `days` 日前にする。文書は、共有の記録だけに持たせる。"""
        entry = self.entry(clone)
        entry[shape.STOCKTAKE_SINCE] = {"at": _ago(days), "commit": self.world.head(str(clone))}
        kept = {**watch_health.EMPTY, **(entry.get(health.KEY) or {})}
        entry[health.KEY] = {**kept, "error": None, health.LOOKED: dict.fromkeys(self.world.health_intervals(""), _ago(days))}

    def observe(self, clone: Path) -> None:
        world, main, entry = self.world, str(clone), self.entry(clone)
        stocktake.observe(world, self.state, main, entry)  # type: ignore[arg-type]
        watch_health.observe_health(world, self.state, main, entry)  # type: ignore[arg-type]
        doc_patrol.observe_docs(world, self.state, main, entry)  # type: ignore[arg-type]
        discover.observe_discover(world, self.state, main, entry)  # type: ignore[arg-type]
        filed.put_filed(world, self.state, main, entry)  # type: ignore[arg-type]

    def start_stocktake(self, clone: Path) -> None:
        main, entry = str(clone), self.entry(clone)
        if stocktake.startable(main, entry, self.world):  # type: ignore[arg-type]
            self.world.stocktake(main, entry[shape.STOCKTAKE_RUN]["since"])
            stocktake.settle_launch(self.state, main, None)

    def turn(self, clone: Path) -> list[str]:
        """1 周を流し、終わるまで続けて、この周に始まったものを `ALL` の順に返す。起票の順位付けの棚卸しは始めずに捨てる。"""
        before = len(self.world.started)
        self.observe(clone)
        self.start_stocktake(clone)
        self.world.active.clear()
        self.observe(clone)
        self.world.active.clear()
        entry = self.entry(clone)
        entry[shape.DISCOVER_RANKS] = []
        entry[shape.STOCKTAKE_RUN] = None
        return sorted(self.world.started[before:], key=ALL.index)

    def release(self, clone: Path, version: str) -> None:
        """新しいバージョンが出たのを測る。"""
        entry = self.entry(clone)
        looked = {"metrics": {"version": version}}
        stocktake.note_releases(self.state, {"repos": {str(clone): looked}})
        entry[events.VERSION] = version


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_FEATURE_SUB_PATROLS", "1")


def _past(clone: Path, days: float, *kinds: str) -> None:
    """共有の記録に、`days` 日前に始めて終わった巡回を書く。"""
    head = str(git_sandbox.sh(clone, "rev-parse", "HEAD", strip=True))
    for kind in kinds or ALL:
        assert patrol_record.note_patrol(clone, kind, patrol_record.read_patrol(clone, kind), _ago(days), head) is not None


def _put(repo: Path, queue: Optional[Mapping[str, Any]] = None, project: Optional[Mapping[str, Any]] = None) -> None:
    """リポジトリの共有の設定を書き、ベースブランチへ push する。"""
    for name, value in (("settings.json", None if queue is None else {"queue": queue}), ("project.json", project)):
        if value is not None:
            (repo / ".ndf" / name).write_text(json.dumps({"version": 1, **value}), encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-q", "-m", "設定", identity=True)
    git_sandbox.sh(repo, "push", "-q", "origin", "main")


def _rule(days: float, lines: int) -> dict[str, Any]:
    every = {"interval_seconds": days * DAY}
    return {HEALTH: every, STOCKTAKE: every, DOCS: {"changed_lines": lines}}


# --- 種類 ---


@pytest.mark.parametrize(
    ("chosen", "started"),
    [({HEALTH: {}}, [HEALTH]), ({STOCKTAKE: {}}, [STOCKTAKE]), ({DOCS: {}}, [DOCS]), ({DISCOVER: {}}, []), ({DEBT: {}}, [])],
)
@pytest.mark.parametrize("sub", [True, False])  # clone の個人設定 `queue.sub_repository` によらない
def test_選んだ種類だけが動く(places: Places, tmp_path: Path, chosen: Any, started: list[str], sub: bool) -> None:  # noqa: F811
    main, clone = (places.repo("main", {"sub_patrols": {TOOL: chosen}}), places.repo("sub", project=CATALOG))
    assert Plan(tmp_path, "a", [main], {TOOL: clone}, sub).turn(clone) == started


def test_設定に書いていないサブリポジトリでは_見張りだけが止まり_棚卸しは流してよい範囲の中だけを見る(
    places: Places,  # noqa: F811
    tmp_path: Path,
) -> None:
    main, clone = (places.repo("main", {"sub_patrols": {LIB: {HEALTH: {}}}}), places.repo("sub", project=CATALOG))
    for key, value in (("queue.sub_repository", "true"), ("queue.scope", "label:needs")):
        assert write.set_value(clone, key, value, "local", None, None)["status"] == "ok"
    assert Plan(tmp_path, "a", [main], {TOOL: clone}).turn(clone) == [STOCKTAKE, DOCS]
    assert sub_scope.stocktake_scope(clone, {}) == "label:needs"


@pytest.mark.parametrize(("sub", "started"), [(True, [STOCKTAKE, DOCS]), (False, ALL)])
def test_フラグが_Off_なら今までどおり始まり_共有の記録も使わない(
    places: Places,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sub: bool,
    started: list[str],
) -> None:
    monkeypatch.setenv("NDF_FEATURE_SUB_PATROLS", "0")
    main, clone = (places.repo("main", {"sub_patrols": {TOOL: {}}}), places.repo("sub", project=CATALOG))
    assert Plan(tmp_path, "a", [main], {TOOL: clone}, sub).turn(clone) == started
    assert [patrol_record.read_patrol(clone, kind) for kind in ALL] == [None, None, None]


def test_棚卸しを選んでいなければ_ほかの巡回の起票に順位を付ける棚卸しも待たせない(places: Places, tmp_path: Path) -> None:  # noqa: F811
    main, clone = (places.repo("main", {"sub_patrols": {TOOL: {HEALTH: {}}}}), places.repo("sub"))
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    for _ in range(2):
        plan.observe(clone)
        plan.world.active.clear()
    assert plan.entry(clone)[shape.DISCOVER_RANKS] == [FILED[HEALTH]]
    assert plan.entry(clone)[shape.STOCKTAKE_RUN] is None


# --- 頻度 ---


def test_頻度を変えると_そのサブリポジトリの次の時期だけが変わる(places: Places, tmp_path: Path) -> None:  # noqa: F811
    main = places.repo("main", {"sub_patrols": {TOOL: _rule(9, 500), LIB: _rule(9, 500)}})
    tool, lib = (places.repo("tool", project=CATALOG), places.repo("lib", project=CATALOG))
    _past(tool, 5)
    _past(lib, 5)
    plan = Plan(tmp_path, "a", [main], {TOOL: tool, LIB: lib})
    plan.world.changed = 300
    assert (plan.turn(tool), plan.turn(lib)) == ([], [])
    _put(main, {"sub_patrols": {TOOL: _rule(4, 300), LIB: _rule(9, 500)}})
    assert (plan.turn(tool), plan.turn(lib)) == (ALL, [])
    others = [str(tool), str(lib)]
    assert [plan.world.sub_patrol(others, str(main), "example/main", kind) for kind in ALL] == [None] * 3  # メインは今の設定のまま


@pytest.mark.parametrize(("ago", "lines", "started"), [(3.9, 299, []), (4.1, 300, [HEALTH, DOCS])])
def test_見張りは書いた間隔がたったとき_文書の巡回は書いた行数に達したときに始まる(
    places: Places,  # noqa: F811
    tmp_path: Path,
    ago: float,
    lines: int,
    started: list[str],
) -> None:
    chosen = {kind: value for kind, value in _rule(4, 300).items() if kind != STOCKTAKE}
    main, clone = (places.repo("main", {"sub_patrols": {TOOL: chosen}}), places.repo("sub", project=CATALOG))
    _past(clone, ago, HEALTH, DOCS)
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    plan.world.changed = lines
    assert plan.turn(clone) == started


def test_メインと同じなら_メインの頻度を変えると一緒に変わる(
    places: Places,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def project(days: int, lines: int) -> dict[str, Any]:
        items = {name: {"every_hours": days * 24} for name in (ITEM, "repo-size")}
        return {"workflow": {"doc_patrol": {"catalog": "c.json", "changed_lines": lines}, "health": {"items": items}}}

    main = places.repo("main", {"sub_patrols": {TOOL: SAME_AS_MAIN}}, project(9, 500))
    clone = places.repo("sub", project=CATALOG)
    every = [9 * DAY]
    monkeypatch.setattr(stocktake_run, "interval", lambda: every[0])  # 棚卸しの間隔は PC の設定で、メインと同じ値になる
    _past(clone, 5, STOCKTAKE, DOCS, f"{HEALTH}-{ITEM}", f"{HEALTH}-repo-size")
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    plan.world.changed = 300
    assert plan.turn(clone) == []
    every[0] = 4 * DAY
    _put(main, project=project(4, 299))
    assert plan.turn(clone) == ALL


@pytest.mark.parametrize(("times", "started"), [(0.9, []), (1.1, ALL)])
def test_頻度を書いていなければ_サブリポジトリの今の既定で動く(
    places: Places,  # noqa: F811
    tmp_path: Path,
    times: float,
    started: list[str],
) -> None:
    main = places.repo("main", {"sub_patrols": {TOOL: {kind: {} for kind in ALL}}})
    own = {"workflow": {"doc_patrol": {"catalog": "c.json", "changed_lines": 700}}}
    clone = places.repo("sub", project=own)
    _past(clone, times * health.health_interval() / DAY, HEALTH)
    _past(clone, times * stocktake_run.interval() / DAY, STOCKTAKE)
    _past(clone, 30, DOCS)
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    plan.world.changed = int(700 * times)
    assert plan.turn(clone) == started


def test_自分の間隔を持つ見るものは_ほかと別に数え_書いた間隔より早くは測らない(places: Places, tmp_path: Path) -> None:  # noqa: F811
    main = places.repo("main", {"sub_patrols": {TOOL: {HEALTH: {"interval_seconds": 2 * DAY}}}})
    items = {ITEM: {"every_hours": 24 * 7}, "repo-size": {"every_hours": 1}}
    clone = places.repo("sub", project={"workflow": {"health": {"items": items}}})
    found = Planned(tmp_path, True).sub_patrol([str(main)], str(clone), TOOL, HEALTH)
    assert found is not None
    assert found.frequency == {"interval_seconds": 2 * DAY, ITEM: 7 * DAY, "repo-size": 2 * DAY}
    _past(clone, 3, f"{HEALTH}-{ITEM}", f"{HEALTH}-repo-size")
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    assert plan.turn(clone) == [HEALTH]
    assert plan.world.measured == [["repo-size"]]


# --- 2 つの計画 ---


@pytest.fixture
def pair(places: Places, tmp_path: Path) -> tuple[Plan, Path, Plan, Path]:  # noqa: F811
    """同じサブリポジトリを、別の clone と別の設定で持つ 2 つの計画。1 つ目は 9 日か 500 行、2 つ目は 4 日か 300 行ごと。"""
    one = places.repo("one", {"sub_patrols": {TOOL: _rule(9, 500)}})
    two = places.repo("two", {"sub_patrols": {TOOL: _rule(4, 300)}})
    here, there = places.repo("sub", project=CATALOG), places.clone("sub", "sub-2")
    return (Plan(tmp_path, "a", [one], {TOOL: here}), here, Plan(tmp_path, "b", [two], {TOOL: there}), there)


def test_2_つの計画は前回の時期を共有し_短い方の頻度で_1_回ずつ動く(pair: tuple[Plan, Path, Plan, Path]) -> None:
    a, here, b, there = pair
    _past(here, 5)
    a.world.changed = b.world.changed = 400
    assert (a.turn(here), b.turn(there)) == ([], ALL)
    assert (a.turn(here), b.turn(there)) == ([], [])
    _past(here, 10)  # 長い方の間隔も過ぎた後は、先に見た計画だけが動く
    a.set_back(here, 100)
    b.set_back(there, 100)
    a.world.changed = b.world.changed = 600
    assert (a.turn(here), b.turn(there)) == (ALL, [])


def test_同時に時期が来ても_始めると書けた計画だけが動く(pair: tuple[Plan, Path, Plan, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    a, here, b, there = pair
    _past(here, 10)
    a.world.changed = b.world.changed = 600
    read = b.world.patrol_record
    seen = {kind: read(str(there), kind) for kind in ALL}
    monkeypatch.setattr(b.world, "share_docs", lambda _main: seen[DOCS])
    monkeypatch.setattr(b.world, "patrol_record", lambda _main, kind: seen[kind])  # 1 つ目の計画が始める前に読んだ記録
    doc_patrol_run.write_patrolled(b.world._run_folder(str(there)), {"at": _ago(10), "commit": "c", "version": "v1", "hidden": []})
    assert (a.turn(here), b.turn(there)) == (ALL, [])


def test_片方だけが選んだ種類は_選んでいないメインの計画からは始まらない(places: Places, tmp_path: Path) -> None:  # noqa: F811
    one = places.repo("one", {"sub_patrols": {TOOL: {HEALTH: {}}}})
    two = places.repo("two", {"sub_patrols": {TOOL: {STOCKTAKE: {}, DOCS: {}}}})
    here, there = places.repo("sub", project=CATALOG), places.clone("sub", "sub-2")
    assert Plan(tmp_path, "a", [one], {TOOL: here}).turn(here) == [HEALTH]
    assert Plan(tmp_path, "b", [two], {TOOL: there}).turn(there) == [STOCKTAKE, DOCS]


def test_失敗した巡回も_ほかの計画が続けてやり直さない(pair: tuple[Plan, Path, Plan, Path]) -> None:
    a, here, b, there = pair
    _past(here, 10)
    a.world.changed = b.world.changed = 600
    a.world.failing = True
    assert (a.turn(here), b.turn(there)) == (ALL, [])


def test_ほかの計画の棚卸しの後は_その計画が見た所を差分の起点にする(pair: tuple[Plan, Path, Plan, Path]) -> None:
    a, here, b, there = pair
    first = a.world.head(str(here))
    _past(here, 10)
    _put(there, project={**CATALOG, "x": 1})
    assert STOCKTAKE in b.turn(there)
    _past(here, 10, HEALTH, DOCS)
    seen = patrol_record.read_patrol(here, STOCKTAKE)
    assert seen is not None and seen.commit == b.world.head(str(there)) != first
    assert patrol_record.note_patrol(here, STOCKTAKE, seen, _ago(10), seen.commit) is not None
    assert STOCKTAKE in a.turn(here)
    assert a.world.since == [seen.commit]


def test_バージョンごとの棚卸しは_同じバージョンを_2_つの計画で重ねない(places: Places, tmp_path: Path) -> None:  # noqa: F811
    main = places.repo("main", {"sub_patrols": {TOOL: {STOCKTAKE: {}}}})
    project = json.loads((Path(__file__).parents[5] / ".ndf/project.json").read_text(encoding="utf-8"))
    here = places.repo("sub", project=project)  # バージョンを持つ、このリポジトリの設定
    there = places.clone("sub", "sub-2")
    a, b = (Plan(tmp_path, "a", [main], {TOOL: here}), Plan(tmp_path, "b", [main], {TOOL: there}))
    assert (a.turn(here), b.turn(there)) == ([], [])  # 間隔では始まらない
    for plan, clone in ((a, here), (b, there)):
        plan.entry(clone)[events.VERSION] = "v1"
        plan.release(clone, "v2")
    assert (a.turn(here), b.turn(there)) == ([STOCKTAKE], [])
    assert a.world.since == ["v1"]


# --- 起票 ---


@pytest.mark.parametrize("kind", ALL)
def test_選んだ巡回が起票した_Issue_は範囲に入り_必要な理由が無いとして外れない(
    places: Places,  # noqa: F811
    tmp_path: Path,
    kind: str,
) -> None:
    main, clone = (places.repo("main", {"sub_patrols": {TOOL: {kind: {}}}}), places.repo("sub", project=CATALOG))
    plan = Plan(tmp_path, "a", [main], {TOOL: clone})
    assert plan.turn(clone) == [kind]
    assert plan.entry(clone)[INSIDE] == [FILED[kind]] == plan.world.in_scope(str(clone), LABEL).numbers
    assert need_reason.reason_of(plan.world.body(FILED[kind])) is not None


@pytest.mark.parametrize("sub", [True, False])
@pytest.mark.parametrize("kind", [HEALTH, STOCKTAKE])
def test_選んでいない種類の起票は範囲に入らない(places: Places, tmp_path: Path, kind: str, sub: bool) -> None:  # noqa: F811
    main, clone = (places.repo("main", {"sub_patrols": {TOOL: {DOCS: {}}}}), places.repo("sub"))
    plan = Plan(tmp_path, "a", [main], {TOOL: clone}, sub)
    plan.world.add(80)
    filed.note_filed(plan.entry(clone), [80], patrol=kind)
    filed.put_filed(plan.world, plan.state, str(clone), plan.entry(clone))  # type: ignore[arg-type]
    assert plan.entry(clone)[INSIDE] == [] and plan.world.labels[80] == set()


# --- 測りの子プロセス ---


def test_計画が決めた見るものだけを_子プロセスが測る(places: Places, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    clone = places.repo("sub")
    asked: list[str] = []
    monkeypatch.setattr(health, "_measured_rows", lambda item, _asked: (asked.append(item.id), ([], []))[1])
    folder = health.debt_run.patrol_folder(clone)
    folder.mkdir(parents=True, exist_ok=True)
    health.write_due(folder, [ITEM])
    assert health.measure_all(clone, {})["status"] == "ok" and asked == [ITEM]
    health.write_due(folder, None)
    health.measure_all(clone, {})
    assert len(asked) > 2  # 計画が決めなければ、間隔のたったものをすべて測る
