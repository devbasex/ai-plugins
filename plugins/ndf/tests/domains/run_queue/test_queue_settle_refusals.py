"""`ndf supervisor` の判断の回答のうち、閉じない・流さない Issue に理由を返す（`settle.settle_answer`）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.queue import scope as scope_mod
from ndf.domains.queue import settle, shape, wish_runs
from ndf.domains.run import record, upgrade

from .test_queue_plan import MAIN, MATERIAL, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def test_閉じない理由と流さない理由は_理由ごとに回答の順で返し_どれも閉じず流さない() -> None:
    # 現状固定: 確かめ待ち・承認待ちは閉じず、子を持つ・着手の条件待ち・同じ失敗の繰り返しは流さない。理由の文と並びを固定する
    entry = {
        **shape.new_entry(),
        scope_mod.AUTHORS: scope_mod.ALL,  # 範囲を絞らない
        shape.VERIFYING: [{"issue": 1, "reason": "partial"}],
        "approvals": [{"issue": 2, "question": "承認するか", "approval": MATERIAL}],
        shape.PARENTS: [4, 3],
        shape.WAITS: [{"issue": 5}],
        "repeated": [{"kind": "build: 落ちた", "step": "build", "reason": "落ちた", "issues": [6], "version": upgrade.OWN_VERSION}],
    }
    close = [{"issue": n, "why": "done", "evidence": "値"} for n in (2, 1)]
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(close=close, queue=[6, 5, 3, 4, 7])}, [])
    assert errors == [
        "#1 は partial で確かめ待ちなので閉じない",
        "#2 は承認か回答を待つので閉じない",
        "#3 は子の Issue を持ち、ndf run では終えられないので流さない",
        "#4 は子の Issue を持ち、ndf run では終えられないので流さない",
        "#5 は本文の着手の条件が揃うのを待つので流さない",
        "#6 は同じ失敗の繰り返しで流すのをやめたので、NDF のバージョンが変わるか、人の要望が番号を挙げて流し直すと頼むまで流さない",
    ]
    assert entry["queue"] == [7]


def test_確かめ待ちの_Issue_を判断がキューへ入れて除いたら_要望の断りに確かめ待ちと書く() -> None:
    # 判断が「queue に入れた」と書いたのに、「キューに入らなかった」とだけ断られた（devbasex/nd-factory#2045・#7192）
    entry = {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL, shape.VERIFYING: [{"issue": 1, "reason": "check: 実機で見る"}]}
    wishes = [{"text": "#1 を流す", "at": "t"}]
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[1])}, wishes)
    (row,) = wish_runs.outcomes(entry, wishes, errors, [1])
    assert (entry["queue"], row["result"]) == ([], wish_runs.REFUSED)
    assert row["reasons"] == ["#1 は partial で確かめ待ちなので、残りの条件が満たされるまで流さない"]
