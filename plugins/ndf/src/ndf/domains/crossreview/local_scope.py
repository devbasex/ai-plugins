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


class _Target(NamedTuple):
    """取得済みの PR のマージ先の参照から求めた、HEAD との merge-base（`base`）と、HEAD がマージ先の祖先か（`behind`。PR の開閉で
    `run` の差し引く範囲が変わる）。"""

    base: str
    behind: bool


def _target_of(g: git.Git, rounds: list, ref: Optional[str], known: Optional[str]) -> Optional[_Target]:
    """PR のマージ先の参照 `ref` から `_Target` を求める（前のラウンドが無ければ求めない。参照を読めなければ None）。`known` は
    求め済みの merge-base（`--base` がマージ先のブランチそのもの）。Git の起動は、HEAD の解決と、`known` が無ければ merge-base の
    1〜2 回である（PR 5577 の r4-1・r4-5）。"""
    if not rounds or ref is None:
        return None
    try:
        base = known or g.merge_base(ref, "HEAD")
        return _Target(base, base == g.rev_parse("HEAD"))
    except git.GitError:  # noqa: NDF401 外部コマンド: 参照を読めなければ、run が全差分を読みうる注意を添える
        return None


def _target_basis(basis: scope_decide.Basis, target: Optional[_Target]) -> scope_decide.Basis:
    """`run` と同じく、マージ先から差し引く範囲を照らす条件を足す。開閉を読まないので、HEAD がマージ先の祖先なら照らさず、注意で
    知らせる（`_with_target`）。"""
    return basis if target is None or target.behind else basis._replace(target_base=target.base)


def _implementation(
    g: git.Git,
    data: Mapping[str, Any],
    seats: tuple[str, ...],
    current: changes.Range,
    branch: Optional[str],
    target: Optional[_Target],
) -> tuple[scope_decide.Scope, list[str], Optional[Mapping[str, Any]]]:
    """実装の PR の範囲と注意と、起点に選んだラウンドの記録（`run` と同じ `round_scope.read_since`。#3780。比較元のブランチ `branch`
    も照らす。#3702）。"""
    number, rewound = scope_decide.current_number(data), scope_decide.is_rewound(data)
    basis = _target_basis(scope_decide.Basis(reviewers=seats, number=number, rewound=rewound, base_branch=branch), target)
    since = round_scope.read_since(g, data, basis, current)
    if since is not None and not since.comparable:
        return scope_decide.Scope(scope_decide.FULL, None, ()), [round_scope.UNCOMPARABLE], None
    prev = None if since is None else since.previous.head
    scope = scope_decide.review_scope(False, len(store.list_of(data, store.ROUNDS)) + 1, prev, (), ())
    return scope, [], None if since is None else since.record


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
    # `--base` がブランチなら、比較元はマージ先の参照の先頭そのもの（`_local_base`）なので、merge-base を求め直さない
    same = based.mvv_ref is not None and based.commit == based.mvv_ref
    target = _target_of(g, rounds, f"refs/remotes/{remote}/{based.branch}" if based.branch else None, merge_base if same else None)
    if not every_section():
        scope, notes, record = _implementation(g, data, resolved.seats.names, changes.Range(merge_base, "HEAD"), based.branch, target)
        return _with_target(scope, notes, record, target)
    now, unsure = _local_mvv(wt, based.mvv_ref)
    unit = scope_decide.unit_id(resolved.unit)
    number = scope_decide.current_number(data)
    seats, focus, rewound = resolved.seats.names, resolved.settings.focus, scope_decide.is_rewound(data)
    # `run` と同じく比較元のブランチも照らす（`--base` を替えた打ち直しは全差分。PR 4638 の r1-1）
    basis = scope_decide.Basis(merge_base, seats, focus, now, unit=unit, number=number, rewound=rewound, base_branch=based.branch)
    basis = _target_basis(basis, target)
    prev, reviewed = round_scope.latest_start(g, data, basis, "HEAD"), round_scope.reviewed(g, data, basis, True)
    found = scope_decide.review_scope(True, len(rounds) + 1, prev, sections, reviewed)
    got = round_scope.descended(g, found, "HEAD")
    return _with_target(got, unsure if rounds else [], scope_decide.read_by_all_record(data, basis), target)


def _with_target(
    scope: scope_decide.Scope, notes: list[str], record: Optional[Mapping[str, Any]], target: Optional[_Target]
) -> tuple[scope_decide.Scope, list[str]]:
    """前のラウンドからの範囲に、`run` が全差分を読みうるときの注意を添える（PR 5577 の r3-2・r4-5）。

    `record` は範囲の起点に選んだラウンドの記録である（head の SHA から探し直すと、責了としたコミットを起点にしたときや、同じ head の
    記録が複数あるときに、別のラウンドを選ぶ）。マージ先から差し引く範囲は、取得済みのマージ先の参照で `run` と同じく照らし済み
    （`_target_basis`）なので、照らせなかった次の 2 つだけを知らせる。どちらも、起点のラウンドが差し引いていた（決められない記録を
    含む）ときだけである。
    - HEAD がマージ先の祖先: `run` は PR が閉じていれば差し引かず、差し引いた変更が戻るので全差分を読む（`OPEN_UNKNOWN`）
    - マージ先の参照を読めない: 差し引く範囲が同じかを確かめられない（`TARGET_UNKNOWN`）
    """
    if scope.kind != scope_decide.SINCE or record is None:
        return scope, notes
    if target is not None and not target.behind:
        return scope, notes
    if not scope_decide.subtracted(record, None if target is None else target.base):
        return scope, notes
    return scope, [*notes, OPEN_UNKNOWN if target is not None else TARGET_UNKNOWN]
