"""マージ済みの PR の、設定のバージョンと承認の突き合わせ（NDF だけで照らす経路。#5099）。`ci_queue` から分けた。

マージの後に、承認した条件のとおりにマージされたかを読む。マージは済んでいるので、読めない・特定できないことで成功を失敗にせず、
警告の値（`outputs.config_drift`・`outputs.approval_revoked`）で知らせる。方式は、投入時に追加の記録へ書いた値を使う
（規則はマージの後に変わり得るため）。
"""

from __future__ import annotations

from typing import Any, Optional

from ndf.adapters import github_queue
from ndf.adapters.github_limits import GitHubError
from ndf.core import merge_approval, merge_method, release_approval
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release.dispatch_decide import epoch_of

SAME, DRIFT, UNKNOWN = "ok", "drift", "unknown"
YES, NO = "yes", "no"


def recorded_method(records: merge_approval.QueueRecords, approval: int) -> Optional[str]:
    """承認 `approval` の、経路が `self` の最新の追加の記録が書いたキューの方式（方式を書いていなければ空）。経路が `self` の記録が無ければ None。"""
    mine = [e for e in merge_approval.valid_enqueues(records, approval) if e.route == merge_method.SELF]
    return max(mine, key=lambda e: e.comment_id).merge_method if mine else None


def config_drift(w: Any, number: int, method: Optional[str]) -> str:
    """マージ直前のマージ先の設定のバージョンが承認時（`w.bound.config`）と同じなら `ok`、違えば `drift`、特定できなければ `unknown`。

    マージ後の設定は読まない。PR を適用する前のコミット（`github_queue.pre_merge_commit`）の設定を読むので、対象の PR 自身が設定を
    変えても `drift` にならず、後から設定が承認時の値に戻っても、マージの時点で違えば `drift` になる。`method` は投入時に追加の記録へ
    書いた方式（読めなければ None）で、マージ後の規則からは読まない。"""
    if method is None:
        return UNKNOWN
    try:
        pull = w.hub.pulls([number])[number]
        before = github_queue.pre_merge_commit(w.hub, number, pull.merge_sha, method) if pull is not None else None
        if pull is None or before is None:
            return UNKNOWN
        oid = github_queue.config_oid_at(w.hub, pull.base_ref, PROJECT_FILE, before)
    except GitHubError:
        return UNKNOWN
    return SAME if oid == w.bound.config else DRIFT


def revoked_before(w: Any, merged_at: Optional[str]) -> str:
    """マージされた時刻 `merged_at` より前に承認が取り消されていたかを `yes`・`no`・`unknown` で返す。

    承認が今も有効なら `no`。回答の連なりで却下に変わっていて、その回答がマージより前なら `yes`、後なら `no`。提示の更新・書き手の
    違い・記録の欠落で有効でなくなったもの、時刻を読めないもの、前後を決められない同一時刻は `unknown`（取り消しとは報告しない）。
    コメントを読めなければ `GitHubError`。"""
    seen = w.hub.comments(w.pull.number)
    if merge_approval.bound_void(seen, w.viewer, w.hub.trusts, w.bound) is None:
        return NO
    shown, trails = merge_approval.release_records(seen, w.viewer, w.bound.head, w.hub.trusts)
    latest = release_approval.latest_presentation(shown, w.bound.head)
    chain = release_approval.answer_chain(trails, latest) if latest is not None else None
    if chain is None or chain.latest is None or chain.latest.answer != merge_approval.REJECTED:
        return UNKNOWN
    answered = next((c.created_at for c in seen if c.comment_id == chain.latest.comment_id), None)
    at, merged = epoch_of(answered), epoch_of(merged_at)
    if at is None or merged is None or at == merged:
        return UNKNOWN
    return YES if at < merged else NO


def merged_warnings(w: Any, merged_at: Optional[str]) -> tuple[dict[str, Any], list[str]]:
    """マージ済みの PR の突き合わせの結果 `outputs`（`config_drift` は `drift`・`unknown` のときだけ、`approval_revoked` は取り消しなら真、
    確かめられなければ `unknown`）と、`summary` の末尾に書く注意の文。コメントを読めなければ、承認の取り消しを載せず、その旨を注意に書く。"""
    outputs: dict[str, Any] = {}
    notes: list[str] = []
    try:
        seen = w.hub.comments(w.pull.number)
        method = recorded_method(merge_approval.queue_records_of(seen, w.viewer.account_id), w.bound.approval)
    except GitHubError:
        method = None
    drift = config_drift(w, w.pull.number, method)
    if drift != SAME:
        outputs["config_drift"] = drift
        notes.append("マージ直前の設定が承認時と違う" if drift == DRIFT else "マージ直前の設定が承認時と同じか確かめられなかった")
    try:
        revoked = revoked_before(w, merged_at)
    except GitHubError:
        notes.append("承認の取り消しを確かめられなかった（コメントを読めない）")
        return outputs, notes
    if revoked == YES:
        outputs["approval_revoked"] = True
        notes.append("マージより前に承認が取り消されていた")
    elif revoked == UNKNOWN:
        outputs["approval_revoked"] = UNKNOWN
        notes.append("承認の取り消しがマージより前かを確かめられなかった")
    return outputs, notes
