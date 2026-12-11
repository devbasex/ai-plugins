"""ステートマシンの事象の列を、工程の中のステップの進みへ畳み込む（純粋な処理。ファイルもプロセスも触らない）。

行のステップの進み（`StepProgress`）・次の 1 手の型（`Action`・`Move`）・回答の語を持つ。事象の種類の定数と、1 回の取得で読んだステートマシン（`View`）は
`ndf.progress.run_view` が持つ。次の 1 手を決めて流すのは `ndf.progress.run` である。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import causes, facts, result
from ndf.core import merge_approval
from ndf.progress import definition, invoke, model, stages
from ndf.progress.run_view import (
    ACTOR,
    ANSWERED,
    APPROVAL_POSTING,
    FAILED,
    FINISH_HELD,
    FINISHED,
    REJECTING_KEY,
    RECOVERY_ANSWERED,
    RECOVERY_APPLIED,
    RECOVERY_APPLYING,
    REOPENED,
    RETRY_EVENT,
    STARTED,
    STEP_EVENT,
    View,
    event_payload,
    posts_rejection,
)


def answer_word(word: str) -> str:
    """回答の語（表 answers の行）。表に無ければ import の時点で `FactsError`。"""
    return str(facts.row(result.ANSWERS, word)["id"])


# 会話で受けた回答が今の対象と合わず、使わないと決めた記録のステップの状態
CARRY_DROPPED = "carry_dropped"
# `retry` の payload のキー。会話の回答のファイルがあったが読み込めなかった理由
CARRY_UNREAD = "carry_unread"
# 回答の語（変更要求）
REQUEST_CHANGES = answer_word("request_changes")
# 工程の開始の事象の payload のキー。出力の失敗の後でも、終わったステップの記録を残して始めた
KEEP_STEPS = "keep_steps"


@dataclass
class StepProgress:
    """実行中の行のステップの進み。`generation` は変更要求と開き直しの回数で、どちらもステップを初めから流し直す。

    `anchor` は回答を数え始める事象の番号（行の開始・ステップの記録・変更要求の後の回答だけを使う）。
    `retries` は行の打ち直し（失敗の後の開始）の回数で、作業へ渡す（プランは打ち直すたびに新しい回を始める。同じ回のキーで
    打つと、プランは終わった回のバックアップの結果を返すだけだからである）。`redo` は工程全体の出力が規約に合わずに行が失敗したか。
    真なら次の開始（`retry` の後）で終わったステップの記録を無効にし、ステップを初めから流し直す（同じ出力を照らし直すだけにしない）。
    ただし保存した出力が開始の時点の規約に合えば残し（`start_progress`）、開始の事象に `KEEP_STEPS` を書く。`keep` はその判定の結果。
    `held_finish` は手で終えて承認を待つ記録（事象 `finish_held` の payload）。待つ間は次のステップを承認ゲートにする。
    `hand_judged` は手の経路の `finish` が打った MVV 判定を持つステップ（`done` に置く）。流し直しには使わない。
    """

    generation: int = 0
    # 承認ゲートで受けた変更要求の回数。開き直しでも 0 に戻さない（#5108 の I3）。レビューの起動へ `--gate-rejections` で渡す
    rejections: int = 0
    retries: int = 0
    done: dict[str, dict[str, Any]] = field(default_factory=dict)
    waiting: Optional[dict[str, Any]] = None
    anchor: int = 0
    answer: Optional[model.Event] = None
    notes: Optional[str] = None
    failed: bool = False
    redo: bool = False
    keep: bool = False
    # #4446: 待ちの記録を持ったステップ（MVV 判定はゲートを省かない）・未了に戻した回数・終わりの事象の番号・設計のレビューへ戻した記録
    held: set[str] = field(default_factory=set)
    resets: dict[str, int] = field(default_factory=dict)
    finished_at: dict[str, int] = field(default_factory=dict)
    again: list[dict[str, Any]] = field(default_factory=list)
    held_finish: Optional[dict[str, Any]] = None
    hand_judged: Optional[str] = None
    # `answer` の後に却下か変更要求の投稿を試みた承認ゲートの区分（`approval_decide.rejection_posted_after` と同じ失効条件）
    rejecting: set[Optional[str]] = field(default_factory=set)
    # #4795: `approval_stale` で失敗した行か、その失敗の後の開始で未了に戻す（承認ゲートと、その前の読み手役の）ステップ。
    # `rejudge` は承認ゲートの前の MVV 判定のステップ、`carried` は最後の `retry` が会話で受けた回答を読み込んだか
    stale: bool = False
    reopen: tuple[str, ...] = ()
    rejudge: tuple[str, ...] = ()
    carried: bool = False
    gates: tuple[str, ...] = ()  # 工程の承認ゲートのステップ

    def next_step(self, stage: stages.StageDef) -> Optional[stages.StepDef]:
        if self.held_finish is not None:
            return next(st for st in stage.steps if st.kind == stages.GATE_KIND)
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

    def _started(self, ev: model.Event, p: dict[str, Any]) -> None:
        """行の開始。数え始めをここへ移し、失敗の後の開始なら打ち直しを数える（出力の失敗なら、`KEEP_STEPS` の無い開始は済んだステップも捨てる）。"""
        self.anchor, self.answer, self.waiting, self.held_finish = ev.seq, None, None, None
        if self.hand_judged is not None:
            self.done.pop(self.hand_judged, None)
            self.hand_judged = None
        if self.failed:
            self.retries += 1
            self.done = {} if self.redo and not p.get(KEEP_STEPS) else self.done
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
        self.failed, self.held_finish = True, None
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
            if self.waiting is not None and self.waiting["step"] == step:
                self.waiting = None
            if self.held_finish is not None and self.held_finish.get("step") == step:
                # 手で終えた回答待ちのゲートを未了へ戻したら回答待ちも外す（外さないと次の `next` が同じ分岐を繰り返す）
                self.held_finish = None
            if isinstance(p.get(stages.REVIEW_AGAIN), dict):
                self.again.append({"seq": ev.seq, "gate": p.get("gate"), **p[stages.REVIEW_AGAIN]})
        else:
            self.waiting = p
            self.held.add(step)
        self.anchor, self.answer = ev.seq, None

    def _reopened(self, ev: model.Event, p: dict[str, Any]) -> None:
        """開き直し。進み・待ち・回答・打ち直しの記録を捨てて世代を上げる（前の回のプランの実行の結果を使わない）。"""
        self.generation += 1
        self.retries, self.done, self.waiting, self.answer, self.anchor = 0, {}, None, None, ev.seq
        self.failed = self.redo = False
        self.held, self.resets, self.finished_at, self.again = set(), {}, {}, []
        self.notes, self.held_finish, self.hand_judged = p.get("notes"), None, None

    def _finish_held(self, ev: model.Event, p: dict[str, Any]) -> None:
        """手で終えた回答待ち。次のステップを承認ゲートにして、回答の数え始めをここへ移す。

        設計の工程は判定のステップの記録（`judged`）を持つ。前に流した判定は捨て、`finish` の判定があればそれに置き換える。"""
        self._void_gate(p["step"])
        judged = p.get("judged")
        if judged is not None:
            self.done.pop(judged["step"], None)
            self.hand_judged = None
            if judged["report"] is not None:
                self.done[judged["step"]], self.hand_judged = judged["report"], judged["step"]
                self.finished_at[judged["step"]] = ev.seq
        self.held_finish, self.waiting, self.answer, self.anchor = p, None, None, ev.seq

    def _void_gate(self, gate: str) -> None:
        """済んだ承認ゲート `gate` と後ろのステップの完了を無効にする。承認されずに打ち直しても、前の承認でマージ・リリースへ
        進まないためである。承認ゲートは待ちを持ったステップにして、MVV 判定で省かない。"""
        if gate in self.done:
            at = self.finished_at[gate]
            self.done = {step: report for step, report in self.done.items() if self.finished_at[step] < at}
        self.held.add(gate)

    def _answered(self, ev: model.Event, p: dict[str, Any]) -> None:
        """回答。承認ゲートの変更要求なら世代と変更要求の回数を上げて初めから流し直し、ほかは数え始めの後の回答だけを残す。

        待っていない工程への回答（`late`）は世代を上げず、待ちへの回答にも使わない。前の読んでいない回答も読まない。
        承認でなければ、済んだ承認ゲートを無効にする（承認は `approval_decide` が事象から読む）。"""
        if p.get("late"):
            self.answer = None
            if p["answer"] != invoke.APPROVED:
                self._void_gate(p["step"])
            return
        if p["answer"] == REQUEST_CHANGES and p["kind"] == invoke.LISTEN:
            self.generation += 1
            self.rejections += 1
            self.done, self.waiting, self.answer, self.anchor = {}, None, None, ev.seq
            self.held, self.again, self.held_finish, self.hand_judged = set(), [], None, None
            self.notes = p["notes"]
        elif ev.seq > self.anchor:
            self.answer, self.rejecting = ev, set()

    def _posting(self, ev: model.Event, p: dict[str, Any]) -> None:
        """証跡の投稿を試みた記録。却下と変更要求なら、承認ゲートの区分を覚える。"""
        if posts_rejection(ev):
            self.rejecting.add(p[REJECTING_KEY])


# 事象の種類 → 進みを書き換える StepProgress のメソッド（表に無い種類は進みを変えない）
_SEES: dict[str, Callable[[StepProgress, model.Event, dict[str, Any]], None]] = {
    ANSWERED: StepProgress._answered,
    STARTED: StepProgress._started,
    FAILED: StepProgress._failed,
    STEP_EVENT: StepProgress._recorded,
    RETRY_EVENT: StepProgress._retried,
    REOPENED: StepProgress._reopened,
    FINISH_HELD: StepProgress._finish_held,
    APPROVAL_POSTING: StepProgress._posting,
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


class Action(StrEnum):
    """次の 1 手の種類（値は結果 JSON の `metrics.move` に載る）。"""

    DONE = "done"
    COMPLETE = "complete"
    START = "start"
    RESUME = "resume"
    GATE = "gate"
    CONSUME = "consume"
    FAILED = "failed"


@dataclass(frozen=True)
class Move:
    """次の 1 手。"""

    action: Action
    stage: Optional[stages.StageDef] = None
    step: Optional[stages.StepDef] = None
    progress: Optional[StepProgress] = None
    event: Optional[model.Event] = None
    candidates: tuple[stages.StageDef, ...] = ()  # START の候補の工程（定義の並びの順。`run_view.choose_phase`）


def step_location(step: str, prog: StepProgress) -> str:
    """ステップのプランの実行の保存先の名前。変更要求（世代）と未了に戻した記録（#4446）で新しい保存先にする（打ち直しは同じ保存先の新しい回）。"""
    reset = prog.resets[step] if step in prog.resets else 0
    return f"{step}-g{prog.generation}" + (f"-r{reset}" if reset else "")


def stage_output(s: stages.StageDef, prog: StepProgress) -> tuple[dict[str, Any], dict[str, Any]]:
    """工程の出力（ステップの結果の並び・要約・定義したキーの出力）と、ステップが出した出力のすべて。"""
    reports = [prog.done[st.id] for st in s.steps]
    merged = stages.step_outputs(s, prog.done)
    out: dict[str, Any] = {"steps": reports, "summary": f"{s.name} の {len(reports)} ステップが終わった"}
    kept, _ = stages.keep_declared(s.outputs, merged)
    if kept:
        out["outputs"] = kept
    return out, merged


def start_progress(v: View, s: stages.StageDef) -> StepProgress:
    """工程を始める時点の進み。工程の出力の失敗の後で、保存した出力が今の規約に合えば、流し直さずに残す（`keep`）。

    規約の違うバージョンが拒んだ出力を、戻したバージョンが `retry` と `next` だけで受け取れるようにする。
    """
    prog = step_progress(v, s.name)
    # 済んでいないステップがあれば（承認を待つ工程を止めて失敗にした場合。#4520）、照らす出力が無いので流し直す
    complete = all(st.id in prog.done for st in s.steps)
    if prog.redo and complete and not definition.validate_stage_output(s, stage_output(s, prog)[0]):
        prog.redo, prog.keep = False, True
    return prog


def reading_args(v: View, s: stages.StageDef, gate: Optional[str]) -> list[str]:
    """読み手役のステップへ足す引数を、工程の記録とゲートの名前だけから作る（`stages.reading_flags`。#4446 の計画の (7)）。"""
    prog = step_progress(v, s.name)
    return stages.reading_flags(s, [a for a in prog.again if a["gate"] == gate], prog.finished_at)


def reading_run(v: View, s: stages.StageDef, step: stages.StepDef, run: invoke.StageRun, work_dir: Path) -> invoke.StageRun:
    """読み手役のステップの argv に、保存先・結果ファイルと工程の記録から作る引数（`reading_args`）を足す。"""
    out = ["--state-dir", str(work_dir), "--out", str(work_dir / stages.READING_OUT)]
    args = {**run.args, "argv": [*run.args["argv"], *out, *reading_args(v, s, step.gate)]}
    return replace(run, inputs=reading_inputs(v, s, step.gate, run.inputs), args=args)


def reading_inputs(v: View, s: stages.StageDef, gate: Optional[str], inputs: Mapping[str, Any]) -> dict[str, Any]:
    """読み手役のステップの入力の MVV 判定を、同じ工程の判定のステップの記録に差し替える。文脈は工程が終わるまで
    書かれず、前の工程の判定が残るためである。判定が無ければ渡さない。"""
    got = {k: value for k, value in inputs.items() if k != model.MVV_KEY}
    step = model.MVV_GATE_STEPS.get(gate) if gate else None
    done = step_progress(v, s.name).done
    outputs = done[step].get("outputs") if step in done else None
    held = outputs.get(model.MVV_KEY) if isinstance(outputs, dict) else None
    if isinstance(held, dict) and model.MVV_KEY in (*s.inputs, *s.optional_inputs):
        got[model.MVV_KEY] = held
    return got


def notes_text(value: str, path: Optional[Path]) -> Optional[str]:
    """変更要求の指摘の本文。変更要求には空でない指摘ファイルが要る（3365-4）。"""
    if value != REQUEST_CHANGES:
        return None
    if path is None:
        raise model.Refused("変更要求（request_changes）には指摘ファイル（--notes）が要る")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise model.Refused(f"指摘ファイル {path} を読めない: {exc}") from exc
    if not text.strip():
        raise model.Refused(f"指摘ファイル {path} が空")
    return text


class Recovery(NamedTuple):
    """1 つの停止（失敗の事象の番号）への続け方の記録（`ndf progress recover`。#5120）。どれも事象の payload で、無ければ None。

    `answered` は回答（選択肢・値・戻す工程・回答の文・回答者・経路・回答の ID）、`applying` は設定の置き換えの前（パス・前と後の値）、
    `applied` は置き換えの後（パス・前と後の値・この操作が書いたと確定したか。再開で確かめた値 `observed`）である。"""

    answered: Optional[dict[str, Any]] = None
    applying: Optional[dict[str, Any]] = None
    applied: Optional[dict[str, Any]] = None


# 続け方の記録の事象の種類 → `Recovery` の欄
# 続け方の記録の事象の種類。`Recovery` の欄は種類から接頭辞 `recovery_` を除いた名前
_RECOVERY_KINDS = (RECOVERY_ANSWERED, RECOVERY_APPLYING, RECOVERY_APPLIED)


def recovery_records(events: Iterable[model.Event], stop: int) -> Recovery:
    """停止 `stop` への続け方の記録。3 つの事象はどれも工程の進みを変えないので、`StepProgress` へは畳み込まない。

    同じ種類が 2 回あれば先の記録を使う（`recover` は済んだ処理を書き直さない）。"""
    found: dict[str, dict[str, Any]] = {}
    for ev in events:
        kind = ev.draft.kind
        name = kind.removeprefix("recovery_") if kind in _RECOVERY_KINDS else None
        p = event_payload(ev) if name is not None else {}
        if name is not None and name not in found and p.get("stop") == stop:
            found[name] = p
    return Recovery(**found)


def step_event(v: View, stage: str, payload: dict[str, Any]) -> model.EventDraft:
    """工程 `stage` のステップ記録の事象の下書き。"""
    return model.EventDraft(STEP_EVENT, ACTOR, stage, payload=payload, rev=v.rev)


def review_again_drafts(v: View, s: stages.StageDef, gate: Optional[str], report: Mapping[str, Any]) -> list[model.EventDraft]:
    """`outputs.review_again` を受けて、設計のレビューから承認ゲート `gate` の前までのステップを未了に戻す事象（#4446）。
    最初の事象が戻したことと `review_again` のコミットを持ち、工程の記録に残る（`folding.reading_args` が読む）。"""
    again = stages.review_again_of(report)
    if again is None:
        return []
    gen, why = step_progress(v, s.name).generation, f"読み手役の直しで文書を push した（{again['commit']}）ので、設計のレビューから流し直す"
    drafts = [
        {"step": i, "status": stages.RESET, "report": None, "generation": gen, "reason": why} for i in stages.review_again_steps(s, gate)
    ]
    drafts[0].update({stages.REVIEW_AGAIN: again, "gate": gate})
    return [step_event(v, s.name, p) for p in drafts]
