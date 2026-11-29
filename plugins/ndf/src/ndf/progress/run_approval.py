"""承認ゲートの回答を読む手と、回答が見た対象（`ndf.progress.run` から分けた）。

次の 1 手を決めて流すのは `run` で、`run` がここを読む。import が輪にならないように、ここは `run` を読まず、
駆動の側の操作は `Hands`（`run.Drive` が持つ）で受ける。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.contracts import result
from ndf.progress import approval_decide, delivery_decide, design_record, invoke, model, stages, store
from ndf.progress.folding import Action, Move
from ndf.progress.run_view import (
    ACTOR,
    ANSWERED,
    CONDUCTOR,
    DEPLOY_STAGE_ID,
    FINISHED,
    NO_RELEASE,
    RECORD_PR,
    STEP_EVENT,
    StageAnswers,
    View,
    closes_only,
    event_payload,
    no_release_disables,
    read_accepted_head,
    work_root,
)

TOOL = __package__.rpartition(".")[2]
# 回答の語（承認）
APPROVED = invoke.APPROVED


class Hands(Protocol):
    """回答を読む手が使う駆動の操作。"""

    machine_id: str
    env: Any  # `run.Env`
    st: store.Store

    def warn(self, text: str) -> None: ...

    def write(self, *drafts: model.EventDraft) -> None: ...

    def write_if_unchanged(self, v: View, *drafts: model.EventDraft) -> bool:
        """`v` を読んだ後に事象が増えていないときだけ書く。書いたら真。"""
        ...

    def synced(self) -> None: ...

    def report(self, v: View, m: Move) -> dict[str, Any]:
        """副作用の無い 1 手の結果。"""
        ...

    def proceed(self, v: View, m: Move, summary: str) -> dict[str, Any]:
        """`next` を打ち直させる結果。"""
        ...

    def refuse(self, v: View, m: Move, detail: str) -> None:
        """今の手の行を、断られた失敗にする。"""
        ...


def gate_report(step: stages.StepDef, answer: model.Event) -> dict[str, Any]:
    """承認ゲートのステップの出力（回答を持つ結果 JSON）。"""
    p = event_payload(answer)
    summary = f"承認ゲート {step.gate} の回答: {p['answer']}（{answer.draft.reason}）"
    return result.result(TOOL, result.OK, summary, metrics={"answer": p["answer"], "seq": answer.seq})


def _pass_without_answer(d: Hands, v: View, m: Move) -> Optional[dict[str, Any]]:
    """回答の無い承認ゲート。有効な先の承認があればそれで済ませ、MVV 判定が省くと決めていれば `service:mvv` の承認を書き、
    どちらでもなければ承認ゲートの待ちを返す。手で終えた回答待ちの先の承認は `finish` が照らしたので使わない。"""
    assert m.stage is not None and m.step is not None and m.progress is not None
    by_hand = m.progress.held_finish is not None
    waiting = replace(m, action=Action.GATE, event=None)
    # 同じ対象への有効な先の承認があれば、MVV の回答を書かずにそれを使う
    found = None if by_hand else standing_approval(d, v, m.stage, m.step)
    if found is not None:
        d.write(_passed(v, m, found))
        return None
    objected = approval_decide.skip_barred(v.stage_events(m.stage.name), m.step.gate, m.stage.mvv_before(m.step.id))
    held = None if objected else model.mvv_skip(m.progress.done, m.stage.mvv_before(m.step.id), m.step.gate)
    if held is None:
        return d.report(v, waiting)
    qid = model.question_id(v.machine_id, v.rev, m.stage.name, m.step.id, m.progress.anchor)
    payload, reason = model.mvv_answer(m.step.id, invoke.LISTEN, APPROVED, held, qid)
    # 判定が読んだ PR が設計の承認の記録と違えば、省かずにレビューへ戻す（#3702）
    extra, back = design_record.mvv_extra(v, m.stage, m.progress.done, held)
    if back:
        d.write(*back)
        return d.proceed(v, m, f"承認ゲートを省かずレビューへ戻した（{back[0].payload['reason']}）。続きは next を打つ")
    draft = model.EventDraft(ANSWERED, CONDUCTOR, m.stage.name, reason=reason, payload={**payload, **extra}, rev=v.rev)
    if by_hand and _judged_target_moved(d, v, m, draft):
        return None
    if not _write_after_answers(d, v, draft):
        return None  # 呼び手が最新の記録から決め直す
    return d.proceed(v, m, f"{reason}。回答は検証を通してから読むので next を打つ")


def consume_answer(d: Hands, v: View, m: Move) -> Optional[dict[str, Any]]:
    """承認ゲートの回答を読む。回答が無ければ直前の MVV 判定が省けると決めた承認ゲートで、`service:mvv` の承認を書く。

    省いた回答を書いたら、同じ駆動では読まずに `next` を返して止まる。同じ呼び出しは判定の前に読んだ対象を持ちうるので、
    続けて読むと判定の後に進んだ PR の head でも承認ゲートを省いてしまう。次の `next` が読み直して照らしてから読む。
    読む回答は、呼び手（`run._compared_move`）が作業の排他の中で対象と照らしてある。
    数えない MVV 判定の回答（`model.mvv_answer_void`）と、省けると決めた判定の無い手は、事象を書かずに承認ゲートの待ちを返す（#3959）。
    """
    assert m.stage is not None and m.step is not None and m.progress is not None
    by_hand = m.progress.held_finish is not None
    if by_hand and m.event is not None:
        return consume_held(d, v, m)
    waiting = replace(m, action=Action.GATE, event=None)
    if m.event is not None and model.mvv_answer_void(event_payload(m.event), m.step.gate):
        return d.report(v, waiting)
    if m.event is None:
        return _pass_without_answer(d, v, m)
    if event_payload(m.event)["answer"] == APPROVED:
        if event_payload(m.event).get("by") == model.MVV_SERVICE:
            _confirm_mvv(d, v, m, lambda: d.write_if_unchanged(v, _passed(v, m, m.event)))
        else:
            d.write(_passed(v, m, m.event))
        return None
    detail = f"承認ゲート {m.step.gate} で承認されなかった（{m.event.draft.reason}）"
    d.refuse(v, m, detail)
    d.synced()
    return None


def _judged_target_moved(d: Hands, v: View, m: Move, draft: model.EventDraft) -> bool:
    """手で終えた回答待ちを省く承認 `draft` を書く前に、判定した対象の全体を今の対象と照らす。違えば承認を書かず、
    承認ゲートを人の回答の待ちにして真を返す。自動の流れは、書いた回答を次の `next` が読む前に照らす（`recheck`）。"""
    assert m.stage is not None and m.step is not None and m.progress is not None
    got = _standing(d, v, m.stage, m.step, model.Event(0, datetime.now(timezone.utc), draft))
    if not got.differences:
        return False
    why = "MVV 判定の対象が今と違うので、人へ問う: " + " / ".join(got.differences)
    wait = {"step": m.step.id, "status": "waiting", "report": None, "generation": m.progress.generation, "reason": why}
    if _write_after_answers(d, v, model.EventDraft(STEP_EVENT, ACTOR, m.stage.name, payload=wait, rev=v.rev)):
        d.warn(why)
    return True


def _write_after_answers(d: Hands, v: View, draft: model.EventDraft) -> bool:
    """回答と共有する排他の中で、`v` を読んだ後に事象が増えていないときだけ `draft` を書く。書いたら真。

    書いている回答があれば終わるまで待つ。待った場合は PR の head やマージ先が変わりうるので、書かずに読んだ対象を捨てる。"""
    with store.approval_lock_after_answer(d.st, v.machine_id, d.env.sleep) as waited:
        if waited:
            d.env.forget()
            return False
        return d.write_if_unchanged(v, draft)


def _confirm_mvv(d: Hands, v: View, m: Move, passed: Callable[[], object]) -> None:
    """MVV 判定の承認を確定する。回答と共有する排他の中で記録を確かめ、承認の証跡を書いてから `passed`（承認ゲートを
    済ませる書き込み）を打つ（#4520 の決定 7）。排他の中では回答が確定しないので、後の変更要求・却下の証跡は承認の
    証跡より後に並ぶ。

    待ったか事象が増えていれば何も書かず、呼び手が決め直す。省けない記録があるか、PR の証跡に同じ対象への利用者の却下が
    あれば、承認ゲートの待ちへ戻す。どれも `passed` は打たない。証跡を書けなければ
    `model.Refused` で、`passed` は打たない。"""
    assert m.stage is not None and m.step is not None and m.progress is not None and m.event is not None
    with store.approval_lock_after_answer(d.st, v.machine_id, d.env.sleep) as waited:
        with store.transaction(d.st) as conn:
            moved = store.last_seq(conn, v.machine_id) != v.events[-1].seq
        if waited or moved:
            d.env.forget()
        elif approval_decide.skip_barred(v.stage_events(m.stage.name), m.step.gate, m.stage.mvv_before(m.step.id)):
            _back_to_waiting(d, v, m, "MVV 判定の後に承認でない回答が記録されたので、人へ問う")
        elif (withheld := d.env.mvv_trail(event_payload(m.event))) is not None:
            _back_to_waiting(d, v, m, withheld.why, withheld)
        else:
            passed()


def _back_to_waiting(d: Hands, v: View, m: Move, why: str, withheld: Optional[approval_decide.Withheld] = None) -> None:
    """工程の承認を取り消して、承認ゲートを待ちへ戻す。呼び手は回答と共有する排他を持つ。

    証跡を書かなかった（`withheld`）なら、その PR は載っている承認だけを取り消す。"""
    assert m.stage is not None and m.step is not None and m.progress is not None
    wait = {"step": m.step.id, "status": "waiting", "report": None, "generation": m.progress.generation, "reason": why}
    revocations = approval_decide.stage_revocations(v, m.stage.name)
    d.env.revoke(revocations if withheld is None else approval_decide.only_posted(revocations, withheld))
    d.write(model.EventDraft(STEP_EVENT, ACTOR, m.stage.name, payload=wait, rev=v.rev))
    d.warn(why)


def _standing(d: Hands, v: View, s: stages.StageDef, step: stages.StepDef, answered: model.Event) -> approval_decide.Standing:
    """承認の回答 `answered` を、今の工程の承認の対象に照らす。"""
    return d.env.standing(v, step.gate, approval_decide.target_pr(v, s, step.gate), answered)


def standing_approval(d: Hands, v: View, s: stages.StageDef, step: stages.StepDef) -> Optional[model.Event]:
    """承認ゲート `step` の有効な先の承認の事象。無ければ None（承認の記録が無ければ対象を読まない）。"""
    found = approval_decide.counted_approval(v.row_events(s.name), step.gate, step.id)
    if found is None:
        return None  # 数えない回答は、対象を読むまでもなく承認でない
    return None if _standing(d, v, s, step, found).differences else found


def _passed(v: View, m: Move, answered: model.Event) -> model.EventDraft:
    """承認の回答 `answered` で承認ゲートのステップを済ませる事象。"""
    assert m.stage is not None and m.step is not None and m.progress is not None
    rep = gate_report(m.step, answered)
    payload = {"step": m.step.id, "status": FINISHED, "report": rep, "generation": m.progress.generation}
    return model.EventDraft(STEP_EVENT, ACTOR, m.stage.name, payload=payload, rev=v.rev)


def prior_approval(d: Hands, v: View, m: Move) -> Optional[dict[str, Any]]:
    """自動の流れの承認ゲートの待ち。有効な先の承認があれば質問せずにステップを済ませ、無ければ待ちを返す。

    手で終えた回答待ちは、回答を `consume_held` が読むので、ここでは先の承認を使わない。
    待ちの状態は回答も受けるので、ステップを済ませる書き込みは回答と共有する排他の中で行う。書いている回答があれば終わるまで
    待つ。待ったか、事象が増えていれば、何も書かずに None を返し、呼び手が最新の記録と対象から次の手を決め直す。"""
    assert m.stage is not None
    if m.step is None or m.progress is None or not invoke.is_listen(m.step) or m.progress.held_finish is not None:
        return d.report(v, m)
    found = standing_approval(d, v, m.stage, m.step)
    if found is None:
        return d.report(v, m)
    # 回答は証跡を投稿してから DB へ確定する。その間にステップを済ませると、PR の却下が DB に残らない
    with store.approval_lock_after_answer(d.st, v.machine_id, d.env.sleep) as waited:
        if waited:
            d.env.forget()  # 待つ間に PR の head やマージ先が変わりうる（DB の事象は増えない）
        else:
            d.write_if_unchanged(v, _passed(v, m, found))
    return None


def consume_held(d: Hands, v: View, m: Move) -> Optional[dict[str, Any]]:
    """手で終えた回答待ちの工程の回答を読み、有効な承認なら終了を書く（工程のステップは流さない）。

    承認の対象が変わっていれば今の対象で質問し直し、設計は承認した PR がマージ済みでなければ終了を書かない。"""
    assert m.stage is not None and m.step is not None and m.progress is not None and m.progress.held_finish is not None
    assert m.event is not None
    if event_payload(m.event)["answer"] != APPROVED:
        d.refuse(v, m, f"承認ゲート {m.step.gate} で承認されなかった（{m.event.draft.reason}）")
        d.synced()
        return None
    got = _standing(d, v, m.stage, m.step, m.event)
    if got.differences:
        why = "承認の後に対象が変わった: " + " / ".join(got.differences)
        if got.merged:
            why += approval_decide.merged_otherwise(event_payload(m.event).get("seen"), got.head, got.base)
        wait = {"step": m.step.id, "status": "waiting", "report": None, "generation": m.progress.generation, "reason": why}
        # 取り消してから境界を進めるまでは、回答の送り直しが取り消した承認を PR へ戻さないように、回答と共有する排他を持つ
        with store.approval_lock(d.st, v.machine_id):
            d.env.revoke(approval_decide.stage_revocations(v, m.stage.name))
            d.write(model.EventDraft(STEP_EVENT, ACTOR, m.stage.name, payload=wait, rev=v.rev))
        d.warn(why)
        return None
    released: dict[str, Any] = {}
    if m.stage.id == DEPLOY_STAGE_ID:
        released, stopped = _released_check(d, v, m)
        if stopped is not None:
            return stopped
    ran: list[Optional[dict[str, Any]]] = []  # 終了の確かめを打ったら 1 件（終了を書いたら None）
    if event_payload(m.event).get("by") != model.MVV_SERVICE:
        ran.append(_finish_held_stage(d, v, m, got, released))
    else:
        # MVV 判定の承認は、マージの確かめの前に証跡を書く（設計 PR のマージが読む）
        _confirm_mvv(d, v, m, lambda: ran.append(_finish_held_stage(d, v, m, got, released)))
    if ran == [None]:
        d.synced()  # 進捗記録の書き直しは、回答と共有する排他を放してから行う
    return ran[0] if ran else None


def _released_check(d: Hands, v: View, m: Move) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    """手で終えたデプロイの工程のリリース記録と CD の結果を、終了を書く直前に確かめ直す。待つ間に `反映失敗` の記録が
    足されうるためである。終了の事象に残す値と、通らないときの止まる結果を返す。"""
    assert m.stage is not None and m.progress is not None and m.progress.held_finish is not None and m.event is not None
    held = m.progress.held_finish
    again = result.command(TOOL, "next", v.machine_id)
    try:
        got = d.env.confirm(v, held)
    except delivery_decide.Unreadable as exc:
        return {}, result.stopped(TOOL, exc.kind, exc.detail, next=again)
    if not got.ok:
        detail = f"リリースの確かめに合わない: {got.why}。直してから ndf progress next {v.machine_id} を打つ"
        return {}, result.stopped(TOOL, "precondition", detail, next=again)
    reason = got.no_release_reason if held.get(NO_RELEASE) is True else None
    differ = approval_decide.purpose_differences(event_payload(m.event), closing=True, no_release_reason=reason)
    if differ:
        retry = f"ndf progress retry {v.machine_id} {m.stage.name} --reason <理由> --later keep"
        detail = f"承認の用途が今の記録と違う: {' / '.join(differ)}。{retry} の後に手で終え直す"
        return {}, result.stopped(TOOL, "precondition", detail)
    if got.cd_result == delivery_decide.UNKNOWN:
        d.warn("CD の実行の結果が分からないまま終える（cd_result: unknown）")
    kept = {k: held[k] for k in (RECORD_PR, NO_RELEASE) if k in held}
    return {**kept, **({"cd_result": got.cd_result} if got.cd_result else {})}, None


def _finish_held_stage(d: Hands, v: View, m: Move, got: approval_decide.Standing, released: dict[str, Any]) -> Optional[dict[str, Any]]:
    """有効な承認を読んだ手で終えた回答待ちの工程に終了を書く。設計の PR が未マージなら、終了を書かずに止まる結果を返す。
    進捗記録は呼び手が書き直す。"""
    assert m.stage is not None and m.step is not None and m.progress is not None and m.progress.held_finish is not None
    assert m.event is not None
    if m.step.gate == approval_decide.DESIGN_GATE and not got.merged:
        detail = (
            f"承認した設計 PR がマージされていない。承認済みのコミット {got.head} をマージしてから ndf progress next {v.machine_id} を打つ"
        )
        return result.stopped(TOOL, "precondition", detail, next=result.command(TOOL, "next", v.machine_id))
    reason = f"手で終えた工程の承認（回答の事象 {m.event.seq}）を読んだ"
    payload = {"output": m.progress.held_finish["output"], "approval": m.event.seq, **released}
    done = model.EventDraft(FINISHED, ACTOR, m.stage.name, reason=reason, payload=payload, rev=v.rev)
    d.write(done, *(no_release_disables(v, m.stage.name) if released.get(NO_RELEASE) else []))
    return None


def approved_seen(answers: StageAnswers, root: Path) -> Optional[dict[str, Any]]:
    """工程の承認ゲートの最新の承認の回答が見た対象（事象の `seen`）。無ければ None（#4409 の決定 5）。

    利用者の回答でも、MVV 判定が通した回答（`service:mvv`）でも同じ形で読む。マージが本番へ反映されない（`production` が偽）
    承認は、出し直さずに繰り上げた head（`gate.recheck`）を重ねる。分からない・本番へ反映される承認には重ねない。
    `root` は状態の保存先。最新の承認の回答は `answers` の走査から得る（#4513）。
    """
    ev = answers.approved()
    if ev is None:
        return None
    p = event_payload(ev)
    if closes_only(p) or approval_decide.saw_another_pr(answers.view, answers.stage, p):
        return None
    rows = [e for e in answers.view.events if e.draft.row_key == answers.stage]
    if approval_decide.rejection_posted_after(rows, p.get("gate"), ev.seq):
        return None
    seen = p.get("seen")
    if not isinstance(seen, dict):
        return None
    gate_id = p.get("gate_id")
    carried = None
    if seen.get("production") is False and gate_id:
        carried = read_accepted_head(work_root(root, answers.machine_id), str(gate_id))
    record = {k: p[k] for k in (design_record.TARGET_KEY,) if isinstance(p.get(k), dict)}
    return {**seen, **({"head": carried} if carried else {}), **record}
