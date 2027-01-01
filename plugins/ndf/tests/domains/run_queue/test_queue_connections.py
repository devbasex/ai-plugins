"""計画の接続の見張り（`connections`。#7642）: 接続できない間は新しく始めず、切れたことを `--status` に、戻ったことを `--wait` に出す。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
from ndf.adapters import github, write_gate
from ndf.adapters.github import GitHubError
from ndf.checks import spec_model
from ndf.contracts import limits
from ndf.domains.queue import connections, events, observe, plan, referee, shape, starts, status, stocktake, verify_cycle, wait
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.scope import ALL, AUTHORS
from ndf.domains.run import advance, flow, outage, record, report, stops
from ndf.domains.run.outage import AI, QUOTA, TRACKER
from ndf.domains.run.outside import Outside

from .test_queue_plan import LIMITS, MAIN, OTHER, Fake, _quick_rest, answer  # noqa: F401 フィクスチャ

AI_LOST, TRACKER_LOST, OTHER_LOST = (None, AI), (MAIN, TRACKER), (OTHER, TRACKER)
COUNT = int(limits.value(outage.LIMIT, "count"))
CUT_STOP = (shape.CUT_OFF, "check", "GitHubError: GitHub へ届かない")


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    found = Fake([], concurrency=4)
    monkeypatch.setitem(plan._ctx, "world", found)
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    return found


def _state(*mains: str, **over: Any) -> dict[str, Any]:
    return {**shape.initial(), "repos": {main: {**shape.new_entry(), AUTHORS: ALL, **over} for main in mains or (MAIN,)}}


def _pass_interval(state: dict[str, Any]) -> None:
    """前の確かめから間隔が過ぎたことにする。"""
    if state[shape.OUTAGE] is not None:
        checked = datetime.fromisoformat(state[shape.OUTAGE]["checked"])
        state[shape.OUTAGE]["checked"] = (checked - timedelta(seconds=limits.value(outage.LIMIT, "interval"))).isoformat()


def _watch(world: Fake, state: dict[str, Any], times: int = 1) -> dict[str, Any]:
    for _ in range(times):
        _pass_interval(state)
        connections.watch_connections(world, state)
    return state


def _observe(state: dict[str, Any], times: int = 1) -> dict[str, Any]:
    for _ in range(times):
        _pass_interval(state)
        state, _happened = plan.queue_observe(state)
    return state


def _job(folder: Path) -> flow.Job:
    data = {**flow.first_record(4), "step": "check", "status": flow.RUNNING}
    return flow.Job(4, folder, folder, Outside(folder, "o/r", "Read"), data)


def _told(state: dict[str, Any], *kinds: str) -> list[tuple[str, str]]:
    return [(e["kind"], e["name"]) for e in state["events"] if e["kind"] in kinds]


@pytest.mark.parametrize(
    ("lost", "begun"),
    [
        (set(), [(MAIN, 3, "again"), (MAIN, 1, "start"), (OTHER, 3, "again"), (OTHER, 1, "start")]),
        ({TRACKER_LOST}, [(OTHER, 3, "again"), (OTHER, 1, "start")]),
        ({AI_LOST}, []),
        ({AI_LOST, TRACKER_LOST, OTHER_LOST}, []),
    ],
)
def test_接続できない相手を使う_ndf_run_だけを始めない(world: Fake, lost: set[Any], begun: list[Any]) -> None:
    world.lost = lost
    state = _watch(world, _state(MAIN, OTHER, queue=[1], running=[3], again=[3]))
    assert sorted(starts.plan_starts(state, world, False)) == sorted(begun)


def test_AI_の_API_だけが切れている間も_AI_を使わない承認の回答とバージョンを出すことは始める(world: Fake) -> None:
    world.lost = {AI_LOST}
    rows = [{"issue": 5, "approved": True}, {"issue": 6, "approved": False, "reason": "対象の外"}]
    state = _watch(world, _state(answers=rows, release="patch", queue=[1]))
    assert starts.plan_starts(state, world, False) == [(MAIN, 5, starts.APPROVE), (MAIN, 0, "patch")]
    assert {stocktake.KIND, verify_cycle.KIND, starts.discover.KIND} <= starts.AI_KINDS


@pytest.mark.parametrize(("lost", "due"), [(set(), True), ({AI_LOST}, False), ({TRACKER_LOST}, False), ({OTHER_LOST}, True)])
def test_判断が使う相手に接続できない間は判断しない(world: Fake, lost: set[Any], due: bool) -> None:
    world.lost = lost
    state = _watch(world, _state(MAIN, OTHER))
    assert plan.queue_look(state, {MAIN: [], OTHER: []})["repos"][MAIN]["due"] is due


def test_判断の間に切れても_起動の直前に確かめて始めない(world: Fake) -> None:
    state = _watch(world, _state(queue=[1]))
    world.lost = {AI_LOST}
    assert plan.queue_plan_starts(state) == []


def test_つながったり切れたりする間は戻ったとみなさず_続けて決まった回数つながって初めて始める(world: Fake) -> None:
    state = _state(queue=[1])
    for lost in ({AI_LOST}, set(), {AI_LOST}, set()):
        world.lost = lost
        _watch(world, state)
        assert starts.plan_starts(state, world, False) == []
    _watch(world, state, COUNT - 2)
    assert starts.plan_starts(state, world, False) == []
    _watch(world, state)
    assert starts.plan_starts(state, world, False) == [(MAIN, 1, "start")]


def test_切れている間の確かめは間隔を空ける(world: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(world, "is_connected", lambda _main, place: bool(asked.append(place)))
    state = _state()
    connections.watch_connections(world, state)
    connections.watch_connections(world, state)  # メッセージが届いて、すぐに読み直した
    assert asked == [AI, QUOTA, TRACKER]
    _watch(world, state)
    assert asked == [AI, QUOTA, TRACKER] * 2


def _graphql(folder: Path, limited: list[bool]) -> github.GitHub:
    """`limited[0]` の間、残りの点数があると示しながら GraphQL の要求を断る GitHub。"""
    refused = {"data": None, "errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}
    headers = {"x-ratelimit-remaining": "3500", "x-ratelimit-reset": "1798720000"}

    def answer_query(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers=headers, json=refused if limited[0] else {"data": {"repository": {"issues": {"nodes": []}}}})

    api = github.client(auth="t", transport=httpx.MockTransport(answer_query))
    return github.GitHub("o/r", api, gate=write_gate.WriteGate(folder / write_gate.GATE_FILE))


def test_GraphQL_の上限で断られたら_残りの表示があっても_再び通るまで新しい_Issue_を始めない(
    world: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limited = [True]
    hub = _graphql(tmp_path, limited)
    monkeypatch.setattr(write_gate, "gate_path", lambda: tmp_path / write_gate.GATE_FILE)
    real = world_mod.World(1)
    monkeypatch.setattr(real, "_hub", lambda _main: hub)
    monkeypatch.setattr(world, "is_connected", lambda main, place: place != QUOTA or real.is_connected(main, place))
    begun = [(MAIN, 1, "start"), (OTHER, 1, "start")]
    state = _watch(world, _state(MAIN, OTHER, queue=[1]))
    assert sorted(starts.plan_starts(state, world, False)) == sorted(begun)  # まだ断られていない
    with pytest.raises(GitHubError):  # 流れている `ndf run` の要求が断られた
        hub.graphql("query { viewer { login } }", {})
    assert starts.plan_starts(_watch(world, state, 3), world, False) == []
    assert connections.wait_kinds(state, MAIN) == ["graphql_limited"]
    assert "GitHub の GraphQL の上限で" in connections.outage_said(state)
    limited[0] = False
    assert sorted(starts.plan_starts(_watch(world, state, COUNT), world, False)) == sorted(begun)


def test_接続できずに止まった_ndf_run_は切れている間は続きのまま待ち_どの回数にも数えない(world: Fake) -> None:
    world.lost, world.states = {TRACKER_LOST}, {1: CUT_STOP, 2: CUT_STOP}
    state = _observe(_state(running=[1, 2]), 5)
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["again"], entry["stuck"]) == ([1, 2], [1, 2], [])
    assert (entry[shape.FAILURES], entry[shape.REPEATED], entry[shape.REFEREE_TRIES]) == ({}, [], {})


def test_つながっていても接続の失敗で止まり続けたら_失敗にもやり直しにも数えずにオーガナイザーへ上げる(world: Fake) -> None:
    world.states = {1: CUT_STOP}
    entry = _state(running=[1])["repos"][MAIN]
    for _ in range(LIMITS["same_failures"] + 1):
        observe.observe_repo(world, MAIN, entry, None)
        entry["again"] = []  # 続きを起動した
    assert [(s["issue"], s["state"]) for s in entry["stuck"]] == [(1, shape.CUT_OFF)]
    assert (entry[shape.FAILURES], entry[shape.REPEATED]) == ({}, [])
    referee.settle_stuck(world, MAIN, entry, answer(queue=[1]), [], [])
    assert (entry[shape.REFEREE_TRIES], entry["stuck"]) == ({}, [])
    assert [(e["issue"], e["reason"]) for e in entry[shape.ESCALATED]] == [(1, referee.CUT_REASON)]


def test_戻ったら切れていた長さと続けた_Issue_と続けられなかった_Issue_を_1_件にまとめて知らせる(world: Fake) -> None:
    since = (datetime.now(timezone.utc) - timedelta(minutes=12)).isoformat()
    waits: dict[int, Any] = {n: {"place": TRACKER, "since": since} for n in (1, 2)}
    world.outage_waits = lambda main: waits
    world.lost, world.states = {TRACKER_LOST, AI_LOST}, {3: CUT_STOP}
    state = _observe(_state(running=[1, 2, 3]))
    waits.clear()
    world.states[2] = (flow.STOPPED, "check", "テストが落ちた")
    state = _observe(state)
    assert _told(state, *events.WAKE) == []  # 切れている間は、Issue ごとの止まりを知らせない
    world.lost = set()
    state = _observe(state, COUNT)
    assert _told(state, *events.WAKE) == []  # 待たせた続きをまだ起動していない
    state["repos"][MAIN]["again"], world.states[3] = [], ("running", None, None)
    state = _observe(state, 3)
    assert _told(state, *events.WAKE) == [(events.CONNECTION_BACK, connections.KIND)]
    (reason,) = [e["reason"] for e in state["events"] if e["kind"] == events.CONNECTION_BACK]
    assert "Issue の管理先（12 分。" in reason and "AI の API（1 分未満。" in reason
    assert "続きから動かした Issue: #1 #3。続けられなかった Issue: #2（テストが落ちた）" in reason
    got = wait.wait_result("supervisor", wait.Seen(state, events.events_of(state), 0, events.last_number(state), wait.EVENT))
    spec_model.result_validator("supervisor").validate(got)
    assert reason in got["summary"]
    back = [(i["result"], i["not_resumed"]) for i in got["items"] if i["kind"] == connections.KIND]
    assert back == [(events.CONNECTION_BACK, 1)]  # 続けられなかった #2 の数


def test_まだ待っている_ndf_run_があれば続きを待ってから知らせる(world: Fake) -> None:
    waits: dict[int, Any] = {1: {"place": AI, "since": datetime.now(timezone.utc).isoformat()}}
    world.outage_waits = lambda main: waits
    world.lost = {AI_LOST}
    state = _observe(_state(running=[1]))
    world.lost = set()
    state = _observe(state, COUNT + 3)
    assert _told(state, events.CONNECTION_BACK) == []
    waits.clear()
    assert _told(_observe(state), events.CONNECTION_BACK) == [(events.CONNECTION_BACK, connections.KIND)]


def test_状態の出力が接続できない相手と切れ始めた時刻と待つ理由を示す(world: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world.lost = {AI_LOST, TRACKER_LOST}
    state = _watch(world, _state(queue=[1]))
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    got = status.state_result("supervisor", tmp_path, None)
    spec_model.result_validator("supervisor").validate(got)
    since = {row["place"]: row["since"] for row in state[shape.OUTAGE]["places"]}
    rows = [(i["name"], i.get("repo"), i["result"], i["since"]) for i in got["items"] if i["kind"] == connections.KIND]
    assert rows == [(AI, None, "disconnected", since[AI]), (TRACKER, MAIN, "disconnected", since[TRACKER])]
    assert f"AI の APIに {since[AI]} から接続できない" in got["summary"]
    assert f"Issue の管理先に {since[TRACKER]} から接続できない" in got["summary"]
    (issue,) = [i for i in got["items"] if i["name"] == "#1"]
    assert [w["kind"] for w in issue["waits"]] == [connections.AI_WAIT, connections.TRACKER_WAIT]


def test_接続できない間は計画を回しても判断も起動もせず_戻ると始める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = limits.value
    monkeypatch.setattr(connections.limits, "value", lambda name, key: 0 if (name, key) == (outage.LIMIT, "interval") else real(name, key))
    world, checks = Fake([answer(queue=[1])]), iter([False] * 6)
    seen: list[list[Any]] = []

    def connected(_main: str, _place: str) -> bool:
        up = next(checks, True)
        if not up:
            seen.append(list(world.calls))
        return up

    monkeypatch.setattr(world, "is_connected", connected)
    state = plan.turn(tmp_path, world, [MAIN])
    assert all(calls == [] for calls in seen) and len(seen) == 6
    assert ("launch", 1) in world.calls and state["repos"][MAIN]["running"] == [1]


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (GitHubError("GitHub へ届かない", unreached=True), stops.OUTAGE),
        (GitHubError("Bad credentials", status=401), None),
    ],
)
def test_工程の外で止まった記録に_接続できない失敗だけ接続の切れの種類を残す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc: Exception, kind: Optional[str]
) -> None:
    monkeypatch.setattr(flow.Job, "save", lambda self, **over: self.data.update(over))
    flow._record_stop(_job(tmp_path), exc)
    assert [note["kind"] for note in stops.read(tmp_path, [4]).values()] == ([] if kind is None else [kind])


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (GitHubError("GitHub へ届かない", unreached=True), stops.OUTAGE),
        (ValueError("壊れた"), stops.ENDED),
    ],
)
def test_例外でプロセスごと終わった記録も_接続できない失敗を分ける(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc: Exception, kind: str
) -> None:
    def broken(_job: flow.Job, _main: Path) -> None:
        raise exc

    monkeypatch.setattr(advance, "_claim_and_run", broken)
    with pytest.raises(type(exc)):
        advance._claim_noted(_job(tmp_path), tmp_path)
    assert [note["kind"] for note in stops.read(tmp_path, [4]).values()] == [kind]


@pytest.mark.parametrize("result", [flow.STOPPED, report.LOST])
def test_接続の切れの記録がある止まりと落ちた実行を接続の切れの状態にする(result: str) -> None:
    row = {"name": "#4", "result": result, "step": "check", "reason": "届かない", "updated_at": None}
    states = observe.run_progress.read_states([row], [4], lambda _n: False, noted={4: shape.CUT_OFF})
    assert states == {4: (shape.CUT_OFF, "check", "届かない")}
    assert observe.run_progress.read_states([row], [4], lambda _n: True, noted={4: shape.CUT_OFF}) == {4: (flow.RUNNING, None, None)}
