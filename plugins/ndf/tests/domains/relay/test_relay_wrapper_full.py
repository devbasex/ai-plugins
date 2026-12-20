"""上限とみなす値（`relay.account-full`、98%）に達したアカウントの会話（#6653）。

- 達した会話は、止めてよい時点で今のアカウントに引継ぎを書かせ（同じ会話を同じアカウントで開く 1 回だけ）、引継ぎの
  次のセグメントのブロックで替え先の新しい会話を始める
- 替え先が無ければブロックを持ったまま待ち、使えるアカウントが出てから新しい会話を始める（待つ間は起動しない）
- 引継ぎの途中で実際の上限に当たったら、替え先で前の会話の記録を読む新しい会話を始める（別のアカウントで `--resume` しない）
- 最初の起動は、指定したアカウントでも達していれば選ばない
値はすべて偽の値で、実のアカウントとネットワークを使わない。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from ndf.adapters import claude_usage
from ndf.domains.relay import accounts, observe, switch_decide, wrapper
from ndf.domains.relay import account_registry as reg
from relay_children import LIMIT_LINE, FakeChild, make_settings, register, rows_of, run_wrapper, taken_over

GOAL = "/goal 引継ぎから続ける"


def _store(tmp_path):
    return reg.store_dir(make_settings(tmp_path).environ)


def put_five(tmp_path, name: str, five: float) -> None:
    """`name` の取得の記録を、今成功した 5 時間の窓 `five`% で置き換える。"""
    now = time.time()
    got = claude_usage.Usage(five_hour=(five, now + 3600))
    accounts.write_fetch(accounts.fetch_path(_store(tmp_path), name, "g1"), got, now)


def answered(tmp_path, session_id: str) -> None:
    """会話の記録の最後に、起動の後の終わった応答を置く（止めてよい時点）。"""
    path = observe.transcript_path(make_settings(tmp_path).environ, tmp_path, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    at = datetime.fromtimestamp(time.time() + 60, timezone.utc).isoformat()
    message = {"role": "assistant", "content": [{"type": "text", "text": "済んだ"}], "stop_reason": "end_turn"}
    path.write_text(json.dumps({"type": "assistant", "message": message, "timestamp": at}) + "\n", encoding="utf-8")


class Child(FakeChild):
    """起動されたとき会話の記録に終わった応答を置き、`on_start` を呼ぶ偽の子。"""

    def __init__(self, tmp_path, outputs=(b"working\r\n",), exit_code=None, on_start=None):
        super().__init__(list(outputs), exit_code)
        self.tmp, self.on_start = tmp_path, on_start

    def started(self, directory, session_id, launch):
        answered(self.tmp, session_id)
        if self.on_start is not None:
            self.on_start()


def no_fetch(target, now, force, gate, since=None):
    """使用率を取るラッパー（取得の記録はテストが置く）。"""
    return None


def _run(tmp_path, names, usage, children, markers, **changes):
    """`names` を登録して先頭を指定し、最初の子の起動の後に使用率 `usage`（名前 → 5 時間の %）が取れたものとして動かす。"""

    def prepare(d, state):
        register(tmp_path, *names)
        accounts.use(state, names[0])

    def fetched():
        for name, five in usage.items():
            put_five(tmp_path, name, five)

    first = children[0]
    if isinstance(first, Child) and first.on_start is None:
        first.on_start = fetched

    return run_wrapper(tmp_path, children, prepare, markers=markers, fetch=changes.pop("fetch", no_fetch), **changes)


def _accounts(spawn):
    return [env.get("NDF_CLAUDE_ACCOUNT") for _, env in spawn.calls]


def test_a_full_conversation_writes_the_handover_and_continues_on_the_target_in_a_new_conversation(tmp_path):
    children = [Child(tmp_path), Child(tmp_path), FakeChild([], 0)]
    ended, spawn, w = _run(tmp_path, ("work1", "work2"), {"work1": 98.0, "work2": 10.0}, children, {1: GOAL})
    (first, _), (handover, _), (third, _) = spawn.calls
    assert _accounts(spawn) == ["work1", "work1", "work2"] and ended.cause == ""
    # 引継ぎを書く 1 回の応答だけ、同じアカウントで同じ会話を開く
    assert handover[1:3] == ["--resume", first[2]] and handover[-1] == switch_decide.handover_prompt(False, limit=True)
    # 引継ぎのブロックで、替え先の新しい会話を始める
    assert third[1] == "--session-id" and third[2] != first[2] and third[-1] == GOAL


def test_without_a_target_the_handover_waits_until_an_account_is_usable(tmp_path):
    class Waiting(Child):
        """引継ぎを書いた子。見回りが 30 回を過ぎたら work1 の使用率を下げる（5 時間の窓が解けた）。"""

        polls = 0

        def isalive(self):
            self.polls += 1
            if self.polls == 30:
                put_five(tmp_path, "work1", 5.0)
            return super().isalive()

    waiting = Waiting(tmp_path)
    children = [Child(tmp_path), waiting, FakeChild([], 0)]
    ended, spawn, w = _run(tmp_path, ("work1",), {"work1": 98.0}, children, {1: GOAL})
    (first, _), (handover, _), (third, _) = spawn.calls
    assert handover[1:3] == ["--resume", first[2]] and handover[-1] == switch_decide.handover_prompt(False, limit=True)
    # 引継ぎを書いた後は使えるようになるまで待ち（その間は起動しない）、使えるようになったら新しい会話をブロックで始める
    assert rows_of(w, "wait_reset") and waiting.polls >= 30
    assert _accounts(spawn) == ["work1", "work1", "work1"] and third[1] == "--session-id" and third[-1] == GOAL


def test_a_limit_during_the_handover_moves_to_the_target_reading_the_previous_conversation(tmp_path):
    store = _store(tmp_path)

    def fetch(target, now, force, gate, since=None):
        if not force:
            return None
        got = claude_usage.Usage(five_hour=(100.0, time.time() + 3600))
        accounts.write_fetch(accounts.fetch_path(store, target.name, target.generation), got, time.time())
        return got

    children = [Child(tmp_path), Child(tmp_path, outputs=(LIMIT_LINE,)), FakeChild([], 0)]
    ended, spawn, w = _run(tmp_path, ("work1", "work2"), {"work1": 98.0, "work2": 10.0}, children, {}, fetch=fetch)
    (first, _), (handover, _), (third, _) = spawn.calls
    assert _accounts(spawn) == ["work1", "work1", "work2"] and handover[1:3] == ["--resume", first[2]]
    assert taken_over(first, third, switch_decide.RESUME_PROMPT)
    assert rows_of(w, wrapper.TAKEOVER)[-1]["from"] == first[2]


def test_the_first_launch_skips_a_named_account_at_the_full_percent(tmp_path):
    def prepare(d, state):
        register(tmp_path, "work1", "work2")
        put_five(tmp_path, "work1", 98.0)
        put_five(tmp_path, "work2", 10.0)
        accounts.use(state, "work1")

    ended, spawn, w = run_wrapper(tmp_path, [FakeChild([], 0)], prepare, fetch=no_fetch)
    assert _accounts(spawn) == ["work2"] and ended.cause == ""
