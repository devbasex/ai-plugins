"""工程の開き直しが承認を取り消す記録（`write_revocations`）を書く。

承認した対象へ担い手 `reopen` の却下の行を足して承認を取り消し、PR をマージキューから外す。行の形と判定は
`core.merge_approval` が持ち、ここは取り消しの書き込みだけを持つ（`merge_approval` が 1,000 行の上限を超えないよう分けた）。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence

from ndf.adapters.github import Authored, GitHub, Viewer, same_repo
from ndf.adapters.publish import Publisher
from ndf.core.approval_words import APPROVED, REJECTED, REOPEN_BY
from ndf.core.merge_approval import (
    MergeRow,
    MergeTarget,
    Revocation,
    TrailError,
    _live_approvals,
    _points_at,
    _require_login,
    _unedited_rows,
    _written_by,
    render_merge_row,
    same_writer,
)


def write_revocations(hub: GitHub, revocations: Sequence[Revocation], viewer: Viewer) -> None:
    """対象ごとに、`approvals` の承認を担い手 `reopen` の却下の行で取り消し、PR をマージキューから外す。

    最新の承認が `approvals` の承認なら、先の承認をすべて取り消す却下を投稿する。それ以外（残る承認が別のものか、
    後の通常の却下で承認が無い）なら、`approvals` の承認だけを指す失効の行を投稿する。残す承認や通常の却下のコメントが
    後で編集・削除されても、取り消した承認を数え直さないためである。`approvals` の承認が無いか、担い手 `reopen` の行で
    失効済みなら書かない（`_not_voided`）。

    `unconfirmed` の取り消しは、PR に指した承認の行か失効の行が無ければ（投稿の前に失敗した）、行も書かず、キューから
    外すかの判定にも使わない（`_traced`）。

    キューから外すのは、残る承認の無い PR と、別のアカウントが `approvals` を今も承認と数える PR（キューに入れたのが
    どの承認かは分からない）。ただし PR の今のマージ先と HEAD が取り消す対象と違い、有効な承認を持つ PR は外さない
    （`_queued_on_another`）。行を書いた後に外し（外した後に始まる `ndf ci merge` は入れ直さない）、行を書き終えた
    打ち直しでも外す。

    別のアカウントに `reopen` の行で失効させていない `approvals` の承認があるなら、token の利用者の分を書いてキューから外した後に `TrailError`
    （そのアカウントの `ndf ci merge` は通るため）。同じ識別子の承認を token の利用者が書いていても同じ。コメントの一覧は
    PR ごとに 1 回だけ読み、公開範囲は全体で 1 回だけ照会する。打ち直しで行は増えない。`viewer` のアカウント ID が
    読めていないか、承認の対象のリポジトリが `hub.repo` と違えば、PR のコメントもキューの状態も読み書きせずに `TrailError`。"""
    _require_login(viewer)
    _reject_foreign_repos(hub.repo, revocations)
    publisher = Publisher(hub)
    read: dict[int, list[tuple[Authored, MergeRow]]] = {}
    leaving: dict[int, None] = {}
    others: dict[str, None] = {}
    applied: defaultdict[int, list[MergeTarget]] = defaultdict(list)
    for target, approvals, record_id, unconfirmed in revocations:
        if target.number not in read:
            read[target.number] = list(_unedited_rows(hub.comments(target.number)))
        found = read[target.number]
        if unconfirmed and not _traced(found, target, approvals, record_id):
            continue
        applied[target.number].append(target)
        holders, leave = _revoke_one(publisher, viewer, found, target, approvals, record_id)
        others.update(dict.fromkeys(holders))
        if leave:
            leaving[target.number] = None
    for number in leaving:
        hub.dequeue(number, keep=_queued_on_another(hub.repo, number, viewer, read[number], applied[number]))
    if others:
        names = "・".join(others)
        raise TrailError(f"取り消す承認の証跡を別のアカウント（{names}）が書いている。承認を書いたアカウントで打ち直す")


def _reject_foreign_repos(repo: str, revocations: Sequence[Revocation]) -> None:
    """承認の対象に今のリポジトリ `repo` と違うものが混ざっていれば、何も読み書きする前に `TrailError`。"""
    foreign = sorted({r.target.repo for r in revocations if not same_repo(r.target.repo, repo)})
    if foreign:
        raise TrailError(f"承認の対象のリポジトリ {'・'.join(foreign)} が今の {repo} と違う。承認の対象のリポジトリで打ち直す")


def _revoke_one(
    publisher: Publisher,
    viewer: Viewer,
    found: Sequence[tuple[Authored, MergeRow]],
    target: MergeTarget,
    approvals: frozenset[str],
    record_id: str,
) -> tuple[list[str], bool]:
    """対象 1 件の `approvals` の承認を担い手 `reopen` の却下の行で取り消す（失効済みなら書かない）。
    返すのは、まだ失効させていない承認を持つ別のアカウントと、PR をキューから外すか（残る承認が無いか、別のアカウントがいる）。"""
    mine = _written_by(found, viewer)
    live = _live_approvals(mine, target)
    holders = _other_holders(found, viewer, target, approvals)
    latest_revoked = bool(live) and _points_at(approvals, live[-1])
    kept = bool(live) and not latest_revoked
    if _not_voided(mine, target, approvals):
        voids = frozenset() if latest_revoked else approvals
        row = MergeRow(REJECTED, REOPEN_BY, target, True, record_id, voids=voids)
        publisher.comment(target.number, render_merge_row(row))
    return holders, not kept or bool(holders)


def _traced(found: Sequence[tuple[Authored, MergeRow]], target: MergeTarget, approvals: frozenset[str], record_id: str) -> bool:
    """`target` への `approvals` の承認の行か、その失効の行（キューから外すのに失敗した打ち直し）が PR にあるか。書き手は問わない。"""
    for _, row in found:
        if not row.target.same(target):
            continue
        if row.answer == APPROVED and _points_at(approvals, row):
            return True
        if row.by == REOPEN_BY and (row.record_id == record_id or not row.voids.isdisjoint(approvals)):
            return True
    return False


def _queued_on_another(
    repo: str, number: int, viewer: Viewer, found: Sequence[tuple[Authored, MergeRow]], revoked: Sequence[MergeTarget]
) -> Callable[[str, str], bool]:
    """PR をキューに残すかを、今のマージ先と HEAD（キューに入っている PR はこれが対象）から決める関数（`GitHub.dequeue` の `keep`）。
    その組が取り消す対象 `revoked` のどれとも一致せず、token の利用者の有効な承認を持つなら残す。"""
    mine = _written_by(found, viewer)

    def keep(base: str, head: str) -> bool:
        now = MergeTarget(repo, number, base, head)
        return not any(now.same(r) for r in revoked) and bool(_live_approvals(mine, now))

    return keep


def _not_voided(rows: Sequence[MergeRow], target: MergeTarget, approvals: frozenset[str]) -> bool:
    """`rows` に、担い手 `reopen` の行でまだ失効させていない `approvals` の承認があるか。

    通常の却下は数えない。その却下のコメントが後で編集・削除されると、承認がまた効くためである。"""
    counted = [r for r in rows if r.answer == APPROVED or r.by == REOPEN_BY]
    return any(_points_at(approvals, row) for row in _live_approvals(counted, target))


def _other_holders(found: Sequence[tuple[Authored, MergeRow]], viewer: Viewer, target: MergeTarget, approvals: frozenset[str]) -> list[str]:
    """`reopen` の行で失効させていない `approvals` の承認（`_not_voided`）を持つ、別のアカウントの名前。

    識別子はアカウントの間で差し引かない（投稿の後に確定が失敗した回答を別のアカウントで送り直すと、同じ識別子が両方に残る）。"""
    theirs: defaultdict[int, list[tuple[str, MergeRow]]] = defaultdict(list)
    for c, row in found:
        if c.author_id > 0 and not same_writer(c, viewer):
            theirs[c.author_id].append((c.author, row))
    return [written[-1][0] for written in theirs.values() if _not_voided([row for _, row in written], target, approvals)]
