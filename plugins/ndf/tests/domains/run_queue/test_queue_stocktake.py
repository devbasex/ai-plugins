"""`ndf supervisor` が棚卸しを流す（#6439）: 版上げの後（リリースを持たないリポジトリは決まった間隔ごと）に差分の棚卸しを 1 回流し、
見直し・大整理は起動の判定どおりに大整理を先に流し、同時に流す数の上限に数え、人の判断待ちを `ndf ask` の質問にして、結果を
`--status` と `--wait` に出す。外の口（`World`）と棚卸しの AI は偽物に差し替える。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf import contracts
from ndf.contracts import result
from ndf.core import places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import shape as ask_shape
from ndf.domains.ask import store, window
from ndf.domains.queue import (
    asked_issue,
    events,
    patrol_record,
    plan,
    shape,
    starts,
    status,
    stocktake,
    stocktake_asks,
    stocktake_material,
    stocktake_pulls,
    stocktake_run,
    stocktake_seen,
    take_ready,
    trigger,
    wait,
)
from ndf.domains.queue.sub_patrols import Patrol
from ndf.domains.run import lock, spend
from ndf.domains.run.ai import Failed

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む

DONE = {"since": "v1.0.0", "depths": [{"depth": "diff", "error": None}], "fixed": 3, "closed": 1, "error": None,
        "pending": [{"issue": 12, "action": "やらない", "reason": "目的が無くなった", "depth": "diff"}]}  # fmt: skip


class Stocktaking(Fake):
    """測るたびに `version` のバージョンを返し、棚卸しの起動と結果を記録する外の口。`active` の間は棚卸しが動いている。"""

    def __init__(self, concurrency: int = 2, has_versions: bool = True) -> None:
        super().__init__([answer() for _ in range(6)], concurrency)
        self.version: Optional[str] = "v1.0.0"
        self.has_versions, self.active, self.result = has_versions, False, dict(DONE)
        self.asked: list[dict[str, Any]] = []
        self.busy = False  # ほかが棚卸しのロックを持っているか（#6648）

    def measure(self, main: str, last: Any) -> trigger.Measured:
        return trigger.Measured("c1", 0, 0, self.version)

    def versioned(self, main: str) -> bool:
        return self.has_versions

    def head(self, main: str) -> str:
        return "c1"

    def stocktaking(self, main: str) -> bool:
        return self.active

    def stocktake(self, main: str, since: str, ranks: Sequence[int] = ()) -> None:
        self.calls.append(("stocktake", since))
        self.ranks = list(ranks)  # 課題発見が起票して順位を付けさせる番号（#6576）
        self.active = True

    def stocktake_result(self, main: str) -> dict[str, Any]:
        return dict(self.result)

    def stocktake_busy(self, main: str) -> bool:
        return self.busy

    def ask_stocktake(self, main: str, row: Any) -> None:
        self.asked.append(dict(row))

    def started(self) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == "stocktake"]


def _pass_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    """続いた版上げをまとめる間隔が過ぎたことにする。"""
    monkeypatch.setattr(stocktake, "releases_interval", lambda: 0.0)


def test_版上げの後に前のバージョンを起点に差分の棚卸しを_1_回だけ流し_結果を_status_と_wait_に出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Stocktaking()
    plan.turn(tmp_path, world, [MAIN])
    assert world.started() == []  # バージョンが出るまでは流さない
    world.version = "v1.0.1"
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    _pass_interval(monkeypatch)
    state = plan.turn(tmp_path, world)
    assert world.started() == [("stocktake", "v1.0.0")]
    assert shape.slots_used(state) == 1  # 流している棚卸しも同時に流す数に数える
    (item,) = [i for i in status.state_result("queue", tmp_path, None)["items"] if i["kind"] == stocktake.KIND]
    assert item["result"] == "running"
    world.active = False  # 棚卸しが終わった
    state = _turn_with_wish(tmp_path, world, "続ける")
    assert world.started() == [("stocktake", "v1.0.0")]  # 同じバージョンでは 2 回流さない
    assert world.asked == DONE["pending"]  # 人の判断待ちを ndf ask の質問にする
    (item,) = [i for i in status.state_result("queue", tmp_path, None)["items"] if i["kind"] == stocktake.KIND]
    assert (item["result"], item["fixed"], item["closed"], item["pending"]) == ("done", 3, 1, DONE["pending"])
    found = [e for e in events.events_of(state) if e["repo"] == MAIN and e["kind"] in (events.STOCKTAKE, events.ASKING)]
    items = wait.wait_result("queue", wait.Seen(state, found, 0, events.last_number(state), wait.EVENT))["items"]
    assert [(i["kind"], i["name"], i["result"]) for i in items if i["kind"] != "issue" or i["result"] == "asking"] == [
        (stocktake.KIND, "diff", "done"),
        ("issue", "#12", "asking"),
    ]
    assert (items[0]["fixed"], items[0]["closed"]) == (3, 1)


def _release(state: dict[str, Any], version: str) -> None:
    """バージョン `version` が出たのを測った周を写す。"""
    looked = {"repos": {MAIN: {"metrics": {"version": version}}}}
    stocktake.note_releases(state, looked)
    events.note_looked(state, looked)


def test_間隔の中で続いた版上げは_最初の起点の_1_回にまとめ_流している間の版上げも次の回が拾う(monkeypatch: pytest.MonkeyPatch) -> None:
    world, state = Stocktaking(), shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    for version in ("v1.0.0", "v1.0.1", "v1.0.2", "v1.1.0"):
        _release(state, version)
        stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN] is None
    (item,) = stocktake.status_items(MAIN, entry)
    assert item["result"] == "queued" and "v1.1.0" in item["reason"]
    _pass_interval(monkeypatch)
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN]["since"] == "v1.0.0"
    stocktake.settle_launch(state, MAIN, None)
    world.active = True
    _release(state, "v1.1.1")  # 棚卸しを流している間に出た
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN]["state"] == shape.RUNNING
    world.active = False
    stocktake.observe(world, state, MAIN, entry)
    assert (entry[shape.STOCKTAKE_RUN]["state"], entry[shape.STOCKTAKE_RUN]["since"]) == (stocktake.DUE, "v1.1.0")


CRASHED = {**stocktake_run.empty_result(None), "error": "結果を出さずに落ちた"}
DIFF_FAILED = {**CRASHED, "since": "v1.0.0", "depths": [{"depth": "diff", "error": "AI が失敗した"}]}


def _seen_v1(monkeypatch: pytest.MonkeyPatch) -> tuple[Stocktaking, dict[str, Any], dict[str, Any]]:
    """v1.0.0 まで測った計画。"""
    _pass_interval(monkeypatch)
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    _release(state, "v1.0.0")
    return Stocktaking(), state, entry


def _since_of(world: Stocktaking, state: dict[str, Any], version: str) -> str:
    """バージョン `version` が出た後に待たせた棚卸しの起点。"""
    _release(state, version)
    stocktake.observe(world, state, MAIN, state["repos"][MAIN])
    return str(state["repos"][MAIN][shape.STOCKTAKE_RUN]["since"])


def _end(world: Stocktaking, state: dict[str, Any], got: dict[str, Any]) -> None:
    """待たせている棚卸しを起動し、結果 `got` で終わらせる。すぐには流し直さない。"""
    stocktake.settle_launch(state, MAIN, None)
    world.result = dict(got)
    stocktake.observe(world, state, MAIN, state["repos"][MAIN])
    assert state["repos"][MAIN][shape.STOCKTAKE_RUN] is None


def _end_busy(world: Stocktaking, state: dict[str, Any]) -> None:
    """待たせている棚卸しを起動し、ほかが流していて始められず、そのロックが外れて待たせ直すまで進める。"""
    stocktake.settle_launch(state, MAIN, None)
    world.result = {**CRASHED, lock.BUSY: {"reason": "ほかが流している", stocktake_run.SAME: False}}
    stocktake.observe(world, state, MAIN, state["repos"][MAIN])
    assert state["repos"][MAIN][shape.STOCKTAKE_RUN]["state"] == stocktake.DUE


def test_issue_8223_順位を付けるためだけの棚卸しは_失敗した回の起点も見て_失敗しても起点を進めない(monkeypatch: pytest.MonkeyPatch) -> None:
    world, state, entry = _seen_v1(monkeypatch)
    entry[shape.STOCKTAKE_RUN] = stocktake.rank_row(entry, "c9", "順位を付ける")
    assert entry[shape.STOCKTAKE_RUN]["since"] == "c9"
    _end_busy(world, state)
    _end(world, state, DIFF_FAILED)
    assert _since_of(world, state, "v1.0.1") == "v1.0.0"  # 順位のための回の起点 c9 には進まない
    _end(world, state, DIFF_FAILED)
    assert stocktake.rank_row(entry, "c9", "順位を付ける")["since"] == "v1.0.0"


@pytest.mark.parametrize("failed", [DIFF_FAILED, CRASHED])
def test_issue_8223_失敗が続いてもいちばん古い起点から見て_成功した後は新しい起点に進む(
    monkeypatch: pytest.MonkeyPatch, failed: dict[str, Any]
) -> None:
    world, state, _ = _seen_v1(monkeypatch)
    assert _since_of(world, state, "v1.0.1") == "v1.0.0"
    _end(world, state, failed)
    assert _since_of(world, state, "v1.0.2") == "v1.0.0"
    _end(world, state, failed)
    assert _since_of(world, state, "v1.0.3") == "v1.0.0"
    _end(world, state, DONE)
    assert _since_of(world, state, "v1.0.4") == "v1.0.3"


def test_issue_8223_起動できなかった後の次の回も同じ起点から見る(monkeypatch: pytest.MonkeyPatch) -> None:
    world, state, entry = _seen_v1(monkeypatch)
    _since_of(world, state, "v1.0.1")
    stocktake.settle_launch(state, MAIN, "起動の失敗")
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN] is None  # 次の時期までは流し直さない
    assert _since_of(world, state, "v1.0.2") == "v1.0.0"


@pytest.mark.parametrize("error", [None, "大整理が止まった"])
def test_issue_8223_全体の棚卸しが成功するか_差分を見終えていれば_古い起点を使わない(
    monkeypatch: pytest.MonkeyPatch, error: Optional[str]
) -> None:
    world, state, _ = _seen_v1(monkeypatch)
    _since_of(world, state, "v1.0.1")
    _end(world, state, DIFF_FAILED)
    _since_of(world, state, "v1.0.2")
    depths = [{"depth": "diff", "error": None}, {"depth": "overhaul", "error": error}]
    _end(world, state, {**DONE, "depths": depths, "error": error})
    assert _since_of(world, state, "v1.0.3") == "v1.0.2"


def test_issue_8223_リリースを持たないリポジトリも失敗した回の起点から見る(monkeypatch: pytest.MonkeyPatch) -> None:
    world, state = Stocktaking(has_versions=False), shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    past = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")
    entry[shape.STOCKTAKE_SINCE] = {"at": past, "commit": "c0"}
    stocktake.observe(world, state, MAIN, entry)
    _end(world, state, CRASHED)
    assert entry[shape.STOCKTAKE_SINCE]["commit"] == "c1"  # 間隔は失敗した回からも数える
    entry[shape.STOCKTAKE_SINCE] = {"at": past, "commit": "c1"}
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN]["since"] == "c0"


@pytest.mark.parametrize(("done", "since"), [(None, "v1.0.0"), ("v1.0.0", "v1.0.0"), ("v1.0.2", "v1.0.2")])
def test_issue_8223_記録を共有する棚卸しは_共有の済ませた所を手元の失敗より先に起点にする(
    monkeypatch: pytest.MonkeyPatch, done: Optional[str], since: str
) -> None:
    world, state, _ = _seen_v1(monkeypatch)
    seen = patrol_record.Record("sha", "2026-12-26T00:00:00+00:00", "ほかのマシン", commit=done)
    monkeypatch.setattr(world, "sub_patrol", lambda *_args: Patrol(True), raising=False)
    monkeypatch.setattr(world, "patrol_record", lambda *_args: seen, raising=False)
    monkeypatch.setattr(world, "begin_patrol", lambda *_args: True, raising=False)
    _since_of(world, state, "v1.0.1")
    _end(world, state, DIFF_FAILED)
    assert _since_of(world, state, "v1.0.3") == since


def test_まとめる間隔は最初の版上げから数える() -> None:
    world, state = Stocktaking(), shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    first = datetime.now(timezone.utc) - timedelta(seconds=stocktake_run.releases_interval() - 60)
    held = {"since": "v1.0.0", "version": "v1.0.9", "at": first.isoformat(timespec="seconds")}
    entry[shape.STOCKTAKE_HELD] = held
    stocktake.observe(world, state, MAIN, entry)
    assert (entry[shape.STOCKTAKE_RUN], entry[shape.STOCKTAKE_HELD]) == (None, held)
    entry[shape.STOCKTAKE_HELD] = {**held, "at": (first - timedelta(seconds=120)).isoformat(timespec="seconds")}
    stocktake.observe(world, state, MAIN, entry)
    assert (entry[shape.STOCKTAKE_RUN]["since"], entry[shape.STOCKTAKE_HELD]) == ("v1.0.0", None)


def test_棚卸しは空いたスロットだけを使い_流れている_ndf_run_を止めない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _pass_interval(monkeypatch)
    world = Stocktaking(concurrency=1)
    world.answers = [answer(queue=[1, 2])] + [answer() for _ in range(5)]
    plan.turn(tmp_path, world, [MAIN])
    assert ("launch", 1) in world.calls
    world.version = "v1.0.1"
    state = _turn_with_wish(tmp_path, world, "続ける")
    assert world.started() == [] and not any(c[0] == "stop" for c in world.calls)  # スロットが空くまで待たせる
    assert state["repos"][MAIN][shape.STOCKTAKE_RUN]["state"] == stocktake.DUE
    world.states[1] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.started() == [("stocktake", "v1.0.0")]
    assert ("launch", 2) not in world.calls and state["repos"][MAIN]["queue"] == [2]  # 棚卸しが 1 本を使う


def test_起動できなければ待たせた棚卸しを捨て_理由を結果に残す() -> None:
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.STOCKTAKE_RUN] = {"state": stocktake.DUE, "since": "v1.0.0", "why": "版上げ"}
    starts.settle_start(state, MAIN, 0, stocktake.KIND, "起動できない")
    assert entry[shape.STOCKTAKE_RUN] is None
    assert "起動できない" in entry[shape.STOCKTAKE_LAST]["error"]
    assert events.events_of(state)[-1]["kind"] == events.STUCK


def test_終わった棚卸しの判断待ちは_やらないだけを人へ質問にし_前倒しとそのほかは人に問わずレフェリーへ渡す() -> None:
    world = Stocktaking()
    rows = [
        {"issue": 12, "action": "やらない", "reason": "目的が無くなった", "depth": "diff"},
        {"issue": 13, "action": "前倒し", "reason": "利用先が待つ", "depth": "diff"},
        {"issue": 14, "action": "そのほか", "reason": "閉じては開き直される", "depth": "diff"},
    ]
    world.result = {**DONE, "pending": rows}
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.STOCKTAKE_RUN] = {"state": shape.RUNNING, "since": "v1.0.0", "why": "版上げ"}
    stocktake.observe(world, state, MAIN, entry)
    assert [r["issue"] for r in world.asked] == [12]  # 人の承認の行になるのは、やらない（閉じる）だけ
    assert [r["issue"] for r in entry[shape.STOCKTAKE_PENDING]] == [13, 14]  # ほかはレフェリーが捌くのを待つ
    asking = [e for e in events.events_of(state) if e["kind"] == events.ASKING]
    assert [e["name"] for e in asking] == ["#12"]
    assert "承認すると次の棚卸しが Issue を閉じる" in asking[0]["reason"]  # 承認した後に何が起きるかを書く


def test_リリースを持たないリポジトリは設定の間隔ごとに前の基準のコミットから流す(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Stocktaking(has_versions=False)
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN] is None and entry[shape.STOCKTAKE_SINCE]["commit"] == "c1"  # 初めは基準を置くだけ
    monkeypatch.setattr(stocktake, "interval", lambda: 3600.0)
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN] is None  # 間隔が過ぎていない
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    entry[shape.STOCKTAKE_SINCE] = {"at": past.isoformat(timespec="seconds"), "commit": "c0"}
    stocktake.observe(world, state, MAIN, entry)
    assert (entry[shape.STOCKTAKE_RUN]["state"], entry[shape.STOCKTAKE_RUN]["since"]) == (stocktake.DUE, "c0")
    world.has_versions = True  # バージョンを持つリポジトリは、間隔では流さない
    entry[shape.STOCKTAKE_RUN] = None
    entry[shape.STOCKTAKE_SINCE] = {"at": past.isoformat(timespec="seconds"), "commit": "c0"}
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN] is None


def test_間隔は設定のキーで変えられ_書かなければ上限の設定の値(monkeypatch: pytest.MonkeyPatch) -> None:
    assert stocktake_run.interval() == stocktake_run.limits.seconds(stocktake_run.INTERVAL)
    monkeypatch.setattr(stocktake_run.settings, "Settings", lambda *_args: _Resolved(120))
    assert stocktake_run.interval() == 120.0


class _Resolved:
    def __init__(self, value: float) -> None:
        self.value = value

    def resolve(self, key: str) -> Any:
        assert key == stocktake_run.SETTING
        return type("Got", (), {"scope": "pc", "value": self.value})()


# --- 子プロセス（`ndf supervisor --stocktake`） ---------------------------------------------


@pytest.fixture
def records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "records"
    monkeypatch.setattr(stocktake_run, "_inputs_folder", lambda main: folder)
    stocktake_run.write_inputs(folder, "v1.0.0", [7], None)
    return folder


@contextmanager
def _held(main: Path) -> Iterator[Any]:
    yield type("Held", (), {"keep": lambda self, step=None: True})()


def _none(skip: Collection[int], admitted: Collection[int]) -> take_ready.Assigned:
    return take_ready.Assigned([])


def _no_pulls() -> stocktake_pulls.Settled:
    return stocktake_pulls.Settled([])


class _NoMemory(stocktake_seen.Memory):
    """前の棚卸しの記録が無く、記録も残さない。"""

    def save(self, *_args: Any) -> None:
        return


def hand(monkeypatch: pytest.MonkeyPatch, *numbers: int, **more: Any) -> None:
    """AI に渡す候補の収集を、番号だけの候補に差し替える。"""
    rows = [{"number": n, "result": "readable", "title": f"題 {n}", "body": ""} for n in numbers]
    material = stocktake_material.Material(rows, **more)
    desk = SimpleNamespace(memory=_NoMemory(Path("no-record")))
    monkeypatch.setattr(stocktake_material, "open_material", lambda *_args: desk)
    monkeypatch.setattr(stocktake_material, "read_material", lambda *_args: material)


def _ai(blocked: Optional[str] = None) -> tuple[list[tuple[str, str, tuple[int, ...]]], stocktake_run.Ask]:
    asked: list[tuple[str, str, tuple[int, ...]]] = []

    def ask(name: str, since: str, approved: Sequence[int]) -> tuple[dict[str, Any], spend.Spend]:
        asked.append((name, since, tuple(approved)))
        pending = [{"issue": 9, "action": "前倒し", "reason": "利用先が待つ"}] if name == "review" else []
        return {"fixed": 1, "closed": 0, "pending": pending, "summary": "済んだ", "blocked": blocked}, spend.Spend(0.1)

    return asked, ask


def test_差分の棚卸しの後に判定し_両方起動するなら大整理を先に流す(records: Path) -> None:
    asked, ask = _ai()
    got = stocktake_run.stocktake(Path("/repo"), ask, lambda name: ["count"], _held, stocktake_run.After(_none, _no_pulls))
    assert [a[0] for a in asked] == ["diff", "overhaul", "review"]
    assert asked[0] == ("diff", "v1.0.0", (7,))  # 起点と、人が承認した番号を渡す
    body = got["metrics"][stocktake_run.KEY]
    assert (got["status"], body["fixed"], body["pending"][0]["issue"], body["pending"][0]["depth"]) == (result.OK, 3, 9, "review")


def test_起動しない深さは流さず_差分の棚卸しが止まれば判定も打たない(records: Path) -> None:
    asked, ask = _ai()
    judged: list[str] = []
    got = stocktake_run.stocktake(
        Path("/repo"),
        ask,
        lambda name: judged.append(name) or ([] if name == "overhaul" else ["carry"]),
        _held,
        stocktake_run.After(_none, _no_pulls),
    )
    assert ([a[0] for a in asked], judged) == (["diff", "review"], ["overhaul", "review"])
    assert got["status"] == result.OK
    asked, ask = _ai(blocked="gh の認証が切れている")
    judged.clear()
    got = stocktake_run.stocktake(
        Path("/repo"), ask, lambda name: judged.append(name) or ["count"], _held, stocktake_run.After(_none, _no_pulls)
    )
    assert ([a[0] for a in asked], judged, got["status"]) == (["diff"], [], result.STOPPED)


def test_現状固定_深さの_AI_が失敗すれば_理由と使用量を残して後の深さを流さない(records: Path) -> None:
    def ask(*_given: Any) -> Any:
        raise Failed("AI が落ちた", spent=spend.Spend(0.4))

    got = stocktake_run.stocktake(Path("/repo"), ask, lambda _name: ["count"], _held, stocktake_run.After(_none, _no_pulls))
    body = got["metrics"][stocktake_run.KEY]
    assert (got["status"], body["fixed"], body["pending"], body["usd"]) == (result.STOPPED, 0, [], pytest.approx(0.4))
    assert "AI が落ちた" in json.dumps(got, ensure_ascii=False)


def test_棚卸しの後に担当者のいない_Issue_を本人に付け_番号を結果に出す(records: Path) -> None:
    skipped: list[set[int]] = []

    def assign(skip: Collection[int], admitted: Collection[int]) -> take_ready.Assigned:
        skipped.append(set(skip))
        return take_ready.Assigned([4, 5], "本人に付けられなかった Issue: #6")

    row = {"pr": 70, "action": "proceed", "reason": "依存の更新", "issue": None, "assigned": True, "error": None}
    pulls = stocktake_pulls.Settled([row], None, spend.Spend(0.2))
    got = stocktake_run.stocktake(Path("/repo"), _ai()[1], lambda name: ["count"], _held, stocktake_run.After(assign, lambda: pulls))
    assert got["metrics"][stocktake_run.KEY]["usd"] == pytest.approx(0.5)  # PR の扱いを決めた分も棚卸しの使用量に数える
    assert skipped == [{9}]  # 人の判断待ちの番号には付けない
    (records / stocktake_run.OUT).write_text(f"{json.dumps(got)}\n", encoding="utf-8")
    ended = stocktake_run.ended(records)
    assert stocktake.counts(ended)["assigned"] == [4, 5]
    assert "本人に付けた 2 件（#4 #5）" in stocktake.result_text(ended) and "#6" in stocktake.result_text(ended)
    assert stocktake.counts(ended)["triaged"] == [row] and "#70 そのまま進める（依存の更新）" in stocktake.result_text(ended)
    stopped = stocktake_run.stocktake(
        Path("/repo"), _ai(blocked="認証切れ")[1], lambda name: [], _held, stocktake_run.After(assign, _no_pulls)
    )
    assert (len(skipped), stopped["status"]) == (1, result.STOPPED)  # 止まった棚卸しの後には付けない


def test_担当者を付けられなくても_棚卸しの結果を失わずに理由を残す(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(main: Path) -> Any:
        raise RuntimeError("GitHub に届かない")

    monkeypatch.setattr(stocktake_run, "hub_of", broken)
    got = stocktake_run.assign_of(Path("/repo"))(set(), set())
    assert got.numbers == [] and "GitHub に届かない" in str(got.note)


def test_ほかのマシンが棚卸しのロックを持てば_何もせずに止まる(records: Path) -> None:
    asked, ask = _ai()

    @contextmanager
    def taken(main: Path) -> Iterator[Any]:
        raise lock.LockError("他のマシン b が棚卸しを進めている")
        yield

    got = stocktake_run.stocktake(Path("/repo"), ask, lambda name: ["count"], taken, stocktake_run.After(_none, _no_pulls))
    assert asked == [] and got["status"] == result.STOPPED and "他のマシン b" in got["summary"]


def test_終わった棚卸しの結果を出力から読み_落ちたら標準エラーを理由にする(tmp_path: Path) -> None:
    (tmp_path / stocktake_run.ERR).write_text("Traceback\nKeyError: x\n", encoding="utf-8")
    assert "KeyError: x" in stocktake_run.ended(tmp_path)["error"]
    body = {"since": "v1", "depths": [], "fixed": 2, "closed": 1, "pending": [], "usd": 0.1}
    line = result.result(stocktake_run.TOOL, result.OK, "済んだ", metrics={stocktake_run.KEY: body})
    (tmp_path / stocktake_run.OUT).write_text(f"{__import__('json').dumps(line)}\n", encoding="utf-8")
    got = stocktake_run.ended(tmp_path)
    assert (got["fixed"], got["closed"], got["error"]) == (2, 1, None)


# --- 人の判断待ちの質問（`ndf ask`） ---------------------------------------------------------


ROW = {"issue": 12, "action": "やらない", "reason": "目的が無くなった", "depth": "review"}
LINK = "https://github.com/o/r/issues/12"


def _answer(folder: Path, ident: str, option: str) -> None:
    store.settle(folder, ident, store.ANSWERED, {"option": option, "note": None, "by": "オーナー"})


def _revise_title(ident: str, title: str, monkeypatch: pytest.MonkeyPatch, main: Path) -> None:
    """`ndf ask revise` で題だけを直す。"""
    monkeypatch.chdir(main)
    (main / "r.json").write_text(json.dumps({"question": title}, ensure_ascii=False), encoding="utf-8")
    argv = ["revise", ident, "--reason", "題だけでは話が分からないため", "--language", "ja", "--file", "r.json"]
    assert ask_cli.main(argv) == 0


def _keep_old(main: Path, **more: Any) -> str:
    """`about_issue` も 3 つの欄も無い前の形の棚卸しの質問を残す。"""
    asked = stocktake_asks.stocktake_question(ROW, LINK, "#12")
    old = {k: v for k, v in asked.items() if k not in ("premise", "problem", "to_decide")}
    old |= {"question": "#12 をやらないにするか", "background": "見直しの話", "blocked": "反映しない", **more}
    return str(window.put_question(old, main, main)["id"])


RETITLED = ["古い画面を残すのをやめてよいか", "#99『別の画面』と一緒に、古い画面を閉じてよいか"]


@pytest.mark.parametrize("title", RETITLED, ids=["番号の無い題", "別の番号で始まる題"])
@pytest.mark.parametrize("form", ["今の形", "前の形", "受け付けの欄を持つ前の形"])
def test_題を直した後に承認しても_元の_Issue_に_1_回だけ渡り_待つ間は同じ質問が重ねて出ない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str, title: str
) -> None:
    monkeypatch.delenv("NDF_ASK_SCREEN", raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    main, folder = str(tmp_path), places.prepare("ndf-ask", tmp_path)
    if form == "今の形":
        assert stocktake_asks.keep_stocktake_question(main, ROW, LINK)
        (asked,) = store.questions(folder, True)
        ident = asked["id"]
        assert contracts.schema_errors(asked, ask_shape.SCHEMA) == []
    else:
        sent = {"question": "#99 の話", "intake": {"state": "forwarded", "issue": 12, "gate": False}}
        ident = _keep_old(tmp_path, **(sent if form == "受け付けの欄を持つ前の形" else {}))
    _revise_title(ident, title, monkeypatch, tmp_path)
    assert store.present_question(folder, ident)["question"] == title
    assert not stocktake_asks.keep_stocktake_question(main, ROW, LINK)
    assert stocktake_asks.keep_stocktake_question(main, {**ROW, "action": "後ろ倒し"}, LINK)  # 違う扱いは別の質問
    _answer(folder, ident, stocktake_asks.APPROVE)
    assert stocktake_asks.take_approved(main) == [12]
    assert stocktake_asks.take_approved(main) == []


def test_承認を渡す_Issue_は_ndf_ask_revise_で直せない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert stocktake_asks.keep_stocktake_question(str(tmp_path), ROW, LINK)
    folder = places.prepare("ndf-ask", tmp_path)
    (asked,) = store.questions(folder, True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NDF_ASK_SCREEN", raising=False)
    (tmp_path / "r.json").write_text('{"about_issue": 13}', encoding="utf-8")
    ask_cli.main(["revise", asked["id"], "--reason", "番号を直すため", "--language", "ja", "--file", "r.json"])
    assert store.questions(folder, True) == [asked]


@pytest.mark.parametrize(
    ("action", "treated"),
    [("やらない", "やらないことにして閉じて"), ("前倒し", "直近のマイルストーンへ"), ("後ろ倒し", "次のマイルストーンへ")],
)
def test_棚卸しの質問の題は_見直しの話と_Issue_の番号と題と_決める扱いを_1_文で言う(action: str, treated: str) -> None:
    issue = asked_issue.AskedIssue("古い画面を消す", None)
    title = stocktake_asks.stocktake_question({**ROW, "action": action}, LINK, "#12", issue)["question"]
    assert title.startswith("残っている Issue の見直しで、") and title.endswith("よいか")
    assert "#12『古い画面を消す』" in title and treated in title and "。" not in title


def test_人の判断待ちは_1_件ずつ質問にし_同じ質問を_2_度出さず_承認は次の棚卸しへ_1_回だけ渡す(tmp_path: Path) -> None:
    main = str(tmp_path)
    row = {"issue": 12, "action": "やらない", "reason": "目的が無くなった", "depth": "review"}
    link = "https://github.com/o/r/issues/12"
    assert stocktake_asks.keep_stocktake_question(main, row, link)
    assert not stocktake_asks.keep_stocktake_question(main, row, link)
    assert stocktake_asks.keep_stocktake_question(main, {**row, "issue": 13}, link.replace("12", "13"))
    folder = places.prepare("ndf-ask", tmp_path)
    asked = {q["about_issue"]: q["id"] for q in store.questions(folder, True)}
    assert set(asked) == {12, 13}
    _answer(folder, asked[12], stocktake_asks.APPROVE)
    _answer(folder, asked[13], stocktake_asks.REJECT)
    assert stocktake_asks.take_approved(main) == [12]
    assert stocktake_asks.take_approved(main) == []  # 渡した回答は次から渡さない


def test_人に問う質問は承認した後に何が起きるかを書き_そのほかは質問にしない() -> None:
    link = "https://github.com/o/r/issues/12"
    later = stocktake_asks.stocktake_question({"issue": 12, "action": "後ろ倒し", "reason": "急がない", "depth": "diff"}, link, "#12")
    approve = next(o for o in later["options"] if o["label"] == stocktake_asks.APPROVE)
    assert "次の棚卸しが Issue を直近から次のマイルストーンへ移す" in approve["changes"]
    with pytest.raises(ValueError, match="人に問わない"):
        stocktake_asks.stocktake_question({"issue": 12, "action": "そのほか", "reason": "調べる", "depth": "diff"}, link, "#12")


def test_棚卸しの指示は理由と要約を設定の言語で書かせる() -> None:
    from ndf import contracts

    prompt = contracts.load_text(stocktake_run.PROMPT)
    assert "`reason` と `summary` は、設定の言語（Claude Code の設定の `language`" in prompt


# --- 失敗した棚卸しの出し方（#6633） ----------------------------------
# 棚卸しの失敗も、次の棚卸しが終わるまで `STOCKTAKE_LAST` に残り、前は止まり（stuck）として出続けた。次の棚卸しは新しいバージョンか
# 間隔の後にしか流れないので、課題発見と同じく、続けて決めた回数失敗するまでは流し直すとして出し、前のバージョンの失敗は出さない。


def _failed_stocktake(times: int) -> dict[str, Any]:
    world = Stocktaking()
    world.result = {**DONE, "pending": [], "error": "棚卸しが結果を出さずに終わった"}
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    for _ in range(times):
        entry[shape.STOCKTAKE_RUN] = {"state": shape.RUNNING, "since": "v1.0.0", "why": "版上げ"}
        stocktake.observe(world, state, MAIN, entry)
    return entry


@pytest.mark.parametrize(("times", "shown"), [(1, shape.RETRYING), (shape.RETRY_LIMIT, "stuck")])
def test_棚卸しの失敗は続けて決めた回数失敗するまで流し直すとして出す(monkeypatch: pytest.MonkeyPatch, times: int, shown: str) -> None:
    monkeypatch.setattr(stocktake.upgrade, "OWN_VERSION", "12.4.30")
    (item,) = stocktake.status_items(MAIN, _failed_stocktake(times))
    assert item["result"] == shown
    assert "結果を出さずに終わった" in item["reason"]


def test_前のバージョンで失敗した棚卸しは出さない(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stocktake.upgrade, "OWN_VERSION", "12.4.28")
    entry = _failed_stocktake(shape.RETRY_LIMIT)
    monkeypatch.setattr(stocktake.upgrade, "OWN_VERSION", "12.4.30")
    assert stocktake.status_items(MAIN, entry) == []


def _busy_stocktake(tmp_path: Path, holder: Optional[lock.Lock]) -> dict[str, Any]:
    """ほかが棚卸しのロックを持つので始めなかった子プロセスの結果を、計画が読む出力へ書いて読む。"""
    folder = tmp_path / "records"
    stocktake_run.write_inputs(folder, "v1.0.0", [], None)

    @contextmanager
    def taken(main: Path) -> Iterator[Any]:
        raise lock.Busy("他のマシン b が棚卸しを進めている（ロックの期限 2026-12-20T00:10:00+00:00）", holder)
        yield

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(stocktake_run, "_inputs_folder", lambda main: folder)
        got = stocktake_run.stocktake(Path("/repo"), _ai()[1], lambda name: [], taken, stocktake_run.After(_none, _no_pulls))
    (folder / stocktake_run.OUT).write_text(f"{__import__('json').dumps(got)}\n", encoding="utf-8")
    return stocktake_run.ended(folder)


def _holder(step: str) -> lock.Lock:
    return lock.Lock(lock.STOCKTAKE, "s", "b", "2026-12-20T00:00:00+00:00", "2026-12-20T00:10:00+00:00", step=step)


@pytest.mark.parametrize(("step", "same", "started"), [("diff v1.0.0", True, []), ("diff v0.9.0", False, [("stocktake", "v1.0.0")])])
def test_issue_6648_ほかが棚卸しのロックを持てば止まりにせず知らせず_外れたら同じ差分を済ませていれば起動しない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, same: bool, started: list[tuple[Any, ...]]
) -> None:
    world = Stocktaking()
    world.result, world.busy = _busy_stocktake(tmp_path, _holder(step)), True
    assert world.result[lock.BUSY][stocktake_run.SAME] is same  # ロックに書いた差分の起点で、同じ差分かを見分ける
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.STOCKTAKE_RUN] = {"state": shape.RUNNING, "since": "v1.0.0", "why": "版上げ"}
    stocktake.observe(world, state, MAIN, entry)
    assert events.events_of(state) == [] and entry[shape.STOCKTAKE_LAST] is None  # stuck の事象も、失敗の記録も残さない
    (item,) = stocktake.status_items(MAIN, entry)
    assert (item["result"], "他のマシン b" in item["reason"]) == ("locked", True)
    assert not stocktake.startable(MAIN, entry, world)  # 外れるまで起動しない
    stocktake.observe(world, state, MAIN, entry)
    assert entry[shape.STOCKTAKE_RUN]["state"] == stocktake.BUSY
    world.busy = False
    stocktake.observe(world, state, MAIN, entry)
    if same:
        assert entry[shape.STOCKTAKE_RUN] is None and stocktake.status_items(MAIN, entry) == []
    else:
        assert (entry[shape.STOCKTAKE_RUN]["state"], entry[shape.STOCKTAKE_RUN]["since"]) == (stocktake.DUE, "v1.0.0")
        assert stocktake.startable(MAIN, entry, world)  # 違う差分なら、同じ起点で人の要望なしに流す
        world.stocktake(MAIN, entry[shape.STOCKTAKE_RUN]["since"])
    assert world.started() == started


def test_issue_6648_棚卸しのロックに差分の起点を書き_断られた側が読める(records: Path) -> None:
    kept: list[Optional[str]] = []

    @contextmanager
    def held(main: Path) -> Iterator[Any]:
        yield type("Held", (), {"keep": lambda self, step=None: kept.append(step) or True})()

    stocktake_run.stocktake(Path("/repo"), _ai()[1], lambda name: [], held, stocktake_run.After(_none, _no_pulls))
    assert kept[0] == stocktake_run.diff_step("v1.0.0") == "diff v1.0.0"
