"""ステートマシンの事象の種類・読んだ形（`View`）と、工程の定義の写しの移行（`ndf.progress.run` から分けた）。

`View` と事象の種類は `ndf.progress.run` が読み書きと次の 1 手の判断に使う。移行（#4409 の決定 6）は、このリリースの前に
始めた状態機械の写しでクリーンアップをデプロイの直後へ移す事象を作るだけで、書くのは `run.migrate_definition` である。

承認を繰り上げた head のファイルもここで読み書きする。`gate` は `run` を読むので、`run` も読むものはその下に置く。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import result
from ndf.core.actors import TURN_END
from ndf.contracts.worker_kinds import DELIVERY, PRODUCT_VERSION, Recorded, recorded_of
from ndf.progress import invoke, model, requirements_stage, stages, store
from ndf.progress.records import failure_summary

ACTOR = invoke.ACTOR
# 回答の事象を書く書き手（progress.json の actors のキー。回答した者は payload の by に分けて残す）
CONDUCTOR, ORGANIZER = "conductor", "organizer"


def _event_kind(kind: str) -> str:
    """進行の事象の種類（コントラクト `workflow/progress.json` のスプリントの行）。表に無ければ import の時点で `KeyError`。"""
    return model.rules()[("sprint", kind)].kind


# 事象の種類。行を終える事象の種類は、終えた行の状態とステップの記録の status にも使う
STARTED = _event_kind("started")
STEP_EVENT = _event_kind("step_recorded")
ANSWERED = _event_kind("answered")
FAILED = _event_kind("failed")
FINISHED = _event_kind("finished")
# 証跡を PR へ投稿する前の記録（回答の確定に失敗しても、承認は取り消す対象を指せ、却下は先の承認を数えない）
APPROVAL_POSTING = _event_kind("approval_posting")
# 工程を開き直す事象。これより前の結果・出力・承認は、記録に残るが今の判断に使わない
REOPENED = stages.REOPENED_EVENT
# 承認ゲートの工程を手で終えて、承認を待つ事象（`ndf progress finish`）
FINISH_HELD = _event_kind("finish_held")
# 工程を終えた後の進捗記録の同期と、その後の `resync` の結果。終了の事象があってこれが無ければ、同期を確かめていない
# （打ち直した `units run` が最後の 1 件を読む）
COMPLETION_SYNCED = _event_kind("completion_synced")
# 失敗した行を待ちへ戻す事象（`ndf progress retry` と同じ種類）
RETRY_EVENT = _event_kind("retry")
# 延長枠切れで止まった工程の続け方の回答・設定の書き換えの前・後の記録（`ndf progress recover`。工程の状態を変えない。#5120）
RECOVERY_ANSWERED = _event_kind("recovery_answered")
RECOVERY_APPLYING = _event_kind("recovery_applying")
RECOVERY_APPLIED = _event_kind("recovery_applied")
# 工程の定義の写しの工程の順を置き換えた事象（このリリースの前に始めた状態機械の移行。#4409 の決定 6）
DEFINITION_MIGRATED = _event_kind("definition_migrated")
# デプロイの工程の回答待ちと回答の payload のキー: リリースしないで閉じる用途とその理由、起きたリリースの追認、
# 読んだ記録の PR。`NO_RELEASE` は、それで無効にした工程の事象の `cause` でもある（このデプロイを開き直すと有効に戻す）
NO_RELEASE, NO_RELEASE_REASON = "no_release", "no_release_reason"
AFTER_RELEASE, RECORD_PR = model.AFTER_RELEASE, "record_pr"
# 文脈のリリースの PR の番号のキー（承認ゲートの回答が書き、手で終えるデプロイの工程の確かめが読む）
RELEASE_PR = "release_pr"
# 文脈のまとめの PR（上げるユニットが無いまとめ）の番号のキー。まとめの PR はリリース記録を持たないので、`release_pr` の代わりに
# 承認ゲートの回答が書く（#5119 の決定 5）
RELEASE_BUNDLE = "release_bundle"


def unrecorded_release(context: Mapping[str, Any]) -> bool:
    """まとめの PR で入り、リリース記録の無いリリースか（文脈に `release_bundle` があり `release_pr` が無い。#5119 の決定 5）。

    後の工程（デプロイの工程を手で終える確かめ）は、このときリリース記録を探さずに進む。`release_pr` を書き忘れた別の経路の
    古い文脈は `release_bundle` も持たないので、これまでどおり記録を探す。"""
    return bool(context.get(RELEASE_BUNDLE)) and not context.get(RELEASE_PR)


# 出したリリースのリクエストの記録（ステートマシン全体の事象。`gate.requests`）
REQUEST_ISSUED = _event_kind("request_issued")
# 工程を無効にする事象の種類
DISABLED = _event_kind("disabled")
# 移行で並べ替える工程（定義の id）。クリーンアップをデプロイの直後へ移す
CLEANUP_STAGE_ID, DEPLOY_STAGE_ID = "cleanup", "deploy"
# 作業の保存先（チェックアウトの保存先の下。保存先の名前と場所は `store` が持つ）
WORK_DIR, work_root = store.WORK_DIR, store.work_root
# 承認資料の保存先（状態機械の作業の保存先 `work_root` の下）
MATERIAL_DIR = "gate-materials"
# 承認の後に文書だけが加わって出し直さなかった head の保存先（承認資料の隣）
ACCEPTED_SUFFIX = ".accepted.json"


def _accepted_path(work: Path, gate_id: str) -> Path:
    return work / MATERIAL_DIR / f"{gate_id}{ACCEPTED_SUFFIX}"


def write_accepted_head(work: Path, gate_id: str, head: Optional[str]) -> None:
    """質問 `gate_id` の承認を、出し直さずに `head` へ繰り上げたことを残す。"""
    path = _accepted_path(work, gate_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"head": head}) + "\n", encoding="utf-8")


def read_accepted_head(work: Path, gate_id: str) -> Optional[str]:
    """質問 `gate_id` の承認を繰り上げた head（繰り上げていなければ None）。"""
    path = _accepted_path(work, gate_id)
    if not path.exists():
        return None
    return str(json.loads(path.read_text(encoding="utf-8"))["head"])


@dataclass(frozen=True)
class View:
    """1 つのトランザクションで読んだステートマシン（最新の改訂・定義・事象）。"""

    machine_id: str
    rev: int
    snap: stages.Snapshot
    doc: dict[str, Any]
    events: list[model.Event]

    @property
    def rows(self) -> dict[str, model.RowState]:
        return model.fold(self.events, self.rev)

    @property
    def whole(self) -> Optional[str]:
        return model.table_state("sprint", self.events)

    def row_events(self, stage: str) -> list[model.Event]:
        return [e for e in self.events if e.draft.row_key == stage and e.draft.rev == self.rev]

    def context(self) -> dict[str, Any]:
        """スプリントの文脈。作成の時点の値に、工程が書いた出力（`outputs_recorded`）を順に重ねる。"""
        return stages.compose_context(self.doc["context"], stages.recorded_outputs(self.events, self.rev))

    def input_context(self) -> dict[str, Any]:
        """工程の入力を解く文脈。`run`（実行を指す値）を持たない旧いステートマシンは、ID から導いた値を足す
        （`requirements_stage.context_run`。工程の任意の入力 `run` が、単位ごとの確認とスプリント PR の前の全件の確認で同じ
        値になる。#4735）。"""
        found = self.context()
        return {**found, requirements_stage.RUN: requirements_stage.context_run(found, self.machine_id)}

    def stage_events(self, stage: str) -> list[model.Event]:
        """工程のすべての改訂の事象（開き直しや改訂で消えない記録を読む）。"""
        return [e for e in self.events if e.draft.row_key == stage]

    def last_reopened(self, stage: str) -> int:
        """工程の直近の開き直しの事象の番号（無ければ 0）。"""
        cut = stages.reopened_at(self.events)
        return cut[stage] if stage in cut else 0

    def last_pr(self) -> Optional[int]:
        """最後に記録した文脈の `pr`。開き直しで今の文脈から外れたものも含む（進捗記録の PR の欄を書く番号）。"""
        for ev in reversed(self.events):
            if ev.draft.kind != stages.OUTPUTS_EVENT or ev.draft.rev != self.rev:
                continue
            pr = result.outputs_of(event_payload(ev)).get("pr")
            if isinstance(pr, int):
                return pr
        pr = self.doc["context"].get("pr")
        return pr if isinstance(pr, int) else None


def event_payload(ev: model.Event) -> dict[str, Any]:
    """事象の payload。無ければ空。"""
    return ev.draft.payload if ev.draft.payload is not None else {}


def reopen_warnings(events: Iterable[model.Event], stage: str, reason: Optional[str] = None) -> Optional[list[str]]:
    """工程 `stage` の開き直しの事象（`reason` を渡せば、その理由のもの）に、開き直しの結果で返した警告として残した `warnings`
    （取り下げなかった質問の ID・ファイルの場所・理由など）。残していなければ（警告を残す前のバージョンの記録）None。書くのは `ndf.progress.gate.finishing` の開き直しで、
    結果を受け取れなかった再送が、初回と同じ警告を返すのに使う。"""
    for ev in events:
        if ev.draft.kind == REOPENED and ev.draft.row_key == stage and (reason is None or ev.draft.reason == reason):
            held = event_payload(ev).get("warnings")
            return [str(w) for w in held] if isinstance(held, list) else None
    return None


def last_event(events: Iterable[model.Event], kind: str) -> Optional[model.Event]:
    """種類 `kind` の最後の事象。無ければ None。"""
    found = None
    for ev in events:
        if ev.draft.kind == kind:
            found = ev
    return found


def _finished(v: View, stage: str) -> bool:
    rows = v.rows
    return stage in rows and rows[stage].state == FINISHED


def completion_sync_drafts(v: View, stage: str, warnings: Sequence[str], failures: Sequence[dict[str, Any]]) -> list[model.EventDraft]:
    """終えた工程の進捗記録の同期の結果を残す事象の下書き。工程が終了でなければ空。

    `warnings` は同期の前に出た警告、`failures` は書けなかった保存先（`records.SyncFailure.stored`）。
    """
    if not _finished(v, stage):
        return []
    payload = {"warnings": list(warnings), "failures": list(failures)}
    return [model.EventDraft(COMPLETION_SYNCED, ACTOR, stage, payload=payload, rev=v.rev)]


def resync_drafts(v: View, stage_id: str, failures: Sequence[dict[str, Any]]) -> list[model.EventDraft]:
    """`resync` の結果を、定義の id が `stage_id` の工程の同期の結果として残す事象の下書き。

    工程を流して終えていない・ステートマシンが終わっていて書けない・残した結果と書けなかった保存先が同じなら空。
    """
    stage = next((s.name for s in v.snap.stages if s.id == stage_id), None)
    if stage is None or model.is_terminal(v.whole) or last_event(v.row_events(stage), FINISHED) is None:
        return []
    found = last_event(v.row_events(stage), COMPLETION_SYNCED)
    held = event_payload(found) if found is not None else None
    if held is not None and held["failures"] == list(failures):
        return []
    return completion_sync_drafts(v, stage, held["warnings"] if held is not None else [], failures)


def _resync_hint(machine_id: str) -> str:
    """同期の警告の末尾に付ける、揃え直す手順の案内。"""
    return f"`ndf progress resync {machine_id}` で揃える"


def sync_warnings(machine_id: str, failures: Sequence[dict[str, Any]]) -> list[str]:
    """書けなかった保存先の警告。初回と打ち直しが同じ値から組む。"""
    return [f"{failure_summary(f)}。{_resync_hint(machine_id)}" for f in failures]


def completion_warnings(v: View, stage: str) -> list[str]:
    """終えた工程の打ち直しに返す警告。同期の結果が残っていなければ（同期の途中で中断した）、そのことを返す。"""
    if not _finished(v, stage):
        return []
    found = last_event(v.row_events(stage), COMPLETION_SYNCED)
    if found is None:
        return [f"工程 {stage} の後の進捗記録の同期を確かめていない。{_resync_hint(v.machine_id)}"]
    held = event_payload(found)
    return [*held["warnings"], *sync_warnings(v.machine_id, held["failures"])]


def migrated_order(snap: stages.Snapshot, events: Sequence[model.Event]) -> stages.Snapshot:
    """事象 `definition_migrated` があれば、その工程の順に並べ替えた写し。無い・工程の名前の集合が合わなければ写しのまま。

    写しそのもの（`sha256`・`definition_version`）は書き換えない（写しの由来を残す）。
    """
    held = next((event_payload(e).get("order") for e in events if e.draft.kind == DEFINITION_MIGRATED), None)
    by_name = {s.name: s for s in snap.stages}
    if not isinstance(held, list) or sorted(map(str, held)) != sorted(by_name) or len(held) != len(by_name):
        return snap
    return replace(snap, stages=tuple(by_name[str(n)] for n in held))


def _new_order(v: View) -> Optional[list[str]]:
    """古い順（クリーンアップ → デプロイ）の写しで、デプロイが始まっておらず、クリーンアップが終わっていなければ、
    クリーンアップをデプロイの直後へ移した工程の名前の並び。移さないなら None。"""
    if any(e.draft.kind == DEFINITION_MIGRATED for e in v.events):
        return None
    ids = [s.id for s in v.snap.stages]
    if CLEANUP_STAGE_ID not in ids or DEPLOY_STAGE_ID not in ids or ids.index(CLEANUP_STAGE_ID) > ids.index(DEPLOY_STAGE_ID):
        return None
    cleanup, deploy = (v.snap.stages[ids.index(i)] for i in (CLEANUP_STAGE_ID, DEPLOY_STAGE_ID))
    if v.row_events(deploy.name) and any(e.draft.kind == STARTED for e in v.row_events(deploy.name)):
        return None
    row = v.rows.get(cleanup.name)
    if row is not None and row.state == FINISHED:
        return None
    names = [s.name for s in v.snap.stages if s.name != cleanup.name]
    names.insert(names.index(deploy.name) + 1, cleanup.name)
    return names


def migration_drafts(v: View) -> list[model.EventDraft]:
    """クリーンアップをデプロイの直後へ移す事象の下書き（移さなければ空）。クリーンアップが開いた PR で止まった
    （`precondition` の失敗）状態機械は、失敗を待ちへ戻す事象も足す。"""
    order = _new_order(v)
    if order is None:
        return []
    moved = model.EventDraft(
        DEFINITION_MIGRATED, ACTOR, None, reason="クリーンアップをデプロイの後へ移した", payload={"order": order}, rev=v.rev
    )
    cleanup = next(s.name for s in v.snap.stages if s.id == CLEANUP_STAGE_ID)
    row = v.rows.get(cleanup)
    if row is None or row.state != FAILED:
        return [moved]
    # 開いた PR で止まったクリーンアップは、デプロイの後に流し直すまで結果を使わない（失敗を待ちへ戻す）
    why = "クリーンアップをデプロイの後へ移したので、デプロイの後に流し直す"
    return [moved, model.EventDraft(RETRY_EVENT, CONDUCTOR, cleanup, reason=why, rev=v.rev)]


def ends_approvals(ev: model.Event) -> bool:
    """工程の事象 `ev` より前の回答を承認として読まないか。開き直し・手で終えた回答待ち・質問の出し直し（承認ゲートの待ちを
    報告なしで書き直した記録）が当たる。"""
    if ev.draft.kind in (REOPENED, FINISH_HELD):
        return True
    p = event_payload(ev)
    return ev.draft.kind == STEP_EVENT and p.get("status") == "waiting" and p.get("report") is None


# 投稿前の記録（`APPROVAL_POSTING`）の payload で、却下か変更要求の投稿だと示すキー（値は承認ゲートの区分）
REJECTING_KEY = "rejecting"


def posts_rejection(ev: model.Event) -> bool:
    """事象 `ev` が、却下か変更要求の投稿を試みた記録か（その承認ゲートの区分は payload の `REJECTING_KEY`）。先の承認を失効させる。"""
    return ev.draft.kind == APPROVAL_POSTING and REJECTING_KEY in event_payload(ev)


def closes_only(payload: Mapping[str, Any]) -> bool:
    """回答が、デプロイの工程を閉じるためだけの確認（実行済みのリリースの追認 `after_release` か、リリースせずに閉じる
    `no_release`）か。マージや後の操作の事前の承認に数えない。"""
    return payload.get(AFTER_RELEASE) is True or payload.get(NO_RELEASE) is True


def no_release_disables(v: View, stage: str) -> list[model.EventDraft]:
    """デプロイの工程 `stage` をリリースしないで終えるとき、出したバージョンを読む未着手の工程を無効にする事象。"""
    rows = v.rows
    names = [s.name for s in v.snap.stages if PRODUCT_VERSION in s.inputs and (s.name not in rows or rows[s.name].state == "pending")]
    payload = {"cause": NO_RELEASE, "stage": stage}
    return [model.EventDraft(DISABLED, CONDUCTOR, n, reason="デプロイなし", payload=payload, rev=v.rev) for n in names]


_UNSEEN: Any = object()


class StageAnswers:
    """工程の事象を新しい順にたどる走査を 1 本だけ持つ（#4513）。走査は工程の直近の開き直しで止まる。

    走査は手で終えた回答待ちと質問の出し直しでも止まる（`ends_approvals`）。
    たどった事象ごとに「最新の承認の回答」と「リリース承認ゲートへの最後の回答とその次の事象」の両方を照らし、最初に当たった
    ものを覚える。`approved` と `release_gate` は、覚えた値があればそれを返し、無ければ止まった所から古い方へ続ける。
    どの順で何回呼んでも、たどる事象の数は工程の事象の数を超えない。
    """

    def __init__(self, v: View, stage: str) -> None:
        self._events = iter(reversed(v.events))
        self.view = v
        self.stage = stage
        self._newer: Optional[model.Event] = None
        self._approved: Any = _UNSEEN
        self._gate: Any = _UNSEEN

    def _advance(self) -> bool:
        """事象を 1 つ古い方へ進める。尽きたら覚えていない値を None にして偽を返す。"""
        ev = next(self._events, None)
        if ev is not None and ev.draft.row_key == self.stage and ends_approvals(ev):
            self._events, ev = iter(()), None
        if ev is None:
            self._finish()
            return False
        self._record(ev)
        return True

    def _finish(self) -> None:
        """走査を終える。覚えていない値を None にする。"""
        self._approved = None if self._approved is _UNSEEN else self._approved
        self._gate = None if self._gate is _UNSEEN else self._gate

    def _record(self, ev: model.Event) -> None:
        """たどった事象 1 件を照らし、最初に当たった承認の回答とリリース承認ゲートへの回答を覚える。"""
        if ev.draft.kind == ANSWERED and ev.draft.row_key == self.stage:
            p = event_payload(ev)
            if self._approved is _UNSEEN and p.get("answer") == invoke.APPROVED:
                self._approved = ev
            if self._gate is _UNSEEN and p.get("kind") == invoke.LISTEN and p.get("gate") == model.release_gate():
                self._gate = (ev, self._newer)
        self._newer = ev

    def approved(self) -> Optional[model.Event]:
        """工程の最新の承認の回答の事象。無ければ None。"""
        while self._approved is _UNSEEN and self._advance():
            pass
        return self._approved

    def release_gate(self) -> Optional[tuple[model.Event, Optional[model.Event]]]:
        """リリース承認ゲートへの最後の回答と、その次の事象（無ければ None）。回答が無ければ None。"""
        while self._gate is _UNSEEN and self._advance():
            pass
        return self._gate


def released_answer(answers: StageAnswers) -> Optional[Recorded]:
    """リリース承認ゲートへの最後の回答がオーガナイザーの承認で、次の事象が値を書いていれば、その記録済みの値（#4513）。

    値は `product_version` と、同じ事象に書いた `delivery`・`release_store`・`release_bundle`（まとめの PR で入ったとき。#5119。
    無ければ None）。ほかは None。
    """
    q = _released_payload(answers)
    if q is None:
        return None
    outputs = result.outputs_of(q)
    store_kind = q.get("release_store")
    kind = store_kind if isinstance(store_kind, str) else None
    return recorded_of(outputs.get(PRODUCT_VERSION), outputs.get(DELIVERY), kind, outputs.get(RELEASE_BUNDLE))


def released_bundle(answers: StageAnswers) -> Optional[str]:
    """リリース承認ゲートへの最後の回答がオーガナイザーの承認で、次の事象が書いたまとめの PR の番号（文脈の `release_bundle`）。
    無ければ None。手で書いた工程の出力はこの値を差し替えられない（反映の根拠は承認ゲートの記録だけから取る。#5119）。"""
    q = _released_payload(answers)
    got = result.outputs_of(q).get(RELEASE_BUNDLE) if q is not None else None
    return str(got) if got else None


def _released_payload(answers: StageAnswers) -> Optional[dict[str, Any]]:
    """リリース承認ゲートへの最後の回答がオーガナイザーの承認なら、その次の値を書いた事象の payload。ほかは None。"""
    found = answers.release_gate()
    if found is None:
        return None
    ev, after = found
    p = event_payload(ev)
    if p.get("answer") != invoke.APPROVED or p.get("by") != ORGANIZER or after is None or after.draft.kind != stages.OUTPUTS_EVENT:
        return None
    return event_payload(after)


# --- フェーズの境（#4050） ---------------------------------------------------------------------------
# 順序（requires）を満たした工程の候補と、フェーズの最初の工程の手前で入るか待つかの判定。外との接点は `run.Env` の
# `hold`・`hold_all`・`peek` だけで、レーン（`ndf.progress.lane`）を import しない。計画の外では `hold` が None を返す


def stage_state(v: View, s: stages.StageDef) -> Optional[str]:
    return v.rows[s.name].state if s.name in v.rows else None


def phase_done(v: View, phase: str) -> bool:
    """フェーズの工程がすべて終わったか（完了・無効・中止）。モードに工程の無いフェーズは真。"""
    return all(model.is_terminal(stage_state(v, s)) for s in v.snap.stages if s.phase == phase)


RETRO_STAGE_ID = "retrospective"


def _retro_enabled(v: View) -> bool:
    """振り返りの工程がステートマシンにあって終わったか。無い・無効・中止なら偽（#3092 の前提 4）。"""
    return any(s.id == RETRO_STAGE_ID and _finished(v, s.name) for s in v.snap.stages)


TABLE_FACTS: dict[str, Callable[[View], bool]] = {"retro_enabled": _retro_enabled}  # ステートマシンから求める条件の語


def phase_started(v: View, s: stages.StageDef) -> bool:
    """行が工程 `s` のフェーズの工程を 1 つでも始めたか（スプリントの記録で読み、計画の記録を読まない）。"""
    return any(ev.draft.kind == STARTED for t in v.snap.stages if t.phase == s.phase for ev in v.row_events(t.name))


def phase_offered(v: View, s: stages.StageDef) -> bool:
    """未着手の工程 `s` が候補になるか: フェーズの requires がすべて終わり、同じフェーズの前の工程が終わっている。"""
    assert v.snap.phases is not None and s.phase is not None
    before = [t for t in v.snap.stages[: v.snap.stages.index(s)] if t.phase == s.phase]
    requires = v.snap.phases[s.phase].requires
    return all(phase_done(v, r) for r in requires) and all(model.is_terminal(stage_state(v, t)) for t in before)


def _needed_phases(v: View, phase: str) -> set[str]:
    """フェーズ `phase` と、その requires をたどって先に終わっている必要があるフェーズ。"""
    assert v.snap.phases is not None
    need, todo = set(), [phase]
    while todo:
        p = todo.pop()
        if p not in need:
            need.add(p)
            todo.extend(v.snap.phases[p].requires)
    return need


def stage_ready(v: View, s: stages.StageDef) -> bool:
    """動いている・失敗した工程 `s` を候補より先に返してよいか: `s` が依存する前の工程がすべて終わっている。

    開き直した前の工程（`reopened`。#4520）が未着手なら偽で、その工程を先に流す。依存は、フェーズの表があれば `s` のフェーズと
    その requires をたどったフェーズの前の工程、表の無い旧形式とフェーズの無い工程は前の工程すべて。
    """
    earlier = v.snap.stages[: v.snap.stages.index(s)]
    if v.snap.phases is not None and s.phase is not None:
        need = _needed_phases(v, s.phase)
        earlier = [t for t in earlier if t.phase in need]
    return all(model.is_terminal(stage_state(v, t)) for t in earlier)


def phase_candidates(v: View) -> tuple[stages.StageDef, ...]:
    """始めてよい未着手の工程を定義の並びの順に返す。フェーズの無い工程（クリーンアップ）でそこで止める。

    フェーズの無い工程は、前の工程がすべて終わっているときだけ（単独で）候補にする。クリーンアップはデプロイのマージと
    確定仕様化が入力に取る worktree・ブランチを片付けるので、前の工程が待つ間に始めると戻せない。
    フェーズの表を持たない旧形式のスナップショットは、今のとおり定義の並びで最初の終わっていない工程だけを返す。
    """
    out: list[stages.StageDef] = []
    pending = False
    for s in v.snap.stages:
        state = stage_state(v, s)
        if model.is_terminal(state):
            continue
        if state in ("running", "failed"):  # 依存する前の工程を開き直して後回しにした工程（`stage_ready`）は候補にしない
            pending = True
            continue
        if v.snap.phases is None or s.phase is None:
            return tuple(out) if pending else (s,)
        pending = True
        if phase_offered(v, s):
            out.append(s)
    return tuple(out)


def at_phase_border(v: View, s: stages.StageDef) -> bool:
    """工程 `s` が、行がまだ入っていないフェーズの最初の工程か。フェーズの表の無い旧形式とフェーズの無い工程は偽。"""
    return v.snap.phases is not None and s.phase is not None and not phase_started(v, s)


@dataclass(frozen=True)
class PhaseChoice:
    """候補から決めたこと（どれか 1 つ）。`stage` は始める工程、`held` は全候補が待つときの待ち、`ended` は終わった行の状態、
    `register` は書くパスの登録が無くて入れない工程（確定仕様化）、`refused` は境でない手に付いた登録の誤り、
    `review` は待つ間に変わったファイルの確認を待つ工程（実装）、`failed` は基のブランチを取得できなかった理由。
    `drift` は待った行の変わったファイル（`stage` と `review` に付く。待たなかった行は None）。"""

    stage: Optional[stages.StageDef] = None
    held: Optional[Mapping[str, Any]] = None
    ended: Optional[str] = None
    register: Optional[stages.StageDef] = None
    refused: Optional[str] = None
    review: Optional[stages.StageDef] = None
    drift: Optional[list[str]] = None
    failed: Optional[str] = None


def registered_border(v: View, s: stages.StageDef) -> bool:
    """工程 `s` が、入る前に書くパスの登録が要るフェーズ（確定仕様化）の境か。"""
    return at_phase_border(v, s) and v.snap.phases is not None and s.phase is not None and v.snap.phases[s.phase].registered


def _border_hold(st: store.Store, machine_id: str, v: View, s: stages.StageDef, env: Any, paths: Optional[list[str]]) -> Any:
    if not at_phase_border(v, s):
        return None
    assert s.phase is not None
    with store.transaction(st) as conn:
        return env.hold(conn, machine_id, s, s.phase, paths if registered_border(v, s) else None)


def _border_pick(got: Any, s: stages.StageDef) -> Optional[PhaseChoice]:
    """1 つの候補の `Env.hold` の結果。入る（か計画の外）なら始め、確認待ち・取得の失敗・終わった行なら止まる。待つなら None。"""
    if got is None:
        return PhaseChoice(stage=s)
    if got.enter:
        return PhaseChoice(stage=s, drift=got.drift)
    if got.review:
        return PhaseChoice(review=s, drift=got.drift)
    if got.failed is not None:
        return PhaseChoice(failed=got.failed)
    if got.record is not None:
        # 待ちの解けた行が予約を持たずに入ろうとした（`lane.enter_phase`）。書いてある待ちのまま止まる（#5151）
        return PhaseChoice(held=got.record)
    return PhaseChoice(ended=got.ended) if got.ended is not None else None


def choose_phase(
    st: store.Store, machine_id: str, v: View, candidates: Sequence[stages.StageDef], env: Any, paths: Optional[list[str]] = None
) -> PhaseChoice:
    """候補を前から順に見て、フェーズの境で待たない最初の工程を選ぶ。全候補が待てば `Env.hold_all` で待ちを 1 回書く。

    `paths` は確定仕様化に入る登録（`--spec-paths`）で、候補に確定仕様化の境が無ければ引数の誤りにする。登録が無くて入れない
    候補（register）は待ちとして書かず、ほかの候補が入れなければ全候補の後で登録を求める。
    確かめ直すと待つ先が空いた候補（retry）は `Env.hold` を 1 回だけ打ち直し、また待てば書かずに待ちを返す。
    """
    if paths is not None and not any(registered_border(v, s) for s in candidates):
        return PhaseChoice(refused="--spec-paths は確定仕様化に入る手前の next にだけ付ける")
    held, register = [], None
    for s in candidates:
        got = _border_hold(st, machine_id, v, s, env, paths)
        picked = _border_pick(got, s)
        if picked is not None:
            return picked
        if got.register:
            register = register or s
        else:
            held.append(got.held)
    if register is not None:
        return PhaseChoice(register=register)
    with store.transaction(st) as conn:
        got = env.hold_all(conn, machine_id, held)
    if got.retry is not None:
        s = next(c for c in candidates if c.name == got.retry)
        again = _border_hold(st, machine_id, v, s, env, paths)
        picked = _border_pick(again, s)
        if picked is not None:
            return picked
        if again.register:
            return PhaseChoice(register=s)
        item = again.held
        return PhaseChoice(held={"phase": [item.phase], "waiting": {item.phase: list(item.waiting)}, "stage": [item.stage]})
    return PhaseChoice(ended=got.ended) if got.ended is not None else PhaseChoice(held=got.record)


def peek_phase(st: store.Store, v: View, s: Optional[stages.StageDef], env: Any, deadline: Optional[float] = None) -> Optional[PhaseChoice]:
    """次に始める工程 `s` がフェーズの境なら、書かずに今の待ち（`row_held` の中身）か確認待ちを読む。無い・`env` が無ければ None。

    `deadline` は読みの期限（`store.read`。省けば今から `progress.busy-timeout`）。"""
    if s is None or env is None or not at_phase_border(v, s):
        return None
    got = store.read(st, lambda conn: env.peek(conn, v.machine_id), deadline)
    if got is None:
        return None
    if got.review:
        return PhaseChoice(review=s, drift=got.drift)
    return PhaseChoice(held=got.record) if got.record is not None else None


def phase_report(tool: str, metrics: Mapping[str, Any], got: PhaseChoice, machine_id: str = "") -> dict[str, Any]:
    """工程を始めない PhaseChoice の結果。待ちは `next` を持たない（待ちが解けると耐久ワークフローが起動し直す）。

    登録の求めは、記録を書かずに、書く確定仕様のパスを `--spec-paths` で登録する `next` を返す。
    """
    if got.refused is not None:
        return result.stopped(tool, "precondition", got.refused, metrics=dict(metrics))
    if got.register is not None:
        s = got.register
        summary = f"工程 {s.name} に入る前に、書く確定仕様のパスを登録する（`--spec-paths <パス>...`。重なりを見ないなら none）"
        nxt = result.command(tool, "next", machine_id, ask=("spec-paths",))
        return result.result(tool, result.OK, summary, metrics={**metrics, "register": {"phase": s.phase, "stage": s.name}}, next=nxt)
    if got.ended is not None:
        detail = f"スプリントのレーンの行は{model.label(got.ended)}で、工程を始めない"
        return result.stopped(tool, "precondition", detail, metrics=dict(metrics))
    if got.failed is not None:
        return result.stopped(tool, "work_stopped", got.failed, metrics=dict(metrics))
    if got.review is not None:
        return drift_report(tool, metrics, got.review, got.drift, machine_id)
    assert got.held is not None
    waiting = "・".join(f"{p}: {', '.join(w)}" for p, w in got.held["waiting"].items())
    summary = f"工程 {'・'.join(got.held['stage'])} の手前でフェーズの待ちに入った（{waiting}）。{TURN_END}"
    return result.result(tool, result.OK, summary, metrics={**metrics, "held": dict(got.held)})


def drift_report(tool: str, metrics: Mapping[str, Any], s: stages.StageDef, drift: Optional[list[str]], machine_id: str) -> dict[str, Any]:
    """待つ間に変わったファイルの確認の結果。工程を始めず、確かめて続けると決めたら `--drift-reviewed <理由>` で打つ `next` を返す。

    `drift` が None なのは差分を読めなかった行で、空と区別して返す（何が変わったか分からないので確かめる）。
    """
    if drift is None:
        found = "待つ間に基のブランチで変わったファイルを読めなかった"
    else:
        found = f"待つ間に touches に当たるファイルが {len(drift)} 件変わった"
    summary = f"工程 {s.name} の実装の待ちが解けた。{found}。設計の前提を確かめてから `--drift-reviewed <理由>` で続ける"
    nxt = result.command(tool, "next", machine_id, ask=("drift-reviewed",))
    return result.result(tool, result.OK, summary, metrics={**metrics, "drift": drift}, next=nxt)


def note_drift_review(st: store.Store, machine_id: str, write: Callable[[Any, str, str], Any], reviewed: Optional[str]) -> None:
    """`--drift-reviewed` の理由があれば、工程を選ぶ前に変わったファイルの確認を記録する（`Env.review_drift`）。"""
    if reviewed is not None:
        with store.transaction(st) as conn:
            write(conn, machine_id, reviewed)


def with_drift(out: dict[str, Any], drift: Optional[list[str]]) -> dict[str, Any]:
    """実装の待ちが解けて始めた行の結果の `metrics` に、変わったファイルを載せる（待たなかった行の `drift` は None で、載せない）。"""
    if drift is not None:
        out["metrics"] = {**(out["metrics"] if "metrics" in out else {}), "drift": drift}
    return out


def add_drift_reviewed(ap: Any) -> None:
    """`next` の `--drift-reviewed`（待つ間に変わったファイルを読んで、続けると判断した理由）。"""
    ap.add_argument("--drift-reviewed", metavar="REASON", help="実装の待ちの間に変わったファイルを確かめて、続けると判断した理由")


def add_spec_paths(ap: Any) -> None:
    """`next` の `--spec-paths`（確定仕様化に入る前に登録する、書く確定仕様のパス）。"""
    ap.add_argument(
        "--spec-paths",
        nargs="+",
        metavar="PATH",
        help="確定仕様化に入る前に登録する、書く確定仕様のパス（glob 可）。重なりを見ないなら none",
    )


def spec_paths_arg(values: Optional[Sequence[str]]) -> Optional[list[str]]:
    """`--spec-paths` の値。付いていなければ None、`none` だけなら重なりを見ない空の登録。"""
    if values is None:
        return None
    return [] if list(values) == ["none"] else list(values)
