"""ステートマシンの事象の列を、工程の中のステップの進みへ畳み込む（純粋な処理。ファイルもプロセスも触らない）。

行のステップの進み（`StepProgress`）と回答の語を持つ。事象の種類の定数と、1 回の取得で読んだステートマシン（`View`）は
`ndf.progress.run_view` が持つ。次の 1 手を決めて流すのは `ndf.progress.run` である。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from ndf.contracts import causes, facts, result
from ndf.core import merge_approval
from ndf.progress import invoke, model, stages
from ndf.progress.run_view import ANSWERED, FAILED, FINISHED, RETRY_EVENT, STARTED, STEP_EVENT, View, event_payload


def answer_word(word: str) -> str:
    """回答の語（表 answers の行）。表に無ければ import の時点で `FactsError`。"""
    return str(facts.row(result.ANSWERS, word)["id"])


# 会話で受けた回答が今の対象と合わず、使わないと決めた記録のステップの状態
CARRY_DROPPED = "carry_dropped"
# `retry` の payload のキー。会話の回答のファイルがあったが読み込めなかった理由
CARRY_UNREAD = "carry_unread"
# 回答の語（変更要求）
REQUEST_CHANGES = answer_word("request_changes")


@dataclass
class StepProgress:
    """実行中の行のステップの進み。`generation` は変更要求の回数で、変更を要求するとステップを初めから流し直す。

    `anchor` は回答を数え始める事象の番号（行の開始・ステップの記録・変更要求の後の回答だけを使う）。
    `retries` は行の打ち直し（失敗の後の開始）の回数で、作業へ渡す（プランは打ち直すたびに新しい回を始める。同じ回のキーで
    打つと、プランは終わった回のバックアップの結果を返すだけだからである）。`redo` は工程全体の出力が規約に合わずに行が失敗したか。
    真なら次の開始（`retry` の後）で終わったステップの記録を無効にし、ステップを初めから流し直す（同じ出力を照らし直すだけにしない）。
    """

    generation: int = 0
    retries: int = 0
    done: dict[str, dict[str, Any]] = field(default_factory=dict)
    waiting: Optional[dict[str, Any]] = None
    anchor: int = 0
    answer: Optional[model.Event] = None
    notes: Optional[str] = None
    failed: bool = False
    redo: bool = False
    # #4446: 待ちの記録を持ったステップ（MVV 判定はゲートを省かない）・未了に戻した回数・終わりの事象の番号・設計のレビューへ戻した記録
    held: set[str] = field(default_factory=set)
    resets: dict[str, int] = field(default_factory=dict)
    finished_at: dict[str, int] = field(default_factory=dict)
    again: list[dict[str, Any]] = field(default_factory=list)
    # #4795: `approval_stale` で失敗した行か、その失敗の後の開始で未了に戻す（承認ゲートと、その前の読み手役の）ステップ。
    # `rejudge` は承認ゲートの前の MVV 判定のステップ、`carried` は最後の `retry` が会話で受けた回答を読み込んだか
    stale: bool = False
    reopen: tuple[str, ...] = ()
    rejudge: tuple[str, ...] = ()
    carried: bool = False
    gates: tuple[str, ...] = ()  # 工程の承認ゲートのステップ

    def next_step(self, stage: stages.StageDef) -> Optional[stages.StepDef]:
        for st in stage.steps:
            if st.id not in self.done:
                return st
        return None

    def answer_value(self) -> Optional[str]:
        return str(event_payload(self.answer)["answer"]) if self.answer is not None else None

    def see(self, ev: model.Event) -> None:
        """事象 1 つを読んで進みを書き換える。変更要求（承認ゲートの request_changes）なら世代を上げてステップを初めから流し直す。"""
        handle = _SEES.get(ev.draft.kind)
        if handle is not None:
            handle(self, ev, event_payload(ev))

    def _started(self, ev: model.Event, _p: dict[str, Any]) -> None:
        """行の開始。数え始めをここへ移し、失敗の後の開始なら打ち直しを数える（出力の失敗なら済んだステップも捨てる）。"""
        self.anchor, self.answer, self.waiting = ev.seq, None, None
        if self.failed:
            self.retries += 1
            self.done = {} if self.redo else self.done
            if self.stale:
                self._reopen_gate()
            self.failed = self.redo = self.stale = False

    def _reopen_gate(self) -> None:
        """承認の対象が変わって止まった行は、承認ゲートが今の対象で質問し直せるように、ゲートと読み手役を未了に戻す
        （同じ 2 つを戻す前例は `answering._reopen_unbound`。設計 PR を作るステップは流し直さない）。

        MVV 判定も今の対象で打ち直す。残すと、古い対象の判定がゲートを省くか、承認資料に今の変更の判定が載らない。
        会話の回答を読み込んだ流し直しだけは残す。判定が変わると承認資料の SHA-256 が変わり、回答を引き継げないためである。"""
        judged = () if self.carried else tuple(s for s in self.rejudge if _holds_judgement(self.done.get(s)))
        for step in (*judged, *self.reopen):
            if self.done.pop(step, None) is not None:
                self.resets[step] = (self.resets[step] if step in self.resets else 0) + 1

    def _retried(self, _ev: model.Event, p: dict[str, Any]) -> None:
        """流し直しの記録。会話で受けた回答を読み込んだかを残す（`retry --carry`）。

        会話の回答のファイルがあった工程（読み込めなかったときを含む）の承認ゲートは、以後 MVV 判定で省かない。人が一度回答した
        ゲートを、回答（却下を含む）を使えなくなった後に AI の承認で通さないためである。"""
        self.carried = isinstance(p.get("carry"), dict)
        if self.carried or p.get(CARRY_UNREAD):
            self.held.update(self.gates)

    def _failed(self, _ev: model.Event, p: dict[str, Any]) -> None:
        """行の失敗。止まったステップが無い（工程全体の出力が規約に合わない）なら、次の開始で初めから流し直す。"""
        self.failed = True
        self.redo = "step" in p and p["step"] is None
        self.stale = causes.kind_of(p.get("cause")) == merge_approval.STALE_KIND

    def _recorded(self, ev: model.Event, p: dict[str, Any]) -> None:
        """ステップの記録。終わったなら結果を残し、未了に戻す記録（`stages.RESET`）なら結果を捨て、ほかは待ちにする。数え始めをここへ移す。"""
        step = p["step"]
        if p["status"] == CARRY_DROPPED:
            return  # 会話で受けた回答を使わないと決めた記録（進みは変えない）
        if p["status"] == FINISHED:
            self.done[step], self.waiting = p["report"], None
            self.finished_at[step] = ev.seq
        elif p["status"] == stages.RESET:
            self.done.pop(step, None)
            self.resets[step] = (self.resets[step] if step in self.resets else 0) + 1
            if isinstance(p.get(stages.REVIEW_AGAIN), dict):
                self.again.append({"seq": ev.seq, "gate": p.get("gate"), **p[stages.REVIEW_AGAIN]})
        else:
            self.waiting = p
            self.held.add(step)
        self.anchor, self.answer = ev.seq, None

    def _answered(self, ev: model.Event, p: dict[str, Any]) -> None:
        """回答。承認ゲートの変更要求なら世代を上げて初めから流し直し、ほかは数え始めの後の回答だけを残す。"""
        if p["answer"] == REQUEST_CHANGES and p["kind"] == invoke.LISTEN:
            self.generation += 1
            self.done, self.waiting, self.answer, self.anchor = {}, None, None, ev.seq
            self.held, self.again = set(), []
            self.notes = p["notes"]
        elif ev.seq > self.anchor:
            self.answer = ev


# 事象の種類 → 進みを書き換える StepProgress のメソッド（表に無い種類は進みを変えない）
_SEES: dict[str, Callable[[StepProgress, model.Event, dict[str, Any]], None]] = {
    ANSWERED: StepProgress._answered,
    STARTED: StepProgress._started,
    FAILED: StepProgress._failed,
    STEP_EVENT: StepProgress._recorded,
    RETRY_EVENT: StepProgress._retried,
}


def _reopened_steps(stage: stages.StageDef) -> tuple[str, ...]:
    """`approval_stale` の後の流し直しで未了に戻すステップ: 承認ゲートと、その前の読み手役。"""
    out: list[str] = []
    for step in stage.steps:
        if step.kind == stages.GATE_KIND:
            reading = stage.reading_for(step.gate)
            out += [step.id, *([reading.id] if reading is not None else [])]
    return tuple(out)


def _judge_steps(stage: stages.StageDef) -> tuple[str, ...]:
    """承認ゲートの前の MVV 判定の位置にあるステップ。判定かどうかは済んだ結果で確かめる（`_holds_judgement`）。"""
    found = (stage.mvv_before(step.id) for step in stage.steps if step.kind == stages.GATE_KIND)
    return tuple(step for step in found if step is not None)


def _holds_judgement(report: Optional[dict[str, Any]]) -> bool:
    """済んだステップの結果が MVV 判定の出力を持つか。判定のステップの無い古い定義では、直前のステップを戻さない。"""
    outputs = report.get("outputs") if isinstance(report, dict) else None
    return isinstance(outputs, dict) and model.MVV_KEY in outputs


def judging_run(s: stages.StageDef, step: stages.StepDef, prog: StepProgress, run: invoke.StageRun) -> invoke.StageRun:
    """人の回答を待つと決まった承認ゲートの MVV 判定のステップには、省かない引数を足す（#4795）。

    省ける判定は PR にマージの承認の証跡を書くので、足さないと、ゲートが人を待つ間も AI の承認で別の経路からマージできる。"""
    asked = any(g.kind == stages.GATE_KIND and g.id in prog.held and model.MVV_GATE_STEPS.get(g.gate) == step.id for g in s.steps)
    if not asked:
        return run
    return replace(run, args={**run.args, "argv": [*run.args["argv"], model.ASK_HUMAN_FLAG]})


def step_progress(v: View, stage: str) -> StepProgress:
    found = v.snap.stage(stage)
    gates = tuple(step.id for step in found.steps if step.kind == stages.GATE_KIND)
    prog = StepProgress(reopen=_reopened_steps(found), rejudge=_judge_steps(found), gates=gates)
    for ev in v.row_events(stage):
        prog.see(ev)
    return prog
