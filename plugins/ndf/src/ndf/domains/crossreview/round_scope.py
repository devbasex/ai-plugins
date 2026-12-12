"""差分の起点に使える前のラウンドの head を git で確かめる（記録が今回の条件に合うかは `scope_decide`）。

実装の PR の起点は `read_since`（相手役・読んだ PR・比較元のブランチ・履歴だけを照らす。#3780・#3702）、設計の PR の起点は `previous_head`
（比較基点・重点・MVV なども照らす）が決める。`run` と `review-scope` は同じ関数を使う。範囲と文書の指摘の重要度の
制限（#4285）は同じ head を使う。別の条件で決まると、全差分を読み直す相手役に「前に読んだ文」の制限がかかる。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.domains.crossreview import changes, scope_decide
from ndf.domains.crossreview import finish_decide as fin

# 比較基点が変わった打ち直しで、読んでいない変更を探せず全差分にしたときの注意
UNCOMPARABLE = "比較基点が前のラウンドと違い、読んでいない変更を手元のコミットで探せないので、全差分を範囲にした"


class Since(NamedTuple):
    """実装の PR の差分の起点。`previous` は起点のラウンドの比較基点と head、`added` は比較基点が変わって新しく PR の変更に
    なったファイル、`listed` は `changes.with_new_in_pr` へ渡す読んだ一覧、`comparable` はそのファイルを探せたか（偽なら呼び手は
    全差分にする）。"""

    previous: changes.Range
    added: tuple[str, ...]
    listed: changes.Listings
    comparable: bool = True
    # 起点に選んだラウンドの記録（`review-scope` が、`run` の差し引きで範囲が変わりうるかの注意に使う。PR 5577 の r4-5）
    record: Mapping[str, Any] = {}


def previous_head(g: git.Git, state: Mapping[str, Any], basis: scope_decide.Basis, head: str) -> Optional[str]:
    """相手役の一部が読めなかったラウンドを除いた最後のラウンドの起点（`origin_start_of`）。今回の `basis` と合わないか、`head` の祖先で
    なければ、それより前のラウンドへは戻らずに None（PR の全差分を読む）。"""
    prev = latest_start(g, state, basis, head)
    return prev if prev is not None and _reachable_from(g, prev, head) else None


def latest_start(g: git.Git, state: Mapping[str, Any], basis: scope_decide.Basis, head: str) -> Optional[str]:
    """`previous_head` の、`head` の祖先かを確かめる前の起点。責了でないラウンドには git を起動しないので、全差分に決まるかも
    しれない `review-scope` はこれを使い、祖先かは範囲が決まった後に `descended` が確かめる。"""
    record = scope_decide.read_by_all_record(state, basis)
    return None if record is None else origin_start_of(g, record, basis, head)


def origin_start_of(g: git.Git, record: Mapping[str, Any], basis: scope_decide.Basis, head: str) -> str:
    """起点に選んだラウンド `record` からの差分の起点のコミット。責了したラウンドで、今回の比較の条件に合い
    （`scope_decide.starts_from_signed_off`）、責了としたコミットが `head` の祖先なら、そのコミット（責了の修正は読み直さない）。
    ほかは相手役が読んだ `head`（#4850 の決定 8）。"""
    signed = record.get(fin.SIGNED)
    commit = signed.get("commit") if isinstance(signed, Mapping) else None
    if isinstance(commit, str) and commit and scope_decide.starts_from_signed_off(record, basis) and _reachable_from(g, commit, head):
        return commit
    return str(record["head"])


def read_origin(
    g: git.Git, state: Mapping[str, Any], basis: scope_decide.Basis, head: str, confirmed: Optional[str] = None
) -> Optional[changes.Range]:
    """差分の起点（`scope_decide.origin_record` のラウンドの比較基点と head。#3780）。起点の記録が無いか、比較基点の記録が
    無いか、その head が `head` の祖先でなければ None。`confirmed` は `head` の祖先と確かめ済みのコミットで、記録の head が
    同じなら git を起動しない。"""
    found = _origin_and_range(g, state, basis, head, confirmed)
    return None if found is None else found[1]


def _origin_and_range(
    g: git.Git, state: Mapping[str, Any], basis: scope_decide.Basis, head: str, confirmed: Optional[str] = None
) -> Optional[tuple[Mapping[str, Any], changes.Range]]:
    """`read_origin` の起点のラウンドの記録と範囲。前のラウンドが差し引いた変更が戻るかを Git で確かめる必要があれば（
    `scope_decide.returns_left_out` が組を返す）、祖先の確かめを打ち、戻るなら起点にしない（PR 5577 の r4-1）。"""
    record = scope_decide.origin_record(state, basis)
    if record is None:
        return None
    base, prev = record.get(scope_decide.BASE), record.get("head")
    if not isinstance(base, str) or not base or not isinstance(prev, str):
        return None
    if prev != confirmed and not _reachable_from(g, prev, head):
        return None
    back = scope_decide.returns_left_out(record, basis)
    # 前の head が今の head の祖先なのは確かめ済みなので、同じ組（開いた PR が続けて fast-forward した）は確かめ直さない（PR 5577 の r5-7）
    if isinstance(back, tuple) and back != (prev, head) and not _reachable_from(g, *back):
        return None
    return record, changes.Range(base, prev)


def read_since(g: git.Git, state: Mapping[str, Any], basis: scope_decide.Basis, current: changes.Range) -> Optional[Since]:
    """実装の PR の差分の起点（`read_origin` のラウンドの `origin_start_of`）と、前の head からの差分に出ないので足すファイル。起点が
    無ければ None。"""
    found = _origin_and_range(g, state, basis, current.head)
    if found is None:
        return None
    record, previous = found
    previous = previous._replace(head=origin_start_of(g, record, basis, current.head))
    listed: changes.Listings = {}
    if previous.base == current.base:
        # 比較基点が同じなら新しく PR の変更になるファイルは無いので、差分を読まない
        return Since(previous, (), listed, record=record)
    added = changes.new_in_pr(g, previous, current, listed)
    if added is None:
        return Since(previous, (), listed, comparable=False, record=record)
    return Since(previous, added, listed, record=record)


def line_origin(g: git.Git, state: Mapping[str, Any], head: str, confirmed: Optional[str] = None) -> Optional[changes.Range]:
    """線引きの起点（相手役の全員が結果を返した最後のラウンドの比較基点と head。#3780）。読んだ顔ぶれと PR は問わないので、
    読んでいない相手役がいて全差分を読むラウンドにも残る。`confirmed` は差分の起点の head（`read_origin` が確かめ済み）。"""
    return read_origin(g, state, scope_decide.Basis(), head, confirmed)


def reviewed(g: git.Git, state: Mapping[str, Any], basis: scope_decide.Basis, every_section: bool) -> set[str]:
    """今の起動で引き継げる詳細レビューの記録（`scope_decide.reviewed_for`）。`run` と `review-scope` の両方がこれを呼ぶ。
    git を起動するのは、詳細レビューを求める起動（`every_section`。設計の PR）で、記録の起点が今の起点と違い、引き継ぐ候補が
    あるときだけである（PR 4638 の r4-2・r5-1・r6-2）。ほかの起動は範囲に記録を使わないので、起点が違えば本文を比べずに外す。"""
    if not every_section:
        return scope_decide.reviewed_for(state, basis)
    return scope_decide.reviewed_for(state, basis, lambda start, now, kept: _base_texts(g, start, now, kept))


def _base_texts(g: git.Git, start: str, now: str, kept: Collection[str]) -> Optional[dict[str, tuple[Optional[str], Optional[str]]]]:
    """2 つの起点の間で変わったファイルのうち、`kept` のセクションを含む文書の、両方の起点の本文。変わったファイルの名前と
    変わり方を 1 回、該当する文書があればその本文を 1 回読む（git の起動は 1〜2 回）。`review-scope` と同じく手元のオブジェクト
    だけを読み、部分クローンで欠けた blob をリモートから取得しない（PR 4638 の r1-8）。どちらかの起点が手元に無い・変わり方から
    あるはずの本文が欠けているなどで読めなければ None（記録を引き継がずに詳細レビューへ回す）。"""
    local = git.Git.offline(g.cwd)
    try:
        fields = local.diff_between(start, now, "--name-status", "-z", changes.NO_RENAMES, "--no-relative").split("\0")
        status = dict(zip(fields[1::2], fields[0::2]))
        paths = [p for p in status if p and any(s.startswith(f"{p}#") for s in kept)]
        if not paths:
            return {}
        got = local.blobs(*(f"{c}:{p}" for p in paths for c in (start, now)))
    except git.GitError:  # noqa: NDF401 外部コマンド: 起点が手元に無いなどで読めなければ、引き継がずに詳細レビューへ回す
        return None
    for i, p in enumerate(paths):
        # 追加（A）なら記録の起点に、削除（D）なら今の起点に本文が無い。ほかに無い本文は手元に無い blob なので、無いファイルと読まない
        if (got[2 * i] is None) != (status[p] == "A") or (got[2 * i + 1] is None) != (status[p] == "D"):
            return None
    text = [b.decode("utf-8", errors="replace") if b is not None else None for b in got]
    return {p: (text[2 * i], text[2 * i + 1]) for i, p in enumerate(paths)}


def descended(g: git.Git, scope: scope_decide.Scope, head: str) -> scope_decide.Scope:
    """前の head を git で確かめる前に決めた範囲のうち、前の head からの差分（`SINCE`）は、その head が `head` の祖先のときだけ
    使い、ほかは PR の全差分へ戻す。全差分の範囲には git を起動しない（`review-scope` は範囲だけを返すので、前の head が要らない）。"""
    if scope.base is None or _reachable_from(g, scope.base, head):
        return scope
    return scope_decide.Scope(scope_decide.FULL, None, ())


def _reachable_from(g: git.Git, prev: str, head: str) -> bool:
    """前の head が `head` の祖先か。巻き直しで前の変更を取り除いた後の `前の head...HEAD` は分岐点から今の側だけを表し、
    前の head からの削除が相手役に渡らない（PR 3944 の r6-7）。"""
    try:
        kept = g.is_ancestor(prev, head)
    except git.GitError:
        # 前の head のコミットが手元に無い（巻き直しで消えた）。前の head からの差分は作れないので全差分にする
        kept = False
    return kept
