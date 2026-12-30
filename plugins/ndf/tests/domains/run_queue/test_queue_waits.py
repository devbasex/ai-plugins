"""`ndf supervisor --status` の待機中の Issue: 題と並び順と待っている理由を種類の値で出し、外の口を読まない（#5998）。"""

from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters import github
from ndf.core import places
from ndf.core.json_files import write_json
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import observe, plan, shape, status
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.pause import PAUSE
from ndf.domains.queue.scope import ALL
from ndf import process_start
from ndf.domains.run import flow, record, report

from .test_queue_cli import repo  # noqa: F401 fixture
from .test_queue_plan import MAIN, Fake, answer

FAR, NEAR = {"repo": "o/other", "number": 7}, {"repo": "o/r", "number": 8}


def _outside(*_args: Any, **_kw: Any) -> Any:
    raise AssertionError("--status が外の口を読んだ")


def test_計画を回した後の_status_は外の口を読まずに題と並び順と_blocked_by_の相手を出す(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2, 3])], concurrency=1)
    world.waiting_for = {4: [FAR, NEAR]}
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    record.stop_dbos()
    for target, name in ((github, "client"), (world_mod, "World"), (socket.socket, "connect"), (socket, "getaddrinfo")):
        monkeypatch.setattr(target, name, _outside)
    assert queue_cli.main(["--status"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    slot = [{"kind": "slot"}]
    assert [(i["name"], i["result"], i["title"], i.get("position"), i.get("waits")) for i in got["items"]] == [
        ("#1", "running", "題 1", None, None),
        ("#2", "queued", "題 2", 1, slot),
        ("#3", "queued", "題 3", 2, slot),
        ("#4", "blocked", "題 4", None, [{"kind": "blocked_by", "issues": [FAR, NEAR]}]),
    ]
    metrics = got["metrics"]["repos"][0]
    assert metrics["blocked_total"] == 1 and metrics["facts_at"] is not None
    assert metrics["queue"] == [2, 3]  # blocked by で流せない Issue はキューに数えない


def _items(folder: Path, monkeypatch: pytest.MonkeyPatch, usage: Any = None, runner: Any = None, **over: Any) -> dict[str, Any]:
    state = {**shape.initial(), "usage": usage, "repos": {str(folder): {**shape.new_entry(), "authors": ALL, **over}}}  # 範囲は読んだ後
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, main: folder / kind)  # `folder` は git のリポジトリでない
    got = status.state_result("queue", folder, runner)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る（`tests/conftest.py` の確かめ）
    return got


@pytest.mark.parametrize(
    ("over", "kinds"),
    [
        ({}, ["slot"]),
        ({"usage": {"state": "limited", "slots": 0, "reset_at": None}}, ["account_limit"]),
        ({"usage": {"state": "near", "slots": 1, "reset_at": None}}, ["slot"]),
        ({"auth": {"gh": "切れた"}}, ["auth"]),
        ({"locked": [{"issue": 1, "machine": "b"}]}, ["other_machine"]),
        ({"blocked": [1]}, ["blocked_by"]),
        ({"auth": {"gh": "切れた"}, "blocked": [1]}, ["auth", "blocked_by"]),  # 当たる理由をすべて並べる
    ],
)
def test_待っている理由を種類の値で出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, over: dict[str, Any], kinds: list[str]) -> None:
    item = _items(tmp_path, monkeypatch, queue=[1], **over)["items"][0]
    assert (item["name"], item["result"], item["title"]) == ("#1", "queued", None)
    assert [w["kind"] for w in item["waits"]] == kinds


def test_マージの順番を待っている_ndf_run_は_待っている_Issue_を理由に出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def running(issue: int, waiting: Any = None) -> dict[str, Any]:
        pid = os.getpid()
        return {
            **flow.first_record(issue), "issue": issue, "status": "running", "step": "merge", "reason": None, "times": [], "updated_at": record.now(),
            "pid": pid, "pid_start": process_start.recorded_start(pid), "host": socket.gethostname(), "waiting": waiting,
        }  # fmt: skip

    waiting = {"kind": "turn", "issues": [5], "since": record.now()}
    rows = [running(6, waiting), running(7)]
    monkeypatch.setattr(report, "issue_records", lambda folder, numbers: [r for r in rows if r["issue"] in numbers])
    items = _items(tmp_path, monkeypatch, running=[6, 7])["items"]
    assert [(i["name"], i["result"], i["reason"]) for i in items] == [
        ("#6", "running", "#5 のマージを待っている（0 分）"),
        ("#7", "running", None),
    ]


def test_マージを待つ_ndf_run_の記録が古いままなら_理由は待っている相手でなく固まっていることと最後に工程を記録した時刻(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid, old = os.getpid(), "2026-12-17T19:32:00+00:00"
    row = {
        **flow.first_record(1023), "issue": 1023, "status": "running", "step": "merge", "reason": None, "times": [], "updated_at": old,
        "pid": pid, "pid_start": process_start.recorded_start(pid), "host": socket.gethostname(),
        "waiting": {"kind": "turn", "issues": [1001], "since": old},
    }  # fmt: skip
    monkeypatch.setattr(report, "issue_records", lambda folder, numbers: [row])
    (item,) = _items(tmp_path, monkeypatch, running=[1023])["items"]
    assert (item["name"], item["result"]) == ("#1023", "running")
    assert item["reason"].startswith("固まっている") and old in item["reason"] and "マージを待っている" not in item["reason"]


def test_中断中は待っている理由が中断になる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_json(tmp_path / PAUSE, {"at": 0, "until": None})
    assert _items(tmp_path, monkeypatch, queue=[1])["items"][0]["waits"] == [{"kind": "paused"}]


def test_blocked_by_で流せない_Issue_は件数で切って全体の件数を出し_ほかの項目や範囲の外と重ねない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = list(range(1, 31))
    scope = {"kind": "label", "name": "go"}
    got = _items(tmp_path, monkeypatch, running=[1], blocked=blocked, scope=scope, in_scope=list(range(1, 30)))
    assert [i["name"] for i in got["items"] if i["result"] == "blocked"] == [f"#{n}" for n in range(2, 22)]
    assert got["metrics"]["repos"][0]["blocked_total"] == 28
    assert _items(tmp_path, monkeypatch, blocked=blocked, leaving=True)["items"] == []


def test_題を読めなければ前の値と時刻を残す(monkeypatch: pytest.MonkeyPatch) -> None:
    world, entry = Fake([]), {**shape.new_entry(), "queue": [1], "facts": ["前"], "facts_at": "前の時刻"}
    monkeypatch.setattr(world, "issue_facts", _outside)
    observe.read_facts(world, MAIN, entry)
    assert (entry["facts"], entry["facts_at"]) == (["前"], "前の時刻")


def test_題と開いた_blocked_by_の相手を_GraphQL_でまとめて読む(monkeypatch: pytest.MonkeyPatch) -> None:
    def node(number: int, state: str, name: str) -> dict[str, Any]:
        return {"number": number, "state": state, "html_url": f"https://github.com/{name}/issues/{number}"}

    class Hub:
        def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
            assert list(selections) == ["1", "2"]
            nodes = [node(7, "OPEN", "o/other"), node(6, "CLOSED", "o/r"), None, node(8, "OPEN", "o/r")]
            return {"1": {"title": "直す", "state": "OPEN", "blockedBy": {"nodes": nodes}}, "2": None}

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: Hub())
    assert world.issue_facts("/repo", [1, 2]) == [{"issue": 1, "title": "直す", "closed": False, "blocked_by": [FAR, NEAR]}]


def test_止まり_質問の_Issue_が閉じたら次のサイクルで計画と質問から消える() -> None:
    world = Fake([])
    world.closed.add(1)  # 止まった #1 と質問の #3 は GitHub で閉じ、止まった #2 と質問の #4 は開いている
    world.closed.add(3)
    stuck = [{"issue": n, "state": "stopped", "step": "check", "reason": "落ちた"} for n in (1, 2)]
    asks = [{"issue": n, "question": "実機で確かめたか", "why": "human"} for n in (3, 4)]
    entry = {**shape.new_entry(), "stuck": stuck, "asks": asks}
    observe.observe_repo(world, MAIN, entry, None)
    assert [s["issue"] for s in entry["stuck"]] == [2]
    assert [a["issue"] for a in entry["asks"]] == [4]
    assert [f["issue"] for f in entry["facts"]] == [2, 4]  # 判断の材料（計画の題の行）にも閉じた Issue を残さない


def test_キューの_Issue_が閉じたら次のサイクルでキューから消える() -> None:
    world = Fake([])
    world.closed.add(1)  # キューの #1 は GitHub で閉じ、#2 は開いている
    entry = {**shape.new_entry(), "queue": [1, 2]}
    observe.observe_repo(world, MAIN, entry, None)
    assert entry["queue"] == [2]
    assert [f["issue"] for f in entry["facts"]] == [2]


def test_設計の承認を待つ相手を_blocked_by_に持つ_Issue_は_waits_に相手の番号を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """設計の承認を待つ相手は確かめ待ちとみなさず（`judge_materials.blocked_issues`）、待つ Issue の理由に相手を出す（#6779）。"""
    approval = {"repo": "o/r", "number": 1686}
    facts = [{"issue": 1706, "title": "題", "closed": False, "blocked_by": [approval]}]
    item = _items(tmp_path, monkeypatch, blocked=[1706], **{shape.FACTS: facts})["items"][0]
    assert (item["name"], item["result"]) == ("#1706", "blocked")
    assert item["waits"] == [{"kind": "blocked_by", "issues": [approval]}]


def test_AI_の起動が資源を待つ計画は_理由と長さと使っている実行を出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """判断の AI がメモリの空きを待つ間、`running` のままに見えて止まっている理由が分からなかった（#7737）。"""
    since = (datetime.now(timezone.utc) - timedelta(minutes=18)).isoformat(timespec="seconds")
    wait = {"since": since, "reason": "memory", "holders": "テスト pid 12（/w）"}
    monkeypatch.setattr(status.launch_slot, "launch_wait_of", lambda pid, start: wait if (pid, start) == (34, "x") else None)

    got = _items(tmp_path, monkeypatch, runner={"pid": 34, "pid_start": "x"})
    assert got["metrics"]["launch_wait"] == wait
    assert all(part in got["summary"] for part in ("メモリ", "18 分", "テスト pid 12（/w）"))

    assert _items(tmp_path, monkeypatch, runner={"pid": 35, "pid_start": "x"})["metrics"]["launch_wait"] is None
