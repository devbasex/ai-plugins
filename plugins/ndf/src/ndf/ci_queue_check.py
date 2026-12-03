"""キューの検査（`ndf ci queue-check`）: 項目に結び付いた承認を記録で決め、その承認が今も有効で、グループのコミットとマージ先の設定の
バージョンが承認した組み合わせと同じときだけ通す（#4795）。照らす経路で確かめられないことは失敗にする。`ci_queue` から分けた。"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable, Sequence
from typing import Any, Optional

from ndf.adapters.ci import poll
from ndf.adapters.github import Authored, GitHub, Pull, Viewer
from ndf.contracts import limits, result
from ndf.core import merge_approval, release_approval, release_config
from ndf.domains.release.dispatch_decide import epoch_of

from ndf import ci_queue
from ndf.ci_queue import MERGER, RETRY, TOOL, pr_items
from ndf.ci_queue_expiry import valid_now

_GROUP = re.compile(r"^(?:refs/heads/)?gh-readonly-queue/(?P<base>.+)/pr-(?P<number>\d+)-(?P<head>[0-9a-f]{40})$")


# --- キューの検査（`ndf ci queue-check`） -----------------------------------------------------------------------------------


def _fail(number: int, detail: str) -> dict:
    return result.stopped(TOOL, "refused", f"#{number} のキューの検査: {detail}", items=pr_items(number))


def _trusted_writers(seen: Sequence[Authored], mark: str, trusts: Callable[[Authored], bool]) -> set[int]:
    """マーカー `mark` を含むコメントの書き手のうち、write 以上の権限を持つ（`trusts` を通る）アカウントの ID。

    追加時刻は PR の公開情報なので、権限の無い人が同じ時刻の偽の記録を書けば本物より優先されてしまう。書き手をここで絞る。"""
    return {c.author_id for c in seen if mark in c.body and c.author_id > 0 and trusts(c)}


def _entries_by_any(
    seen: Sequence[Authored], entry_at: Optional[str], trusts: Callable[[Authored], bool]
) -> Optional[merge_approval.QueueEntry]:
    """信用する書き手（`trusts`）の結び付けのうち、追加時刻 `entry_at` を持つ最も新しいもの（書き手は呼び手が提示・回答の書き手と照らす）。"""
    writers = _trusted_writers(seen, merge_approval.ENTRY_MARK, trusts)
    found = [e for w in writers if (e := merge_approval.entry_binding(merge_approval.queue_records_of(seen, w), entry_at))]
    return max(found, key=lambda e: e.comment_id) if found else None


def _recent_enqueue(seen: Sequence[Authored], entry_at: Optional[str], trusts: Callable[[Authored], bool]) -> bool:
    """今の項目の追加時刻より前の、結び付けを待つ上限の秒以内に、信用する書き手（`trusts`）が投稿した有効な追加の記録があるか。"""
    at = epoch_of(entry_at)
    if at is None:
        return False
    window = float(limits.value(RETRY, "binding_seconds"))
    writers = _trusted_writers(seen, merge_approval.ENQUEUE_MARK, trusts)
    for writer in writers:
        records = merge_approval.queue_records_of(seen, writer)
        valid = {e.comment_id for a in {e.approval for e in records.enqueues} for e in merge_approval.valid_enqueues(records, a)}
        for e in records.enqueues:
            posted = epoch_of(e.created_at)
            if e.comment_id in valid and posted is not None and at - window <= posted <= at:
                return True
    return False


def entry_approved(hub: GitHub, seen: Sequence[Authored], pull: Pull, oid: Optional[str], entry_at: Optional[str]) -> bool:
    """追加時刻 `entry_at` のキューの項目に結び付いた承認が、今の HEAD・マージ先・設定のバージョン `oid` で有効か（#5133）。

    キューの検査（`queue_check`）と同じく、結び付けを書いた信用するアカウント（`_entries_by_any`）を特定し、そのアカウントの提示と
    回答で照らす（`ndf ci merge` を打ち直したアカウントの証跡だけには絞らない）。結び付けが記録した設定のバージョンも `oid` と比べる
    （キューの検査がマージ先の設定のバージョンと比べるのと同じ）。結び付けが無ければ偽。"""
    entry = _entries_by_any(seen, entry_at, hub.trusts)
    return entry is not None and entry.config == oid and valid_now(hub, seen, Viewer("", entry.author_id), pull, oid, entry)


def _binding(hub: GitHub, number: int, entry_at: Optional[str]) -> tuple[Optional[merge_approval.QueueEntry], Sequence[Authored]]:
    """項目に結び付いた承認と、読んだコメントの一覧。結び付けが無く追加の記録が新しければ、現れるまで読み直して待つ。"""
    seen = hub.comments(number)
    entry = _entries_by_any(seen, entry_at, hub.trusts)
    if entry is not None or not _recent_enqueue(seen, entry_at, hub.trusts):
        return entry, seen
    until = (epoch_of(entry_at) or ci_queue.clock()) + float(limits.value(RETRY, "binding_seconds"))
    seen, _ = poll(
        lambda: hub.comments(number),
        lambda found: _entries_by_any(found, entry_at, hub.trusts) is not None,
        until,
        lambda: ci_queue.clock(),
        lambda secs: ci_queue.sleep(secs),
    )
    return _entries_by_any(seen, entry_at, hub.trusts), seen


def add_queue_check(sub: Any, hub_of: Callable[[argparse.Namespace], GitHub]) -> None:
    """サブコマンド `queue-check` の引数（`ndf ci` の引数の表に足す）。`hub_of` は引数から GitHub の読み書きを作る。"""
    q = sub.add_parser("queue-check", help="merge queue の項目を、結び付いた承認とマージ先の設定のバージョンで照らす（#4795）")
    q.add_argument("--repo", required=True, help="<所有者>/<リポジトリ>")
    q.add_argument("--group-head", required=True, help="グループのコミット（merge_group.head_sha）")
    q.add_argument("--group-base", required=True, help="グループのマージ先のコミット（merge_group.base_sha）")
    q.add_argument("--head-ref", required=True, help="グループのブランチ名（merge_group.head_ref）")
    q.set_defaults(run=lambda args: queue_check(hub_of(args), args))


def queue_check(hub: GitHub, args: argparse.Namespace) -> dict:
    """キューの項目（グループのブランチ名 `--head-ref`）が、結び付いた承認とその時点の設定で照らせるときだけ通す。"""
    m = _GROUP.match(args.head_ref)
    if m is None:
        return result.stopped(TOOL, "invalid", f"--head-ref {args.head_ref} は merge queue のグループのブランチ名でない")
    base, number, head = m["base"], int(m["number"]), m["head"]
    group = release_config.read_queue_group(hub, number, base, args.group_head, args.group_base, head)
    entry, seen = _binding(hub, number, group.pull.enqueued_at)
    if entry is None:
        return _unbound(hub, number, head, seen)
    writer = Viewer("", entry.author_id)
    now = merge_approval.BoundNow(entry.presentation, entry.approval, head, base, entry.config, MERGER)
    void = merge_approval.bound_void(seen, writer, hub.trusts, now)
    if void is not None:
        return _fail(number, f"結び付いた承認 {entry.approval} が今の有効な承認でない（{void}）")
    if group.base_oid != entry.config:
        return _fail(number, f"キューのマージ先の設定のバージョン {group.base_oid} が承認した {entry.config} と違う")
    if group.group_oid not in (entry.config, group.head_oid):
        return _fail(number, f"グループのコミットの設定のバージョン {group.group_oid} が承認した組み合わせと違う")
    return result.result(TOOL, result.OK, f"#{number} の承認 {entry.approval} と設定のバージョンを照らした", items=pr_items(number))


def _unbound(hub: GitHub, number: int, head: str, seen: Sequence[Authored]) -> dict:
    """結び付けの無い項目: 最新の提示が `ndf ci merge` の主体を固定していれば照らす経路の項目なので失敗、ほかは照らさずに通す。"""
    shown = [p for i, c in enumerate(seen) if not c.edited and hub.trusts(c) and (p := release_approval.request_in(c, i)) is not None]
    latest = release_approval.latest_presentation(shown, head)
    if latest is not None and latest.fixed is not None and latest.fixed.merger == MERGER:
        return _fail(number, "ndf ci merge が担う提示への項目なのに、承認との結び付けの記録が無い")
    return result.result(TOOL, result.OK, f"#{number} は提示に結び付いたマージの項目でないので照らさない", items=pr_items(number))
