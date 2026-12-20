"""`ndf supervisor` の承認待ち: 材料を添えて人に質問し、人の回答（承認・却下）だけで ndf run を流し直す。
AI の回答が承認と言っても承認を書かない（#5880。`test_queue_plan` から分けた）。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from ndf.domains.queue import plan

from .test_queue_plan import MAIN, MATERIAL, WAITING, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む


def _wait_for(folder: Path, done: Any) -> None:
    end = time.monotonic() + 30
    while not ((found := plan.last_cycle(folder)) and found.data and done(found.data)):
        assert time.monotonic() < end
        time.sleep(0.05)


def test_承認待ちの_Issue_は材料を添えて人に質問し_要望で承認すると_approve_を付けて流し直しマージまで進む(tmp_path: Path) -> None:
    approve = [{"issue": 1, "approved": True, "reason": None}]
    world = Fake([answer(queue=[1, 2]), answer(approvals=approve)], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = WAITING  # 運用中のフェーズで、本番へのマージの前に承認を待つ
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()
    _wait_for(tmp_path, lambda data: data["repos"][MAIN]["approvals"])
    entry = plan.last_cycle(tmp_path).data["repos"][MAIN]
    assert [(a["issue"], a["approval"]) for a in entry["approvals"]] == [(1, MATERIAL)]  # 承認の材料を添えて質問する
    assert "--approve 1 --head abc" in entry["approvals"][0]["question"]  # 決まった形の回答のコマンドを添える（#6399）
    assert (entry["running"], entry["failures"]) == ([2], {})  # 失敗として数えない
    assert world.calls == []  # 人の回答が無い間は判断も流し直しもしない
    assert plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "#1 を承認する", "at": "t"}) is not None
    resting.join(60)
    assert world.calls == [("judge", ("出来事: 人の要望: #1 を承認する",)), ("answer", 1, True, None)]
    entry = done[0]["repos"][MAIN]
    assert (entry["approvals"], entry["answers"], entry["running"]) == ([], [], [2, 1])
    world.states[1] = ("done", "merge", None)  # 承認を受けた ndf run がマージまで進んだ
    state = plan.turn(tmp_path, world)
    assert state["repos"][MAIN]["running"] == [2]


def test_却下の回答は理由を添えて_reject_で流し直す(tmp_path: Path) -> None:
    reject = [{"issue": 1, "approved": False, "reason": "文言を直す"}]
    world = Fake([answer(queue=[1]), answer(approvals=reject)], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = WAITING
    resting = threading.Thread(target=lambda: plan.turn(tmp_path, world))
    resting.start()
    _wait_for(tmp_path, lambda data: data["repos"][MAIN]["approvals"])
    assert plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "#1 は却下。文言を直す", "at": "t"}) is not None
    resting.join(60)
    assert world.calls[-1] == ("answer", 1, False, "文言を直す")


def test_人の回答が無い間は_AI_が承認と回答しても承認を書かず_ほかの_Issue_は流し続ける(tmp_path: Path) -> None:
    made_up = [{"issue": 1, "approved": True, "reason": None}]
    world = Fake([answer(queue=[1, 2, 3]), answer(approvals=made_up, queue=[1, 3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = WAITING
    world.lines = 1200  # 要望は無いが、変更の量が起点を超えて判断が回る
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert not any(c[0] == "answer" for c in world.calls)
    assert [a["issue"] for a in entry["approvals"]] == [1] and entry["answers"] == []
    assert "#1 への承認の回答" in state["judgments"][-1]["errors"][0]
    assert ("launch", 3) in world.calls  # 承認待ちの 1 はキューへ戻さず、空いたスロットに 3 を流す
    assert (entry["running"], entry["queue"]) == ([2, 3], [])
