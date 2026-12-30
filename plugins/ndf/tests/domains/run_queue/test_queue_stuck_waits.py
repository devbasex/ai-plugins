"""止まった後に本文の `## 着手の条件` へ行を足した Issue を、停止理由によらず止まり（`stuck`）から外し、条件待ちの 1 行だけで出す。
条件が揃えば流し直し、条件待ちから外れてキューに入らなければ止まった記録から止まりへ戻す（#6782）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import issue_rows, plan, shape, status
from ndf.domains.run import halt, record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする

BODY = "本文\n\n## 着手の条件\n\n- after: #3\n"
USER_STOP = (halt.USER_STOP, "pr", halt.REASON)  # 人かオーガナイザーが ndf run --stop で止めた
AI_STOP = ("stopped", "impl", "AI が進められないと返した: 前提の実装が無い")
STOPS = pytest.mark.parametrize("stop", [USER_STOP, AI_STOP], ids=["人が止めた", "AI が進められないと返した"])


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _stuck(tmp_path: Path, stop: tuple[str, str, str]) -> tuple[Fake, dict[str, Any]]:
    """#5 を流し、`stop` で止まりに入った周まで流す。後の周の判断は何も決めない。"""
    world = Fake([answer(queue=[5]), *(answer() for _ in range(8))], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[5] = stop
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [s["issue"] for s in entry["stuck"]] == [5]
    return world, entry


def _waited(tmp_path: Path, stop: tuple[str, str, str]) -> tuple[Fake, dict[str, Any]]:
    """止まった #5 の本文へ、満たされていない `after:` の行を足して条件待ちのラベルが付いた周まで流す。"""
    world, _ = _stuck(tmp_path, stop)
    world.waiting[5] = {"updated_at": "t1", "body": BODY}
    world.lines += 1200  # 条件を足すだけでは出来事にならないので、変更の量で判断を回して周を終える
    return world, plan.turn(tmp_path, world)["repos"][MAIN]


def _rows_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int) -> list[str]:
    """`ndf supervisor --status` の項目のうち、Issue `number` の行の result。偽のリポジトリは止める記録の保存先を持たない。"""
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    return [i["result"] for i in status.state_result("queue", tmp_path, None)["items"] if i.get("name") == f"#{number}"]


@STOPS
def test_止まった_Issue_に満たされていない条件を足すと_止まりから外れ_状態に条件待ちの_1_行だけ出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: tuple[str, str, str]
) -> None:
    world, entry = _waited(tmp_path, stop)
    assert (entry["stuck"], shape.waiting_issues(entry)) == ([], {5})
    assert _rows_of(tmp_path, monkeypatch, 5) == [issue_rows.WAITING_ON]
    world.lines += 1200  # 次の周も判断が回るが、止まった記録から止まりへ置き直さず、流し直さない
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert sum(c[0] == "judge" for c in world.calls) >= 2
    assert (entry["stuck"], entry["queue"]) == ([], [])
    assert _rows_of(tmp_path, monkeypatch, 5) == [issue_rows.WAITING_ON]
    assert world.calls.count(("launch", 5)) == 1


@STOPS
def test_条件が揃ったら_止まりにも条件待ちにも残さず流し直す(tmp_path: Path, stop: tuple[str, str, str]) -> None:
    world, _ = _waited(tmp_path, stop)
    world.closed_refs.add((None, 3))
    world.states[5] = ("running", None, None)  # 本物の ndf run は止まった工程の続きから流す
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("unlabel", 5) in world.calls and world.calls.count(("launch", 5)) == 2
    assert (entry[shape.WAITS], entry["stuck"], entry["running"]) == ([], [], [5])


def test_条件が揃わないまま条件待ちから外れたら_止まった記録から止まりへ戻る(tmp_path: Path) -> None:
    world, _ = _waited(tmp_path, AI_STOP)
    world.waiting.pop(5)  # 人がラベルを外した
    world.lines += 1200
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert entry[shape.WAITS] == []
    assert [(s["issue"], s["state"], s["step"], s["reason"]) for s in entry["stuck"]] == [(5, *AI_STOP)]


@STOPS
def test_条件待ちでない止まりは止まりのまま出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: tuple[str, str, str]) -> None:
    world, _ = _stuck(tmp_path, stop)
    world.lines += 1200
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [(s["issue"], s["state"], s["reason"]) for s in entry["stuck"]] == [(5, stop[0], stop[2])]
    assert _rows_of(tmp_path, monkeypatch, 5) == ["stuck"]
