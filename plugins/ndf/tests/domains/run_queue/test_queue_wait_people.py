"""人の要望で「人の作業を待つ・もう一度問わない」と回答した Issue を、本文の `## 進行` に結果が書かれるまで問わず流さず、
書かれたら流さずに判断し直す（#6330）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import plan, run_progress, settle, shape, status
from ndf.core import durable
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする

WISH = "#5 は人の実機を待つ。閉じない。流さず、結果が本文に書かれるまでもう一度問わない"
ASK = [{"issue": 5, "question": "実機で確かめたか", "why": "information"}]
WAIT = [{"issue": 5, "work": "人が実機で確かめる"}]


class People(Fake):
    def wait_for_people(self, main: str, number: int, work: str) -> Optional[str]:
        """本物と同じく、人の作業を本文の着手の条件に書いて条件待ちのラベルを付け、書く前の `## 進行`（無い）を返す。"""
        self.calls.append(("wait_for_people", number))
        self.waiting[number] = {"updated_at": "t1", "body": f"## 着手の条件\n\n- human: {work}\n"}
        return None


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


def _waited(tmp_path: Path, *later: dict[str, Any]) -> tuple[People, dict[str, Any]]:
    """#5 を人に問うた後、人が待つと回答した周まで流す。"""
    world = People([answer(ask=ASK), answer(wait_human=WAIT, ask=ASK, queue=[5]), *later], concurrency=2)
    asked = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert [a["issue"] for a in asked["asks"]] == [5]
    _send(tmp_path, WISH)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    return world, entry


def test_人の作業を待つと回答した_Issue_は条件待ちにし_その周も次の周も問わず流さない(tmp_path: Path) -> None:
    world, entry = _waited(tmp_path, answer(ask=ASK, queue=[5]))
    assert ("wait_for_people", 5) in world.calls and ("launch", 5) not in world.calls
    assert (entry["asks"], entry["queue"], entry[shape.PEOPLE]) == ([], [], [5])
    world.lines = 1200  # 要望は無いが、変更の量が起点を超えて判断が回り、AI がまた問い流すと回答する
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert sum(c[0] == "judge" for c in world.calls) == 3
    assert ("launch", 5) not in world.calls
    assert (entry["asks"], entry["queue"], [w["issue"] for w in entry[shape.WAITS]]) == ([], [], [5])


def test_本文の進行に人の結果が書かれたら_流さずに判断し直す(tmp_path: Path) -> None:
    world, _ = _waited(tmp_path, answer(queue=[5]))
    world.waiting[5] = {"updated_at": "t2", "body": f"{world.waiting[5]['body']}\n## 進行\n\n- 実機で確かめた\n"}
    world.calls.clear()
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    judged = [c for c in world.calls if c[0] == "judge"]
    assert ("unlabel", 5) in world.calls
    assert judged and "出来事: #5 の人の作業の結果が本文に書かれた" in judged[0][1]
    assert world.calls.index(judged[0]) < world.calls.index(("launch", 5))  # 判断が流すと決めてから流す
    assert (entry[shape.PEOPLE], entry[shape.WAITS]) == ([], [])


def test_計画の値を失っても_本文の条件待ちが残る_Issue_は問わず流さない() -> None:
    entry = {**shape.new_entry(), "authors": "all", shape.WAITS: [{"issue": 5, "updated_at": "t1", "progress": None, "awaiting": []}]}
    world = People([])
    settle.settle_answer(world, MAIN, entry, {"answer": answer(ask=ASK, queue=[5])}, [])  # バージョンの更新で `people` を持たない計画
    assert (entry["asks"], entry["queue"]) == ([], [])


def test_人の要望が挙げていない_Issue_は_AI_が待つと回答しても条件待ちにしない() -> None:
    entry = {**shape.new_entry(), "authors": "all"}
    world = People([])
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(wait_human=WAIT)}, [])
    assert ("wait_for_people", 5) not in world.calls and entry[shape.PEOPLE] == []
    assert any("#5" in e for e in errors)


STOP = ("stopped", "pr", "AI が何も変えなかった")


def _stuck_then_waited(tmp_path: Path) -> tuple[People, dict[str, Any]]:
    """流した #5 が止まり、人の要望で判断が #5 を人の作業待ちに置いた周まで流す（#6523）。"""
    world = People([answer(queue=[5]), answer(), answer(wait_human=WAIT), answer(), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[5] = STOP  # 止まった実行の記録が残る
    stuck = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [s["issue"] for s in stuck["stuck"]] == [5]
    _send(tmp_path, WISH)
    return world, plan.turn(tmp_path, world)["repos"][MAIN]


def _rows_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int) -> list[str]:
    """`ndf supervisor --status` の項目のうち、Issue `number` の行の result。偽のリポジトリは止める記録の保存先を持たない。"""
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    return [i["result"] for i in status.state_result("queue", tmp_path, None)["items"] if i.get("name") == f"#{number}"]


def test_止まった_Issue_を人の作業待ちに置くと_止まりから外れ_状態に人の作業待ちの_1_行だけ出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, entry = _stuck_then_waited(tmp_path)
    assert (entry["stuck"], entry[shape.PEOPLE]) == ([], [5])
    assert _rows_of(tmp_path, monkeypatch, 5) == ["human_work"]
    world.lines = 1200  # 次の周も判断が回るが、止まった実行の記録から止まりへ置き直さない
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert entry["stuck"] == [] and _rows_of(tmp_path, monkeypatch, 5) == ["human_work"]


def test_人の作業が済んで待ちから外れると_止まった実行の記録があれば止まりへ戻る(tmp_path: Path) -> None:
    world, _ = _stuck_then_waited(tmp_path)
    world.waiting[5] = {"updated_at": "t2", "body": f"{world.waiting[5]['body']}\n## 進行\n\n- 実機で確かめた\n"}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert entry[shape.PEOPLE] == []
    assert [(s["issue"], s["state"], s["step"], s["reason"]) for s in entry["stuck"]] == [(5, *STOP)]


def test_人の作業待ちから外れても_止まった実行の記録が無ければ止まりへ置かない(tmp_path: Path) -> None:
    world = People([answer(), answer(wait_human=WAIT), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    _send(tmp_path, WISH)
    plan.turn(tmp_path, world)
    world.states[5] = ("stopped", None, run_progress.NO_RECORD)  # 本物は記録の無い Issue をこう読む
    world.waiting[5] = {"updated_at": "t2", "body": f"{world.waiting[5]['body']}\n## 進行\n\n- 実機で確かめた\n"}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry[shape.PEOPLE], entry["stuck"]) == ([], [])
