"""ステートマシンを読んで工程を流す（`ndf progress next`・`wait`・`answer`・`resync` と、`next` が起動する `work`）。

ステートマシンの状態の SSOT は事象で、次に何をするかは事象を畳み込んだ表だけから決める（`decide`。受け入れ条件 4）。
再開に `--from` を組み立てる必要は無い。終わったステップ（事象 `step_recorded`）は流し直さない。

- `next` は排他（`store.run_lock`）を取って次の 1 手を決め、工程を流す作業（`work`）を別のプロセスで起動してすぐ返る。
  長く動く工程を前景で抱えない。待ちは `wait <ステートマシン>` の 1 本で行い、上限で戻れば同じ `wait` を打ち直す（3366-1）
- `work` は排他を持ったまま工程のステップを順に呼ぶ（`invoke`）。打ち直しで直る止まり（停止理由の表の
  ルートが `retry`）はここで方針どおりに打ち直し、conductor へ返すのは人か conductor の判断が要る止まりだけで、
  `routes` を持つ（SF8）。終了コードは停止理由の種類から引く
- 承認ゲート（`ndf.listen`）とプランの中の承認ゲートは、行を実行中のまま `work` を抜け、`next` が `gate` と `routes` を返す。
  回答は `answer`（と `ndf answer`。`ndf.progress.gate`）が事象 `answered` で残す。変更要求には指摘ファイルが要る（3365-4）。
  書かれた回答を読む手と、回答が見た対象は `ndf.progress.run_approval` が持つ。
  直前の MVV 判定が省けると決めた承認ゲートは、回答した者 `service:mvv` の承認を書いて人へ質問せずに通す（#3745）。
  手で終えた承認ゲートの工程は承認を読むまで終了にせず、同じ対象の先の承認があれば質問せずに通す（#4520）
- スプリントの完了と同じトランザクションで `Env.ended` を打つ（レーンの行を終える口。決定 17。`ndf.progress.gate.lane_env`）
- 工程の出力は工程の出力の規約で照らしてから終了のマーカーを付ける。合わなければマーカーを付けず失敗にする（受け入れ条件 8）
- 課題の工程表とスプリント PR の「通した工程」は終了のマーカーから作る（受け入れ条件 6）。書けなくても工程は進め、`resync` で揃え直せる（3377-9）
"""

from __future__ import annotations

import argparse
import functools
import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional, TypeVar

from ndf.contracts import causes, facts, limits, result
from ndf.contracts.worker_kinds import Recorded
from ndf.core import durable, merge_approval, places
from ndf.core.plan import cli as plan_cli
from ndf.progress import (
    approval_decide,
    command,
    definition,
    delivery_decide,
    design_record,
    invoke,
    issue_values,
    model,
    recover,
    redo,
    requirements_stage,
    run_failed,
    run_view,
    stages,
    store,
    tickets_port,
    tickets_stage,
    units_guard,
    units_wait,
)
from ndf.progress.folding import (
    KEEP_STEPS,
    REQUEST_CHANGES,
    Action,
    Move,
    StepProgress,
    answer_word,
    judging_run,
    notes_text,
    reading_run,
    review_again_drafts,
    stage_output,
    start_progress,
    step_event,
    step_location,
    step_progress,
)
from ndf.progress.records import RecordsOf, SyncFailure, tracker_records
from ndf.progress.run_failed import APPROVAL_STALE, failed_gaps, failed_routes, stale_routes
from ndf.progress.run_approval import approved_seen, consume_answer, prior_approval, standing_approval
from ndf.progress.run_view import (
    ACTOR,
    ANSWERED,
    CONDUCTOR,
    FAILED,
    FINISHED,
    ORGANIZER,
    STARTED,
    STEP_EVENT,  # noqa: F401  外から呼ぶ名前
    TABLE_FACTS,
    StageAnswers,
    View,
    completion_sync_drafts,
    event_payload,
    last_event,
    migrated_order,
    migration_drafts,
    released_answer,
    resync_drafts,
    sync_warnings,
)

TOOL = run_failed.TOOL
carry_path = run_failed.carry_path  # 外から呼ぶ名前（`gate.entry`・テスト）


# 回答の語（承認・変更要求・承認しない）
APPROVED = invoke.APPROVED
REJECTED = answer_word("rejected")
# 外から待つ問い合わせの間隔と、作業が排他を取るまでの待ちの間隔（どちらも設定の値）
WAIT_POLL = plan_cli.WAIT_POLL
LOCK_POLL = durable.POLL
# 作業の保存先と起動のマーカー（どちらも `store` が持つ。計画の耐久ワークフローも工程の処理の確かめに使う。#4575）
WORK_DIR, LAUNCH_FILE = store.WORK_DIR, store.LAUNCH_FILE
work_root, launch_path, launching, is_live = store.work_root, store.launch_path, store.launching, store.is_live
launch_worker = store.launch_worker  # `Env.launch` の既定


# --- ステートマシンの読み書き ---------------------------------------------------------------------


def view(conn: Any, machine_id: str) -> View:
    rev, raw, snap, events = command.read_current(conn, machine_id)
    return View(machine_id, rev, migrated_order(snap, events), raw, events)


def migrate_definition(st: store.Store, machine_id: str) -> Optional[int]:
    """このリリースの前に始めた状態機械の写しで、クリーンアップをデプロイの直後へ移す事象を 1 回だけ書き、その番号を返す
    （#4409 の決定 6。下書きは `run_view.migration_drafts`）。クリーンアップが開いた PR で止まった（`precondition` の失敗）
    状態機械も移す。移さなければ None。"""
    seqs = append(st, machine_id, migration_drafts)
    return seqs[0] if seqs else None


def read(st: store.Store, machine_id: str, deadline: Optional[float] = None) -> View:
    return store.read(st, lambda conn: view(conn, machine_id), deadline)


def append(
    st: store.Store, machine_id: str, build: Callable[[View], list[model.EventDraft]], after: Callable[[Any], Any] = lambda _conn: None
) -> list[int]:
    """`build` が今のステートマシンから作った下書きを追記する（ぶつかれば作り直す。空なら書かない）。`after` は同じトランザクションで打つ。"""

    def write(conn: Any) -> list[int]:
        v = view(conn, machine_id)
        drafts = build(v)
        seqs = store.append_events(conn, machine_id, drafts, v.events[-1].seq if v.events else 0) if drafts else []
        after(conn)
        return seqs

    return command.retrying_transaction(st, write)


def _write(st: store.Store, machine_id: str, *drafts: model.EventDraft) -> list[int]:
    return append(st, machine_id, lambda _v: list(drafts))


# --- 次の 1 手（純粋な判断） ----------------------------------------------------------------


def _last_of_kind(events: Iterable[model.Event], kind: str) -> Optional[model.Event]:
    found = None
    for ev in events:
        if ev.draft.kind == kind:
            found = ev
    return found


def _void_answer(v: View, ev: Optional[model.Event], gate: Optional[str]) -> bool:
    """回答 `ev` が、回答として数えない MVV 判定の回答か（`model.mvv_answer_void`）。"""
    return ev is not None and model.mvv_answer_void(event_payload(ev), gate)


def _reopen(v: View, s: stages.StageDef, prog: StepProgress) -> None:
    """数えない MVV 判定の回答で済んだ承認ゲートのステップを、後ろのステップが済んでいなければ済んでいないものにする（#3959）。

    更新前の NDF が `service:mvv` の回答を消費して済みにした承認ゲートを、再開の後に改めて人へ質問するためである。後ろのステップ（マージなど）
    が済んでいれば、承認を取り直しても戻せないので開き直さない。記録の事象は書き換えない。
    """
    last = next((st for st in reversed(s.steps) if st.id in prog.done), None)
    if last is None or not invoke.is_listen(last):
        return
    report = prog.done[last.id]
    metrics = report.get("metrics") if isinstance(report.get("metrics"), dict) else {}
    by_seq = {ev.seq: ev for ev in v.row_events(s.name) if ev.draft.kind == ANSWERED}
    if _void_answer(v, by_seq.get(metrics.get("seq")), last.gate):
        del prog.done[last.id]


def _running_move(v: View, s: stages.StageDef) -> Move:
    prog = step_progress(v, s.name)
    by_hand = prog.held_finish is not None
    if not by_hand:
        _reopen(v, s, prog)
    step = prog.next_step(s)
    if step is None:
        return Move(Action.RESUME, s, None, prog)
    listen = invoke.is_listen(step)
    # 失効した承認は読まずに待ちにする。回答を読む手で断ると、質問が待ちにならず回答し直せない
    rejected = listen and prog.answer_value() == invoke.APPROVED and step.gate in prog.rejecting
    void = rejected or _void_answer(v, prog.answer, step.gate)
    answer = None if void else prog.answer
    waiting = listen or (prog.waiting is not None and prog.waiting["step"] == step.id)
    # 手で終えた回答待ちは、前に流したステップの判定でなく `finish` が打った判定があるときだけ省く
    held = prog.hand_judged is None if by_hand else step.id in prog.held
    # 承認でない回答が残る承認ゲートは、判定で省かない
    objected = listen and approval_decide.skip_barred(v.stage_events(s.name), step.gate, s.mvv_before(step.id))
    undecided = listen and prog.waiting is None and not held and not objected
    skip = undecided and model.mvv_skip(prog.done, s.mvv_before(step.id), step.gate) is not None
    if waiting and answer is None and not skip:
        return Move(Action.GATE, s, step, prog)
    return Move(Action.CONSUME if listen else Action.RESUME, s, step, prog, answer)


def decide(v: View) -> Move:
    """事象を畳み込んだ表だけから次の 1 手を決める。終わった行は飛ばし、動いている・失敗した工程を候補（`run_view.phase_candidates`）より
    先に返す。ただし依存する前の工程を開き直した（#4520）工程は候補の後に回す（`run_view.stage_ready`。候補が無ければ返す）。"""
    if model.is_terminal(v.whole):
        return Move(Action.DONE)
    held = [s for s in v.snap.stages if run_view.stage_state(v, s) in ("failed", "running")]
    ready = [s for s in held if run_view.stage_ready(v, s)]
    offered = () if ready else run_view.phase_candidates(v)
    if offered:
        return Move(Action.START, offered[0], candidates=offered)
    if not held:
        return Move(Action.COMPLETE)
    s = (ready or held)[0]
    if run_view.stage_state(v, s) == "failed":
        return Move(Action.FAILED, s, event=last_event(v.row_events(s.name), FAILED))
    return _running_move(v, s)


# --- 結果 JSON ------------------------------------------------------------------------------


_cmd = run_failed.cmd


def _listen_choices(step: stages.StepDef) -> list[str]:
    """承認ゲートの回答の語（出力の規約の `answer` の enum。`definition.answer_choices`）。"""
    return definition.answer_choices(step.output_ref)


def _route_choices(prog: StepProgress) -> list[str]:
    """プランの承認ゲートの回答の語（待っているステップの結果の routes）。"""
    waiting = prog.waiting if prog.waiting is not None else {}
    routes = waiting["report"]["routes"] if isinstance(waiting["report"].get("routes"), dict) else {}
    return list(routes)


def choices(m: Move) -> list[str]:
    """待っているステップへの回答の選択肢。承認ゲートは出力の規約の回答の語、プランの承認ゲートはプランの routes。"""
    assert m.step is not None and m.progress is not None
    known = facts.ids(result.ANSWERS)
    listed = _listen_choices(m.step) if invoke.is_listen(m.step) else _route_choices(m.progress)
    return [a for a in listed if a in known]


def _gate_routes(machine_id: str, m: Move) -> dict[str, Any]:
    assert m.stage is not None
    out = {}
    for a in choices(m):
        ask = ("notes", "reason") if a == REQUEST_CHANGES else ("reason",)
        out[a] = _cmd("answer", machine_id, m.stage.name, "--answer", a, ask=ask)
    return out


def _metrics(v: View, m: Move) -> dict[str, Any]:
    out: dict[str, Any] = {"machine_id": v.machine_id, "rev": v.rev, "state": v.whole, "move": m.action}
    if m.stage is not None:
        out["stage"] = m.stage.name
    if m.step is not None:
        out["step"] = m.step.id
    return out


def _failed_report(v: View, m: Move, st: Optional[store.Store] = None) -> dict[str, Any]:
    """失敗した工程の結果。保存先 `st` があり、延長枠切れで止まった工程なら続け方（`metrics.recovery`。#5120）を載せる。"""
    assert m.stage is not None
    p = event_payload(m.event) if m.event is not None else {}
    cause = p["cause"] if isinstance(p.get("cause"), dict) else {}
    kind = causes.kind_of(cause)
    kind = kind if kind is not None and causes.has(kind) else "unknown"
    detail = cause["detail"] if isinstance(cause.get("detail"), str) and cause["detail"] else f"工程 {m.stage.name} が失敗した"
    summary = f"工程 {m.stage.name} が失敗した: {detail}"
    gaps = failed_gaps(cause, p.get("step"), p.get("gaps"))
    extra = {"gaps": gaps} if gaps else {}
    if kind == APPROVAL_STALE:
        routes, nxt = stale_routes(v.machine_id, m.stage.name)
        summary = f"{summary}。routes の retry で工程を流し直す記録を書き、next で承認ゲートから質問し直す"
        return result.stopped(TOOL, kind, detail, summary=summary, metrics=_metrics(v, m), routes=routes, next=nxt)
    rec = recover.recovery_metrics(v, m.stage, m.event, gaps, st) if st is not None and m.event is not None and gaps else None
    metrics = {**_metrics(v, m), **({"recovery": rec} if rec is not None else {})}
    return result.stopped(TOOL, kind, detail, summary=summary, metrics=metrics, routes=failed_routes(v.machine_id, m.stage.name), **extra)


def report(v: View, m: Move, st: Optional[store.Store] = None) -> dict[str, Any]:
    """副作用の無い 1 手の結果（`wait`・`show` と、`next` が流せない手）。`st` は失敗の続け方を読む保存先（`_failed_report`）。"""
    if m.action == Action.DONE:
        summary, left = f"ステートマシン {v.machine_id} は{model.label(v.whole)}", redo.left_workspaces(v)  # 作業が完了させた分もここで返す
        return result.result(TOOL, result.OK, summary, metrics=_metrics(v, m), warnings=left)
    if m.action == Action.FAILED:
        return _failed_report(v, m, st)
    if m.action == Action.COMPLETE:
        summary = "工程はすべて終わり、スプリントの完了が残る。next で完了させる（止まれば next が理由を返す）"
        return result.result(TOOL, result.OK, summary, metrics=_metrics(v, m), next=_cmd("next", v.machine_id))
    assert m.stage is not None
    if m.action == Action.GATE:
        assert m.step is not None
        summary = f"工程 {m.stage.name} のステップ {m.step.id} が回答を待っている"
        return result.result(TOOL, result.GATE, summary, metrics=_metrics(v, m), routes=_gate_routes(v.machine_id, m))
    summary = f"次に流すのは工程 {m.stage.name}（{m.action}）"
    return result.result(TOOL, result.OK, summary, metrics=_metrics(v, m), next=_cmd("next", v.machine_id))


# --- 依存（テストが差し替える） ------------------------------------------------------------


Facts = Callable[[tuple[str, ...], Mapping[str, Any], Path], Mapping[str, bool]]
Launch = Callable[[store.Store, str, Path], Optional[int]]
Invoker = Callable[[invoke.StageRun, Path, Path, Optional[str]], invoke.StageResult]
# プランの差し込みを組んで保存先へ残す（呼び出し・保存先・打った場所）。上げた例外は `invoke.plan_failure` が分ける
Prepare = Callable[[invoke.StageRun, Path, Path], object]


def _invoke(run: invoke.StageRun, cwd: Path, work_dir: Path, answer: Optional[str]) -> invoke.StageResult:
    return invoke.invoke(run, cwd, work_dir, answer)


@dataclass(frozen=True)
class Env:
    """`next`・`work` が使う外との接点。`facts` は工程の条件の語の値、`records` は進捗記録の保存先を作る。"""

    facts: Facts
    launch: Launch = launch_worker
    invoker: Invoker = _invoke
    prepare: Prepare = invoke.prepare_plan
    records: Callable[[Path], RecordsOf] = tracker_records  # 書き先の種類（Issue・PR）ごとの保存先
    sleep: Callable[[float], None] = time.sleep
    ended: Callable[[Any, str], Any] = lambda _conn, _machine_id: None  # スプリントの完了と同じトランザクションで打つ
    # スプリントが計画のレーンの行にあるか（読み手役のステップを済ませる判定。レーンは `ndf.progress.gate.lane_env` が読む）
    in_lane: Callable[[store.Store, str], bool] = lambda _st, _machine_id: False
    # フェーズの境の口（#4050。`run_view.choose_phase`）: 最初の工程の手前（None は計画の外）・全候補が待つとき・書かずに今の待ちを読む
    hold: Callable[[Any, str, stages.StageDef, str, Optional[list[str]]], Any] = lambda _conn, _mid, _s, _phase, _paths: None
    hold_all: Callable[[Any, str, list[Any]], Any] = lambda _conn, _mid, _items: None
    peek: Callable[[Any, str], Any] = lambda _conn, _mid: None
    # 待つ間に変わったファイルを確かめて続ける記録（`next --drift-reviewed`。計画の外では何もしない）
    review_drift: Callable[[Any, str, str], Any] = lambda _conn, _mid, _reason: None
    # 記録した承認を今の対象に照らす口と、読んだ対象を捨てる口（GitHub を読むのは `ndf.progress.gate`）
    standing: approval_decide.StandingOf = approval_decide.unreadable_standing
    # 手で終えたデプロイの回答待ちを終える前に、リリース記録と CD の結果を確かめ直す口（GitHub を読むのは `ndf.progress.gate`）
    confirm: Callable[[View, Mapping[str, Any]], delivery_decide.Verdict] = delivery_decide.unconfirmable
    forget: Callable[[], None] = lambda: None
    # 承認の境界が移る前に、PR の証跡の承認を取り消す口（GitHub へ書くのは `ndf.progress.gate`）
    revoke: Callable[[list[merge_approval.Revocation]], None] = lambda _revocations: None
    # MVV 判定の承認を確定する前に、判定した対象の PR へ承認の証跡を書く口（GitHub へ書くのは `ndf.progress.gate`）。
    # 利用者の却下があって書かなければ、その理由を返す
    mvv_trail: Callable[[Mapping[str, Any]], Optional[approval_decide.Withheld]] = lambda _answered: None
    # 回答を対象と照らす口（作業の排他の中で読んだ記録と、読む回答の事象の番号。回答を読まない最初の手は None）。作業の排他の中で打ち、
    # 待ちへ戻したか繰り上げたら理由を返す
    verify: Callable[[View, Optional[int]], Optional[str]] = lambda _view, _seq: None
    # マージ済みの設計を開き直したかを見るために PR を読む口。無ければ作り直しを決めない
    pull_of: Optional[redo.PullOf] = None
    # 作り直し用のブランチからマージした PR を読む口。無ければマージ済みを記録しない
    pulls_of_head: Optional[redo.PullsOfHead] = None
    # 外のオーガナイザーの下のレーンで、スプリントの PR の作成・マージのステップが終わった時点の今の値と知らせを書く口。警告を返す
    lane_published: Callable[[View, stages.StageDef, stages.StepDef, Mapping[str, Any]], list[str]] = lambda _v, _s, _step, _report: []


def resync(st: store.Store, machine_id: str, cwd: Path, env: Env) -> dict[str, Any]:
    v = read(st, machine_id)
    items, errors = tickets_stage.synced(v, st.root, cwd, env.records)
    implement, stored = design_record.IMPLEMENT_DEFINITION.stem, [e.stored() for e in errors]
    if resync_drafts(v, implement, stored):  # 同期の前に工程「実装」が終わっていて、残した結果が変わる
        append(st, machine_id, lambda now: resync_drafts(now, implement, stored))
    left = [*map(str, errors), *tickets_stage.unwritten(v, cwd)]
    if left:
        return result.stopped(TOOL, "transient", "; ".join(left), items=items, next=_cmd("resync", machine_id))
    return result.result(TOOL, result.OK, f"ステートマシン {machine_id} の進捗記録を揃えた（{len(items)} 件）", items=items)


# --- 手を進める（next と work） ---------------------------------------------------------------


@dataclass
class Drive:
    """1 回の駆動。`inline` が真なら工程をこのプロセスで流し（`work`）、偽なら作業を起動して返す（`next`）。"""

    st: store.Store
    machine_id: str
    cwd: Path
    env: Env
    inline: bool
    warnings: list[str] = field(default_factory=list)
    spec_paths: Optional[list[str]] = None  # 確定仕様化に入る登録（`next --spec-paths`。空は重なりを見ない none）
    drift: Optional[list[str]] = None  # 実装の待ちが解けて始めた行の変わったファイル（待たなかった行は None。結果の metrics.drift）
    scans: dict[Path, Any] = field(default_factory=dict)  # 作業場所 → 移行の計画（1 回の駆動で 1 回だけ読む。#5300）
    launched: bool = False  # この駆動のエントリポイントが背景の完全な削除を起動した（完了がそのロックを待たない。#5300）

    def write(self, *drafts: model.EventDraft) -> None:
        _write(self.st, self.machine_id, *drafts)

    def write_if_unchanged(self, v: View, *drafts: model.EventDraft) -> bool:
        """`v` を読んだ後に事象が増えていないときだけ書き、書いたら真。追記が読み直す記録で照らすので、確かめの読み取りは増えない。"""
        seen = v.events[-1].seq
        return bool(append(self.st, self.machine_id, lambda now: list(drafts) if now.events[-1].seq == seen else []))

    def report(self, v: View, m: Move) -> dict[str, Any]:
        return report(v, m, self.st)

    def proceed(self, v: View, m: Move, summary: str) -> dict[str, Any]:
        return result.result(TOOL, result.OK, summary, metrics=_metrics(v, m), next=_cmd("next", self.machine_id))

    def refuse(self, v: View, m: Move, detail: str) -> None:
        assert m.stage is not None and m.step is not None
        self.write(_failed(m.stage, m.step.id, v.rev, "refused", detail))

    def warn(self, text: str) -> None:
        self.warnings.append(text)

    def synced(self) -> list[SyncFailure]:
        """行を終えた後に進捗記録を書き直す。記録の失敗は工程を止めず警告に載せ、返す。"""
        _, errors = tickets_stage.synced(read(self.st, self.machine_id), self.st.root, self.cwd, self.env.records)
        self.warnings.extend(map(str, errors))
        return errors


def _forced(v: View, stage: str) -> bool:
    """conductor が無効から戻した行は、定義の条件を見ずに流す。"""
    last = None
    for ev in v.row_events(stage):
        if ev.draft.state is not None:
            last = ev.draft.kind
    return last == "enabled"


def _when_off(d: Drive, v: View, s: stages.StageDef) -> Optional[str]:
    """定義の条件の最初の偽の語。全て真・conductor が戻した・設定が有効にした行は None。求められなければ `command.FactUnknown`。"""
    if not s.when or _forced(v, s.name) or stages.enabled_by_project(v.doc["enablement"], s.name):
        return None
    outer = tuple(w for w in s.when if w not in TABLE_FACTS)
    values = {**d.env.facts(outer, v.context(), d.cwd), **{w: TABLE_FACTS[w](v) for w in s.when if w in TABLE_FACTS}}
    off = [w for w in s.when if not values[w]]
    return off[0] if off else None


def _start(d: Drive, v: View, m: Move) -> Optional[dict[str, Any]]:
    """候補のうちフェーズの境で待たない最初の工程を始める（`run_view.choose_phase`）。条件が偽なら無効として飛ばし、入力が欠けるか形が違えば始めずに止まる。"""
    with command.base_refs_once():
        # 条件の判定と差し込みの組み立てが同じ起点を使う。求めるのは 1 回だけにする（#3908 の r2-5）
        got = run_view.choose_phase(d.st, d.machine_id, v, m.candidates, d.env, d.spec_paths)
        d.spec_paths = None if got.refused is None else d.spec_paths  # 登録は境の 1 回で使い切る（後の手へ持ち越さない）
        d.drift = got.drift if got.stage is not None and got.drift is not None else d.drift
        return _start_once(d, v, got.stage) if got.stage is not None else run_view.phase_report(TOOL, _metrics(v, m), got, v.machine_id)


def _start_once(d: Drive, v: View, s: stages.StageDef) -> Optional[dict[str, Any]]:
    """`_start` の本体（起点を 1 回だけ求める範囲の中で打つ）。承認の記録の欠けは作業を起動せず、開始・未了化・失敗を 1 回で書く。"""
    m = Move(Action.START, s)
    try:
        off = _when_off(d, v, s)
    except command.FactUnknown as exc:
        detail = f"工程 {s.name} の{exc}（流すなら disable の後に enable、外すなら disable を打つ）"
        return result.stopped(TOOL, "precondition", detail, metrics=_metrics(v, m))
    if off is not None:
        d.write(model.EventDraft("skipped", ACTOR, s.name, reason=f"条件 {off} が偽", payload={"when": off}, rev=v.rev))
        return None
    rec, stopped = redo.before_stage(d, v, s)
    if stopped is not None:
        return stopped
    lacking = tickets_stage.missing_pr(s, v.context(), d.cwd)
    if lacking is not None:
        return result.stopped(TOOL, "precondition", lacking, metrics=_metrics(v, m))
    prog, entering = start_progress(v, s), tickets_stage.entering(d.cwd)
    try:
        inputs = redo.redirect_inputs(
            rec, invoke.resolve_inputs(s, stages.carried_inputs(s, v.input_context(), {} if prog.redo else prog.done))
        )
    except invoke.StageInputError as exc:
        return result.stopped(TOOL, exc.kind, str(exc), items=exc.items, metrics=_metrics(v, m))
    started = model.EventDraft(
        STARTED, ACTOR, s.name, payload={"inputs": inputs, **({KEEP_STEPS: True} if prog.keep else {}), **entering}, rev=v.rev
    )
    failed = _prepare(d, v, s, prog, inputs)
    if failed is not None and failed["cause"]["kind"] == APPROVAL_STALE and design_record.applies(v.snap, s):
        step = s.steps[0] if prog.redo else prog.next_step(s)
        assert step is not None  # 差し込みを組んで止まるのは、次に流すステップがあるときだけ
        d.write(started, *_step_draft(v, s, step, prog, invoke.StageResult(failed, {})))  # 未了化は実行中の工程にだけ書ける
        return None
    if failed is not None:
        cause, items = failed["cause"], failed["items"] if "items" in failed else []
        wait = cause["retry_after"] if "retry_after" in cause else None
        detail = f"工程 {s.name} の{cause['detail']}"
        return result.stopped(TOOL, cause["kind"], detail, retry_after=wait, items=items, metrics=_metrics(v, m))
    unread = None if d.inline else tickets_port.copies(TOOL, inputs, d.cwd, None)
    if unread is not None:
        return unread
    d.write(started)
    return None if d.inline else _launched(d, v, m)


def _prepare(d: Drive, v: View, s: stages.StageDef, prog: StepProgress, inputs: dict[str, Any]) -> Optional[dict[str, Any]]:
    """試行の始まりに、前の試行の値（`values.json` と課題のコピー）を工程のすべてのステップの保存先から消し（消せなければ
    precondition）、次に流すステップがプランならその差し込みを組んで確かめる（#3908 の決定 2・4）。組めなければ `invoke.plan_failure` の結果、組めれば None。
    次に流すステップは、出力の失敗で初めから流し直す（`redo`）なら最初のステップ、ほかは終わっていない最初のステップである。
    2 つ目以降のプランのステップは前のステップが作った値を差し込みに使うので、ここでは組まず、流すときに `plan_path` が組む。
    """
    try:
        issue_values.clear_values(step_dir(d.st, v, s, st) for st in s.steps)
    except OSError as exc:
        return result.stopped(invoke.PLAN, "precondition", f"前の試行の値を保存先から消せない: {exc}")
    step = s.steps[0] if prog.redo else prog.next_step(s)
    if step is None or invoke.kind_of(step) != invoke.PLAN:
        return None
    answers = StageAnswers(v, s.name)
    run = replace(
        invoke.stage_run(s, step, inputs),
        approved=approved_seen(answers, d.st.root),
        released=_released_reader(answers),
        sprint=units_guard.sprint_plan(v, s, d.st.root),
        generation=prog.generation,
        resets=prog.resets[step.id] if step.id in prog.resets else 0,
    )
    if invoke.template(run.name) is None:
        return None  # テンプレートの無いプランは、流すときの _call_plan が precondition で止める
    try:
        d.env.prepare(run, step_dir(d.st, v, s, step), d.cwd)
    except invoke.PLAN_FAILURES as exc:
        failed = invoke.plan_failure(run.name, exc)
        if failed is None:
            raise
        return failed
    return None


def _launched(d: Drive, v: View, m: Move) -> dict[str, Any]:
    """作業を起動し、排他を持ったまま起動のマーカーを書く。作業が排他を取るまでの間も `is_live` が生きているとみなす。"""
    assert m.stage is not None
    pid = d.env.launch(d.st, d.machine_id, d.cwd)
    if pid is not None:
        mark = launch_path(d.st.root, d.machine_id)
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(json.dumps({"pid": pid}), encoding="utf-8")
    summary = f"工程 {m.stage.name} から流す作業を起動した。承認ゲート・失敗・完了までは wait で待つ"
    return result.result(TOOL, result.OK, summary, metrics=_metrics(v, m), next=_cmd("wait", d.machine_id))


def _complete(d: Drive, v: View) -> dict[str, Any]:
    stopped = redo.return_to_sprint(d, v)
    if stopped is not None:
        return stopped
    # この手の片付けで残ったものは `return_to_sprint` が警告に足した。それより前に残ったものは読んだ記録から引く
    d.warnings.extend(w for w in redo.left_workspaces(v) if w not in d.warnings)
    done = model.EventDraft("completed", ACTOR, None, rev=v.rev)
    append(d.st, d.machine_id, lambda _v: [done], after=lambda conn: d.env.ended(conn, d.machine_id))
    d.synced()
    done = read(d.st, d.machine_id)
    out = result.result(TOOL, result.OK, f"ステートマシン {d.machine_id} を完了にした", metrics=_metrics(done, Move(Action.DONE)))
    docs = command.issue_docs
    return (
        out if docs is None else docs.with_purge(out, d.st, d.cwd, d.machine_id, d.warnings, launched=d.launched)
    )  # 退避した文書の完全な削除（#5300 の決定 5）。同じ駆動で背景に起動した削除は待たない


def _resume(d: Drive, v: View, m: Move) -> Optional[dict[str, Any]]:
    """実行中の行の続き。`next` なら作業を起動し、`work` なら次のステップか工程の終わりを流す。"""
    assert m.stage is not None
    # 開き直しの後ろに残した実行中の工程（`--later keep`）も流す前にマージする。`next` は起動の前に打ち、停止と解き方を返す
    stopped = redo.return_to_sprint(d, v, m.stage, resumed=True) or redo.check_resumed(v, m.stage, d.cwd)
    if stopped is not None:
        return stopped
    if not d.inline:
        return tickets_port.copies(TOOL, v.context(), d.cwd, tickets_stage.entered(v, m.stage.name)) or _launched(d, v, m)
    mark = len(d.warnings)
    if m.step is None:
        _finish_stage(d, v, m.stage)
    else:
        d.write(*_run_step(d, v, m.stage, m.step))
    if decide(read(d.st, d.machine_id)).stage != m.stage:
        _synced_stage(d, m.stage, mark)
    return None


def _synced_stage(d: Drive, s: stages.StageDef, mark: int) -> None:
    """工程を終えた後の同期。打ち直した `units run` が読む工程「実装」だけ、結果を残す（`completion_sync_drafts`）。

    残す前に中断すれば、終了の事象だけが残り、同期を確かめていないと分かる。例外の文は保存せず、警告も残す値から組む。
    """
    before = d.warnings[mark:]
    failed = d.synced()
    if s.id != design_record.IMPLEMENT_DEFINITION.stem:
        return
    stored = [f.stored() for f in failed]
    append(d.st, d.machine_id, lambda v: completion_sync_drafts(v, s.name, before, stored))
    d.warnings[mark:] = [*before, *sync_warnings(d.machine_id, stored)]


Hand = Callable[[Drive, View, Move], Optional[dict[str, Any]]]
# 副作用を持つ手 → 打つ関数（表に無い手は副作用の無い結果 `report` を返す）
_HANDS: dict[Action, Hand] = {
    Action.COMPLETE: lambda d, v, _m: _complete(d, v),
    Action.CONSUME: consume_answer,
    Action.GATE: prior_approval,
    Action.START: _start,
    Action.RESUME: _resume,
}


def play_move(d: Drive, v: View, m: Move) -> Optional[dict[str, Any]]:
    """1 手を打つ。続けて次の手を決めるなら None。"""
    play = _HANDS.get(m.action)
    return play(d, v, m) if play is not None else report(v, m, d.st)


def _compared_move(d: Drive, first: bool) -> tuple[View, Move]:
    """次の 1 手を決める。駆動の最初の手と回答を読む手は、先に `Env.verify` で対象と照らし、記録が変われば決め直す。

    最初の手でも照らすのは、読んだ後でマージの前の承認を待ちへ戻すことがあるためである。"""
    while True:
        v = read(d.st, d.machine_id)
        m = decide(v)
        seq = m.event.seq if m.action == Action.CONSUME and m.event is not None else None
        why = d.env.verify(v, seq) if first or seq is not None else None
        if why is None:
            return v, m
        d.warn(why)
        first = False


def _drive(d: Drive) -> dict[str, Any]:
    first = read(d.st, d.machine_id)
    tickets_stage.require_tickets(d.cwd)
    d.warnings.extend(tickets_stage.write_back(first, d.st.root, d.cwd, d.env.records))  # 前に書けなかったチケットの記録（#5418）
    if not model.is_terminal(first.whole) and places.CONTEXT_CHECKOUT not in first.context():
        # この変更より前のスプリントへチェックアウトの識別を書き足す（#5300）。識別を持つスプリントでは読み直さない
        command.note_checkout(d.st, d.machine_id, d.cwd)
    docs = command.issue_docs
    if docs is not None:  # 前の背景の削除の報告を載せ、続きの必要な片付けを背景で起動する（#5300 の決定 5）
        d.launched = docs.drive_entry(d.st, d.cwd, d.warnings)
    # 1 手ごとに行かステップが 1 つ進む（行ごとに始めと終わり、ステップごとに流すと回答の読み取り）に、最後の完了の 1 手を
    # 足す。手の数はこの数を超えない。工程の無いステートマシン（開発ループの行。#3558）も完了の 1 手で終わる
    for n in range(3 * (len(first.snap.stages) + len(first.snap.steps())) + 1):
        v, m = _compared_move(d, n == 0)
        moved = None if docs is None else docs.migration_move(TOOL, v.context(), m.action, d)
        out = moved or play_move(d, v, m)
        if out is not None:
            d.warnings.extend(tickets_stage.retro_written(read(d.st, d.machine_id), d.st.root, d.cwd))
            return command.with_warnings(run_view.with_drift(out, d.drift), before=d.warnings)
    raise AssertionError("手の数が行とステップの数を超えた")


def advance(
    st: store.Store, machine_id: str, cwd: Path, env: Env, spec_paths: Optional[list[str]] = None, reviewed: Optional[str] = None
) -> dict[str, Any]:
    """`next`: 排他を取り、終わるか待つか作業を起動するまで手を進める（作業が動いていれば `wait`）。引数は `--spec-paths`・`--drift-reviewed`。"""
    if is_live(st, machine_id):
        return units_wait.working_report(machine_id)
    with store.run_lock(st, machine_id):
        migrate_definition(st, machine_id)
        run_view.note_drift_review(st, machine_id, env.review_drift, reviewed)
        return _drive(Drive(st, machine_id, cwd, env, inline=False, spec_paths=spec_paths))


def hand(st: store.Store, v: View) -> Optional[dict[str, Any]]:
    """次に打つ 1 手（`show` が返す。プロセスが落ちた後も同じ）。作業が動いていれば `wait`、終わっていれば無し、ほかは `next`。"""
    if model.is_terminal(v.whole):
        return None
    return _cmd("wait" if is_live(st, v.machine_id) else "next", v.machine_id)


# --- wait ----------------------------------------------------------------------------------


def wait(
    st: store.Store,
    machine_id: str,
    timeout: float | units_wait.WaitFor,
    sleep: Callable[[float], None] = time.sleep,
    *,
    clock: Callable[[], float] = time.monotonic,
    env: Optional[Env] = None,
) -> dict[str, Any]:
    """作業が動いている間だけ待ち、止まったら今の 1 手を返す。上限に当たれば同じ `wait` を打ち直す手を返す。

    動いている工程のステップの単位（工程「実装」）のどれかが conductor へ戻したら、ほかの単位が動いていても待たずに返す。
    数えるのは `units_wait.WaitFor.after`（省けばステートマシンの最後の事象の時刻）より後の止まりだけで、返す `next` の `wait` は
    返した止まりの時刻を `--after` に持つ。止まった単位の項目は、工程へ再開を渡す `ndf progress resume` を持つ。上限で返すときも単位ごとの最新のステップと経過の秒を `items` に載せる（#5230）。
    `clock` は期限を測る単調な時計（テストが `sleep` と組で差し替える）。`env` があればフェーズの境の待ちも返す（#4050）。
    `units_wait.WaitFor.cwd`（打った場所）があれば、作業が書けなかったチケットの記録と片付けを引き継ぐ（`tickets_stage.finished_wait`。#5418）。
    """
    window = timeout if isinstance(timeout, units_wait.WaitFor) else units_wait.WaitFor(timeout)
    interval = limits.value(WAIT_POLL, "interval")
    deadline = clock() + window.seconds
    # 工程を打ち直す前の作業で止まった単位を数えないように、既定はステートマシンの最後の事象より後の止まりだけを読む
    absorbed = functools.partial(_absorbed, deadline=deadline, clock=clock, sleep=sleep, interval=interval)
    after = window.after if window.after is not None else absorbed(lambda d: read(st, machine_id, d)).events[-1].at.timestamp()
    units = units_wait.UnitsWatch(lambda: units_wait.current_root(work_root(st.root, machine_id)), after)
    while is_live(st, machine_id):
        back = units.poll()
        if back:
            return units_wait.returned_report(machine_id, units.units, back)
        if clock() >= deadline:
            detail = f"ステートマシン {machine_id} を流す作業がまだ動いている（{window.seconds:g} 秒待った）"
            items = units_wait.unit_rows(units.units, machine_id, window.after)
            return result.stopped(TOOL, "wait_timeout", detail, items=items, next=units_wait.wait_command(machine_id, window.after))
        sleep(interval)
    v = absorbed(lambda d: read(st, machine_id, d))
    m = decide(v)
    held = absorbed(lambda d: run_view.peek_phase(st, v, m.stage if m.action == Action.START else None, env, d))
    out = run_view.phase_report(TOOL, _metrics(v, m), held, v.machine_id) if held is not None else report(v, m, st)
    return tickets_stage.finished_wait(out, v, st, window.cwd, env.records if env is not None else tracker_records)


T = TypeVar("T")


def _absorbed(
    call: Callable[[float], T], *, deadline: float, clock: Callable[[], float], sleep: Callable[[float], None], interval: float
) -> T:
    """待ちの中の読み `call(読みの期限)` を、待ちの期限の前に受けた混雑（`StoreBusy`）の間だけ間隔を置いて読み直す（#5550 の決定 2）。"""
    while True:
        got = store.read_or_defer(call, deadline, clock)
        if not isinstance(got, store.Deferred):
            return got
        sleep(min(interval, max(0.0, deadline - clock())))


# --- answer --------------------------------------------------------------------------------


def answer_draft(v: View, stage: str, value: str, reason: str, text: Optional[str], extra: Mapping[str, Any]) -> model.EventDraft:
    """待っているステップへの回答の事象。待っていない行・選択肢に無い回答・承認ゲートへの質問の id（`gate_id`）を持たない
    回答（3364-2）は断る。`extra` は payload へ足す（`by` は回答した者で、payload に残す）。

    事象の書き手は回答した者と分ける: 回答した者（`human:<名前>`・`service:<主体>` など）は事象 `answered` の書き手の表に無く、
    回答を書くのは `ndf progress` / `ndf answer` を打つ conductor だからである（organizer が回答したときだけ organizer）。"""
    m = decide(v)
    if m.action != Action.GATE or m.stage is None or m.stage.name != stage or m.step is None:
        raise model.Refused(f"工程 {stage} は回答を待っていない")
    if invoke.is_listen(m.step) and "gate_id" not in extra:
        raise model.Refused(f"工程 {stage} は承認ゲートで、回答は ndf answer で質問の id と見た対象を添える（next の routes）")
    allowed = choices(m)
    if value not in allowed:
        raise model.Refused(f"工程 {stage} の回答は {', '.join(allowed)} のどれか（渡された値 {value}）")
    return answered_event(v, stage, m.step, reason, {"answer": value, "notes": text, **extra})


def answered_event(v: View, stage: str, step: stages.StepDef, reason: str, answered: Mapping[str, Any]) -> model.EventDraft:
    """ステップ `step` への回答の事象の下書き（待っているかは呼び手が確かめる）。`answered` は回答の語と指摘を持つ payload。"""
    payload = {**answered, "step": step.id, "kind": invoke.kind_of(step)}
    writer = ORGANIZER if "by" in answered and answered["by"] == ORGANIZER else CONDUCTOR
    return model.EventDraft(ANSWERED, writer, stage, reason=reason, payload=payload, rev=v.rev)


def answer(st: store.Store, machine_id: str, stage: str, value: str, reason: str, notes: Optional[Path]) -> dict[str, Any]:
    """待っているステップへの回答を事象 `answered` で残す（`answer_draft`）。"""
    text, extra = notes_text(value, notes), ({"notes_path": str(notes)} if notes is not None else {})
    seqs = append(st, machine_id, lambda v: [answer_draft(v, stage, value, reason, text, extra)])
    summary = f"工程 {stage} へ回答 {value} を書いた。続きは next で流す"
    return result.result(TOOL, result.OK, summary, metrics={"machine_id": machine_id, "seqs": seqs}, next=_cmd("next", machine_id))


# --- work（next が起動する作業） ----------------------------------------------------------------


def _failed_with(
    s: stages.StageDef, step: Optional[str], rev: int, cause: dict[str, Any], gaps: Sequence[Mapping[str, Any]] = ()
) -> model.EventDraft:
    """行を失敗にする事象の下書き（停止理由と、止まったステップ。欠けがあれば `gaps` へ載せる）。"""
    payload: dict[str, Any] = {"cause": cause, "step": step}
    if gaps:
        payload["gaps"] = [dict(g) for g in gaps]
    return model.EventDraft(FAILED, ACTOR, s.name, payload=payload, rev=rev)


def _failed(s: stages.StageDef, step: Optional[str], rev: int, kind: str, detail: str) -> model.EventDraft:
    return _failed_with(s, step, rev, causes.cause(kind, detail))


def _step_draft(v: View, s: stages.StageDef, step: stages.StepDef, prog: StepProgress, res: invoke.StageResult) -> list[model.EventDraft]:
    """ステップの結果を事象にする。終われば出力の規約で照らし、承認ゲートで止まれば待ちを残し、止まれば失敗にする。

    出力の規約は終わった結果（ok）だけに当てる。承認ゲートの待ちの結果は出力を持たないためである。読み手役のステップが
    文書を直して `outputs.review_again` を返したら、続けて設計のレビューから流し直す事象を足す（`review_again_drafts`。#4446）。
    """
    if res.status == result.STOPPED:
        cause = res.cause if res.cause is not None else causes.cause("unknown", "作業が理由なく止まった")
        # 未了に戻す事象は実行中の行にしか書けないので、失敗の事象より先に置く
        why = f"ステップ {step.id} が {APPROVAL_STALE} で止まったので、レビューから流し直す"
        back = design_record.stale_step_drafts(v, s, step.id, causes.kind_of(cause), why)
        gaps = res.report.get("gaps") if causes.kind_of(cause) == "incomplete" else None
        return [*back, _failed_with(s, step.id, v.rev, cause, failed_gaps(cause, step.id, gaps))]
    errs = definition.validate_io(step.output_ref, res.report) if step.output_ref and res.status == result.OK else []
    if errs:
        return [_failed(s, step.id, v.rev, "bad_report", _step_gap_detail(step, res.report, errs))]
    status = FINISHED if res.status == result.OK else "waiting"
    payload = {"step": step.id, "status": status, "report": res.report, "generation": prog.generation, "warnings": list(res.warnings)}
    done = step_event(v, s.name, payload)
    again = review_again_drafts(v, s, step.gate, res.report) if status == FINISHED and step.kind == stages.READING_KIND else []
    return [done, *again]


def _step_gap_detail(step: stages.StepDef, report: Mapping[str, Any], errs: list[str]) -> str:
    """ステップの出力が規約に合わない失敗の理由。承認の回答を経た結果（`metrics.waited`）なら、規約が必須とするキーのうち
    結果に無い名前と、判断を求めたステップの要約と、次の操作を示す（#4513）。ほかは今の文。"""
    ref = step.output_ref

    def missing() -> list[str]:
        outputs = result.outputs_of(report)
        return [n for n in definition.required_outputs(ref) if n not in outputs] if ref else []

    return definition.gap_failure_detail([report], missing, f"ステップ {step.id} の出力が規約に合わない: {'; '.join(errs)}")


def _reading_skipped(d: Drive, v: View, s: stages.StageDef, step: stages.StepDef, prog: StepProgress) -> Optional[list[model.EventDraft]]:
    """読み手役のステップを打たずに済ませるなら、済ませた記録の事象。打つなら None（`model.reading_skip`）。"""
    gate = next((st for st in s.steps if st.kind == stages.GATE_KIND and st.gate == step.gate), None)
    # 承認でない回答が残る承認ゲートは人へ問うので、読み手役を打つ
    objected = approval_decide.objection_remains(v.stage_events(s.name), step.gate)
    waiting_gate = gate is not None and (gate.id in prog.held or objected)
    in_lane = step.gate == model.release_gate() and d.env.in_lane(d.st, v.machine_id)
    # 読み手役が文書を直すと承認した対象が変わるので、有効な先の承認がある設計では打たない
    approved = step.gate == approval_decide.DESIGN_GATE and gate is not None and standing_approval(d, v, s, gate) is not None
    if not approved and not model.reading_skip(prog.done, s.before(step.id), step.gate, waiting_gate, in_lane):
        return None
    why = "計画のレーンの行にあるスプリントなので" if in_lane else "直前の MVV 判定が承認ゲートを省くので"
    why = "同じ対象の承認が記録されているので" if approved else why
    rep = result.result(TOOL, result.OK, f"{why}、読み手役のステップ {step.id} を打たずに済ませた")
    payload = {"step": step.id, "status": FINISHED, "report": rep, "generation": prog.generation, "warnings": []}
    return [step_event(v, s.name, payload)]


def step_dir(st: store.Store, v: View, s: stages.StageDef, step: stages.StepDef) -> Path:
    """ステップのプランの実行の保存先。`_start`・`_run_step`・`wait` が同じ世代の同じ保存先を得る。"""
    return work_root(st.root, v.machine_id) / s.id / step_location(step.id, step_progress(v, s.name))


def _released_reader(answers: StageAnswers) -> Callable[[], Optional[Recorded]]:
    """記録済みの値を初回の呼び出しで 1 回だけ求める関数（リリースの識別子を使うプランだけが呼ぶ。呼ばれるまで履歴をたどらない）。"""
    return functools.cache(lambda: released_answer(answers))


def _run_step(d: Drive, v: View, s: stages.StageDef, step: stages.StepDef) -> list[model.EventDraft]:
    """ステップを 1 つ呼ぶ。打ち直しで直る止まりは方針どおりに打ち直す（SF8）。読み手役のステップは済ませるかを先に決める（#4446）。"""
    prog = step_progress(v, s.name)
    skipped = _reading_skipped(d, v, s, step, prog) if step.kind == stages.READING_KIND else None
    if skipped is not None:
        return skipped
    rec = redo.for_stage(v, s)
    try:
        inputs = redo.redirect_inputs(rec, invoke.resolve_inputs(s, stages.carried_inputs(s, v.input_context(), prog.done)))
    except invoke.StageInputError as exc:
        return [_failed(s, step.id, v.rev, exc.kind, str(exc))]
    answers = StageAnswers(v, s.name)
    approved = approved_seen(answers, d.st.root)
    run = invoke.stage_run(s, step, inputs)
    resets = prog.resets[step.id] if step.id in prog.resets else 0
    run = replace(run, notes=prog.notes, retries=prog.retries, approved=approved, generation=prog.generation, resets=resets)
    run = judging_run(s, step, prog, run)
    run = replace(run, sprint=units_guard.sprint_plan(v, s, d.st.root), since=tickets_stage.entered(v, s.name))
    if run.kind == invoke.SCRIPT:
        run = replace(run, env_extra={"NDF_MACHINE_ID": v.machine_id})
    if invoke.kind_of(step) == invoke.PLAN:
        run = replace(run, released=_released_reader(answers))
    waited = prog.waiting is not None and prog.waiting["step"] == step.id
    ans = prog.answer_value() if waited else None
    work_dir = step_dir(d.st, v, s, step)
    units_wait.mark_current(work_root(d.st.root, v.machine_id), work_dir)  # `wait`・`resume` が今のステップの単位を読む目印
    if step.kind == stages.READING_KIND:
        work_dir.mkdir(parents=True, exist_ok=True)
        run = reading_run(v, s, step, run, work_dir)
    run = approval_decide.kept_by_objection(v, s, step, run)
    res = invoke.retrying(lambda again: d.env.invoker(replace(run, again=again), d.cwd, work_dir, ans), d.env.sleep)
    d.env.forget()  # 流したステップは PR へ push しうるので、次は対象を読み直してから比べる
    if step.kind == "merge" and res.status == result.OK:
        d.warnings.extend(redo.note_merged(d.st, v, rec, d.env.pulls_of_head))
    if res.status == result.OK:
        d.warnings.extend(d.env.lane_published(v, s, step, res.report))
    return _step_draft(v, s, step, prog, res)


def _finish_stage(d: Drive, v: View, s: stages.StageDef) -> None:
    """全ステップが終わった工程の出力を工程の出力の規約で照らし、合えば出力を文脈へ書いて終了のマーカーを付ける。

    `finish` と同じく `requirements_stage.checked_output` を通す（要求の工程は要求仕様書を読み、パスと SHA-256 の組にして書く）。"""
    out, merged = stage_output(s, step_progress(v, s.name))
    issues = v.context()["issues"] if s.name == requirements_stage.STAGE else ()
    out, errs, gaps = requirements_stage.checked_output(s, out, d.cwd, issues)
    merged = {**merged, **(out["outputs"] if "outputs" in out else {})}
    if errs:
        why = f"工程 {s.name} の出力が規約に合わない: {'; '.join(errs)}"
        d.write(_failed(s, None, v.rev, "bad_report", definition.gap_failure_detail(out["steps"], lambda: [k for k, _ in gaps], why)))
        return
    gap = tickets_stage.retro_gap(s, merged, v.context(), d.cwd)
    if gap is not None:
        d.write(_failed(s, None, v.rev, "bad_report", gap))
        return
    draft, warnings = stages.outputs_draft(s, v.rev, merged, ACTOR)
    done = model.EventDraft(FINISHED, ACTOR, s.name, reason=out["summary"], payload={"steps": len(out["steps"])}, rev=v.rev)
    d.write(*([draft] if draft is not None else []), done)
    d.warnings.extend(warnings)


def _work_lock(stack: ExitStack, st: store.Store, machine_id: str, sleep: Callable[[float], None]) -> bool:
    """作業の排他を取る。起動した `next` が放すまで待ち、待ちの上限までに取れなければ偽（ほかの作業が流している）。"""
    interval = limits.value(LOCK_POLL, "interval")
    for _ in range(max(1, int(limits.value(WAIT_POLL, "interval") / interval))):
        try:
            stack.enter_context(store.run_lock(st, machine_id))
        except model.Refused:
            sleep(interval)
        else:
            return True
    return False


def work(st: store.Store, machine_id: str, cwd: Path, env: Env) -> dict[str, Any]:
    """工程を順に流す。回答を待つステップ・失敗・ステートマシンの終わりで抜ける。"""
    with ExitStack() as stack:
        locked = _work_lock(stack, st, machine_id, env.sleep)
        launch_path(st.root, machine_id).unlink(missing_ok=True)  # 排他を取った（か、ほかの作業が持つ）ので起動のマーカーは要らない
        if not locked:
            return result.result(
                TOOL, result.OK, f"ステートマシン {machine_id} はほかの作業が流している", metrics={"machine_id": machine_id}
            )
        return _drive(Drive(st, machine_id, cwd, env, inline=True))
    raise AssertionError("到達しない")


# --- サブコマンド ndf progress のエントリポイント ----------------------------------------------------------------


def _cmd_next(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    return advance(st, a.machine_id, cwd, a.env, run_view.spec_paths_arg(a.spec_paths), a.drift_reviewed)


def _cmd_wait(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    return wait(st, a.machine_id, units_wait.WaitFor(a.timeout, a.after, cwd), env=a.env)


def _cmd_resume(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    """目印（今のステップの単位の根と、それを書いた作業）と工程の稼働を読み、リクエストを書いた後は目印（書いた作業が動いているかも
    含む）と起動の ID（`units_wait.request_resume`）だけで同じ起動かを照らす（工程の稼働の排他 `is_live` は取り直さない）。"""
    root = work_root(st.root, a.machine_id)
    marker, live = units_wait.current_marker(root), is_live(st, a.machine_id)

    def same() -> bool:
        return units_wait.current_marker(root) == marker

    target = units_wait.Target(a.machine_id, marker.root if marker is not None else None, live, same)
    return units_wait.request_resume(target, a.unit, a.stopped_at, a.after)


def _cmd_answer(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    return answer(st, a.machine_id, a.stage, a.answer, a.reason, Path(a.notes) if a.notes else None)


def _cmd_resync(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    return resync(st, a.machine_id, cwd, a.env)


def _cmd_work(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    return work(st, a.machine_id, cwd, a.env)


def _cmd_show(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """ステートマシンの表示に、次に打つ 1 手（`next`）を足す。プロセスが落ちた後もこの 1 手で続けられる（3366-1）。"""
    out = command.COMMANDS["show"](a, cwd, st)
    held = hand(st, read(st, a.machine_id))
    if held is not None:
        out["next"] = held
    return out


# サブコマンドの名前 → 受ける関数（名前は関数の `_cmd_<サブコマンド>` から引く）
COMMANDS: dict[str, command.Command] = {
    fn.__name__.removeprefix("_cmd_"): fn for fn in (_cmd_next, _cmd_wait, _cmd_resume, _cmd_answer, _cmd_resync, _cmd_work, _cmd_show)
}


def add_driving(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """next・wait・resume・resync の引数。受ける `parser` と、規約の生成の入力の `command.parser` が同じ定義を使う。"""
    for name, text in (("next", "次の工程を流す"), ("wait", "工程を流す作業の終わりを待つ"), ("resync", "進捗記録を揃え直す")):
        sub.add_parser(name, help=text).add_argument("machine_id")
    sub.choices["wait"].add_argument("--timeout", type=float, default=plan_cli.wait_default_seconds(), help="待つ秒数の上限")
    units_wait.add_arguments(sub)
    run_view.add_spec_paths(sub.choices["next"])
    run_view.add_drift_reviewed(sub.choices["next"])


def parser() -> argparse.ArgumentParser:
    """工程を流すサブコマンド（next・wait・answer・resync・work）と、次の 1 手を足した show の引数。"""
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} {TOOL}", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    add_driving(sub)
    for name, text in (("work", "工程を流す作業（next が起動する）"), ("show", "ステートマシンを表示する")):
        sub.add_parser(name, help=text).add_argument("machine_id")
    ans = sub.add_parser("answer", help="回答を待つ工程へ回答を書く")
    command.add_stage_target(ans)
    ans.add_argument("--answer", required=True, choices=facts.ids(result.ANSWERS))
    ans.add_argument("--notes", help="変更要求（request_changes）の指摘ファイル")
    command.add_cwd(sub.choices.values())
    return ap


def main(argv: list[str]) -> int:
    """サブコマンド `ndf progress`。工程を流すサブコマンドはここで受け、ほか（new・disable など）は `command` へ渡す。"""
    if not argv or argv[0] not in COMMANDS:
        return command.main(argv)
    env = Env(facts=command.facts_of)
    return command.run_main(parser(), lambda a, cwd: command.with_store(cwd, COMMANDS[a.action], with_env(a, env)), argv)


def with_env(a: argparse.Namespace, env: Env) -> argparse.Namespace:
    """サブコマンドの引数に外との接点 `env` を足す（エントリポイントの `ndf.progress.gate` は包んだ `Env` を渡す）。"""
    return argparse.Namespace(**vars(a), env=env)
