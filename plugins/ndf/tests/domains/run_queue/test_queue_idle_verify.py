"""流すものが無い事象（`idle`）と、待つステップの `ndf verify` の起動し直し（#7042）。"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import events, plan, verify_cycle, verify_steps

from .test_queue_plan import MAIN, Fake, _close, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import RESTART, _body
from .test_queue_verify_cycle import AT, Verifying, _entry, _waiting

# 計画が 1 回休むと進む時間と、起動した `ndf verify` が待つステップで終わってから次に起動してよくなるまでの時間（計画は 3 回休む）
STEP = timedelta(seconds=1)
RETRY = 3 * STEP


class Rest:
    """計画の休みの偽物。待たずに、届いた要望があれば渡し、無ければ時刻 `now` を進める。時刻は休みのほかでは進まない。"""

    def __init__(self) -> None:
        self.now, self.wishes, self.count = AT, list[dict[str, Any]](), 0

    def recv(self, _topic: str, seconds: float) -> Optional[dict[str, Any]]:
        if self.wishes:
            return self.wishes.pop(0)
        if seconds > 0:  # 0 は、周の終わりに届いているものを読むだけで、休まない
            self.count += 1
            assert self.count < 50, "計画が休みから起きない"
            self.now += STEP
        return None

    def turn_with_wish(self, folder: Path, world: Fake, text: str) -> dict[str, Any]:
        """休みに入った周へ人の要望を渡し、判断が済んだ後の計画を返す。"""
        self.wishes.append({"kind": "request", "repo": MAIN, "text": text})
        return plan.turn(folder, world)


@pytest.fixture(autouse=True)
def rest(monkeypatch: pytest.MonkeyPatch) -> Rest:
    made = Rest()
    monkeypatch.setattr(plan.durable, "recv", made.recv)
    monkeypatch.setattr(verify_cycle, "_cycle_time", lambda: made.now)
    return made


class Probing(Verifying):
    """起動した `ndf verify` がすぐ終わる外の口。`ends` を順に結果にし、尽きたら待つステップで終わる。"""

    def __init__(self, rest: Rest) -> None:
        super().__init__()
        self.rest = rest
        self.ends: list[dict[str, Any]] = []
        self.broken: Optional[str] = None
        _waiting(self, {101: _body(RESTART)})

    def verify(self, main: str, number: int) -> None:
        if self.broken is not None:
            raise OSError(self.broken)
        self.calls.append(("verify", number))
        retry_at = (self.rest.now + RETRY).isoformat()
        waiting = {"state": verify_steps.WAITING, "results": [], "retry_at": retry_at}
        self.results[number] = {**waiting, **(self.ends.pop(0) if self.ends else {})}


def _idles(state: dict[str, Any]) -> list[str]:
    return [e["reason"] for e in state["events"] if e["kind"] == events.IDLE]


def _probed(folder: Path, world: Probing, turns: int) -> dict[str, Any]:
    """確かめを起動し、待つステップのまま `turns` 回起動し直した後の計画。"""
    state = plan.turn(folder, world, [MAIN])
    for _ in range(turns):
        state = plan.turn(folder, world)
    assert len(world.of("verify")) == turns + 1
    return state


def test_待つステップの確かめを何度起動し直しても_流すものが無い事象は_1_件だけ足す(tmp_path: Path, rest: Rest) -> None:
    assert _idles(_probed(tmp_path, Probing(rest), 3)) == ["何も流していない。キューも空"]


def test_待ち終わった確かめが_AI_のステップを流して終わると_流すものが無い事象をもう_1_件足す(tmp_path: Path, rest: Rest) -> None:
    world = Probing(rest)
    _probed(tmp_path, world, 1)
    rows = [{"issue": 101, "text": RESTART, "result": "unverified"}]
    world.ends = [{"results": rows}, {"state": verify_steps.FINISHED, "results": rows, "retry_at": None}]
    assert len(_idles(plan.turn(tmp_path, world))) == 1  # 起動した時点では、先へ進んだかがまだ分からない
    assert len(_idles(plan.turn(tmp_path, world))) == 2  # AI のステップを流し、次の待つステップで休みに戻った
    assert len(_idles(rest.turn_with_wish(tmp_path, world, "続ける"))) == 3  # 手順を終えて休みに戻った


def test_ndf_run_を起動して終わるたびに_流すものが無い事象を足す(tmp_path: Path, rest: Rest) -> None:
    world = Fake([answer(queue=[1]), answer(), answer(queue=[2]), answer(), answer()])
    plan.turn(tmp_path, world, [MAIN])
    world.closed, world.states = {1}, {1: ("done", None, None)}
    plan.turn(tmp_path, world)
    state = rest.turn_with_wish(tmp_path, world, "2 を流す")
    assert (len(_idles(state)), state["repos"][MAIN]["running"]) == (1, [2])
    world.closed, world.states = {1, 2}, {2: ("done", None, None)}
    plan.turn(tmp_path, world)
    assert len(_idles(rest.turn_with_wish(tmp_path, world, "続ける"))) == 2


def test_待ち終わった確かめの起動に失敗すると_止まりの事象を足す(tmp_path: Path, rest: Rest) -> None:
    world = Probing(rest)
    _probed(tmp_path, world, 1)
    world.broken = "起動できない"
    state = plan.turn(tmp_path, world)
    stuck = [(e["name"], e["reason"]) for e in state["events"] if e["kind"] == events.STUCK]
    assert stuck == [("#201", "OSError: 起動できない")]


def test_休みの間にキューの件数が変わると_流すものが無い事象を足し直す() -> None:
    state: dict[str, Any] = {"repos": {MAIN: _entry([])}, "events": [], "idle": None}
    for queue in ([5], [5], [5, 6]):
        state["repos"][MAIN]["queue"] = queue
        events.note_looked(state, {"repos": {}, events.IDLE: events.idle_reason({"repos": {MAIN: {**_entry([]), "queue": queue}}}, False)})
    assert _idles(state) == ["何も流していない。キューの 1 件を流せない", "何も流していない。キューの 2 件を流せない"]
