"""ステートマシンの事象の種類・読んだ形（`View`）と、工程の定義の写しの移行（`ndf.progress.run` から分けた）。

`View` と事象の種類は `ndf.progress.run` が読み書きと次の 1 手の判断に使う。移行（#4409 の決定 6）は、このリリースの前に
始めた状態機械の写しでクリーンアップをデプロイの直後へ移す事象を作るだけで、書くのは `run.migrate_definition` である。

承認を繰り上げた head のファイルもここで読み書きする。`gate` は `run` を読むので、`run` も読むものはその下に置く。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import result
from ndf.contracts.worker_kinds import DELIVERY, PRODUCT_VERSION, Recorded, recorded_of
from ndf.progress import invoke, model, requirements_stage, stages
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
# 工程の定義の写しの工程の順を置き換えた事象（このリリースの前に始めた状態機械の移行。#4409 の決定 6）
DEFINITION_MIGRATED = _event_kind("definition_migrated")
# デプロイの工程の回答待ちと回答の payload のキー: リリースしないで閉じる用途とその理由、起きたリリースの追認、
# 読んだ記録の PR。`NO_RELEASE` は、それで無効にした工程の事象の `cause` でもある（このデプロイを開き直すと有効に戻す）
NO_RELEASE, NO_RELEASE_REASON = "no_release", "no_release_reason"
AFTER_RELEASE, RECORD_PR = model.AFTER_RELEASE, "record_pr"
# 文脈のリリースの PR の番号のキー（承認ゲートの回答が書き、手で終えるデプロイの工程の確かめが読む）
RELEASE_PR = "release_pr"
# 出したリリースのリクエストの記録（ステートマシン全体の事象。`gate.requests`）
REQUEST_ISSUED = _event_kind("request_issued")
# 工程を無効にする事象の種類
DISABLED = _event_kind("disabled")
# 移行で並べ替える工程（定義の id）。クリーンアップをデプロイの直後へ移す
CLEANUP_STAGE_ID, DEPLOY_STAGE_ID = "cleanup", "deploy"
# 作業の保存先（チェックアウトの保存先の下）
WORK_DIR = "progress-work"
# 承認資料の保存先（状態機械の作業の保存先 `work_root` の下）
MATERIAL_DIR = "gate-materials"
# 承認の後に文書だけが加わって出し直さなかった head の保存先（承認資料の隣）
ACCEPTED_SUFFIX = ".accepted.json"


def work_root(root: Path, machine_id: str) -> Path:
    """ステートマシンごとの作業の保存先（プランの実行の保存先と作業の記録）。名前はステートマシンの識別子の sha256 の頭。"""
    return root / WORK_DIR / hashlib.sha256(machine_id.encode()).hexdigest()[: model.REPO_KEY_LENGTH]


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

    値は `product_version` と、同じ事象に書いた `delivery`・`release_store`（無ければ None）。ほかは None。
    """
    found = answers.release_gate()
    if found is None:
        return None
    ev, after = found
    p = event_payload(ev)
    if p.get("answer") != invoke.APPROVED or p.get("by") != ORGANIZER or after is None or after.draft.kind != stages.OUTPUTS_EVENT:
        return None
    q = event_payload(after)
    outputs = result.outputs_of(q)
    store_kind = q.get("release_store")
    return recorded_of(outputs.get(PRODUCT_VERSION), outputs.get(DELIVERY), store_kind if isinstance(store_kind, str) else None)
