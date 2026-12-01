"""開いている質問へ回答の 1 行を渡す手順（#4304。`Wrapper` の基底クラス `AnswerSteps` が持つ）。

`ndf relay answer` が書いた `answer.json` の ID が開いている質問と同じなら、質問の hook と同じ排他の中で起動の記録と
質問のファイルを外してから子を止め、同じ会話をその 1 行で続ける（`claude --resume <ID> <1 行>`）。開いていた質問は、
Claude Code が中断として閉じ、1 行を次の入力として受ける（2026-11-30 に Claude Code 2.1.332 の実の子で確かめた）。
渡せたか（`entered`）は、続けた子の起動の記録（子の SessionStart の hook が書く）を確かめ、API キーの子では保留した 1 行を
端末へ送った後に書く。1 行は `claude` の起動の引数の最後に付くので、`-` で始まる行（`signals.dashed_line`）は受けない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf.domains.relay import launch_target, signals, switch_decide
from ndf.domains.relay.launch_target import Choice
from ndf.domains.relay.wrapper_launch import Ended

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
# 回答の結果の詳細（`answer-result.json` の `detail`）
CLOSED = "質問が閉じたか替わった"
NOT_STOPPED = "子が終わらない"
ENDED_EARLY = "続けた子が会話を始める前に終わった"
NOT_TYPED = "続けた子を、回答の 1 行を入力する前に止めることになった"
DASHED = "回答の 1 行が - で始まり、claude がオプションとして読む"
ENTERED = "回答の 1 行で会話を続けた"


class AnswerSteps:
    """`Wrapper` の回答の受け渡し。属性と手（`_log`・`_relaunch`・`_stop_child`・`_clear_launch` など）は `Wrapper` が持つ。"""

    dir: Path
    _log: Callable[[Mapping[str, Any]], None]
    _current: Callable[[], Section]
    _stale: Callable[[Section, Mapping[str, Any]], Optional[str]]
    _stop_child: Callable[..., bool]
    _clear_launch: Callable[[], bool]
    _child_alive: Callable[[Section], Ended]
    _relaunch: Callable[..., Optional[Ended]]

    def _answer_line(self, sec: Section, qid: Optional[str]) -> Optional[str]:
        """開いている質問（ID `qid`。開いていなければ None）と同じ ID の回答の 1 行。違う ID の回答は消して `failed` を書く。"""
        sec.answer = None
        got = signals.read_answer_signal(self.dir)
        if got is None:
            return None
        if signals.dashed_line(got["line"]):  # `ndf relay answer` を通らずに書かれた行も起動の引数に載せない
            self._answer_failed(got["tool_use_id"], DASHED)
            return None
        if qid is not None and got["tool_use_id"] == qid:
            sec.answer = got
            return got["line"]
        self._answer_failed(got["tool_use_id"], CLOSED)
        return None

    def _answer_failed(self, tool_use_id: str, detail: str) -> None:
        """`answer.json` を消して `failed` を書く。"""
        signals.drop(self.dir, signals.ANSWER_FILE)
        self._answer_result(tool_use_id, "failed", detail)

    def _answer_result(self, tool_use_id: str, result: str, detail: str) -> None:
        """回答の結果を `answer-result.json` と `log.jsonl` に書く。"""
        signals.write_answer_result(self.dir, tool_use_id, result, detail)
        self._log({"kind": "answer_result", "tool_use_id": tool_use_id, "result": result, "reason": detail})

    def _on_answer(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """子を止め、同じ会話を回答の 1 行（`step.prompt`）で続ける。続けた子に、結果を待つ回答の ID を残す。"""
        tool_use_id = sec.answer["tool_use_id"]
        stopped = self._stop_for_answer(sec, tool_use_id)
        if stopped == "held":  # answer.json を残し、次の見回りでもう一度止める
            sec.ended_at = None
            return None
        if stopped == "mismatch":
            sec.ended_at = None
            self._answer_failed(tool_use_id, CLOSED)
            return None
        if stopped == "alive":
            self._answer_failed(tool_use_id, NOT_STOPPED)
            return self._child_alive(sec)
        signals.drop(self.dir, signals.ANSWER_FILE)
        choice = Choice(launch_target.named(sec.account), fixed=True)  # 同じ会話を別の認証で続けない
        ended = self._relaunch(step, sec, choice, "cut", handover_asked=sec.handover_asked)
        if ended is not None:
            self._answer_result(tool_use_id, "failed", ended.reason)
            return ended
        self._current().answering = tool_use_id
        return None

    def _stop_for_answer(self, sec: Section, tool_use_id: str) -> str:
        """質問の hook と同じ排他の中で、開いている質問の ID が `tool_use_id` と同じことを確かめ、起動の記録と質問を外してから子を止める。

        返りは `stopped`・`held`（排他を取れない・外せない）・`mismatch`（質問が閉じたか替わった）・`alive`（子が終わらない）。
        質問のファイルが在っても止める（`_stop_if_clear` は質問が在ると止めないので使わない）。
        """
        with signals.held(self.dir / signals.STOP_LOCK, 0) as got:
            if not got:
                return "held"
            try:
                question = signals.read_question(self.dir)
            except signals.SignalError:  # 読めない質問は ID を確かめられないので、閉じたとして扱う
                question = None
            if question is None or signals.question_id(question) != tool_use_id or self._stale(sec, question) is not None:
                return "mismatch"
            if not self._clear_launch():
                return "held"
            return "stopped" if self._stop_child(sec) else "alive"

    def _note_answer(self, sec: Section, alive: bool) -> None:
        """回答の 1 行で続けた子が 1 行を受けたら `entered` を、受ける前に止まるか終われば `failed` を書く。

        受けたと見なすのは、子の起動の記録（子の SessionStart の hook が書く）があり、1 行を保留していない場合だけである。
        API キーの子は、1 行を起動の引数に載せず `sec.held` に保留し、最初の払い出しを見届けてから端末へ送る（`_first_payout`）。
        SessionStart は払い出しより前に動くので、起動の記録だけで `entered` にすると、送る前に払い出しで止まった回答を失う。
        止める必要が立った子（`sec.must_end`）は保留した 1 行を送らずに捨てるので `failed` にする。
        見回りのたびに、子の終わりを扱う前に呼ぶ（`alive` はその見回りで読んだ子の生き死に）。
        """
        tool_use_id = sec.answering
        if tool_use_id is None:
            return
        if sec.must_end:
            sec.answering = None
            self._answer_result(tool_use_id, "failed", NOT_TYPED)
        elif sec.held is None and signals.read_busy(self.dir, sec.launch, sec.session_id) is not None:
            sec.answering = None
            self._answer_result(tool_use_id, "entered", ENTERED)
        elif not alive:
            sec.answering = None
            self._answer_result(tool_use_id, "failed", ENDED_EARLY)
