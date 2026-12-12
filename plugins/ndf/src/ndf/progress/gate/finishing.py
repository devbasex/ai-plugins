"""サブコマンド `ndf progress` の、工程を手で扱う `finish`・`check`・`retry`・`recover`・`question`・`request-status`
（`ndf.progress.command` から分けた）。

引数の形は `command.parser` が持つ。`main` はこれらを受け、ほかのサブコマンドは `command` へ渡す。
"""

from __future__ import annotations

import argparse
import functools
import os
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result
from ndf.contracts.worker_kinds import PRODUCT_VERSION, Recorded
from ndf.core import merge_approval
from ndf.progress import (
    approval_decide,
    carry,
    command,
    definition,
    delivery_decide,
    design_record,
    invoke,
    lane,
    model,
    plan,
    recover,
    redo,
    reopening,
    requirements_stage,
    run,
    run_failed,
    stages,
    store,
)
from ndf.progress.gate import delivery_check, records, requests
from ndf.progress.gate.answering import github_observe, reopened_items, shared_hub
from ndf.progress.gate.asking import (
    busy_result,
    check_stage_pr,
    gate_result,
    gate_stage,
    off_wait_question,
    pr_url,
    question,
    showing,
)
from ndf.progress.gate.rechecking import standing
from ndf.progress.gate.targets import TargetReader
from ndf.progress.run_view import (
    DEPLOY_STAGE_ID,
    FINISH_HELD,
    NO_RELEASE,
    NO_RELEASE_REASON,
    RECORD_PR,
    RELEASE_BUNDLE,
    REOPENED,
    StageAnswers,
    reopen_warnings,
    no_release_disables,
    released_answer,
    released_bundle,
    work_root,
)
from ndf.progress.records import github_records, sync_records
from ndf.progress.recover import held

# 手で終える操作が MVV 判定のステップを打つ口。テストは差し替える
judge_invoker: run.Invoker = invoke.invoke


@dataclass
class _Judgement:
    """手で終える工程の MVV 判定。追記の打ち直しでは打ち直さない（`done` が真なら `report` を使う）。"""

    done: bool = False
    report: Optional[dict[str, Any]] = None
    warnings: tuple[str, ...] = ()


def revoker(get_hub: Callable[[], GitHub], not_done: str) -> reopening.Revoke:
    """承認の取り消しを PR へ書き、マージキューから外す口。どちらかができなければ `model.Refused`（`not_done` は記録しないこと）。"""

    def revoke(revocations: list[merge_approval.Revocation]) -> None:
        if not revocations:
            return
        try:
            hub = get_hub()
            merge_approval.write_revocations(hub, revocations, hub.viewer())
        except (merge_approval.TrailError, GitHubError, GitError) as exc:
            numbers = "・".join(f"#{n}" for n in sorted({r.target.number for r in revocations}))
            raise model.Refused(f"PR {numbers} の承認の取り消しとマージキューからの取り外しを終えられないので、{not_done}: {exc}") from None

    return revoke


def pull_reader(get_hub: Callable[[], GitHub]) -> redo.PullOf:
    """作り直しの要否を決めるときに PR を読む口（無ければ None）。"""
    return lambda number: get_hub().pulls([number]).get(number)


def head_pulls_reader(get_hub: Callable[[], GitHub]) -> redo.PullsOfHead:
    """作り直し用のブランチからマージした PR を確かめるときに、head のブランチの PR を読む口。"""
    return lambda branch: get_hub().pulls_by_head([branch])[branch]


def _retry_refusal(machine_id: str, stage: str, state: str, later: Optional[str], by_hand: bool = False) -> Optional[str]:
    """`retry` を断る理由と、代わりに打てるコマンド。打てるなら None。失敗の工程は `--later` なし、終了と手で終えた
    回答待ち（`by_hand`）の工程は必須。"""
    base = f"ndf progress retry {machine_id} {stage} --reason <理由>"
    if state == "failed":
        return f"失敗した工程 {stage} は --later を受けない。{base} を打つ" if later else None
    if state == run.FINISHED or by_hand:
        what = "手で終えた回答待ちの" if by_hand else "終了した"
        return None if later else f"{what}工程 {stage} は後ろの扱いを指定する。{base} --later reopen か --later keep を打つ"
    others = {
        "pending": f"ndf progress next {machine_id} で流す",
        "running": f"ndf progress wait {machine_id} で待つか、承認ゲートの回答を ndf answer で記録する",
        command.TOGGLE_KINDS["disable"]: f"ndf progress enable {machine_id} {stage} --reason <理由> で有効に戻す",
    }
    other = others[state] if state in others else f"ndf progress show {machine_id} で状態を確かめる"
    return f"工程 {stage} は{model.label(state)}で、retry を打てるのは失敗と終了の工程。{other}"


def _reopen_stage(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """終了した工程を開き直し、進捗記録を書き直す。PR の承認の取り消しとリクエストの取り下げは、DB の追記より先に行う。

    読み取りから追記までは、回答と共有する排他（`store.approval_lock`）の中で行う。"""
    with store.approval_lock(st, a.machine_id):
        planned, seqs = _append_reopen(a, st, revoker(shared_hub(cwd), "開き直さない"))
    _, errors = sync_records(run.read(st, a.machine_id), cwd, github_records)
    unsynced = [f"{e}（{run_failed.shell(run_failed.cmd('resync', a.machine_id, '--cwd', str(cwd)))} で揃える）" for e in errors]
    return command.with_warnings(_reopened_result(a, planned, seqs), after=[*planned.warnings, *unsynced])


def _append_reopen(a: argparse.Namespace, st: store.Store, revoke: reopening.Revoke) -> tuple[reopening.Reopen, list[int]]:
    """承認を取り消し、出したリクエストを取り下げてから、開き直しを追記する。追記がぶつかって打ち直すときは、取り消す対象と
    取り下げる記録が変わった場合だけ、もう一度行う。

    返す警告（取り下げなかった質問の ID・ファイルの場所・理由など）は、指定の工程の事象 `reopened` の payload の `warnings` にも
    残す。結果を受け取れなかった再送（`_replayed_reopen`・`recover`）が、同じ警告を記録から返すためである。"""
    attempts = command.append_attempts()
    revoked: list[merge_approval.Revocation] = []
    withdrawn: list[requests.Issued] = []
    left: list[str] = []
    for attempt in range(1, attempts + 1):
        v = run.read(st, a.machine_id)
        planned = reopening.plan_reopen(v, a.stage, later=a.later, reason=a.reason, trigger=_trigger(a))
        if planned.revoke != revoked:
            reopening.revoke_approvals(planned, revoke)
            revoked = planned.revoke
        records = requests.issued(v, [stage for stage, _ in planned.gates])
        if records != withdrawn:
            left, withdrawn = requests.withdraw_files(records), records
        # ファイルの探索は、DB の書き込みの排他を延ばさないようにトランザクションの前に済ませる
        candidates = requests.unrecorded_candidates(v, planned.gates, st.root, os.environ)
        try:
            with store.transaction(st) as conn:
                found = requests.plan_requests(conn, a.machine_id, planned.gates)
                known = [str(r.body.get("id")) for r in found[1]]
                extra = [*left, *requests.unrecorded_warnings(candidates, known)]
                drafts = _with_warnings(planned.drafts, a.stage, [*planned.warnings, *extra])
                seqs = store.append_events(conn, a.machine_id, drafts, v.events[-1].seq)
                requests.close_plan_requests(conn, v, planned.gates, found)
            planned.warnings.extend(extra)
            return planned, seqs
        except store.Conflict:
            if attempt == attempts:
                raise
    raise AssertionError("到達しない")


def _with_warnings(drafts: list[model.EventDraft], stage: str, warnings: list[str]) -> list[model.EventDraft]:
    """工程 `stage` の事象 `reopened` の payload に、開き直しの結果で返す警告を足す。"""
    return [
        replace(d, payload={**d.payload, "warnings": warnings})
        if d.kind == REOPENED and d.row_key == stage and d.payload is not None
        else d
        for d in drafts
    ]


def _trigger(a: argparse.Namespace) -> dict[str, str]:
    """開き直しの事象に残すきっかけ。指定した工程は、送り直しの判定に使う。"""
    return {"by": "retry", "stage": a.stage}


def _reopened_result(a: argparse.Namespace, planned: reopening.Reopen, seqs: list[int], note: str = "") -> dict[str, Any]:
    summary = f"ステートマシン {a.machine_id} の工程を開き直した: {'・'.join(planned.stages)}。続きは ndf progress next で流す{note}"
    return result.result(
        command.TOOL,
        result.OK,
        summary,
        items=reopened_items(planned.stages),
        metrics={"machine_id": a.machine_id, "seqs": seqs},
        next=result.command(command.TOOL, "next", a.machine_id),
    )


def _replayed_reopen(a: argparse.Namespace, v: run.View) -> Optional[dict[str, Any]]:
    """確定した開き直しの送り直しなら、書かず GitHub へ要求も送らずに初回と同じ結果を返す。違えば None。

    送り直しと扱うのは、同じ工程・理由・後ろの扱いの開き直しがあり、開き直した工程にその後の記録が無いときである。"""
    batch = reopening.committed_reopen(v, trigger=_trigger(a), later=a.later, reason=a.reason)
    if not batch:
        return None
    before = replace(v, events=[ev for ev in v.events if ev.seq < batch[0].seq])
    planned = reopening.plan_reopen(before, a.stage, later=a.later, reason=a.reason, trigger=_trigger(a))
    note = f"（開き直しは記録済み。進捗記録が古ければ {run_failed.shell(run_failed.cmd('resync', a.machine_id))} で揃える）"
    out = _reopened_result(a, planned, [ev.seq for ev in batch], note)
    # 警告を残していない開き直し（警告を残す前のバージョンの記録）は、開き直しの前の記録から組み直した警告を返す
    held = reopen_warnings(batch, a.stage)
    return command.with_warnings(out, after=planned.warnings if held is None else held)


def _cmd_retry(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """失敗の工程は事象 `retry` を書く（済んだステップを残す）。終了の工程は `--later` に従って開き直す。

    確定した開き直しの送り直し（`_replayed_reopen`）は書かないので、作業の排他を取れなくても受ける。"""
    if not a.reason.strip():
        raise model.Refused("retry には理由が要る（--reason <理由>）")
    with ExitStack() as stack:
        try:
            stack.enter_context(reopening.work_stopped(st, a.machine_id))
        except model.Refused:
            # 開き直しの直後に起動した作業が排他を持つ場合。履歴を読み足すのは、排他を取れないときだけにする
            replayed = _replayed_reopen(a, run.read(st, a.machine_id)) if a.later else None
            if replayed is None:
                raise
            return replayed
        return _retry_stopped(a, cwd, st)


def _retry_stopped(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """作業の排他を取った後の `retry`。送り直しは、排他を取るまでの間に確定した開き直しも含めて、ここで読んだ記録で見分ける。"""
    v = run.read(st, a.machine_id)
    replayed = _replayed_reopen(a, v) if a.later else None
    if replayed is not None:
        return replayed
    v.snap.stage(a.stage)  # 工程の無い名前はここで断る
    state = v.rows[a.stage].state
    by_hand = state == "running" and run.step_progress(v, a.stage).held_finish is not None
    refused = _retry_refusal(a.machine_id, a.stage, state, a.later, by_hand)
    if refused is not None:
        whole = f"ステートマシンは{model.label(v.whole)}。" if model.is_terminal(v.whole) else ""
        raise model.Refused(whole + refused)
    if state == "failed":
        return carry.retry_failed(a, st)
    if a.carry:
        raise model.Refused("--carry は失敗した工程の打ち直しにだけ指定できる")
    return _reopen_stage(a, cwd, st)


class _StageOutput(NamedTuple):
    """`finish` と `check` が読んだ工程の出力。`outputs` は手で書いた `outputs` から NDF が作るキーを除いた値で、
    `generated` は除いたキー（承認ゲートを持つ工程だけ）。`created` は作成の時点の文脈（要求の工程の打ち直しが読む。#4735）。"""

    stage: stages.StageDef
    errors: list[str]
    missing: list[tuple[str, Optional[str]]]
    outputs: Mapping[str, Any]
    generated: list[str]
    created: Mapping[str, Any]


def _read_stage_output(a: argparse.Namespace, cwd: Path, st: store.Store) -> _StageOutput:
    """`finish` と `check` の共通の前半。出力を読み、工程の定義を引き、`requirements_stage.checked_output` で規約と突き合わせる。

    承認ゲートを持つ工程の出力は、NDF が作るキー（`definition.generated_outputs`）を求めず、書かれていれば使わない。
    要求の工程の要求仕様書はメインディレクトリから読み、パスと SHA-256 の組にする（#4735）。"""
    output = command.read_json(Path(a.output))
    with store.transaction(st) as conn:
        current = command.read_current(conn, a.machine_id)
    stage = current.snapshot.stage(a.stage)
    if (a.no_release or a.record_pr is not None) and stage.id != DEPLOY_STAGE_ID:
        raise model.Refused(f"--record-pr と --no-release はデプロイの工程だけで指定できる（{a.stage} はデプロイの工程でない）")
    issues = command.machine_context(current)["issues"] if stage.name == requirements_stage.STAGE else ()
    checked, errs, missing = requirements_stage.checked_output(
        stage, output, cwd, issues, handwritten=bool(stage.gates), no_release=a.no_release
    )
    outputs = checked["outputs"] if not errs and "outputs" in checked else {}
    made = definition.generated_outputs(stage.id) if stage.gates else ()
    generated = [k for k in made if k in outputs]
    kept = {k: v for k, v in outputs.items() if k not in generated}
    return _StageOutput(stage, errs, missing, kept, generated, current.raw["context"])


def _generated_warnings(read: _StageOutput) -> list[str]:
    return [f"工程 {read.stage.name} の {k} は NDF が作るので、手で書いた値は使わない" for k in read.generated]


def _release_facts(a: argparse.Namespace, v: run.View, read: _StageOutput, cwd: Path, reader: TargetReader) -> dict[str, Any]:
    """手で終えるデプロイの工程のリリース記録と CD の結果を確かめ、事象に残す値を返す。ほかの工程は空。

    条件に合わなければ `model.Refused`、読めなければ `delivery_decide.Unreadable`。承認の有無は問わない（#4520）。"""
    if read.stage.id != DEPLOY_STAGE_ID:
        return {}
    # まとめの PR で入った根拠（`release_bundle`）は、この工程のリリース承認ゲートが記録した回答からだけ取る。手で書いた出力や
    # 前の改訂の文脈の値で差し替えると、反映を確かめていないバージョンを済んだと記録できる（#5119）
    context = {k: val for k, val in {**v.context(), **read.outputs}.items() if k != RELEASE_BUNDLE}
    answers = StageAnswers(v, read.stage.name)
    if (bundle := released_bundle(answers)) is not None:
        context[RELEASE_BUNDLE] = bundle
        _same_bundle_version(a.stage, read.outputs, released_answer(answers))
    record_pr = a.record_pr if a.record_pr is not None else delivery_check.default_record_pr(context)
    asked = delivery_check.Asked(record_pr, a.no_release, delivery_check.stage_reopened_time(v, a.stage))
    got = delivery_check.check(shared_hub(cwd), cwd, context, asked, reader)
    if not got.ok:
        raise model.Refused(f"工程 {a.stage} を終えられない: {got.why}（読んだ PR #{record_pr}。別の PR は --record-pr <番号>）")
    facts: dict[str, Any] = {} if record_pr is None else {RECORD_PR: record_pr}
    if a.no_release:
        facts.update({NO_RELEASE: True, NO_RELEASE_REASON: got.no_release_reason})
    if got.cd_result is not None:
        facts["cd_result"] = got.cd_result
    return facts


def _same_bundle_version(stage: str, outputs: Mapping[str, Any], recorded: Optional[Recorded]) -> None:
    """まとめの PR の反映を根拠に終えるとき、手で書いた `product_version` が承認ゲートの記録したバージョンと同じかを確かめる。

    まとめの PR にはリリース記録が無く、確かめ（`delivery_check.check`）はバージョンを比べない。違うバージョンを完了の記録に残すと、
    リリース後テストが反映していないバージョンを対象にするので、違えば `model.Refused`。手で書いていなければ記録の値のまま進む。"""
    written = outputs.get(PRODUCT_VERSION)
    if written is None:
        return
    if recorded is None or str(written) != recorded.version:
        had = "無い" if recorded is None else recorded.version
        raise model.Refused(
            f"工程 {stage} を終えられない: 手で書いた {PRODUCT_VERSION} {written} が、まとめの PR の反映で承認ゲートが記録したバージョン（{had}）と違う"
        )


def _standing_answer(v: run.View, read: _StageOutput, root: Path, reader: TargetReader, facts: Mapping[str, Any]) -> Optional[model.Event]:
    """手で終える工程の有効な承認の事象。無ければ None（承認の記録が無ければ PR を読まない）。

    設計の工程で、承認した PR が未マージなら `model.Refused`。"""
    gate_step = next(s for s in read.stage.steps if s.kind == stages.GATE_KIND)
    rows = v.row_events(read.stage.name)
    reason = facts.get(NO_RELEASE_REASON)
    found = approval_decide.counted_approval(rows, gate_step.gate, gate_step.id, closing=True, no_release_reason=reason)
    if found is None:
        return None
    # 手で書いた出力の値を、文脈より先に承認の対象にする
    context = {**v.context(), **read.outputs}
    pr = approval_decide.gate_pr(context, read.stage, {}, gate_step.gate, by_hand=True)
    got = standing(reader, root)(v, gate_step.gate, pr, found)
    if got.differences:
        return None
    if gate_step.gate == approval_decide.DESIGN_GATE and not got.merged:
        raise model.Refused(
            f"承認した設計 PR #{pr} がマージされていない。承認済みのコミット {got.head} をマージしてから ndf progress finish を打ち直す"
        )
    return found


def _finish_refusal(v: run.View, stage: str) -> Optional[str]:
    """手で終えられない状態の理由と、代わりに打てるコマンド。終えられる状態は None（追記の確かめに任せる）。"""
    if model.is_terminal(v.whole):
        return f"ステートマシンは{model.label(v.whole)}で、工程を終えられない。状態は ndf progress show {v.machine_id} で確かめる"
    found = v.snap.stage(stage)
    row = v.rows.get(stage)
    state = row.state if row is not None else None
    if found.gates and state == command.TOGGLE_KINDS["disable"]:
        return f"承認ゲートを持つ工程 {stage} は無効のままでは終えない。ndf progress enable {v.machine_id} {stage} --reason <理由> で戻す"
    if state == run.FINISHED and found.name != requirements_stage.STAGE:
        # 完了した要求の工程への打ち直しは、状態を変えずに出力の記録だけを足す（`requirements_stage.finish_requirements`。#4735）
        also = f"。変更を求められたなら ndf progress question {v.machine_id} {stage} の質問へ回答する" if found.gates else ""
        return (
            f"工程 {stage} は{model.label(state)}で、手で終えられない。直すなら "
            f"ndf progress retry {v.machine_id} {stage} --reason <理由> --later reopen|keep を打つ{also}"
        )
    if state != "running":
        return None
    if run.step_progress(v, stage).held_finish is not None:
        return (
            f"工程 {stage} は手で終えて承認を待っている。ndf progress next {v.machine_id} が返す回答のコマンドで回答する。"
            f"直すなら ndf progress retry {v.machine_id} {stage} --reason <理由> --later reopen を打つ"
        )
    m = run.decide(v)
    if m.action == run.Action.GATE and m.stage is not None and m.stage.name == stage:
        return f"工程 {stage} は承認ゲートの回答を待っている。ndf progress next {v.machine_id} が返す回答のコマンドで回答する"
    return f"工程 {stage} は{model.label(state)}で、手で終えられない。ndf progress wait {v.machine_id} で作業の終わりを待つ"


def ask_question(st: store.Store, machine_id: str, stage: str, pr: Optional[int], cwd: Path) -> dict[str, Any]:
    """承認ゲートの工程の質問・承認資料・回答のコマンドを作る（`ndf progress question`）。回答を待っていれば今の質問を返す。

    `--pr` は設計承認ゲートだけで受け、同じリポジトリの、head のブランチが工程のブランチの PR に限る。リリースのリクエストは
    出さない。"""
    v = run.read(st, machine_id)
    found, step = gate_stage(v, stage)
    hub = shared_hub(cwd)
    observe = github_observe(cwd, st.root, hub, TargetReader(hub))
    try:
        repo: Optional[str] = Git(cwd).remote_repo()
    except GitError:  # 表示の URL だけに使うので、無ければ番号で示す
        repo = None
    number = _question_pr(v, found, step.gate, pr)
    m = run.decide(v)
    waits = m.action == run.Action.GATE and m.stage is not None and m.stage.name == stage and invoke.is_listen(step)
    q = question(v, m, repo=repo) if waits else off_wait_question(v, stage, pr=number, repo=repo)
    if not waits and found.id == DEPLOY_STAGE_ID and delivery_check.released(hub)(v, stage):
        q = replace(q, after_release=True)
    # 対象の PR の記録が無い待ちの質問は、`--pr` の番号を対象にする
    adopted = waits and q.pr is None and number is not None
    if adopted:
        q = replace(q, pr=number, pr_url=pr_url(repo, number))
    if adopted or not waits:
        check_stage_pr(v, found, step.gate, q.pr, observe(q, material=False))
    with showing(st, v, q, observe) as shown:
        if shown is None:
            return busy_result(machine_id, cwd, "question", machine_id, stage, *([] if pr is None else ["--pr", str(pr)]))
        q, path = shown
    # 結果の `tool` は打ったコマンド（回答のルートは `ndf answer` のまま）
    return gate_result(q, {"machine_id": machine_id, "stage": stage}, path, tool=command.TOOL)


def _question_pr(v: run.View, stage: stages.StageDef, gate: Optional[str], pr: Optional[int]) -> Optional[int]:
    """質問の対象の PR。設計承認ゲートは記録した `design_pr`、無ければ `--pr`。ほかのゲートは文脈の `pr` だけ。"""
    known = approval_decide.target_pr(v, stage, gate)
    again = f"ndf progress question {v.machine_id} {stage.name}"
    if gate != approval_decide.DESIGN_GATE:
        if pr is not None:
            raise model.Refused(f"工程 {stage.name} の承認ゲートは --pr を受けない（対象は文脈の pr）。{again} を打つ")
        return known
    if known is not None and pr is not None and pr != known:
        raise model.Refused(f"工程 {stage.name} の対象の PR は #{known}。{again}（--pr は省くか #{known}）を打つ")
    if known is None and pr is None:
        raise model.Refused(f"工程 {stage.name} の設計 PR の記録が無い。{again} --pr <番号> を打つ")
    return known if known is not None else pr


def _cmd_off_wait(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    return ask_question(st, a.machine_id, a.stage, a.pr, cwd)


def _judge_step(stage: stages.StageDef) -> Optional[stages.StepDef]:
    """工程の設計の MVV 判定のステップ。無ければ None（デプロイの判定は supervisor が打つ）。"""
    found = model.MVV_GATE_STEPS[approval_decide.DESIGN_GATE]
    return next((s for s in stage.steps if s.id == found), None)


def _judge_design(st: store.Store, v: run.View, read: _StageOutput, cwd: Path) -> _Judgement:
    """設計の工程の MVV 判定のステップを、自動の流れと同じく入力の作業場所で打つ（#4520 の決定 7）。承認の対象の PR を
    `--expect-pr` で渡す。打てない・失敗した判定は結果を持たず、人へ問う。"""
    step = _judge_step(read.stage)
    assert step is not None
    failed = "MVV 判定をできないので、承認は人へ問う: "
    # 手で書いた出力の値を、文脈より先に判定の入力と対象にする
    context = {**v.context(), **read.outputs}
    pr = approval_decide.gate_pr(context, read.stage, {}, approval_decide.DESIGN_GATE, by_hand=True)
    if pr is None:
        return _Judgement(True, warnings=(failed + "設計 PR の番号が無い",))
    try:
        inputs = redo.redirect_inputs(redo.for_stage(v, read.stage), invoke.resolve_inputs(read.stage, context))
    except invoke.StageInputError as exc:
        return _Judgement(True, warnings=(failed + str(exc),))
    made = invoke.stage_run(read.stage, step, inputs)
    made = replace(made, args={**made.args, "argv": [*made.args["argv"], "--expect-pr", str(pr)]})
    made = approval_decide.kept_by_objection(v, read.stage, step, made)
    location = run.step_location(step.id, run.step_progress(v, read.stage.name))
    got = judge_invoker(made, cwd, work_root(st.root, v.machine_id) / read.stage.id / location, None)
    if got.status != result.OK:
        why = got.cause["detail"] if got.cause is not None else "判定のステップが終わらない"
        return _Judgement(True, warnings=(*got.warnings, failed + why))
    errs = definition.validate_io(step.output_ref, got.report) if step.output_ref else []
    if errs or model.MVV_KEY not in got.outputs:
        return _Judgement(True, warnings=(*got.warnings, failed + "判定の結果が出力の規約に合わない " + "; ".join(errs)))
    return _Judgement(True, got.report, tuple(got.warnings))


def _finish_drafts(
    a: argparse.Namespace,
    v: run.View,
    read: _StageOutput,
    held: bool,
    judged: Optional[_Judgement] = None,
    facts: Optional[Mapping[str, Any]] = None,
) -> tuple[list[model.EventDraft], list[str]]:
    """手で終える事象（`held` なら回答待ちの `finish_held`）と、工程が流れたときと同じ形で出力を文脈へ書く事象
    （後の工程と承認の対象が読む）。捨てた出力のキーの警告も返す。

    `judged` は回答待ちの工程の MVV 判定で、結果を回答待ちの事象に持たせ、出力にも書く。`facts` はデプロイの工程の
    確かめた値で、事象に残す。リリースしないで終了を書くなら、出したバージョンを読む工程を同じ追記で無効にする。"""
    facts = facts if facts is not None else {}
    payload: dict[str, Any] = {"output": a.output, **facts}
    outputs = read.outputs
    if held:
        payload["step"] = next(s.id for s in read.stage.steps if s.kind == stages.GATE_KIND)
    step = _judge_step(read.stage) if held else None
    if step is not None:
        report = judged.report if judged is not None else None
        payload["judged"] = {"step": step.id, "report": report}
        if report is not None:
            outputs = {**outputs, model.MVV_KEY: report["outputs"][model.MVV_KEY]}
    if held and design_record.applies(v.snap, read.stage):
        # 承認資料に載せる記録は `finish` の時点で組む。組めなければ回答待ちに入らず断る（足りない値の名前を返す）
        payload[design_record.HELD_KEY] = design_record.from_outputs(outputs)
    kind = FINISH_HELD if held else "manual_finished"
    done = model.EventDraft(kind, command.ACTOR, a.stage, reason=a.reason, payload=payload, rev=v.rev)
    draft, dropped = stages.outputs_draft(read.stage, v.rev, outputs, command.ACTOR)
    off = no_release_disables(v, a.stage) if not held and facts.get(NO_RELEASE) else []
    return [done, *([draft] if draft is not None else []), *off], dropped


class _HandFinished(NamedTuple):
    """承認ゲートを持つ工程を手で終えた結果。`held` は回答待ちを書いたか、`skips` は MVV 判定が承認を省くと決めたか。"""

    held: bool
    seqs: list[int]
    dropped: list[str]
    skips: bool = False


def _hand_finish(a: argparse.Namespace, cwd: Path, st: store.Store, read: _StageOutput) -> _HandFinished:
    """承認ゲートを持つ工程を手で終える。有効な承認があれば終了、無ければ回答待ちを書く。

    確かめから MVV 判定、追記まで作業の排他を持つ。承認の回答は排他を取らないので、追記がぶつかれば読み直して決め直す。"""
    with reopening.work_stopped(st, a.machine_id):
        return _retried_hand_finish(a, cwd, st, read)


def _retried_hand_finish(a: argparse.Namespace, cwd: Path, st: store.Store, read: _StageOutput) -> _HandFinished:
    """追記がぶつかる間（`command.append_attempts` 回まで）、読み直して決め直す。MVV 判定は打ち直さない。"""
    attempts = command.append_attempts()
    judged = _Judgement()
    for attempt in range(1, attempts + 1):
        try:
            return _append_hand_finish(a, cwd, st, read, judged)
        except store.Conflict:
            if attempt == attempts:
                raise
    raise AssertionError("到達しない")


def _append_hand_finish(a: argparse.Namespace, cwd: Path, st: store.Store, read: _StageOutput, judged: _Judgement) -> _HandFinished:
    """今の記録を読んで 1 回だけ決めて追記する。読んだ後に事象が増えていれば `store.Conflict`。"""
    v = run.read(st, a.machine_id)
    refused = _finish_refusal(v, a.stage)
    if refused is not None:
        raise model.Refused(refused)
    reader = TargetReader(shared_hub(cwd))
    facts = _release_facts(a, v, read, cwd, reader)
    held = _standing_answer(v, read, st.root, reader, facts) is None
    drafts, dropped = _finish_drafts(a, v, read, held, facts=facts)

    def append(skips: bool = False) -> _HandFinished:
        if facts.get("cd_result") == delivery_decide.UNKNOWN:
            st.warnings.append("CD の実行の結果が分からず、未確定の記録を受けた（cd_result: unknown）")
        with store.transaction(st) as conn:
            return _HandFinished(held, store.append_events(conn, a.machine_id, drafts, v.events[-1].seq), dropped, skips)

    if not held:
        return append()
    # 回答待ちを書くと先の承認は境界の前になるので、PR の証跡も先に取り消す。回答待ちを書けない状態なら、判定と取り消しの前に断る
    model.check_event("sprint", model.rows_for("sprint", v.events, drafts[0]), v.whole, drafts[0])
    skips = False
    if _judge_step(read.stage) is not None:
        if not judged.done:
            got = _judge_design(st, v, read, cwd)
            judged.done, judged.report, judged.warnings = got.done, got.report, got.warnings
        drafts, dropped = _finish_drafts(a, v, read, held, judged, facts)
        skips = _skips(v, read.stage, judged)
    # 取り消してから追記するまでは、回答の送り直しが取り消した承認を PR へ戻さないように、回答と共有する排他を持つ
    with store.approval_lock_after_answer(st, a.machine_id, time.sleep):
        with store.transaction(st) as conn:
            moved = store.last_seq(conn, a.machine_id) != v.events[-1].seq
        if moved:
            raise store.Conflict("排他を待つ間に事象が増えた")  # 確定した回答を読み直して、取り消す前に決め直す
        revoker(shared_hub(cwd), "回答待ちを書かない")(approval_decide.stage_revocations(v, a.stage))
        done = append(skips)
    st.warnings.extend(judged.warnings)
    return done


def _skips(v: run.View, stage: stages.StageDef, judged: _Judgement) -> bool:
    """次の `next` が MVV 判定で承認を省くか（`run.decide` が回答待ちで見る条件のうち、記録を書く前に分かるもの）。"""
    step = _judge_step(stage)
    gate = approval_decide.DESIGN_GATE
    if step is None or judged.report is None or approval_decide.objection_remains(v.stage_events(stage.name), gate):
        return False
    return model.mvv_skip({step.id: judged.report}, step.id, gate) is not None


def _record_redo(a: argparse.Namespace, cwd: Path, st: store.Store, read: _StageOutput) -> None:
    """設計の工程を手で終える前に、開き直しの後の作り直しの要否を記録する（作業場所は作らない）。読めなければ `redo.Stop`。

    `next` と同じ作業の排他の中で読み直して決める（重なった `next` が作った作業場所の記録を、古い記録で上書きしない）。
    `next` が動いていれば `model.Refused`。"""
    if read.stage.id not in redo.redo_decide.DESIGN_STAGE_IDS:
        return
    with store.run_lock(st, a.machine_id):
        v = run.read(st, a.machine_id)
        if _finish_refusal(v, a.stage) is None:
            redo.redo_record(st, v, cwd, pull_reader(shared_hub(cwd)))


def _cmd_finish(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    read = _read_stage_output(a, cwd, st)
    if read.errors:
        raise model.Refused(f"{a.stage} の出力が規約に合わない: {'; '.join(read.errors)}")
    try:
        _record_redo(a, cwd, st, read)
    except redo.Stop as exc:
        return result.stopped(command.TOOL, exc.kind, exc.detail)
    held = skips = False
    if read.stage.gates:
        try:
            held, seqs, dropped, skips = _hand_finish(a, cwd, st, read)
        except delivery_decide.Unreadable as exc:
            return result.stopped(command.TOOL, exc.kind, exc.detail)
    else:
        dropped = []

        def build(rev: int, _snap: stages.Snapshot, events: list[model.Event]) -> list[model.EventDraft]:
            now = run.View(a.machine_id, rev, _snap, {}, events)
            refused = _finish_refusal(now, a.stage)
            if refused is not None:
                raise model.Refused(refused)
            drafts, dropped[:] = _finish_drafts(a, now, read, held=False)
            if read.stage.name == requirements_stage.STAGE:
                return requirements_stage.finish_requirements(rev, events, drafts[0], drafts[1] if len(drafts) > 1 else None, read.created)
            return drafts

        seqs = command._append(st, a.machine_id, build)
    st.warnings.extend([*_generated_warnings(read), *dropped])
    metrics = {"machine_id": a.machine_id, "seqs": seqs}
    if not held:
        summary = f"ステートマシン {a.machine_id} の {a.stage} に manual_finished を書いた"
        return result.result(command.TOOL, result.OK, summary, metrics=metrics)
    summary = f"工程 {a.stage} は承認の記録が無いので回答を待つ。ndf progress next {a.machine_id} で回答のコマンドを受け取る"
    if skips:
        summary = f"工程 {a.stage} は MVV 判定が承認を省くと決めた。承認は ndf progress next {a.machine_id} が記録する"
    return result.result(command.TOOL, result.OK, summary, metrics=metrics, next=result.command(command.TOOL, "next", a.machine_id))


def _cmd_check(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """工程の出力を `finish` と同じ規則（要求の工程は対象の Issue ごとのパスの有無と要求仕様書の読み取りも）で確かめ、書かずに返す。
    `metrics.outputs` は工程の定義のキー、`warnings` は `finish` が捨てるキー。"""
    read = _read_stage_output(a, cwd, st)
    stage = read.stage
    metrics = {"machine_id": a.machine_id, "stage": a.stage, "outputs": list(stage.outputs)}
    if read.errors:
        missing = [{"kind": "missing", "key": k, "source": source} for k, source in read.missing]
        return result.stopped(
            command.TOOL, "refused", f"{a.stage} の出力が規約に合わない: {'; '.join(read.errors)}", metrics=metrics, items=missing
        )
    if stage.gates and design_record.applies(run.read(st, a.machine_id).snap, stage):
        # `finish` が回答待ちへ載せる承認の記録を、同じ関数で組めるかを確かめる（HEAD の不一致などを `finish` の前に知らせる）
        design_record.from_outputs(read.outputs)
    _, dropped = stages.keep_declared(stage.outputs, read.outputs)
    st.warnings.extend(_generated_warnings(read))
    st.warnings.extend(f"工程 {a.stage} の定義の outputs に無いキーを finish が捨てる: {k}" for k in dropped)
    return result.result(command.TOOL, result.OK, f"{a.stage} の出力は規約に合う", metrics=metrics)


def request_status(st: store.Store, machine_id: str, ident: str) -> dict[str, Any]:
    """リリースのリクエストの ID が、今の質問のものかを `metrics.valid` で返す。何も書かず、GitHub を読まない。"""
    valid = requests.current_request(run.read(st, machine_id), st.root) == ident
    summary = f"リクエスト {ident} は今の質問の{'ものである' if valid else 'ものでない（承認を求めず、捨てる）'}"
    return result.result(command.TOOL, result.OK, summary, metrics={"machine_id": machine_id, "request_id": ident, "valid": valid})


def _cmd_request_status(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    return request_status(st, a.machine_id, a.request_id)


def _lane_requests(st: store.Store, machine_id: str) -> Optional[Mapping[str, Any]]:
    """スプリントが並列開発のレーンに属していれば、そのレーンのリクエスト（ID → リクエスト）。レーンの外は None。

    属するかは進捗の記録だけで決める。環境変数（ラッパーの名前）の有無で、レーンのスプリントを会話の回答で進めない。"""
    with store.transaction(st) as conn:
        found = lane.sprint_row(conn, machine_id)
        if found is None:
            return None
        view, _ = lane.read_plan(conn, found[0])
    return {key: r for key, r in view.requests.items() if r.lane == found[1]}


def _cmd_recover(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """延長枠切れで止まった工程への続け方の回答（#5120）。工程を動かす操作は、手で打つ `retry`・`cancel` と同じ関数で行う。"""
    moves = {run_failed.EXTEND: _cmd_retry, run_failed.REOPEN: _cmd_retry, run_failed.CANCEL: command.COMMANDS["cancel"]}
    sources = held.Sources(records.mvv_record_path("reading-checks"), functools.partial(_lane_requests, st), plan.QUESTION_KIND)
    return recover.run_recover(st, a, cwd, moves, sources)


def _leaving(handler: command.Command) -> command.Command:
    """工程の停止を離れる操作の後に、続きに使わなくなった隔離したリポジトリを片付ける（`recover.discard_held`）。"""

    def run_and_discard(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
        out = handler(a, cwd, st)
        recover.discard_held(st, a.machine_id)
        return out

    return run_and_discard


COMMANDS: dict[str, command.Command] = {
    **{name: _leaving(handler) for name, handler in command._answer_commands((_cmd_retry, _cmd_finish)).items()},
    "cancel": _leaving(command.COMMANDS["cancel"]),
    "recover": _cmd_recover,
    "check": _cmd_check,
    "question": _cmd_off_wait,
    "request-status": _cmd_request_status,
}


def _with_existing_store(cwd: Path, handler: command.Command, a: argparse.Namespace) -> dict[str, Any]:
    """照会だけのサブコマンドの `command.with_store`。保存先と DB を用意せず、変えずに開く（`store.open_existing`）。

    用意か移行が要れば、何も書かずに `store.StoreNotReady`。"""
    root = command.store_root_of(cwd)
    with store.open_existing(store.default_url(root), root) as st:
        return command.with_warnings(handler(a, cwd, st), after=st.warnings)


def main(argv: list[str], extra: Iterable[command.AddSubcommands] = ()) -> int:
    """サブコマンド `ndf progress` のうち工程を流さないもの。`COMMANDS` はここで受け、ほかは `command` へ渡す。

    next・wait・resync の引数（`run.add_driving`）は、下位の命令を選ばないとき（規約の生成の `main([])` とヘルプ）だけ足す。
    `wait` の既定の秒は上限の設定を読んで決まるので、ほかのサブコマンドの起動では読まない。`extra` は上の層が持つ
    サブコマンドを足す関数（`units_cli.add_parsers`。`command.parser` の `extra`）。"""
    if argv and argv[0] in COMMANDS:
        opened = _with_existing_store if argv[0] == "request-status" else command.with_store
        return command.run_main(command.parser(extra=(recover.add_parser,)), lambda a, cwd: opened(cwd, COMMANDS[a.action], a), argv)
    listing = not argv or argv[0].startswith("-")
    return command.main(argv, run.add_driving if listing else None, (recover.add_parser, *extra))
