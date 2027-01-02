"""`ndf supervisor` が課題発見（`ndf discover --plan`）を呼ぶ（#6576）: 着手できる待機の Issue がしきい値を下回るか、前回から決まった時間が
たつと空いたスロットで呼び、最短の間隔の中では呼ばず、起票の無かった回の後は間隔を延ばし、設定で止められ、起票があれば棚卸しで順位を
付けさせて判断へ渡す。外の口（`World`）は偽物に差し替える。"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import settings
from ndf.domains.queue import discover, discover_run, events, plan, scope, shape, starts, status, stocktake, trigger, wait
from ndf.domains.run import discovered

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む

HOUR = 3600.0
TIMING = discover.Timing(below=3, interval=7 * 24 * HOUR, min_seconds=6 * HOUR)
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
FILED = {"filed": [41], "dropped": [{"aspect": "development", "title": "遅いテスト", "reason": "根拠が無い"}], "private": 0, "error": None,
         "summary": "課題発見: 開発 × .github を調べ、起票 1（#41）・落とした 1（根拠が無い 1）"}  # fmt: skip


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


def _record(at: Optional[str] = None, empty: int = 0) -> dict[str, Any]:
    return {"at": at, "empty": empty, "turn": 0, "places": {}}


def set_ranks(count: int, seconds: float = 86400) -> None:
    """順位を付けるためだけの棚卸しを流す件数と時間を、所有PC の設定に書く。"""
    path = settings.scope_dir(os.environ) / "pc.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"version": 1, "queue": {"stocktake_rank_count": count, "stocktake_rank_seconds": seconds}}
    path.write_text(json.dumps(body), encoding="utf-8")


class Discovering(Fake):
    """課題発見の起動と結果を記録する外の口。`active` の間は課題発見が動いている。棚卸しは起動を記録するだけ。"""

    def __init__(self, answers: Sequence[dict[str, Any]] = (), concurrency: int = 2) -> None:
        super().__init__([*answers] or [answer() for _ in range(4)], concurrency)
        self.active, self.stocking, self.result = False, False, dict(FILED)
        self.timing, self.record = TIMING, _record()
        self.ranks: list[int] = []

    def discovering(self, main: str) -> bool:
        return self.active

    def discover(self, main: str) -> None:
        self.calls.append(("discover",))
        self.active = True

    def discover_result(self, main: str) -> dict[str, Any]:
        return dict(self.result)

    def discover_record(self, main: str) -> dict[str, Any]:
        return dict(self.record)

    def discover_timing(self, main: str) -> discover.Timing:
        return self.timing

    def head(self, main: str) -> str:
        return "c1"

    def stocktaking(self, main: str) -> bool:
        return self.stocking

    def stocktake(self, main: str, since: str, ranks: Sequence[int] = ()) -> None:
        self.calls.append(("stocktake", since, tuple(ranks)))
        self.stocking = True

    def launched(self) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == "discover"]


# --- 呼ぶ時期（表） ----------------------------------


@pytest.mark.parametrize(
    ("hours", "empty", "ready", "called"),
    [
        (None, 0, 5, True),  # まだ流していない
        (1, 0, 0, False),  # 待機が 0 件でも、最短の間隔（6 時間）の中では呼ばない
        (7, 0, 2, True),  # 最短の間隔を過ぎ、着手できる待機が 2 件でしきい値 3 件を下回った
        (7, 0, 3, False),  # しきい値に届いていて、前回から 7 日たっていない
        (7 * 24, 0, 10, True),  # 待機が多くても、前回から 7 日たった
        (13, 1, 0, True),  # 起票の無かった回が 1 回: 最短の間隔は 12 時間
        (13, 2, 0, False),  # 2 回続くと 24 時間に延びる
        (25, 2, 0, True),
        (7 * 24 - 1, 10, 0, False),  # 延ばしても上限は 7 日
        (7 * 24, 10, 0, True),
    ],
)
def test_待機がしきい値を下回るか前回から決まった時間がたつと呼び_最短の間隔の中では呼ばず_起票の無かった回の後は間隔が延びる(
    hours: Optional[float], empty: int, ready: int, called: bool
) -> None:
    at = None if hours is None else (NOW - timedelta(hours=hours)).isoformat()
    assert (discover.discover_reason(TIMING, _record(at, empty), None, ready, NOW) is not None) is called


def test_計画が起動した時刻も前回に数え_結果を出さずに落ちた回を最短の間隔の中で起動し直さない() -> None:
    launched = (NOW - timedelta(hours=1)).isoformat()
    assert discover.discover_reason(TIMING, _record(None), launched, 0, NOW) is None


def test_既定の時期は上限の設定から読む(tmp_path: Path) -> None:
    timing = discover.timing_of(str(tmp_path), os.environ)
    assert (timing.below, timing.interval, timing.min_seconds) == (3, 7 * 24 * HOUR, 6 * HOUR)


# --- 計画の周 ----------------------------------


def test_着手できる待機がしきい値を下回ると空いたスロットで呼び_流している間は_1_本に数えて_2_本目を起動しない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    world = Discovering()
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [("discover",)]
    assert shape.slots_used(state) == 1  # 流している課題発見も同時に流す数に数える
    (item,) = [i for i in status.state_result("queue", tmp_path, None)["items"] if i["kind"] == discover.KIND]
    assert item["result"] == "running"
    world.record = _record(_ago(0))
    _turn_with_wish(tmp_path, world, "続ける")
    assert world.launched() == [("discover",)]


def test_待機の_Issue_を先に流し_残った空きが無ければ呼ばず_流れている_ndf_run_を止めない(tmp_path: Path) -> None:
    world = Discovering([answer(queue=[1])] + [answer() for _ in range(3)], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    assert ("launch", 1) in world.calls
    assert world.launched() == [] and not any(c[0] == "stop" for c in world.calls)


def test_最短の間隔の中では呼ばない(tmp_path: Path) -> None:
    world = Discovering()
    world.record = _record(_ago(1))  # 人が 1 時間前に Skill から呼んだ
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == []


def test_起票があると棚卸しが流れて起票した_Issue_に順位を付け_判断が待機へ入れる(tmp_path: Path) -> None:
    set_ranks(1)
    world = Discovering([answer(), answer(queue=[41]), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [("discover",)]
    world.active = False  # 課題発見が終わり、#41 を起票した
    world.record = _record(_ago(0))
    state = plan.turn(tmp_path, world)
    assert ("stocktake", "c1", (41,)) in world.calls  # 起票した番号を棚卸しへ渡して順位を付けさせる
    entry = state["repos"][MAIN]
    assert entry[shape.DISCOVER_RANKS] == []  # 渡したので空にする
    assert 41 in entry[shape.INSIDE]
    judged = [c for c in world.calls if c[0] == "judge"]
    assert any("課題発見が #41 を起票した" in r for r in judged[-1][1])  # 判断へ出来事として渡す
    assert 41 in entry["queue"] or 41 in entry["running"]  # 判断がほかの Issue と同じく待機へ入れる
    (item,) = discover.discover_items(MAIN, entry)  # `--status` の課題発見の項目
    assert (item["result"], item["reason"]) == ("done", FILED["summary"])
    found = [e for e in events.events_of(state) if e["kind"] == events.DISCOVERED]
    items = wait.wait_result("queue", wait.Seen(state, found, 0, events.last_number(state), wait.EVENT))["items"]
    assert [(i["name"], i["result"], i["reason"]) for i in items if i["name"] == discover.KIND] == [
        (discover.KIND, events.DISCOVERED, FILED["summary"])
    ]


def test_棚卸しが流れていれば_終わった後に順位を付ける棚卸しを待たせる() -> None:
    set_ranks(1)
    world = Discovering()
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.DISCOVER_RUN] = {"state": shape.RUNNING, "at": _ago(1)}
    entry[shape.STOCKTAKE_RUN] = {"state": shape.RUNNING, "since": "v1", "why": "版上げ"}
    happened = discover.observe_discover(world, state, MAIN, entry)
    assert happened and entry[shape.DISCOVER_RANKS] == [41]
    assert entry[shape.STOCKTAKE_RUN]["why"] == "版上げ"  # 流している棚卸しには重ねない
    entry[shape.STOCKTAKE_RUN] = None  # 棚卸しが終わった
    discover.observe_discover(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN]["state"] == stocktake.DUE and "#41" in entry[shape.STOCKTAKE_RUN]["why"]


# --- 順位待ちの番号をまとめて 1 回の棚卸しへ渡す（#8165） ----------------------------------


def _waiting(ranks: list[int], hours: Optional[float]) -> dict[str, Any]:
    """順位待ちの番号 `ranks` を持ち、最も古い番号が `hours` 時間前に入った（None は時刻の項目の無い）計画を 1 周読んだ後の項目。"""
    entry = shape.new_entry()
    entry[shape.DISCOVER_RANKS] = ranks
    del entry[shape.DISCOVER_RANKS_AT]
    if hours is not None:
        entry[shape.DISCOVER_RANKS_AT] = _ago(hours)
    state = {**shape.initial(), "repos": {MAIN: entry}}
    discover.observe_discover(Discovering(), state, MAIN, entry)
    return entry


@pytest.mark.parametrize(
    ("ranks", "hours", "due"),
    [
        ([1, 2, 3, 4], 23, False),  # 既定は 5 件か 24 時間。どちらにも届かない
        ([1, 2, 3, 4, 5], 0, True),  # 件数に達した
        ([1], 25, True),  # 1 件でも、最も古い番号が時間を過ぎた
        ([], 25, False),  # 番号が無い
    ],
)
def test_順位待ちの番号が既定の件数に達するか_最も古い番号が既定の時間を過ぎたときだけ棚卸しを待たせる(
    ranks: list[int], hours: float, due: bool
) -> None:
    run = _waiting(ranks, hours)[shape.STOCKTAKE_RUN]
    assert (run is not None) is due
    if run is not None:
        assert run["state"] == stocktake.DUE and all(f"#{n}" in run["why"] for n in ranks)  # まとめて 1 回で渡す


@pytest.mark.parametrize(("count", "seconds", "due"), [(3, 7200, False), (2, 7200, True), (3, 1800, True)])
def test_順位待ちの件数と時間は設定で変えられる(count: int, seconds: float, due: bool) -> None:
    set_ranks(count, seconds)
    assert (_waiting([1, 2], 1)[shape.STOCKTAKE_RUN] is not None) is due


def test_時刻の項目の無い前の形の計画は_読んだ時刻から数え_次の周で数え直さない() -> None:
    entry = _waiting([1], None)
    first = entry[shape.DISCOVER_RANKS_AT]
    assert entry[shape.STOCKTAKE_RUN] is None and datetime.now(timezone.utc) - datetime.fromisoformat(first) < timedelta(minutes=1)
    entry[shape.DISCOVER_RANKS_AT] = kept = _ago(5)
    entry[shape.DISCOVER_RANKS] = [1, 2]  # 後から番号が増えた
    discover.observe_discover(Discovering(), {**shape.initial(), "repos": {MAIN: entry}}, MAIN, entry)
    assert entry[shape.DISCOVER_RANKS_AT] == kept


class Releasing(Discovering):
    """測るたびに `version` のバージョンを返す外の口。`has_versions` が偽ならリリースを持たない。"""

    version, has_versions = "v1.0.0", True

    def measure(self, main: str, last: Any) -> trigger.Measured:
        return trigger.Measured("c1", 0, 0, self.version)

    def versioned(self, main: str) -> bool:
        return self.has_versions


def _filed_41(tmp_path: Path, world: Releasing) -> None:
    """課題発見が #41 を起票して終わり、その番号が順位待ちに残った計画を作る。"""
    plan.turn(tmp_path, world, [MAIN])
    world.active, world.record = False, _record(_ago(0))
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert not [c for c in world.calls if c[0] == "stocktake"]  # 起票だけでは流さない
    assert entry[shape.DISCOVER_RANKS] == [41] and entry[shape.DISCOVER_RANKS_AT] is not None


@pytest.mark.parametrize(("has_versions", "since"), [(True, "v1.0.0"), (False, "c1")])
def test_新しいバージョンか間隔の棚卸しが先に来たら_順位待ちの番号をその回へまとめて渡して空にする(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_versions: bool, since: str
) -> None:
    world = Releasing()
    world.has_versions = has_versions
    _filed_41(tmp_path, world)
    if has_versions:
        world.version = "v1.0.1"
        monkeypatch.setattr(stocktake, "releases_interval", lambda: 0.0)
    else:
        monkeypatch.setattr(stocktake, "interval", lambda: 0.0)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [c for c in world.calls if c[0] == "stocktake"] == [("stocktake", since, (41,))]
    assert (entry[shape.DISCOVER_RANKS], entry[shape.DISCOVER_RANKS_AT]) == ([], None)


def test_終わった回は_1_行と観点ごとの数と割合の_1_行を人へ知らせ_止まった回はこの知らせを送らない() -> None:
    world = Discovering()
    rows = [{"body": discovered.HEADING.format(name="開発"), "state": "open", "state_reason": None}]
    world.result = {**FILED, discover_run.COUNTS: discovered.discovered_counts(rows)}
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.DISCOVER_RUN] = {"state": shape.RUNNING, "at": _ago(1)}
    discover.observe_discover(world, state, MAIN, entry)
    assert world.notices == [
        (
            discover.NOTICE,
            f"{FILED['summary']}\n課題発見が起票した Issue: 設計 0 件 / 不具合 0 件 / 非機能 0 件 / 開発 1 件（直った 0（0%）・やらない 0（0%）・開いている 1（100%））",
        )
    ]
    world.notices, world.result = [], {**FILED, "error": "落ちた"}
    entry[shape.DISCOVER_RUN] = {"state": shape.RUNNING, "at": _ago(1)}
    discover.observe_discover(world, state, MAIN, entry)
    assert world.notices == []  # 止まりは事象（止まり）に残る


def test_起動できなければ理由を結果に残し_その時刻から最短の間隔を数える() -> None:
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    starts.settle_start(state, MAIN, 0, discover.KIND, "起動できない")
    assert entry[shape.DISCOVER_RUN] is None and "起動できない" in entry[shape.DISCOVER_LAST]["error"]
    assert events.events_of(state)[-1]["kind"] == events.STUCK
    assert discover.discover_reason(TIMING, _record(None), discover.launched_at(entry), 0, datetime.now(timezone.utc)) is None


def test_着手できる待機は条件待ちと_blocked_by_を数えない() -> None:
    entry = shape.new_entry()
    entry["queue"], entry["blocked"], entry[scope.AUTHORS] = [1, 2, 3], [2], "all"
    assert starts.ready_queue(entry) == [1, 3]


# --- 失敗した回の出し方（#6633） ----------------------------------

FAILED = {"filed": [], "dropped": [], "private": 0, "error": "課題発見が結果を出さずに終わった: AttributeError"}


def _fail_once(world: Discovering, state: dict[str, Any], entry: dict[str, Any]) -> None:
    world.result = dict(FAILED)
    entry[shape.DISCOVER_RUN] = {"state": shape.RUNNING, "at": _ago(1)}
    discover.observe_discover(world, state, MAIN, entry)


def _failed_entry(world: Discovering, times: int) -> dict[str, Any]:
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    for _ in range(times):
        _fail_once(world, state, entry)
    return entry


def test_課題発見が_1_回失敗しても止まりに出さず_流し直すことと理由を出す(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    (item,) = discover.discover_items(MAIN, _failed_entry(Discovering(), 1))
    assert item["result"] == shape.RETRYING
    assert "流し直す" in item["reason"] and "AttributeError" in item["reason"]


@pytest.mark.parametrize(("times", "shown"), [(shape.RETRY_LIMIT - 1, shape.RETRYING), (shape.RETRY_LIMIT, "stuck")])
def test_同じ失敗が決めた回数続くと止まりになる(monkeypatch: pytest.MonkeyPatch, times: int, shown: str) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    (item,) = discover.discover_items(MAIN, _failed_entry(Discovering(), times))
    assert item["result"] == shown


def test_成功した回の後は失敗の数を数え直す(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    world = Discovering()
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    for _ in range(shape.RETRY_LIMIT - 1):
        _fail_once(world, state, entry)
    world.result = dict(FILED)
    entry[shape.DISCOVER_RUN] = {"state": shape.RUNNING, "at": _ago(1)}
    discover.observe_discover(world, state, MAIN, entry)
    _fail_once(world, state, entry)
    (item,) = discover.discover_items(MAIN, entry)
    assert item["result"] == shape.RETRYING


@pytest.mark.parametrize("old", [{"version": "12.4.28", "failed_times": shape.RETRY_LIMIT}, {}])
def test_前のバージョンとバージョンを持たない失敗の記録は出さない(monkeypatch: pytest.MonkeyPatch, old: dict[str, Any]) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    entry = shape.new_entry()
    entry[shape.DISCOVER_LAST] = {"at": _ago(48), **FAILED, **old}  # `{}` は #6633 の前の形（バージョンも回数も持たない）
    assert discover.discover_items(MAIN, entry) == []


def test_前のバージョンの失敗は新しいバージョンの失敗の回数に数えない(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    world = Discovering()
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.DISCOVER_LAST] = {"at": _ago(48), **FAILED, "version": "12.4.28", "failed_times": shape.RETRY_LIMIT}
    _fail_once(world, state, entry)
    (item,) = discover.discover_items(MAIN, entry)
    assert item["result"] == shape.RETRYING


def test_人が流した課題発見が結果を出して終わると前の失敗を出さない(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    world = Discovering()
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    for _ in range(shape.RETRY_LIMIT):
        _fail_once(world, state, entry)
    world.record = _record(_ago(0))  # 人が Skill から呼んだ回が、この後に終わった
    entry[shape.DISCOVER_LAST]["at"] = _ago(1)
    discover.observe_discover(world, state, MAIN, entry)
    (item,) = discover.discover_items(MAIN, entry)
    assert item["result"] == "done"


def test_失敗の後に終わった回が無ければ失敗の記録を替えない(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover.upgrade, "OWN_VERSION", "12.4.30")
    world = Discovering()
    world.record = _record(_ago(2))  # 失敗より前に終わった回
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    _fail_once(world, state, entry)
    discover.observe_discover(world, state, MAIN, entry)
    (item,) = discover.discover_items(MAIN, entry)
    assert item["result"] == shape.RETRYING
