"""一度も入力を受けていない会話と、会話の記録の無い会話の起動し直し（#6654）。

最初の入力を受けていない会話には会話の記録のファイルが無く、`claude --resume` で開けない（終了コード 1 で終わる）。
"""

from __future__ import annotations

import pytest
from ndf.domains.relay import accounts
from ndf.domains.relay.account_decide import Pick
from relay_children import register

PROMPT = "最初の 1 行"


def test_a_child_that_never_got_input_is_not_restarted_however_long_it_stays_silent(patrol):
    p = patrol(prompt="", record=False)
    p.busy(0)
    kinds = [p.later(1000.0).kind for _ in range(8)]  # 止まりとみなす秒（1,000 秒）を何度も越える
    assert set(kinds) == {"active"} and len(p.spawn.calls) == 1


@pytest.mark.parametrize(("record", "head"), [(True, "--resume"), (False, "--session-id")], ids=["recorded", "unrecorded"])
def test_a_child_given_the_first_line_but_silent_is_restarted_as_before(patrol, record, head):
    p = patrol(record=record)
    p.busy(0)  # 作業も監視も残っていない子
    assert p.later(1000.0).kind == "restart"
    (first, _), (again, _) = p.spawn.calls
    assert again[1:3] == [head, first[2]]
    assert again[-1] != PROMPT  # 最初の 1 行を送り直さない


def test_a_child_without_a_record_moves_to_another_account_as_a_new_conversation(patrol, tmp_path):
    register(tmp_path, "work1", "work2")
    accounts.use(tmp_path / "state", "work1")
    p = patrol(prompt="", record=False)
    p.w._guard_pick = lambda sec, now: Pick("switch", "work2", "閾値を越えた")
    p.w._safe_point = lambda sec, idle: True
    p.busy(0)
    assert p.later(10.0).kind == "account"
    (first, _), (again, env) = p.spawn.calls
    assert env["NDF_CLAUDE_ACCOUNT"] == "work2" and "--resume" not in again
    assert again[again.index("--session-id") + 1] == first[first.index("--session-id") + 1]
    assert again[-1] == "x"  # 続けさせる 1 行を送らない（起動引数の最後は `--model x`）
