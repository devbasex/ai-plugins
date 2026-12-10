"""`review-scope` の範囲を、手元のオブジェクトと状態の記録から決める（リモートから取得しない。#3181・#3780）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git
from ndf.domains.crossreview import changes, round_scope, scope_decide, store
from ndf.domains.records import mvv


# 前のラウンドからの範囲を返すときの注意（PR 5577 の r3-2）。`run` は、差分の比較に使う PR のマージ先との merge-base で、
# マージ先から差し引く範囲を決める。差し引く範囲が前のラウンドと違えば、前のラウンドを起点にせず全差分を読む
TARGET_UNKNOWN = (
    "PR のマージ先の取得済みの参照を手元で読めないので、マージ先から差し引く範囲が前のラウンドと同じかを確かめられない。"
    "違えば、run はこの範囲でなく全差分を読む"
)
OPEN_UNKNOWN = (
    "HEAD が PR のマージ先の祖先なので、PR の開閉で読む範囲が変わる。手元の記録だけでは開閉を確かめられないので、"
    "PR が閉じていて前のラウンドがマージ先の変更を差し引いていれば、run はこの範囲でなく全差分を読む"
)


class _Policy(Protocol):
    @property
    def main(self) -> Path: ...


class _Seats(Protocol):
    @property
    def names(self) -> tuple[str, ...]: ...


class _Settings(Protocol):
    @property
    def focus(self) -> tuple[str, ...]: ...


class ScopeSettings(Protocol):
    """範囲を決めるのに読む、実行者の設定から決まる値（`cli.Resolved`）。"""

    @property
    def policy(self) -> _Policy: ...

    @property
    def seats(self) -> _Seats: ...

    @property
    def settings(self) -> _Settings: ...

    @property
    def unit(self) -> str: ...


class _LocalBase(NamedTuple):
    """取得済みの参照だけから決めた、差分の比較元のコミットと、MVV を読む参照（決められなければ None）と、`run` がラウンドに
    記録する比較元のブランチ（決められなければ None。詳細レビューの記録を同じ比較元のものだけ使う。#3702）。"""

    commit: str
    mvv_ref: Optional[str]
    branch: Optional[str] = None


def _local_base(g: git.Git, remote: str, base: str, branch: Optional[str]) -> _LocalBase:
    """`run` の起動の始めと同じ決め方で、リモートから取得せずに比較元と MVV を読む参照を決める。

    `--base` がブランチなら、取得済みのリモートのブランチの先頭が両方になる。コミット（SHA・タグなど）なら、MVV は PR の
    マージ先のブランチから読むので、`run` がラウンドの記録に残した `branch` を使う。記録が無ければ MVV を読む参照は決められない。
    """
    tracking = f"refs/remotes/{remote}"
    commit = base if git.FULL_SHA.match(base) else None
    if commit is None:
        name = base.removeprefix(f"{remote}/")
        try:
            tip = g.rev_parse(f"{tracking}/{name}")
            return _LocalBase(tip, tip, name)
        except git.GitError:
            commit = g.commit_named(base)
    if commit is None:
        # リモートに無い手元だけのブランチ。`run` は止まるので、MVV を読む先も無い
        return _LocalBase(base, None)
    return _LocalBase(commit, f"{tracking}/{branch}" if branch is not None else None, branch)


def _local_mvv(wt: Path, ref: Optional[str]) -> tuple[str, list[str]]:
    """参照 `ref` の MVV を見分ける値と注意。確かめられなければ `scope_decide.UNKNOWN_MVV`（全差分になる）。"""
    if ref is None:
        why = "MVV を読むブランチを決められない（`--base` は取得済みのリモートのブランチか、`run` に渡したコミットにする）"
    else:
        try:
            return mvv.identity_at(wt, ref), []
        except mvv.MvvError as exc:
            why = str(exc)
    return scope_decide.UNKNOWN_MVV, [f"前のラウンドと MVV が同じかを確かめられないので、全差分を範囲にした: {why}"]


def _local_sections(g: git.Git, base: str, wt: Path) -> tuple[list[str], Optional[str]]:
    """変わった Markdown のセクション。手元のオブジェクトだけで読めなければ、読めない理由（全差分になる）。"""
    try:
        return changes.changed_sections(g, base, wt), None
    except git.GitError as exc:
        return [], f"変わった文書のセクションを手元のオブジェクトだけで読めないので、全差分を範囲にした: {exc}"


def _implementation(
    g: git.Git, data: Mapping[str, Any], seats: tuple[str, ...], current: changes.Range, branch: Optional[str]
) -> tuple[scope_decide.Scope, list[str]]:
    """実装の PR の範囲と注意（`run` と同じ `round_scope.read_since`。#3780。比較元のブランチ `branch` も照らす。#3702）。"""
    number, rewound = scope_decide.current_number(data), scope_decide.is_rewound(data)
    basis = scope_decide.Basis(reviewers=seats, number=number, rewound=rewound, base_branch=branch)
    since = round_scope.read_since(g, data, basis, current)
    if since is not None and not since.comparable:
        return scope_decide.Scope(scope_decide.FULL, None, ()), [round_scope.UNCOMPARABLE]
    prev = None if since is None else since.previous.head
    return scope_decide.review_scope(False, len(store.list_of(data, store.ROUNDS)) + 1, prev, (), ()), []


def decide(
    wt: Path, base: str, every_section: Callable[[], bool], data: Mapping[str, Any], resolved: ScopeSettings
) -> tuple[scope_decide.Scope, list[str]]:
    """次のラウンドの範囲と注意を、手元のオブジェクトと状態の記録 `data` から決める（リモートから取得しない）。

    `every_section`（設計の PR か）は、範囲がセクションの読み取りで全差分に決まらないときだけ呼ぶ（呼ぶとルートのテンプレートを
    読んで検証する）。実装の PR の範囲は MVV で変わらないので、MVV は設計の PR のときだけ読む（#3780）。
    """
    rounds = store.list_of(data, store.ROUNDS)
    g = git.Git.offline(wt)
    # `cli._resolve` が求めたメインディレクトリから読む（`g.remote()` は `git worktree list` を打ち直す）
    remote = git.remote_of(resolved.policy.main)
    based = _local_base(g, remote, base, scope_decide.mvv_branch(data))
    # ラウンドの記録の比較基点は merge-base の SHA（PR 3944 の r2-1）。`--base` の誤りは、セクションを読む前にここで止まる
    merge_base = g.merge_base(based.commit, "HEAD")
    sections, unread = _local_sections(g, based.commit, wt)
    if unread is not None:
        # 全差分に決まっているので、範囲を変えない MVV を読まない
        return scope_decide.Scope(scope_decide.FULL, None, ()), [unread]
    if not every_section():
        scope, notes = _implementation(g, data, resolved.seats.names, changes.Range(merge_base, "HEAD"), based.branch)
        return _with_target(g, data, scope, notes, f"refs/remotes/{remote}/{based.branch}" if based.branch else None)
    now, unsure = _local_mvv(wt, based.mvv_ref)
    unit = scope_decide.unit_id(resolved.unit)
    number = scope_decide.current_number(data)
    seats, focus, rewound = resolved.seats.names, resolved.settings.focus, scope_decide.is_rewound(data)
    # `run` と同じく比較元のブランチも照らす（`--base` を替えた打ち直しは全差分。PR 4638 の r1-1）
    basis = scope_decide.Basis(merge_base, seats, focus, now, unit=unit, number=number, rewound=rewound, base_branch=based.branch)
    prev, reviewed = round_scope.latest_start(g, data, basis, "HEAD"), round_scope.reviewed(g, data, basis, True)
    found = scope_decide.review_scope(True, len(rounds) + 1, prev, sections, reviewed)
    got = round_scope.descended(g, found, "HEAD")
    return _with_target(g, data, got, unsure if rounds else [], f"refs/remotes/{remote}/{based.branch}" if based.branch else None)


def _with_target(
    g: git.Git, data: Mapping[str, Any], scope: scope_decide.Scope, notes: list[str], target: Optional[str]
) -> tuple[scope_decide.Scope, list[str]]:
    """前のラウンドからの範囲に、`run` が全差分を読みうるときの注意を添える（PR 5577 の r3-2）。

    `run` は、HEAD が PR のマージ先の祖先で PR が閉じていると、マージ先の変更を差し引かない。このとき、前のラウンドが差し引いていれば
    （`scope_decide.subtracted`）、差し引いた変更が差分に戻るので、前のラウンドを起点にせず全差分を読む。`review-scope` は開閉を
    読まないので、前のラウンドが差し引いていて、HEAD が取得済みのマージ先の参照 `target` の祖先なら `OPEN_UNKNOWN` を添える。
    参照を読めなければ `TARGET_UNKNOWN` を添える。Git の起動は、前のラウンドが差し引いていたときの祖先の確かめ 1 回だけである。
    """
    record = _origin_of(data, scope)
    if record is None or not scope_decide.subtracted(record):
        return scope, notes
    try:
        if target is not None and not g.is_ancestor("HEAD", target):
            return scope, notes
    except git.GitError:
        target = None
    return scope, [*notes, OPEN_UNKNOWN if target is not None else TARGET_UNKNOWN]


def _origin_of(data: Mapping[str, Any], scope: scope_decide.Scope) -> Optional[Mapping[str, Any]]:
    """前のラウンドからの範囲の起点（`scope.base`）を head に持つ、最後のラウンドの記録。全差分なら None。"""
    if scope.kind != scope_decide.SINCE:
        return None
    rounds = [r for r in store.list_of(data, store.ROUNDS) if isinstance(r, Mapping) and r.get("head") == scope.base]
    return rounds[-1] if rounds else None
