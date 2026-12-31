"""周の耐久ステップ（AI を呼ぶ読み取りと判断）が続く間に届いた版上げの承認の回答を、`--status` と状態の合図がすぐに反映する（#7772）。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import answers, plan, plan_signal, received_answers, shape, status, trigger
from ndf.domains.run import record, status_signal

from .test_queue_plan import Fake, _quick_rest, answer  # noqa: F401 fixture

HEAD = "0123456789abcdef0123456789abcdef01234567"
PULL = "https://github.com/o/r/pull/9"
# 回答を送る所: 判断の AI の間・状態の読み取りの AI の間
JUDGE, OBSERVE = "judge", "observe"


@pytest.fixture(autouse=True)
def _close() -> Iterator[None]:
    yield
    record.stop_dbos()


@pytest.fixture
def main(tmp_path: Path) -> str:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)
    return str(tmp_path / "main")


class Slow(Fake):
    """版上げの PR が承認を待つ偽の外の口。ステップ `at` の中で、1 回だけ `act` を行う。"""

    at: Optional[str] = None
    act: Callable[[], None]

    def waiting_release(self, main: str) -> Optional[dict[str, Any]]:
        return {"level": "minor", "approval": {"pr": PULL, "head": HEAD, "version": "12.3.0"}}

    def _pass(self, place: str) -> None:
        if self.at == place:
            self.at = None
            self.act()

    def judge(self, main: str, materials: Any, prior: Any = None) -> Any:
        self._pass(JUDGE)
        return super().judge(main, materials, prior)

    def sync_main(self, main: str, before: Any) -> Any:
        self._pass(OBSERVE)
        return super().sync_main(main, before)


def _reply(main: str, head: str = HEAD, approved: bool = True) -> dict[str, Any]:
    reason = None if approved else "まだ早い"
    more = {"head": head, "approved": approved, "reason": reason, "at": record.now()}
    return {"kind": answers.ANSWER, "repo": main, "target": answers.RELEASE, **more}


def _release_result(folder: Path) -> Optional[str]:
    """`ndf supervisor --status` の版上げの項目の `result`。項目が無ければ None。"""
    items = status.state_result("ndf supervisor", folder, None)["items"]
    return next((i["result"] for i in items if i["kind"] == "release"), None)


def _seen_while(folder: Path, main: str, place: str, reply: dict[str, Any]) -> tuple[Slow, list[Optional[str]]]:
    """版上げが承認を待つ計画で、ステップ `place` の中で回答 `reply` を送り、送る前と後に `--status` が出した版上げの `result` を返す。"""
    world, seen = Slow([answer(), answer(), answer()]), []

    def act() -> None:
        seen.append(_release_result(folder))
        assert plan.send_message(folder, reply) is not None
        seen.append(_release_result(folder))

    world.act = act  # type: ignore[method-assign]
    if place == OBSERVE:
        plan.turn(folder, world, [main])  # 承認を待つ所まで進めておく
        world.measure = lambda main, last: trigger.Measured("c2", 1200, 0)  # type: ignore[method-assign]
    world.at = place
    plan.turn(folder, world, [main])
    return world, seen


@pytest.mark.parametrize("place", [JUDGE, OBSERVE])
def test_AI_のステップの間に届いた版上げの承認は_ステップの終わりを待たずに承認待ちでなくなる(
    tmp_path: Path, main: str, place: str
) -> None:
    world, seen = _seen_while(tmp_path, main, place, _reply(main))
    assert seen == ["asking", "answered"]
    plan.turn(tmp_path, world, [main])  # ステップの間に届いた承認は、次の周が続きを起動する
    assert world.calls.count(("release", "minor", "approve")) == 1  # 見せるだけで、続きの起動は周が 1 回だけ行う


def test_却下も承認待ちから外れ_先頭の違う回答では承認待ちのまま(tmp_path: Path, main: str) -> None:
    _world, seen = _seen_while(tmp_path / "rejected", main, JUDGE, _reply(main, approved=False))
    assert seen[0] == "asking" and seen[1] != "asking"
    record.stop_dbos()
    _world, seen = _seen_while(tmp_path / "other", main, JUDGE, _reply(main, head="f" * 40))
    assert seen == ["asking", "asking"]


def test_休む間に読んだ承認は_次の読み取りの間も承認待ちに戻らない(tmp_path: Path, main: str) -> None:
    world, seen = Slow([answer()]), []
    plan.turn(tmp_path, world, [main])
    found = plan.last_cycle(tmp_path)
    assert found is not None

    def look() -> None:
        seen.append(_release_result(tmp_path))

    def send_at_rest(main_dir: str, last: Any) -> Any:
        if world.at is None and not seen:  # 起点を測る所で送るので、この周は休みに入ってすぐに読む
            plan.send_message(tmp_path, _reply(main))
            world.at, world.act = OBSERVE, look  # type: ignore[method-assign]
        return trigger.Measured("c1", 0, 0)

    world.measure = send_at_rest  # type: ignore[method-assign]
    plan.turn(tmp_path, world, [main])
    assert seen == ["answered"]


def test_回答を受け取ると状態の合図を置き_その承認の行を送らない(tmp_path: Path, main: str, monkeypatch: pytest.MonkeyPatch) -> None:
    signals = tmp_path / "signals"
    monkeypatch.setenv("NDF_STATUS_SIGNAL_DIR", str(signals))
    monkeypatch.setattr(status_signal, "_readers", {status_signal.PLAN: plan_signal.read_plan_signal})
    monkeypatch.setattr(status_signal, "_placed", {})
    world, folder, placed = Slow([answer()]), tmp_path / "queue", []

    def tell() -> bool:
        """見張りの 1 回。状態の合図を置いたか。"""
        path = signals / status_signal.PLAN_FILE
        path.unlink(missing_ok=True)
        received_answers.tell_unread(folder)
        return path.exists()

    def act() -> None:
        placed.append(tell())  # 回答が無い
        plan.send_message(folder, _reply(main))
        placed.extend([tell(), tell()])  # 届いた回答と、もう知らせた回答
        found = plan.last_cycle(folder)
        assert found is not None and found.data is not None
        shown = plan_signal.read_plan_signal(folder, found.data).visible  # 周が回答を読む前の計画を書いても、承認の行は戻らない
        assert not [i for i in shown["items"] if i["kind"] == "release" and i["result"] == "asking"]

    world.act, world.at = act, JUDGE  # type: ignore[method-assign]
    state = plan.turn(folder, world, [main])
    assert placed == [False, True, False]
    assert [kind for kind, _text in world.notices].count("approval") == 1  # 回答の前に問うた 1 回だけ
    assert state["repos"][main][shape.RELEASE_RUN]["state"] == shape.APPROVED
