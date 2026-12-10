"""ラッパーの回答待ちの質問の扱い: 質問を閉じるまで残して 1 回だけ転送し、ロックの中で質問が無いと確かめてから子を止める（#3814）。

偽の子と偽の時計は `tests/support/relay_children.py` にある。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from ndf import identity
from ndf.contracts import limits
from ndf.domains.relay import accounts, cli, registry, signals, stop_signal, switch_decide, wrapper, wrapper_ask, wrapper_launch
from ndf.domains.relay.account_decide import Usage
from relay_children import (
    LIMIT_LINE,
    AskingChild,
    FakeChild,
    log_rows,
    no_work,
    put_usages,
    register,
    rows_of,
    run_wrapper,
)


def test_question_that_cannot_reach_the_plan_keeps_the_reason(tmp_path, monkeypatch):
    # 計画のリクエストへ載せられない質問は、理由を状態と log.jsonl に残す（#3035）。質問のファイルは子が終わると消える（#3814）
    asked = []

    def ask_plan(path):
        asked.append(json.loads(path.read_text(encoding="utf-8"))["questions"])
        return "サブコマンド lanes question の結果を読めない（終了コード 2）: 壊れた"

    states = []
    real = wrapper.Wrapper._write_state

    def spy(self, state, reason):
        states.append((state, reason))
        return real(self, state, reason)

    monkeypatch.setattr(wrapper.Wrapper, "_write_state", spy)
    ended, _, w = run_wrapper(tmp_path, [AskingChild({1: "q"}, exit_at=3)], ask_plan=ask_plan)
    assert asked == [[{"question": "q"}]] and ended.cause == ""
    assert not signals.has_question(w.dir)
    assert any(state == "waiting" and "計画のリクエストへ載せられない" in reason for state, reason in states)
    assert [(r["ok"], "壊れた" in r["reason"]) for r in log_rows(w) if r["kind"] == "plan_question"] == [(False, True)]


def test_a_question_put_on_the_plan_request_is_waited_on(tmp_path, monkeypatch):
    # #4304 の退行テスト: 計画のリクエストへ載せられた質問は待ちになる。子は止めず、状態の理由は転送の文だけ
    states = []
    real = wrapper.Wrapper._write_state

    def spy(self, state, reason):
        states.append((state, reason))
        return real(self, state, reason)

    monkeypatch.setattr(wrapper.Wrapper, "_write_state", spy)
    child = AskingChild({1: "q"}, exit_at=6)
    ended, _, w = run_wrapper(tmp_path, [child], ask_plan=lambda path: "")
    assert ended.cause == "" and child.killed is None
    assert ("waiting", switch_decide.FORWARD.format(id="q")) in states
    assert [reason for state, reason in states if state == "stalled"] == []
    assert [r["ok"] for r in log_rows(w) if r["kind"] == "plan_question"] == [True]


def test_i1_forwarded_question_keeps_the_child_alive_past_the_marker_until_it_is_answered(tmp_path):
    # I1・受け入れ条件 1（要求仕様の「事象」の再現）: マーカーを書いた子が質問を出したまま生き続けても switch が出ない。
    # hook が質問を消した（12 回目の見回り）後に初めて切り替える
    first = AskingChild({1: "toolu_1", 12: None})
    ended, spawn, w = run_wrapper(tmp_path, [first, FakeChild([], 0)], markers={0: "/goal 次"})
    assert ended.cause == "" and len(spawn.calls) == 2
    assert first.killed is not None and first.killed[0] >= 12 and first.killed[1] is False
    assert [r["reason"] for r in rows_of(w, "forward")] == [switch_decide.FORWARD.format(id="toolu_1")]
    assert [r["reason"] for r in rows_of(w, "wait")][:1] == [switch_decide.QUESTION_PENDING]
    assert len(rows_of(w, "switch")) == 1


def _asked_ids(asked: list):
    def ask_plan(path):
        asked.append(json.loads(path.read_text(encoding="utf-8"))["tool_use_id"])
        return ""

    return ask_plan


def test_i2_one_question_is_forwarded_once_and_dropped_when_the_child_ends(tmp_path):
    # I2・受け入れ条件 5・6: 1 つの質問で forward と plan_question の行が 1 つずつ。子が終わると質問のファイルが消える
    asked: list = []
    ended, _, w = run_wrapper(tmp_path, [AskingChild({1: "A"}, exit_at=6)], ask_plan=_asked_ids(asked))
    assert ended.cause == "" and asked == ["A"]
    assert (len(rows_of(w, "forward")), len(rows_of(w, "plan_question"))) == (1, 1)
    assert not signals.question_present(w.dir)
    assert not (w.dir / wrapper.FORWARD_FILE).exists()


def test_i2_a_question_that_replaces_the_forwarded_one_is_forwarded_too(tmp_path):
    # I2・受け入れ条件 5: A を転送した次の見回りまでに hook が A を B へ置き換える（間に別の判断の行が無い）。行は A・B で 1 つずつ
    asked: list = []
    ended, _, w = run_wrapper(tmp_path, [AskingChild({1: "A", 2: "B", 5: None}, exit_at=7)], ask_plan=_asked_ids(asked))
    assert ended.cause == "" and asked == ["A", "B"]
    reasons = [r["reason"] for r in rows_of(w, "forward")]
    assert reasons == [switch_decide.FORWARD.format(id="A"), switch_decide.FORWARD.format(id="B")]
    assert len(rows_of(w, "plan_question")) == 2


SESSION = "11111111-1111-1111-1111-111111111111"


@pytest.mark.parametrize(
    "question",
    [
        {"session_id": SESSION, "tool_use_id": "old", "launch": "前の起動", "at": "x"},  # 同じ会話の起動し直しの前の子
        {"session_id": "s-other", "tool_use_id": "old", "at": "x"},  # launch の無い、セッションの違う質問
    ],
    ids=["launch", "session"],
)
def test_i3_a_question_of_another_launch_is_dropped_with_one_row(tmp_path, question):
    # I3・受け入れ条件 6: 今の子のものでない質問は転送せずに消し、log.jsonl に stale_question を 1 行残す
    def prepare(d, state):
        d.mkdir(parents=True, exist_ok=True)
        (d / signals.QUESTION_FILE).write_text(json.dumps(question), encoding="utf-8")

    ended, _, w = run_wrapper(tmp_path, [FakeChild([b"x\r\n", b"y\r\n"], 0)], prepare, first_session=SESSION, first_resume=True)
    assert ended.cause == "" and not signals.question_present(w.dir)
    assert len(rows_of(w, "stale_question")) == 1 and rows_of(w, "forward") == []


@pytest.mark.parametrize("content", [b"{", b'{"q": "\xff"}'], ids=["json", "utf8"])
def test_a_broken_question_file_is_waited_on_not_a_broken_config(tmp_path, content):
    # 決定 5: 壊れた質問のファイルは回答待ちとして扱い、転送せず子を止めない。question_broken を 1 行残す
    child = AskingChild({}, exit_at=6)

    def broken(directory, session_id, launch):
        child.where = (directory, session_id, launch)
        (directory / signals.QUESTION_FILE).write_bytes(content)

    child.started = broken
    ended, _, w = run_wrapper(tmp_path, [child])
    assert ended.cause == "" and child.killed is None
    assert len(rows_of(w, "question_broken")) == 1 and rows_of(w, "forward") == []
    assert [r["reason"] for r in rows_of(w, "wait")][:1] == [switch_decide.QUESTION_PENDING]
    assert not signals.question_present(w.dir)  # 子が終わると消える


# --- ロックの中で質問が無いと確かめてから子を止める（#3814 の Task 6） ---


def _over_context(monkeypatch) -> None:
    """文脈の量を上限（800,000）より多く読ませ、静かになったら引継ぎの手が出る形にする。"""
    monkeypatch.setattr(wrapper.observe, "context_tokens", lambda path, size: 900_000)


def _race_setup(kind: str, first: FakeChild, monkeypatch) -> tuple[dict, object]:
    """`kind` の手が出る形（設定の変更・マーカー・使用率・文脈の量）を返す。"""
    if kind == "handover":
        _over_context(monkeypatch)
        no_work(first)
        return {}, None
    if kind == "switch":

        def prepare(d, state):
            store = register(state.parent, "team", "main")
            put_usages(store, [Usage("team", 95.0, 95.0, None, None, False), Usage("main", 10.0, 10.0, None, None, False)])
            accounts.use(state, "team")

        return {"markers": {0: "/goal 次"}}, prepare
    if kind == "account":
        first.outputs = [LIMIT_LINE]

        def prepare(d, state):
            store = register(state.parent, "team", "main")
            put_usages(
                store,
                [Usage("team", 50.0, 50.0, None, None, False), Usage("main", 5.0, 5.0, None, None, False)],
                fetched_at=time.time() - 3600,
            )
            accounts.use(state, "team")

        return {}, prepare
    return {"stall": 3.0}, None


def _question_after_decide(monkeypatch, kind: str, child: "AskingChild", injected: list) -> None:
    """判定が `kind` を返した直後（`_state` の後・手を打つ前）に、子の hook が質問を書く競合を作る。"""
    real = switch_decide.decide

    def decide(state):
        step = real(state)
        if step.kind == kind and not injected:
            directory, session_id, launch = child.where
            injected.append(child.polls)
            payload = {"tool_use_id": "late", "tool_input": {"questions": [{"question": "late"}]}}
            assert signals.write_question(directory / signals.QUESTION_FILE, session_id, payload, 0.1, launch=launch)
        return step

    monkeypatch.setattr(wrapper.switch_decide, "decide", decide)


@pytest.mark.parametrize("kind", ["switch", "account", "restart", "handover"])
def test_i4_a_question_written_after_the_decision_keeps_the_child_alive(tmp_path, monkeypatch, kind):
    # I4・受け入れ条件 1・3・10: 判定の後に質問が書かれたら、ロックの中の確かめが外れて子を止めない。
    # hook が質問を消した（30 回目の見回り）後に初めて止める。切り替えの account の行は止めた後に書く
    first = AskingChild({30: None})
    changes, prepare = _race_setup(kind, first, monkeypatch)
    injected: list = []
    _question_after_decide(monkeypatch, kind, first, injected)
    ended, spawn, w = run_wrapper(tmp_path, [first, FakeChild([], 0)], prepare, **changes)
    assert ended.cause == "" and len(spawn.calls) == 2
    assert injected and injected[0] < 30
    assert first.killed is not None and first.killed[0] >= 30 and first.killed[1] is False
    assert [r["reason"] for r in rows_of(w, "forward")] == [switch_decide.FORWARD.format(id="late")]
    if kind == "switch":
        rows = log_rows(w)
        forward_at = next(i for i, r in enumerate(rows) if r["kind"] == "forward")
        account_at = [i for i, r in enumerate(rows) if r["kind"] == "account"]
        # 最初のセグメントの account の行（起動の理由 first）と、切り替えの行の 2 つ。切り替えの行は転送の後
        assert len(account_at) == 2 and account_at[0] < forward_at < account_at[1]


class Unkillable(FakeChild):
    """強制終了を受けても `exit_after` 回の見回りまで終わらない（None なら終わらない）。ptyprocess の偽の戻り値を真似る。"""

    def __init__(self, exit_after: int | None):
        super().__init__([b"working\r\n"], None)
        self.exit_after = exit_after
        self.after_kill: int | None = None

    def isalive(self):
        if self.after_kill is not None:
            self.after_kill += 1
            if self.exit_after is not None and self.after_kill >= self.exit_after:
                self.alive, self.exitstatus = False, -9
            return self.alive
        return super().isalive()

    def terminate(self, force=False):
        self.after_kill = 0
        return False


@pytest.mark.parametrize("changes", [{"markers": {0: "/goal 次"}}, {"stall": 3.0}], ids=["switch", "restart"])
def test_i4_a_child_that_outlives_the_kill_starts_no_next_child(tmp_path, changes):
    # I4・受け入れ条件 7: 強制終了しても relay.child-exit の秒のうちに終わらない子では、次の子を起動せず refused で終わる
    ended, spawn, w = run_wrapper(tmp_path, [Unkillable(None), FakeChild([], 0)], **changes)
    seconds = limits.seconds("relay.child-exit")
    assert ended == wrapper.Ended("refused", wrapper_launch.CHILD_ALIVE.format(pid=4242, seconds=seconds))
    assert len(spawn.calls) == 1
    assert log_rows(w)[-1]["kind"] == "end"


def test_i4_a_child_that_ends_within_the_wait_after_the_kill_is_replaced(tmp_path):
    # I4・受け入れ条件 7 の境界: 強制終了が偽を返しても、待ちのうちに終わった子は止めたとして次の子を起動する
    ended, spawn, _ = run_wrapper(tmp_path, [Unkillable(2), FakeChild([], 0)], markers={0: "/goal 次"})
    assert ended.cause == "" and len(spawn.calls) == 2


# --- 引継ぎを子の端末へ書かず、同じ会話の起動し直しで頼む（#3814 の Task 7） ---


def test_i6_handover_restarts_the_same_conversation_without_writing_to_the_child(tmp_path, monkeypatch):
    # I6・受け入れ条件 2: 引継ぎは子の端末へ書かず、子を止めて --resume <同じ ID> <引継ぎを頼む文> で起動し直す。
    # 起動し直しの回数には数えず、次の子では引継ぎを頼み直さない。起動ごとに起動の ID が違う
    _over_context(monkeypatch)
    first = no_work(FakeChild([b"working\r\n"], None))
    ended, spawn, w = run_wrapper(tmp_path, [first, FakeChild([], 0)])
    assert ended.cause == ""
    (one, one_env), (two, two_env) = spawn.calls
    assert two == [wrapper.CLAUDE, "--resume", one[2], "--model", "x", switch_decide.HANDOVER_PROMPT]
    assert first.written == [] and first.alive is False
    assert w.section.number == 1 and w.section.handover_asked is True
    assert one_env["NDF_RELAY_LAUNCH"] != two_env["NDF_RELAY_LAUNCH"]
    assert len(rows_of(w, "handover")) == 1


def test_a_resume_in_the_same_section_keeps_the_handover_asked(tmp_path, monkeypatch):
    # 引継ぎを頼んだ後に同じセグメントで起動し直しても、文脈の量が上限を超えたままなら引継ぎを頼み直さない
    _over_context(monkeypatch)
    children = [no_work(FakeChild([b"working\r\n"], None)), FakeChild([b"working\r\n"], 1), FakeChild([b"working\r\n"], 1)]
    ended, spawn, w = run_wrapper(tmp_path, children, stall=3.0, spin=switch_decide.Spin(3, 120.0))
    assert ended.cause == "spin" and len(spawn.calls) == 3
    assert spawn.calls[2][0][-1] != switch_decide.HANDOVER_PROMPT
    assert w.section.handover_asked is True and len(rows_of(w, "handover")) == 1


# --- 質問の状態を読めないときと例外の経路でも子を止めない（#3814 の Task 8） ---


def _tamper_question_file_on_start(child: AskingChild, tamper) -> None:
    """子の起動時に、起動先を `child.where` へ残してから質問のファイルのパスを `tamper` へ渡して細工させる。"""

    def started(directory, session_id, launch):
        child.where = (directory, session_id, launch)
        tamper(directory / signals.QUESTION_FILE)

    child.started = started


def _make_unreadable(path: Path) -> None:
    path.write_text("{}", encoding="utf-8")
    path.chmod(0)


@pytest.mark.skipif(os.geteuid() == 0, reason="root は読む権限の無いファイルも読める")
def test_an_unreadable_question_file_is_waited_on_not_a_broken_config(tmp_path):
    # 決定 5: 読む権限の無い質問のファイルも回答待ちとして扱い、転送せず子を止めない。question_broken を 1 行残す
    child = AskingChild({}, exit_at=6)
    _tamper_question_file_on_start(child, _make_unreadable)
    ended, _, w = run_wrapper(tmp_path, [child])
    assert ended.cause == "" and child.killed is None
    assert len(rows_of(w, "question_broken")) == 1 and rows_of(w, "forward") == []
    assert not signals.question_present(w.dir)  # 子が終わると消える


def _broken_next(d, state):
    d.mkdir(parents=True, exist_ok=True)
    (d / signals.NEXT_FILE).write_text('{"block": "/goal"}', encoding="utf-8")


def test_a_broken_config_waits_for_the_pending_question_before_stopping_the_child(tmp_path, monkeypatch):
    # 決定 5・受け入れ条件 1: 回答待ちの質問がある間に設定（次のセグメントのマーカー）が壊れても子を止めず waiting にする。
    # hook が質問を消した（10 回目の見回り）後に子を止めて config_broken で終わる
    states = []
    real = wrapper.Wrapper._write_state

    def spy(self, state, reason):
        states.append(state)
        return real(self, state, reason)

    monkeypatch.setattr(wrapper.Wrapper, "_write_state", spy)
    child = AskingChild({1: "q", 10: None})
    ended, spawn, _ = run_wrapper(tmp_path, [child], _broken_next)
    assert ended.cause == "config_broken" and len(spawn.calls) == 1
    assert child.killed is not None and child.killed[0] >= 10 and child.killed[1] is False
    assert "waiting" in states and states[-1] == "stopped"


def test_a_broken_config_ends_when_the_child_ends_by_itself(tmp_path):
    # 決定 5: 回答待ちのまま子が自分で終わったら、止めずに config_broken で終わる
    child = AskingChild({1: "q"}, exit_at=5)
    ended, _, _ = run_wrapper(tmp_path, [child], _broken_next)
    assert ended.cause == "config_broken" and child.killed is None


# --- 開いている質問へ回答の 1 行を渡す（#4304 の Task 4） ---


class AnsweredChild(AskingChild):
    """`ask` の回で質問 `qid` を書き、`answer_at` の回に `ndf relay answer` の代わりに回答の 1 行を書く。"""

    def __init__(self, qid: str, line: str, ask: int = 1, answer_at: int = 2, answer_id: str | None = None):
        super().__init__({ask: qid})
        self.answer = (answer_at, answer_id or qid, line)
        self.wrote: str | None = None

    def isalive(self):
        at, tid, line = self.answer
        alive = super().isalive()
        if self.polls == at and self.wrote is None:
            self.wrote = signals.write_answer(self.where[0], tid, line, 0.1, "a1")
        return alive


def test_an_answer_resumes_the_same_conversation_with_the_line_as_the_first_input(tmp_path):
    # 質問のファイルが在っても子を止め、回答の 1 行を最初の入力にして同じ会話を 1 回だけ続ける。
    # 続けた子の起動の記録を確かめてから entered を書く（answer.json を書けただけでは渡せたことにしない）
    first = AnsweredChild("Q", "質問「好きな色は？」への回答: 青")
    ended, spawn, w = run_wrapper(tmp_path, [first, no_work(FakeChild([], 0))])
    assert ended.cause == "" and first.wrote == "written" and len(spawn.calls) == 2
    (one, _), (two, _) = spawn.calls
    assert two == [wrapper.CLAUDE, "--resume", one[2], "--model", "x", "質問「好きな色は？」への回答: 青"]
    assert first.killed is not None and first.killed[1] is False  # 起動の記録と質問のファイルを外してから止めた
    assert not (w.dir / signals.ANSWER_FILE).exists()
    got = signals.read_answer_result(w.dir)
    assert (got["tool_use_id"], got["result"]) == ("Q", "entered")
    assert len(rows_of(w, "answer")) == 1


def test_an_answer_whose_resumed_child_ends_before_its_record_is_failed(tmp_path):
    # 続けた子が起動の記録（SessionStart の hook）を書く前に終われば failed を書く
    first = AnsweredChild("Q", "回答: 赤")
    ended, spawn, w = run_wrapper(tmp_path, [first, FakeChild([], 0)])
    assert ended.cause == "" and len(spawn.calls) == 2
    got = signals.read_answer_result(w.dir)
    assert (got["tool_use_id"], got["result"]) == ("Q", "failed")


def test_an_answer_to_another_question_is_dropped_without_stopping_the_child(tmp_path):
    # 開いている質問と ID が違う回答（書いた後に質問が替わった）は消して failed を書き、子を止めない
    child = AskingChild({1: "R"}, exit_at=6)

    def started(directory, session_id, launch):
        child.where = (directory, session_id, launch)
        signals.replace_json(directory / signals.ANSWER_FILE, {"tool_use_id": "Q", "line": "回答", "at": "x"})

    child.started = started
    ended, spawn, w = run_wrapper(tmp_path, [child])
    assert ended.cause == "" and len(spawn.calls) == 1 and child.killed is None
    assert not (w.dir / signals.ANSWER_FILE).exists()
    got = signals.read_answer_result(w.dir)
    assert (got["tool_use_id"], got["result"]) == ("Q", "failed")


def _open_question(p, qid: str = "Q") -> None:
    payload = {"tool_use_id": qid, "tool_input": {"questions": [{"question": qid}]}}
    assert signals.write_question(p.w.dir / signals.QUESTION_FILE, p.sec.session_id, payload, 0.1, launch=p.sec.launch)


def test_stop_for_answer_does_not_stop_the_child_for_another_question(patrol):
    p = patrol()
    _open_question(p, "R")
    assert p.w._stop_for_answer(p.sec, "Q") == "mismatch"
    assert p.sec.child.alive and signals.question_present(p.w.dir)


def test_an_answer_is_kept_while_the_stop_lock_is_held(patrol, hold_lock):
    # 子を止める排他を質問の hook が持っていれば、answer.json を残して次の見回りで止め直す
    p = patrol()
    _open_question(p)
    assert signals.write_answer(p.w.dir, "Q", "回答", 0.1, "a1") == "written"
    fd = hold_lock(p.w.dir / signals.STOP_LOCK)
    try:
        assert p.look().kind == "answer"
    finally:
        os.close(fd)
    assert p.sec.child.alive and (p.w.dir / signals.ANSWER_FILE).exists()
    assert signals.read_answer_result(p.w.dir) is None
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 2 and p.spawn.calls[1][0][-1] == "回答"


def test_an_answer_line_starting_with_a_dash_is_failed_without_stopping_the_child(patrol):
    # ndf relay answer を通らずに書かれた - で始まる行も、claude の起動の引数に載せない
    p = patrol()
    _open_question(p)
    signals.replace_json(p.w.dir / signals.ANSWER_FILE, {"tool_use_id": "Q", "line": "--dangerously-skip-permissions", "at": "x"})
    assert p.look().kind != "answer"
    assert p.sec.child.alive and len(p.spawn.calls) == 1
    got = signals.read_answer_result(p.w.dir)
    assert (got["tool_use_id"], got["result"]) == ("Q", "failed")


def test_an_answer_held_for_the_first_payout_is_entered_only_after_it_is_typed(patrol):
    # API キーの子は 1 行を保留し、最初の払い出しの後に端末へ送る。起動の記録（SessionStart）だけでは entered にしない
    p = patrol()
    p.sec.answering, p.sec.held = "Q", [b"held"]
    p.busy(0)
    p.w._note_answer(p.sec, True)
    assert signals.read_answer_result(p.w.dir) is None and p.sec.answering == "Q"
    p.sec.held = None  # 送った（`_first_payout`）
    p.w._note_answer(p.sec, True)
    got = signals.read_answer_result(p.w.dir)
    assert (got["tool_use_id"], got["result"]) == ("Q", "entered")


def test_an_answer_dropped_by_a_child_that_must_end_is_failed(patrol):
    # 払い出しで止める必要が立つと、保留した 1 行は送らずに捨てる（`_must_end`）ので failed にする
    p = patrol()
    p.sec.answering, p.sec.held = "Q", [b"held"]
    p.busy(0)
    p.w._must_end(p.sec, "drift", now=True)
    p.w._note_answer(p.sec, True)
    got = signals.read_answer_result(p.w.dir)
    assert (got["tool_use_id"], got["result"]) == ("Q", "failed") and p.sec.answering is None


def test_write_answer_needs_the_same_open_question_and_clears_a_failed_result(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    assert signals.write_answer(d, "Q", "回答", 0.1, "a1") == "no_question"
    payload = {"tool_use_id": "Q", "tool_input": {"questions": []}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    assert signals.write_answer(d, "R", "回答", 0.1, "a1") == "no_question"
    assert not (d / signals.ANSWER_FILE).exists()
    assert signals.write_answer_result(d, "Q", "failed", "前の試行")
    assert signals.write_answer(d, "Q", "回答", 0.1, "a1") == "written"
    assert signals.read_answer_result(d) is None  # 前の試行の失敗を今の試行の結果として読まない
    got = signals.read_answer_signal(d)
    assert (got["tool_use_id"], got["line"]) == ("Q", "回答")


def _state(**changes) -> switch_decide.SectionState:
    values = dict(question=True, question_forwarded=True, question_id="Q", next_block=None, child_alive=True, child_exit=None)
    return switch_decide.SectionState(**{**values, **changes})


def test_decide_answers_an_open_question_with_the_line():
    step = switch_decide.decide(_state(answer_line="回答"))
    assert (step.kind, step.prompt) == ("answer", "回答")
    assert switch_decide.decide(_state(answer_line="回答", question_forwarded=False)).kind == "answer"
    assert switch_decide.decide(_state()).kind == "wait"


# --- 載せられない質問の打ち直しと、質問の止まり（#4304 の受け入れ条件 4・I4） ------------------------------------


def test_decide_forwards_until_the_failures_reach_the_limit_then_stalls_on_the_question():
    # 判断の関数に回数を与えて確かめ、時間を待たない
    open_q = dict(question_forwarded=False, ask_limit=5)
    assert switch_decide.decide(_state(**open_q, ask_failures=4)).kind == "forward"
    stalled = switch_decide.decide(_state(**open_q, ask_failures=5))
    assert stalled.kind == "ask_stalled" and stalled.reason == switch_decide.ASK_UNSENT
    # 上限 0 は計画のレーンでない（数えない）
    assert switch_decide.decide(_state(question_forwarded=False, ask_failures=9)).kind == "forward"


def test_decide_waits_for_the_retry_time_instead_of_retrying_every_patrol():
    assert switch_decide.decide(_state(question_forwarded=False, ask_limit=5, ask_failures=1, ask_retry_due=False)).kind == "wait"
    assert switch_decide.decide(_state(question_forwarded=False, ask_limit=5, ask_failures=1)).kind == "forward"


@pytest.mark.parametrize("exit_code", [0, 1])
def test_decide_holds_a_question_stall_without_restarting_the_ended_child(exit_code):
    ended = dict(question=False, question_forwarded=False, question_id=None, child_alive=False, child_exit=exit_code)
    assert switch_decide.decide(_state(**ended, ask_held="unsent")).kind == "repost"
    assert switch_decide.decide(_state(**ended, ask_held="unsent", ask_retry_due=False)).kind == "wait"
    assert switch_decide.decide(_state(**ended, ask_held="done")).kind == "wait"
    # 保持は API キーの子の停止（`_revoked`）よりも先
    assert switch_decide.decide(_state(**ended, ask_held="done", must_end=True, end_ready=True)).kind == "wait"


def test_decide_stalls_on_denials_over_the_limit_even_without_an_open_question():
    step = switch_decide.decide(_state(question=False, question_id=None, denied="同じ理由の拒否が 4 回続いた"))
    assert step.kind == "ask_stalled" and "同じ理由の拒否が 4 回続いた" in step.reason


def _failing_plan(asked: list, results: list):
    """計画のリクエストへ載せる手の偽物。呼ばれた時刻を `asked` に残し、`results` を先頭から返す（尽きたら失敗の理由）。"""

    def ask_plan(path):
        asked.append(json.loads(path.read_text(encoding="utf-8"))["tool_use_id"])
        return results.pop(0) if results else "計画の DB の排他を取れない"

    return ask_plan


def _tries(p, seconds: list[float]) -> list[str]:
    """`seconds` の秒ずつ時計を進めて見回り、各回の手の種類を返す。"""
    return [p.later(s).kind for s in seconds]


def test_a_question_that_cannot_reach_the_plan_is_retried_with_doubling_intervals_then_stalls(patrol):
    asked: list = []
    p = patrol(ask_plan=_failing_plan(asked, []))
    child = p.sec.child
    _open_question(p)
    assert p.look().kind == "forward" and len(asked) == 1
    state, reason = p.state()
    assert state == "waiting" and "計画のリクエストへ載せられない" in reason
    # 5・10・20・40 秒の間隔で打ち直す（見回りごとには打たない）
    assert _tries(p, [4, 1]) == ["wait", "forward"] and len(asked) == 2
    assert _tries(p, [9, 1]) == ["wait", "forward"] and len(asked) == 3
    assert _tries(p, [19, 1]) == ["wait", "forward"] and len(asked) == 4
    assert _tries(p, [39, 1]) == ["wait", "forward"] and len(asked) == 5
    # 上限の 5 回に達したら子を止め、質問の止まりにする
    assert p.look().kind == "ask_stalled"
    assert not child.isalive() and len(p.spawn.made) == 1
    data = registry.read_state(p.w.dir)
    kept = p.w.dir / wrapper_ask.KEPT_FILE
    assert (data["state"], data["stall"]) == ("stalled", "ask") and str(kept) in data["reason"]
    saved = json.loads(kept.read_text(encoding="utf-8"))
    assert saved["tool_use_id"] == "Q" and saved["session_id"] == p.sec.session_id
    assert not signals.question_present(p.w.dir) and signals.current_launch(p.w.dir) is None


def test_a_question_stall_is_held_and_reposted_until_it_reaches_the_plan_once(patrol):
    asked: list = []
    results: list = []
    p = patrol(ask_plan=_failing_plan(asked, results))
    _open_question(p)
    for s in [0, 5, 10, 20, 40]:
        p.later(s)
    assert p.look().kind == "ask_stalled" and len(asked) == 5
    # 保持の間は子を起動し直さず、打ち直しの間隔は倍々に広がる（次は 80 秒後）
    assert p.later(79).kind == "wait" and len(asked) == 5
    assert p.later(1).kind == "repost" and len(asked) == 6
    assert p.state()[0] == "stalled"
    results.append("")  # 次の載せ直しは載る
    assert p.later(159).kind == "wait"
    assert p.later(1).kind == "repost" and len(asked) == 7
    data = registry.read_state(p.w.dir)
    assert data["state"] == "waiting" and data.get("stall") is None
    # 載った後は載せ直さず、子も起動し直さない（リクエストは 1 件だけ）
    assert [p.later(1000).kind for _ in range(3)] == ["wait"] * 3
    assert len(asked) == 7 and len(p.spawn.made) == 1


def test_denials_over_the_limit_stop_the_child_without_putting_the_question_on_the_plan(patrol):
    asked: list = []
    p = patrol(ask_plan=_failing_plan(asked, []))
    child = p.sec.child
    payload = {"tool_use_id": "D", "tool_input": {"questions": [{"question": "どちらにする？"}]}}
    assert signals.write_denied(p.w.dir, p.sec.launch, p.sec.session_id, payload, "同じ理由の拒否が 4 回続いた", 0.1)
    assert p.look().kind == "ask_stalled"
    data = registry.read_state(p.w.dir)
    assert not child.isalive() and (data["state"], data["stall"]) == ("stalled", "ask")
    assert "同じ理由の拒否が 4 回続いた" in data["reason"] and str(p.w.dir / wrapper_ask.KEPT_FILE) in data["reason"]
    assert not (p.w.dir / signals.DENIED_FILE).exists()
    # 拒否で止めた質問は載せ直さない
    assert [p.later(1000).kind for _ in range(2)] == ["wait"] * 2 and asked == [] and len(p.spawn.made) == 1


def test_denials_of_another_launch_are_dropped_without_stopping_the_child(patrol):
    p = patrol()
    payload = {"tool_use_id": "D", "tool_input": {"questions": [{"question": "q"}]}}
    assert signals.write_denied(p.w.dir, "0" * 32, p.sec.session_id, payload, "前の起動の拒否", 0.1)
    assert p.look().kind != "ask_stalled" and p.sec.child.isalive()
    assert not (p.w.dir / signals.DENIED_FILE).exists()


def test_a_question_that_cannot_be_kept_still_stalls_without_a_path(patrol, monkeypatch):
    p = patrol(ask_plan=_failing_plan([], []))

    def refuse(self, sec, question):
        raise PermissionError("書けない")

    _open_question(p)
    for s in [0, 5, 10, 20, 40]:
        p.later(s)
    monkeypatch.setattr(wrapper.Wrapper, "_keep_question", refuse)
    assert p.look().kind == "ask_stalled"
    data = registry.read_state(p.w.dir)
    assert (data["state"], data["stall"]) == ("stalled", "ask") and wrapper_ask.NOT_KEPT in data["reason"]
    assert not p.sec.child.isalive()
    assert str(p.w.dir / wrapper_ask.KEPT_FILE) not in data["reason"]


def test_a_held_question_stall_ends_on_the_stop_signal(tmp_path, monkeypatch):
    # 保持の間は子が居なくても、停止シグナルファイルで終わる。保持の間は API キーの子の処理（_key_step）を打たない
    child = AskingChild({}, exit_at=None)

    def started(directory, session_id, launch):
        child.where = (directory, session_id, launch)
        payload = {"tool_use_id": "D", "tool_input": {"questions": [{"question": "q"}]}}
        assert signals.write_denied(directory, launch, session_id, payload, "拒否が続いた", 0.1)

    child.started = started
    real = wrapper.Wrapper._write_state
    keys = []

    def stalled_then_stop(self, state, reason, stall=None):
        real(self, state, reason, stall)
        if stall == wrapper_ask.STALL_ASK:
            keys.clear()
            stop_signal.location_stop(self.dir)

    real_key = wrapper.Wrapper._key_step

    def key_step(self):
        keys.append(1)
        return real_key(self)

    monkeypatch.setattr(wrapper.Wrapper, "_write_state", stalled_then_stop)
    monkeypatch.setattr(wrapper.Wrapper, "_key_step", key_step)
    ended, spawn, w = run_wrapper(tmp_path, [child])
    assert ended.reason == wrapper.STOP_REASON and len(spawn.calls) == 1 and keys == []


def test_failures_of_another_question_are_counted_again_from_one(patrol):
    asked: list = []
    p = patrol(ask_plan=_failing_plan(asked, []))
    _open_question(p, "A")
    for s in [0, 5, 10]:
        p.later(s)
    # A の次の打ち直し（20 秒後）を待たずに B を打ち、B の間隔は 5・10 秒から始まる
    _open_question(p, "B")
    assert p.look().kind == "forward"
    assert _tries(p, [4, 1]) == ["wait", "forward"]
    assert _tries(p, [9, 1]) == ["wait", "forward"]
    assert asked == ["A", "A", "A", "B", "B", "B"]


def test_the_retry_time_starts_when_the_failed_try_returns_and_is_capped_while_held(patrol):
    holder: list = []

    def slow_plan(path):
        holder[0].now += 100  # 載せる手に時間がかかる
        return "載らない"

    p = patrol(ask_plan=slow_plan, ask_retry=wrapper_ask.AskRetry(2, 5.0, 8.0))
    holder.append(p)
    _open_question(p)
    assert p.look().kind == "forward"
    assert _tries(p, [4, 1]) == ["wait", "forward"]
    assert p.look().kind == "ask_stalled"
    stalled = p.state()[1]
    expected = f"{stalled}。{wrapper_ask.NOT_REPOSTED.format(note='載らない')}"
    # 打ち直しも載せ直しも、手が返った時刻から数える。間隔は 8 秒で頭打ちで、止まりの理由は積み重ならない
    for _ in range(2):
        assert _tries(p, [7, 1]) == ["wait", "repost"]
        assert p.state() == ("stalled", expected)


# --- 返送の直前のキャッシュの確かめと試行の ID（#5151 の Task 10） ---

NOW = 1_795_000_000.0


def _record_reply(p, at: float, **usage) -> None:
    """子の会話の記録に、時刻 `at` の応答 1 つ（キャッシュの使用量 `usage`）を書く。"""
    path = p.w._transcript(p.sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")
    split = {"ephemeral_1h_input_tokens": usage.get("w1h", 0), "ephemeral_5m_input_tokens": usage.get("w5m", 0)}
    use = {
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_input_tokens": usage.get("read", 0),
        "cache_creation_input_tokens": sum(split.values()),
        "cache_creation": split,
    }
    msg = {"id": "m1", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "x"}], "usage": use}
    path.write_text(json.dumps({"type": "assistant", "timestamp": stamp, "message": msg}) + "\n", encoding="utf-8")


def _ask(p, attempt: str = "a1", require_cache: bool = True) -> None:
    _open_question(p)
    assert signals.write_answer(p.w.dir, "Q", "回答", 0.1, attempt, require_cache) == "written"
    p.w.wall = wrapper.WallClock(now=lambda: NOW)


def test_write_answer_carries_the_attempt_and_require_cache_and_keeps_only_an_entered_result(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    payload = {"tool_use_id": "Q", "tool_input": {"questions": []}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    assert signals.write_answer(d, "Q", "回答", 0.1, "a1", True) == "written"
    got = signals.read_answer_signal(d)
    assert (got["attempt"], got["require_cache"]) == ("a1", True)
    assert signals.write_answer_result(d, "Q", "cache-expired", "失効", "a1")
    assert signals.write_answer(d, "Q", "回答", 0.1, "a2") == "written"
    assert signals.read_answer_result(d) is None  # cache-expired の後の要求は、前の結果を消して書く
    assert signals.read_answer_signal(d)["require_cache"] is False
    assert signals.write_answer_result(d, "Q", "entered", "", "a2")
    assert signals.write_answer(d, "Q", "回答", 0.1, "a3") == "written"
    assert signals.read_answer_result(d)["attempt"] == "a2"  # entered は残す


def test_a_fresh_cache_lets_the_answer_stop_the_child_and_drops_the_request_under_the_lock(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p)
    assert p.w._stop_for_answer(p.sec, "Q") == "stopped"
    assert not (p.w.dir / signals.ANSWER_FILE).exists()  # 排他の中で消してから止めた
    assert not p.sec.child.alive


def test_a_fresh_cache_resumes_with_the_attempt_carried_to_the_result(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p, "a7")
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 2 and p.spawn.calls[1][0][-1] == "回答"
    assert p.w.section.answering == "Q" and p.w.section.answering_attempt == "a7"


@pytest.mark.parametrize(
    "usage",
    [{"w5m": 300}, {"w1h": 300, "at": NOW - 3600}, {"read": 300}, {}, None],
    ids=["five-minutes", "one-hour-expired", "read-only-no-write", "not-cached", "no-record"],
)
def test_an_expired_or_unknown_cache_keeps_the_child_and_the_question_and_writes_cache_expired(patrol, usage):
    p = patrol()
    if usage is not None:
        _record_reply(p, usage.pop("at", NOW - 100), **usage)
    _ask(p, "a1")
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 1 and p.sec.child.alive
    assert signals.question_present(p.w.dir) and not (p.w.dir / signals.ANSWER_FILE).exists()
    got = signals.read_answer_result(p.w.dir)
    assert (got["tool_use_id"], got["result"], got["attempt"]) == ("Q", "cache-expired", "a1")
    assert p.w.section.answering is None


def test_an_answer_without_require_cache_does_not_look_at_the_cache(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w5m=300)
    _ask(p, require_cache=False)
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 2


def test_a_request_held_by_the_lock_is_checked_again_when_it_is_taken_up(patrol, hold_lock):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p)
    fd = hold_lock(p.w.dir / signals.STOP_LOCK)
    try:
        assert p.look().kind == "answer"
    finally:
        os.close(fd)
    assert signals.read_answer_result(p.w.dir) is None and (p.w.dir / signals.ANSWER_FILE).exists()
    _record_reply(p, NOW - 3600, w1h=300)  # 待つ間に失効した
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 1 and signals.read_answer_result(p.w.dir)["result"] == "cache-expired"


def test_a_request_withdrawn_after_it_was_read_does_not_stop_the_child(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p, "a1")
    drawn = []
    p.look(between=lambda: drawn.append(signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1)))
    assert drawn == ["withdrawn"]
    assert len(p.spawn.calls) == 1 and p.sec.child.alive and signals.read_answer_result(p.w.dir) is None


def test_withdraw_answer_tells_withdrawn_settled_taken_and_busy(tmp_path, hold_lock):
    d = tmp_path / "w"
    d.mkdir()
    payload = {"tool_use_id": "Q", "tool_input": {"questions": []}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    assert signals.write_answer(d, "Q", "回答", 0.1, "a1") == "written"
    assert signals.withdraw_answer(d, "Q", "other", 0.1) == "taken"  # 別の試行の要求は消さない
    assert (d / signals.ANSWER_FILE).exists()
    fd = hold_lock(d / signals.STOP_LOCK)
    try:
        assert signals.withdraw_answer(d, "Q", "a1", 0.0) == "busy"
    finally:
        os.close(fd)
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn" and not (d / signals.ANSWER_FILE).exists()
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # もう一度実行しても取り下げた結果を返す
    assert signals.write_answer(d, "Q", "回答", 0.1, "a2") == "written"
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 次の試行の要求を書いた後も変わらない
    (d / signals.ANSWER_FILE).unlink()  # ラッパーが要求を取った後
    assert signals.withdraw_answer(d, "Q", "a2", 0.1) == "taken"
    assert signals.write_answer_result(d, "Q", "failed", "x", "a2")
    assert signals.withdraw_answer(d, "Q", "a2", 0.1) == "settled"


def test_the_wrapper_state_names_the_answer_features(patrol):
    p = patrol()
    assert registry.read_state(p.w.dir)["answer_features"] == ["attempt", "require_cache", "withdraw"]


@pytest.fixture
def asked_wrapper(monkeypatch, hold_lock):
    """動いているラッパー `lane-1`（錠を持つ）と、そこで開いている質問 Q。"""
    monkeypatch.delenv("NDF_RELAY_PLAN", raising=False)
    monkeypatch.delenv("NDF_ORGANIZER_DIR", raising=False)
    d = registry.wrapper_dir(identity.load().state_dir, "lane-1")
    fd = hold_lock(d / registry.LOCK_FILE)
    payload = {"tool_use_id": "Q", "tool_input": {"questions": [{"question": "Q"}]}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    yield d
    os.close(fd)


ASK = ["answer", "lane-1", "--tool-use-id", "Q", "--line", "回答: 青"]


def _wrapper_state(d: Path, **extra) -> None:
    registry.write_state(d, {"name": "lane-1", **extra})


def _wrapper_replies(monkeypatch, d: Path, result: str) -> None:
    """要求を見た最初の待ちで、ラッパーの代わりに同じ試行の結果を書く。"""

    def reply(seconds):
        got = signals.read_answer_signal(d)
        assert signals.write_answer_result(d, "Q", result, "d", got["attempt"])

    monkeypatch.setattr(cli.time, "sleep", reply)


def _no_wait(monkeypatch) -> None:
    monkeypatch.setattr(limits, "value", lambda name, key, real=limits.value: 0.0 if key == "answer_seconds" else real(name, key))


@pytest.mark.parametrize(
    "state",
    [None, {}, {"answer_features": ["attempt"]}, {"answer_features": "require_cache"}],
    ids=["no-state", "no-features", "old", "bad-shape"],
)
def test_require_cache_to_a_wrapper_without_the_feature_is_unsupported_and_writes_nothing(asked_wrapper, capsys, last_result, state):
    if state is not None:
        _wrapper_state(asked_wrapper, **state)
    assert cli.main([*ASK, "--require-cache"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "unsupported"
    assert not (asked_wrapper / signals.ANSWER_FILE).exists()


def test_require_cache_to_a_broken_state_file_is_unsupported(asked_wrapper, capsys, last_result):
    (asked_wrapper / registry.STATE_FILE).write_text("{", encoding="utf-8")
    assert cli.main([*ASK, "--require-cache"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "unsupported"
    assert not (asked_wrapper / signals.ANSWER_FILE).exists()


def test_require_cache_is_written_into_the_request_and_cache_expired_is_returned(asked_wrapper, monkeypatch, capsys, last_result):
    _wrapper_state(asked_wrapper, answer_features=["attempt", "require_cache", "withdraw"])
    seen = []
    real = signals.write_answer

    def spy(*args):
        seen.append(args[4:])
        return real(*args)

    monkeypatch.setattr(cli.signals, "write_answer", spy)
    _wrapper_replies(monkeypatch, asked_wrapper, "cache-expired")
    assert cli.main([*ASK, "--require-cache"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "cache_expired"
    assert len(seen) == 1 and len(seen[0][0]) == 32 and seen[0][1] is True


def test_a_plain_answer_right_after_cache_expired_waits_for_its_own_attempt(asked_wrapper, monkeypatch, capsys, last_result):
    assert signals.write_answer_result(asked_wrapper, "Q", "cache-expired", "前の試行", "old")
    _wrapper_replies(monkeypatch, asked_wrapper, "entered")
    assert cli.main(ASK) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_a_result_of_another_attempt_is_not_read_as_this_result(asked_wrapper, monkeypatch, capsys, last_result):
    _no_wait(monkeypatch)
    real = signals.write_answer

    def write_then_foreign(*args):
        got = real(*args)
        assert signals.write_answer_result(asked_wrapper, "Q", "entered", "", "someone-else")
        return got

    monkeypatch.setattr(cli.signals, "write_answer", write_then_foreign)
    assert cli.main(ASK) != 0
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "pending" and len(out["cause"]["instance"]) == 32


@pytest.mark.parametrize("features", [list(signals.ANSWER_FEATURES), None], ids=["new", "old"])
def test_withdraw_removes_a_pending_request_only_on_a_wrapper_that_supports_it(asked_wrapper, monkeypatch, capsys, last_result, features):
    if features is not None:
        _wrapper_state(asked_wrapper, answer_features=features)
    _no_wait(monkeypatch)
    assert cli.main(ASK) != 0
    drawn = ["answer", "lane-1", "--tool-use-id", "Q", "--withdraw", last_result(capsys.readouterr().out)["cause"]["instance"]]
    for _ in range(2):  # もう一度実行しても同じ結果を返す
        out = last_result((cli.main(drawn), capsys.readouterr().out)[1])
        assert out["metrics"] == {"withdraw": "withdrawn"} if features else out["cause"]["kind"] == "unsupported"
    assert (asked_wrapper / signals.ANSWER_FILE).exists() is (features is None)  # 古いラッパーの要求は消さない


def test_cache_expired_does_not_drop_a_request_of_the_next_attempt(patrol):
    # 失効の結果の記録と要求の削除は排他の中で済むので、排他を放した後に書かれた次の試行の要求は残る
    p = patrol()
    _record_reply(p, NOW - 3600, w1h=300)
    _ask(p, "a1")
    real = p.w._stop_for_answer

    def then_next(sec, tool_use_id):
        got = real(sec, tool_use_id)
        assert signals.write_answer(p.w.dir, "Q", "回答", 0.1, "a2") == "written"
        return got

    p.w._stop_for_answer = then_next
    assert p.look().kind == "answer"
    assert signals.read_answer_signal(p.w.dir)["attempt"] == "a2"


def test_a_closed_question_drops_only_the_request_of_the_same_attempt(patrol):
    p = patrol()
    _ask(p, "a1", require_cache=False)
    p.sec.answer = signals.read_answer_signal(p.w.dir)
    assert signals.write_answer(p.w.dir, "Q", "回答", 0.1, "a2") == "written"
    assert p.w._stop_for_answer(p.sec, "Q") == "withdrawn"  # 読んだ試行の要求は別の試行へ替わった
    assert signals.read_answer_signal(p.w.dir)["attempt"] == "a2"
    p.w._answer_failed("Q", "閉じた", "a1")
    assert signals.read_answer_signal(p.w.dir)["attempt"] == "a2" and signals.read_answer_result(p.w.dir) is None


def test_an_answer_that_could_not_take_the_lock_is_transient_without_an_attempt(asked_wrapper, monkeypatch, capsys, last_result):
    monkeypatch.setattr(cli.signals, "write_answer", lambda *args: "busy")
    assert cli.main(ASK) != 0
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "transient" and not out["cause"].get("instance")


@pytest.mark.parametrize("features, kind", [(None, "ok"), (list(signals.ANSWER_FEATURES), "pending")], ids=["old", "new"])
def test_a_result_without_an_attempt_is_read_only_from_an_old_wrapper(asked_wrapper, monkeypatch, capsys, last_result, features, kind):
    # 試行の ID に対応しない旧いラッパー（answer_features が無い）は、結果に試行の ID を書かない
    if features is not None:
        _wrapper_state(asked_wrapper, answer_features=features)
    _no_wait(monkeypatch)
    real = signals.write_answer

    def write_then_bare(*args):
        got = real(*args)
        assert signals.write_answer_result(asked_wrapper, "Q", "entered", "", None)
        return got

    monkeypatch.setattr(cli.signals, "write_answer", write_then_bare)
    cli.main(ASK)
    out = last_result(capsys.readouterr().out)
    assert (out["status"] if kind == "ok" else out["cause"]["kind"]) == kind


@pytest.mark.parametrize("previous", ["a0", None], ids=["with-attempt", "without-attempt"])
def test_an_old_wrapper_result_is_read_after_a_previous_result_could_not_be_dropped(
    asked_wrapper, monkeypatch, capsys, last_result, previous
):
    # 試行の ID に対応しない旧いラッパー（answer_features が無い）は、今回の結果も試行の ID 無しで書く
    assert signals.write_answer_result(asked_wrapper, "Q", "failed", "前", previous)
    real = signals.drop

    def fail(directory, name):
        if name == signals.ANSWER_RESULT_FILE:
            raise OSError("消せない")
        real(directory, name)

    monkeypatch.setattr(signals, "drop", fail)
    _wrapper_replies_bare(monkeypatch, asked_wrapper, "entered")
    assert (cli.main(ASK) == 0) is (previous is not None)
    out = last_result(capsys.readouterr().out)
    if previous is not None:  # 前の結果は試行の ID が違うので読まず、旧いラッパーが書いた今回の結果を読む
        assert out["status"] == "ok"
    else:  # 前の結果と今回の結果を見分けられないので、要求を書かずにやり直しを求める
        assert out["cause"]["kind"] == "transient" and signals.read_answer_signal(asked_wrapper) is None


def _wrapper_replies_bare(monkeypatch, d: Path, result: str) -> None:
    """要求を見た最初の待ちで、旧いラッパーの代わりに試行の ID の無い結果を書く。"""

    def reply(seconds):
        assert signals.read_answer_signal(d) is not None
        assert signals.write_answer_result(d, "Q", result, "d", None)

    monkeypatch.setattr(cli.time, "sleep", reply)
