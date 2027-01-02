"""人の要望で「ある Issue が始まるまで待たせる」と頼まれた Issue を、次の判断で頼みが消えても、条件が揃うまで流さない（#6628）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.core import durable
from ndf.domains.queue import holds, issue_rows, plan, shape, status
from ndf.domains.queue import cli as queue_cli
from ndf.domains.run import issues, record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_plan import _turn_with_wish

WISH = "#5 は o/x#3 が始まるまで流さない"
HOLD = [{"issue": 5, "repo": "o/x", "number": 3, "until": holds.STARTS}]


class Holding(Fake):
    """待つ相手の状態を `targets`（相手 → 閉じているか・始まっているか）から返す。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.targets: dict[holds.Ref, dict[str, bool]] = {}

    def hold_states(self, main: str, refs: Any) -> dict[holds.Ref, dict[str, bool]]:
        self.calls.append(("hold_states", tuple(refs)))
        return {r: self.targets[r] for r in refs if r in self.targets}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _send(folder: Path, text: str) -> None:
    """終わった周へ人の要望を送る（次の周が読む）。"""
    ended = plan.last_cycle(folder)
    assert ended is not None
    with durable.records_reader(record.database_url(folder)) as client:
        client.send(ended.workflow_id, {"kind": "request", "repo": MAIN, "text": text, "at": "t"}, plan.TOPIC)


def _held(tmp_path: Path, *later: dict[str, Any]) -> tuple[Holding, dict[str, Any]]:
    """#5 をキューに入れた後、人が o/x#3 が始まるまで待たせると頼み、判断が反映した周まで流す。"""
    world = Holding([answer(queue=[5]), answer(hold=HOLD), *later], concurrency=0)
    plan.turn(tmp_path, world, [MAIN])
    _send(tmp_path, WISH)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["queue"], [h["issue"] for h in entry[shape.HOLDS]]) == ([], [5])
    world.concurrency = 2
    return world, entry


def test_待たせる頼みを反映した後に別の起点で判断しても_条件が揃うまでキューに入れない(tmp_path: Path) -> None:
    world, _ = _held(tmp_path, answer(queue=[5, 6]))
    world.targets[("o/x", 3)] = {holds.CLOSED: False, holds.STARTED: False}
    world.lines = 1200  # 要望は無いが、変更の量が起点を超えて判断が回り、AI が #5 を流すと回答する
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert sum(c[0] == "judge" for c in world.calls) == 3
    assert ("launch", 5) not in world.calls and ("launch", 6) in world.calls
    assert (5 in entry["queue"], [h["issue"] for h in entry[shape.HOLDS]]) == (False, [5])


def test_別のリポジトリの相手が始まると_人が頼み直さなくてもキューに入る(tmp_path: Path) -> None:
    world, _ = _held(tmp_path)
    world.targets[("o/x", 3)] = {holds.CLOSED: False, holds.STARTED: True}
    world.calls.clear()
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("hold_states", (("o/x", 3),)) in world.calls
    assert [c for c in world.calls if c[0] in ("judge", "launch")] == [("launch", 5)]  # 判断を待たずに流す
    assert entry[shape.HOLDS] == []


def test_人が流すよう頼み直すと_条件が揃う前でもキューに入る(tmp_path: Path) -> None:
    world, _ = _held(tmp_path, answer(queue=[]))  # 判断が入れなくても、流すと頼んだ Issue はキューへ足す
    world.targets[("o/x", 3)] = {holds.CLOSED: False, holds.STARTED: False}
    _send(tmp_path, "#5 を流す")
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("launch", 5) in world.calls
    assert entry[shape.HOLDS] == []


def test_閉じるのを待つ条件は_相手が始まっただけでは揃わない() -> None:
    entry = {**shape.new_entry(), shape.HOLDS: [{"issue": 5, "repo": "o/x", "number": 3, "until": holds.CLOSES}]}
    assert holds.free_holds(entry, {("o/x", 3): {holds.CLOSED: False, holds.STARTED: True}}, "o/a") == []
    assert holds.free_holds(entry, {("o/x", 3): {holds.CLOSED: True, holds.STARTED: True}}, "o/a") == [5]
    assert entry["queue"] == [5]


def test_同じリポジトリの相手は_流し始めたら始まったとする() -> None:
    entry = {**shape.new_entry(), "running": [3], shape.HOLDS: [{"issue": 5, "repo": None, "number": 3, "until": holds.STARTS}]}
    assert holds.free_holds(entry, {}, None) == [5]
    assert entry["queue"] == [5]


# 現状固定（#8145）: Issue を 1 回で読む GraphQL の文と変数
def test_待つ相手を読む_GraphQL_は_相手ごとに別名と変数を持つ() -> None:
    assert issues.hold_query([("o/x", 1), ("p/y", 2)]) == (
        "query($o0: String!, $n0: String!, $i0: Int!, $o1: String!, $n1: String!, $i1: Int!) {"
        " h0: repository(owner: $o0, name: $n0) { issue(number: $i0) { state labels(first: 50) { nodes { name } }"
        " closedByPullRequestsReferences(first: 1, includeClosedPrs: true) { totalCount } } }"
        " h1: repository(owner: $o1, name: $n1) { issue(number: $i1) { state labels(first: 50) { nodes { name } }"
        " closedByPullRequestsReferences(first: 1, includeClosedPrs: true) { totalCount } } } }",
        {"o0": "o", "n0": "x", "i0": 1, "o1": "p", "n1": "y", "i1": 2},
    )


def test_着手の条件を読む_GraphQL_は_Issue_の後に検索を並べる() -> None:
    query, values = issues.condition_query([(None, 1), ("p/y", 2)], ["repo:p/y is:open"], "o/x")
    assert query == (
        "query($o0: String!, $n0: String!, $i0: Int!, $o1: String!, $n1: String!, $i1: Int!, $q0: String!) {"
        " c0: repository(owner: $o0, name: $n0) { issue(number: $i0) { state } }"
        " c1: repository(owner: $o1, name: $n1) { issue(number: $i1) { state } }"
        " s0: search(query: $q0, type: ISSUE, first: 1) { issueCount } }"
    )
    assert values == {"o0": "o", "n0": "x", "i0": 1, "o1": "p", "n1": "y", "i1": 2, "q0": "repo:p/y is:open"}


def test_相手の状態は_閉じた_流している_閉じる_PR_があるのどれかで始まったと読む() -> None:
    refs = [("o/x", 1), ("o/x", 2), ("o/y", 3), ("o/y", 4)]
    query, values = issues.hold_query(refs)
    assert "closedByPullRequestsReferences" in query and values["o2"] == "o" and values["n2"] == "y" and values["i3"] == 4

    def issue(state: str, labels: list[str], pulls: int) -> dict[str, Any]:
        nodes = [{"name": n} for n in labels]
        return {"issue": {"state": state, "labels": {"nodes": nodes}, "closedByPullRequestsReferences": {"totalCount": pulls}}}

    data = {"h0": issue("CLOSED", [], 0), "h1": issue("OPEN", ["ndf: running (m1)"], 0), "h2": issue("OPEN", [], 1), "h3": None}
    got = issues.hold_answer(data, refs, "ndf: running")
    assert {r: s[holds.STARTED] for r, s in got.items()} == {("o/x", 1): True, ("o/x", 2): True, ("o/y", 3): True}
    assert got[("o/x", 2)][holds.CLOSED] is False


def test_status_は待たせている_Issue_を待つ相手と条件と一緒に出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = {**shape.new_entry(), "authors": "all", shape.HOLDS: [holds.hold_row(HOLD[0], None)]}
    state = {**shape.initial(), "repos": {str(tmp_path): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    got = status.state_result("queue", tmp_path, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    items = {i["name"]: i for i in got["items"]}
    assert items["#5"]["result"] == issue_rows.WAITING_ON
    assert "o/x#3" in items["#5"]["reason"] and holds.UNTIL_TEXT[holds.STARTS] in items["#5"]["reason"]


# 2026-12-21 に `#` を付けずに送り、反映したのに断りと返り、待ちも残らなかった要望（#6830）
COMPETITOR = (
    "競合の調査から 6 と 5 を起票しました。6（PR からマージまでの時間と取り消しの対の指標）は普通の順で流してください。"
    "5（まとめて検査して二分する）は、o/x の 3 と 4 が閉じるまで始めないでください（本文の着手の条件のとおり）。"
)
TWO = [{"issue": 5, "repo": "o/x", "number": n, "until": holds.CLOSES} for n in (3, 4)]


def test_番号に_シャープを付けない待たせる要望は反映と返り_別のリポジトリの相手がすべて閉じるまで後の判断でもキューへ戻らない(
    tmp_path: Path,
) -> None:
    world = Holding([answer(queue=[5]), answer(queue=[6], hold=TWO), answer(queue=[5, 6]), answer(queue=[5, 6])], concurrency=0)
    plan.turn(tmp_path, world, [MAIN])
    _send(tmp_path, COMPETITOR)
    state = plan.turn(tmp_path, world)
    row = state["judgments"][-1]["wishes"][0]
    assert (row["result"], row["reasons"]) == ("reflected", [])
    assert [(h["issue"], h["number"]) for h in state["repos"][MAIN][shape.HOLDS]] == [(5, 3), (5, 4)]
    world.concurrency, world.lines = 2, 1200  # 要望は無いが、変更の量が起点を超えて判断が回り、AI が #5 を流すと回答する
    world.targets = {("o/x", 3): {holds.CLOSED: True, holds.STARTED: True}, ("o/x", 4): {holds.CLOSED: False, holds.STARTED: False}}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("launch", 5) not in world.calls and 5 in holds.holding(entry)
    world.targets[("o/x", 4)] = {holds.CLOSED: True, holds.STARTED: True}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("launch", 5) in world.calls and entry[shape.HOLDS] == []


def test_流すと頼んで別の_Issue_の後まで待たせた要望は_キューに無くても反映と返る(tmp_path: Path) -> None:
    after = [{"issue": 6, "repo": None, "number": 5, "until": holds.STARTS}]
    world = Holding([answer(queue=[5]), answer(queue=[5], hold=after)], concurrency=0)
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, "#6 をこのマシンで流してください。#5 の後に始めてください")
    row = state["judgments"][-1]["wishes"][0]
    assert (row["result"], row["reasons"]) == ("reflected", [])
    entry = state["repos"][MAIN]
    assert 6 not in entry["queue"] and 6 in holds.holding(entry)


def test_複数の相手を待つ_Issue_は_status_に相手を並べた_1_行で出し_一部が揃っただけでは戻らない() -> None:
    entry = {**shape.new_entry(), shape.HOLDS: [holds.hold_row(h, None) for h in TWO]}
    assert list(holds.hold_texts(entry)) == [5] and "o/x#3" in holds.hold_texts(entry)[5] and "o/x#4" in holds.hold_texts(entry)[5]
    assert holds.free_holds(entry, {("o/x", 3): {holds.CLOSED: True, holds.STARTED: True}}, "o/a") == []
    assert holds.free_holds(entry, {("o/x", 4): {holds.CLOSED: True, holds.STARTED: True}}, "o/a") == [5]
    assert entry["queue"] == [5]
