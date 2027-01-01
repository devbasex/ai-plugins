"""`ndf supervisor --wait`: 急ぐ事象があればすぐ、急がない事象だけならためて 1 回で戻り、前の待ちからの変化と次の待ちを返す（#5980・#8003）。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.checks import spec_model
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import events, plan, shape, trigger, wait
from ndf.domains.queue.pause import PAUSE
from ndf.domains.relay import queue_window
from ndf.domains.run import detach, record
from ndf.domains.run.spend import Spend

from .test_queue_cli import _last, repo  # noqa: F401 フィクスチャ
from .test_queue_plan import WAITING, Fake, _quick_rest, answer  # noqa: F401 フィクスチャ

MAIN = "/repo/a"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _limit(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """待ちの上限の秒を短くする（読み直しの間隔は 0.02 秒）。"""
    real_seconds, real_value = limits.seconds, limits.value
    monkeypatch.setattr(wait.limits, "seconds", lambda name: seconds if name == wait.LIMIT else real_seconds(name))
    monkeypatch.setattr(wait.limits, "value", lambda name, key: 0.02 if name in (wait.LIMIT, plan.LIMIT) else real_value(name, key))


def _wait(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    assert queue_cli.main(["--wait", *argv]) == 0
    got = _last(capsys)
    spec_model.result_validator("supervisor").validate(got)  # 共有の形（usage.schema.json）への参照も解く
    return got


def _kinds(state: dict[str, Any]) -> list[tuple[str, str]]:
    return [(e["kind"], e["name"]) for e in state["events"] if e["kind"] != events.JUDGED]


def test_終わった_Issue_だけではすぐに起きず_間隔を過ぎると題と一緒に_1_回で載る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
        world.states[1] = ("done", None, None)
        plan.turn(folder, world)  # 1 が終わり、2 を流す
    record.stop_dbos()
    _limit(monkeypatch, 0.3)
    monkeypatch.setattr(queue_cli.runner, "starting", lambda _folder: True)
    started = time.monotonic()
    got = _wait(capsys, "--after", "0")
    assert time.monotonic() - started >= 0.3
    assert (got["metrics"]["woke_by"], got["metrics"]["running"], got["metrics"]["queued"], got["metrics"]["usd"]) == ("timeout", 1, 0, 0.5)
    assert [(i["name"], i["result"]) for i in got["items"]] == [("#1", "done"), ("#2", "running")]
    assert got["items"][0]["title"] == "題 1" and "終わった: #1（題 1）" in got["summary"]
    assert "使用量" not in got["summary"]  # 判断の使用量は報告の材料にしない（#8003）
    last = got["metrics"]["last_seq"]
    assert got["next"]["argv"][1:] == ["supervisor", "--wait", "--after", str(last)]
    monkeypatch.setattr(queue_cli.runner, "starting", lambda _folder: False)
    again = _wait(capsys, *got["next"]["argv"][3:])
    assert (again["metrics"]["after"], again["metrics"]["usd"]) == (last, 0)  # 前の待ちで返した変化は繰り返さない
    assert [i["result"] for i in again["items"]] == ["running"]


def test_待っている間に_Issue_が止まると上限を待たずに戻り_理由と次の待ちを返す(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1]), answer(queue=[1])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    _limit(monkeypatch, 60)
    monkeypatch.setattr(queue_cli.runner, "starting", lambda _folder: True)
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない

    clock = [0.0]

    def sleep(seconds: float) -> None:  # 待ちが始まった後の最初の休みの間に止まる。時計は休みだけで進む
        if clock[0] == 0:
            world.states[1] = ("stopped", "check", "検査が落ちた")
            plan.turn(folder, world)
        clock[0] += seconds

    monkeypatch.setattr(wait, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    got = _wait(capsys)
    monkeypatch.undo()
    assert clock[0] < 30
    assert got["metrics"]["woke_by"] == "event"
    stuck = [(i["name"], i["reason"]) for i in got["items"] if i["result"] == "stuck"]
    assert stuck == [("#1", "検査が落ちた")]  # 次の判断でキューへ戻っても、止まったことが残る
    assert got["next"]["argv"][-1] == str(got["metrics"]["last_seq"])


def test_スーパーバイザーが居なければすぐに戻り_次の待ちを返さない(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    got = _wait(capsys)
    assert got["metrics"]["woke_by"] == "gone"
    assert "next" not in got


def test_detach_の結果に最初の待ちのコマンドが載る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(detach, "tmux_missing", lambda _env: None)
    monkeypatch.setattr(detach, "start_detached", lambda *_a, **_k: detach.Launched("起動した", detach.Session("ndf-run-main-1", [])))
    assert queue_cli.main(["--detach"]) == 0
    assert _last(capsys)["next"]["argv"][1:] == ["supervisor", "--wait", "--after", "0"]


def test_登録の無い会話で_detach_すると見張りが付かないことが結果に載る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """一覧に無いバージョンの子は `NDF_RELAY_REWAKE` を持たない。その会話を窓口にした結果は見張りが付かないと知らせる（#6180）。"""
    monkeypatch.setattr(detach, "tmux_missing", lambda _env: None)
    monkeypatch.setattr(detach, "start_detached", lambda *_a, **_k: detach.Launched("起動した", detach.Session("ndf-run-main-1", [])))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "0f0e0d0c-0b0a-4908-8706-050403020100")
    monkeypatch.delenv("NDF_RELAY_REWAKE", raising=False)
    assert queue_cli.main(["--detach"]) == 0
    assert _last(capsys)["warnings"] == [queue_cli.NO_WATCH]
    monkeypatch.setenv("NDF_RELAY_REWAKE", "1")
    assert queue_cli.main(["--detach"]) == 0
    assert "warnings" not in _last(capsys)


def test_人に問う_承認待ち_同じ失敗_流すものが無い_中断の完了が_1_回ずつ事象に残る(tmp_path: Path) -> None:
    ask = [{"issue": 9, "question": "どちらにするか"}]
    world = Fake([answer(queue=[1, 2, 3], ask=ask, release="minor"), answer(ask=ask), answer(ask=ask)], concurrency=3)
    state = plan.turn(tmp_path, world, [MAIN])
    assert _kinds(state) == [("asking", "#9"), ("asking", "minor")]
    world.states.update({1: WAITING, 2: ("stopped", "check", "落ちた"), 3: ("stopped", "check", "落ちた")})
    state = plan.turn(tmp_path, world)
    assert _kinds(state)[2:] == [("stuck", "#2"), ("stuck", "#3"), ("asking", "#1"), ("repeated", "#2")]

    def rest() -> None:  # 流すものが無いので休み続ける。中断の後、要望で周を終える
        plan.turn(tmp_path, world)

    resting = threading.Thread(target=rest)
    resting.start()
    _until(tmp_path, "idle")
    (tmp_path / PAUSE).write_text(json.dumps({"at": 0, "until": None}))
    state = _until(tmp_path, "paused")
    assert [k for k, _n in _kinds(state)].count("idle") == 1  # 休みの間に繰り返し測っても 1 回だけ
    (tmp_path / PAUSE).unlink()
    plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "判断して", "at": record.now()})
    resting.join(60)


def _until(folder: Path, kind: str) -> dict[str, Any]:
    end = time.monotonic() + 30
    while True:
        found = plan.last_cycle(folder)
        if found is not None and found.data and kind in [k for k, _n in _kinds(found.data)]:
            return dict(found.data)
        assert time.monotonic() < end, f"{kind} の事象が出ない"
        time.sleep(0.05)


def _state(**entry: Any) -> dict[str, Any]:
    return {**shape.initial(), "repos": {MAIN: {**shape.new_entry(), **entry}}}


def test_タグが変わるとバージョンを出した事象を足し_初めて測った値では足さない() -> None:
    state = _state(running=[1])
    for version in ("v1.0.0", "v1.0.0", "v1.0.1"):
        events.note_looked(state, {"repos": {MAIN: {"metrics": trigger.Measured("c", 0, 0, version)._asdict()}}})
    events.note_looked(state, {"repos": {MAIN: {"metrics": None}}})  # 測れない回は変えない
    assert _kinds(state) == [("released", "v1.0.1")]


def test_起票できた_NDF_の不具合だけを事象に足す() -> None:
    state = _state(blocked=[1])
    bugs = [{"issue": 1, "title": "落ちる"}, {"issue": 2, "title": "起票できなかった"}]
    events.note_judged(state, MAIN, {**Spend(0.1).fields(), "answer": answer(ndf_bugs=bugs)})
    assert _kinds(state) == [("ndf_bug", "#1")]


def test_流せないキューは理由に件数を添え_流しているかバージョンを出している間は流すものが無いとしない() -> None:
    assert "2 件を流せない" in str(events.idle_reason(_state(queue=[1, 2]), False))
    assert events.idle_reason(_state(running=[1]), False) is None
    assert events.idle_reason(_state(), True) is None


def test_前の形の計画にも事象を足せて_番号は古い事象を捨てても続く(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events, "KEPT", 2)
    state = _state()
    del state["events"], state["idle"]
    for n in range(3):
        events.add_event(state, events.DONE, MAIN, f"#{n}")
    assert [e["seq"] for e in state["events"]] == [2, 3]


SECONDS = 1800
SID = "0f0e0d0c-0b0a-4908-8706-050403020100"


class Plan:
    """差し替えの計画の記録と時計。休むたびに時計が進み、`later` の秒を過ぎたら、その事象を計画へ足す。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]) -> None:
        self.state, self.clock = state, 1_000_000.0
        self.start = self.clock
        self.later: list[tuple[float, Any]] = []
        self.ends_at = float("inf")  # この秒を過ぎたらスーパーバイザーが居なくなる
        _limit(monkeypatch, SECONDS)
        clock = SimpleNamespace(monotonic=lambda: self.clock, time=lambda: self.clock, sleep=self._sleep)
        monkeypatch.setattr(wait, "time", clock)
        monkeypatch.setattr(queue_window, "time", clock)
        monkeypatch.setattr(wait.limits, "value", lambda _name, _key: 10)
        monkeypatch.setattr(wait, "_read", lambda _folder: self.state)

    def _sleep(self, seconds: float) -> None:
        self.clock += seconds
        for row in [r for r in self.later if r[0] <= self.elapsed]:
            self.later.remove(row)
            row[1](self.state)

    @property
    def elapsed(self) -> float:
        return self.clock - self.start

    def wait(self, folder: Path, after: int) -> wait.Seen:
        return wait.wait_events(folder, after, lambda: self.elapsed < self.ends_at)


def _add(kind: str, name: str = "#1", reason: Any = None, **more: Any) -> Any:
    def add(state: dict[str, Any]) -> None:
        events.add_event(state, kind, MAIN, name, reason)
        state["events"][-1].update(more)

    return add


DONE = _add(events.DONE)
COUNTS = {"fixed": 1, "closed": 0}
QUIET = {
    "終わった Issue": DONE,
    "理由の無い反映した要望": _add(events.WISH_REFLECTED, "先に流す"),
    "判断待ちの無い棚卸し": _add(events.STOCKTAKE, "diff", "棚卸し", **COUNTS, pending=[]),
    "続けられた接続の回復": _add(events.CONNECTION_BACK, "connection", "戻った", not_resumed=0),
}
URGENT = {
    "理由のある反映した要望": _add(events.WISH_REFLECTED, "先に流す", "失敗した"),
    "判断待ちのある棚卸し": _add(events.STOCKTAKE, "diff", "棚卸し", **COUNTS, pending=[{"issue": 3}]),
    "続けられなかった接続の回復": _add(events.CONNECTION_BACK, "connection", "戻った", not_resumed=1),
    "値の無い前のバージョンの接続の回復": _add(events.CONNECTION_BACK, "connection", "戻った"),
    "止まった棚卸し": _add(events.STUCK, "diff", "落ちた", **COUNTS, pending=[]),
    **{
        kind: _add(kind, "#2", "理由")
        for kind in (
            *(
                "human_answered",
                "operation_answered",
                "stuck",
                "repeated",
                "asking",
                "human_work",
            ),  # 人の回答・失敗・止まり・質問・人の作業
            *("released", "idle", "paused", "discovered", "escalated", "handed"),  # 挙げていない知らせは今と同じくすぐに起床させる
            *("ndf_bug", "filed_outside", "wish_refused", "theme_held", "rerun_wanted", "main_dir_behind"),
        )
    },
}


@pytest.mark.parametrize("quiet", QUIET.values(), ids=QUIET.keys())
def test_急がない知らせだけなら間隔までためて_1_回で知らせる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, quiet: Any) -> None:
    world = Plan(monkeypatch, _state(running=[5]))
    world.later = [(100, quiet), (900, _add(events.DONE, "#7"))]
    seen = world.wait(tmp_path, 0)
    assert (seen.why, world.elapsed, [e["seq"] for e in seen.found]) == (wait.TIMEOUT, SECONDS, [1, 2])
    world.later = [(SECONDS + 100, _add(events.DONE, "#8"))]
    assert [e["name"] for e in world.wait(tmp_path, seen.last).found] == ["#8"]  # 漏れも重なりも無い


@pytest.mark.parametrize("urgent", URGENT.values(), ids=URGENT.keys())
def test_急ぐ知らせはすぐに起床させ_ためた分も同じ_1_回に入れる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, urgent: Any) -> None:
    world = Plan(monkeypatch, _state())
    world.later = [(100, DONE), (200, urgent)]
    seen = world.wait(tmp_path, 0)
    assert (seen.why, world.elapsed, [e["seq"] for e in seen.found]) == (wait.EVENT, 200, [1, 2])


def test_急ぐ知らせの一覧は待ちを終える種類をすべて確かめている() -> None:
    checked: dict[str, Any] = _state()
    for add in URGENT.values():
        add(checked)
    assert {e["kind"] for e in checked["events"]} == events.WAKE | {events.WISH_REFLECTED}


def test_ためた分が無ければ間隔を過ぎても起床させず_プロセスが居なくなればすぐに起床させる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(running=[5])
    events.add_event(state, events.JUDGED, MAIN, "judge")  # 判断の使用量だけでは起床させない
    world = Plan(monkeypatch, state)
    world.ends_at = SECONDS * 3
    seen = world.wait(tmp_path, 0)
    assert (seen.why, world.elapsed) == (wait.GONE, SECONDS * 3)


def test_待ちを張り直しても_まとめる間隔は前に渡した時刻から数える(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state()
    DONE(state)
    world = Plan(monkeypatch, state)
    queue_window.claim(tmp_path, SID, tmp_path, 0)
    queue_window.move_after(tmp_path, SID, 1, wait.told_of(state))
    _add(events.DONE, "#2")(state)
    world.clock += 1500
    queue_window.claim(tmp_path, SID, tmp_path, 9)  # 同じ会話が ndf supervisor を打っても、渡した時刻は残る
    seen = world.wait(tmp_path, 1)
    assert (seen.why, world.elapsed, [e["name"] for e in seen.found]) == (wait.TIMEOUT, SECONDS, ["#2"])


def test_前に渡した流している_Issue_と変わっていない質問は繰り返さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(running=[5], asks=[{"issue": 9, "question": "どちら"}])
    DONE(state)
    world = Plan(monkeypatch, state)
    queue_window.claim(tmp_path, SID, tmp_path, 0)
    queue_window.move_after(tmp_path, SID, 1, wait.told_of(state))
    state["repos"][MAIN]["running"] = [5, 6]
    _add(events.DONE, "#2")(state)
    got = wait.wait_result("supervisor", world.wait(tmp_path, 1))
    spec_model.result_validator("supervisor").validate(got)
    assert [(i["name"], i["result"]) for i in got["items"]] == [("#2", "done"), ("#6", "running")]
    assert "流している 2 件" in got["summary"] and "質問" not in got["summary"]
    state["repos"][MAIN]["asks"] = []
    assert "回答を待つ質問 0 件" in wait.wait_result("supervisor", world.wait(tmp_path, 1))["summary"]  # 減ったときも出す


def test_ためた終わった_Issue_は知らせる前も後も計画の記録から読める(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
        world.states[1] = ("done", None, None)
        plan.turn(folder, world)

    def recorded() -> list[tuple[str, str]]:
        found = plan.last_cycle(folder)
        assert found is not None
        return _kinds(found.data)

    assert recorded() == [("done", "#1")]
    _limit(monkeypatch, 0)
    monkeypatch.setattr(queue_cli.runner, "starting", lambda _folder: True)
    assert _wait(capsys, "--after", "0")["metrics"]["woke_by"] == "timeout"
    assert recorded() == [("done", "#1")]
