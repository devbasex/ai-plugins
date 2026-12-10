"""`review-scope` の範囲を、手元のオブジェクトと状態の記録から決める（リモートから取得しない。#3181・#3780）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git, git_merge
from ndf.domains.crossreview import changes, round_scope, scope_decide, store
from ndf.domains.records import mvv


# 前のラウンドからの範囲を返すときの注意（PR 5577 の r3-2）。`run` は、差分の比較に使う PR のマージ先との merge-base で、
# マージ先から差し引く範囲を決める。差し引く範囲が前のラウンドと違えば、前のラウンドを起点にせず全差分を読む
TARGET_UNKNOWN = (
    "PR のマージ先の取得済みの参照を手元で読めないので、マージ先から差し引く範囲が前のラウンドと同じかを確かめられない。"
    "違えば、run はこの範囲でなく全差分を読む"
)
OPEN_UNKNOWN = (
    "HEAD が PR のマージ先の祖先なので、PR の開閉で run の読む範囲が変わる。手元の記録だけでは開閉を確かめられないので、"
    "PR が開いているとみなした範囲を返した。PR が閉じていれば、run はこれと違う範囲を読む"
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
) -> tuple[scope_decide.Scope, list[str], Optional[Mapping[str, Any]], scope_decide.Basis]:
    """実装の PR の範囲と注意と、起点に選んだラウンドの記録と照らした条件（`run` と同じ `round_scope.read_since`。#3780。比較元の
    ブランチ `branch` も照らす。#3702）。マージ先から差し引く範囲は、起点が残ったときだけ後で照らす（`_with_target`）。"""
    number, rewound = scope_decide.current_number(data), scope_decide.is_rewound(data)
    basis = scope_decide.Basis(reviewers=seats, number=number, rewound=rewound, base_branch=branch)
    since = round_scope.read_since(g, data, basis, current)
    if since is not None and not since.comparable:
        return scope_decide.Scope(scope_decide.FULL, None, ()), [round_scope.UNCOMPARABLE], None, basis
    prev = None if since is None else since.previous.head
    scope = scope_decide.review_scope(False, len(store.list_of(data, store.ROUNDS)) + 1, prev, (), ())
    return scope, [], None if since is None else since.record, basis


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
    # `--base` がブランチなら、比較元はマージ先の参照の先頭そのもの（`_local_base`）なので、merge-base は比較基点と同じ
    target = _Target(
        f"refs/remotes/{remote}/{based.branch}" if based.branch else None,
        merge_base,
        based.mvv_ref is not None and based.commit == based.mvv_ref,
    )
    if not every_section():
        scope, notes, record, basis = _implementation(g, data, resolved.seats.names, changes.Range(merge_base, "HEAD"), based.branch)
        return _with_target(g, (scope, notes), record, basis, target, False)
    now, unsure = _local_mvv(wt, based.mvv_ref)
    unit = scope_decide.unit_id(resolved.unit)
    number = scope_decide.current_number(data)
    seats, focus, rewound = resolved.seats.names, resolved.settings.focus, scope_decide.is_rewound(data)
    # `run` と同じく比較元のブランチも照らす（`--base` を替えた打ち直しは全差分。PR 4638 の r1-1）
    basis = scope_decide.Basis(merge_base, seats, focus, now, unit=unit, number=number, rewound=rewound, base_branch=based.branch)
    prev, reviewed = round_scope.latest_start(g, data, basis, "HEAD"), round_scope.reviewed(g, data, basis, True)
    found = scope_decide.review_scope(True, len(rounds) + 1, prev, sections, reviewed)
    got = round_scope.descended(g, found, "HEAD")
    record = scope_decide.read_by_all_record(data, basis)
    return _with_target(g, (got, unsure if rounds else []), record, basis, target, True)


class _Target(NamedTuple):
    """PR のマージ先。`ref` は取得済みの参照（分からなければ None）、`base` は比較基点、`same` は `--base` がマージ先のブランチ
    そのもの（merge-base は比較基点と同じで、差し引く変更は無い）。"""

    ref: Optional[str]
    base: str
    same: bool


def _left_outs(g: git.Git, target: _Target) -> Optional[tuple[tuple[str, ...], Optional[str]]]:
    """`run` が全差分から差し引くマージ先の変更の終わり（`git_merge.left_out_end`。空文字列は差し引かない）として取りうる値と、
    HEAD の SHA（求めなければ None）。HEAD がマージ先の祖先なら PR の開閉で変わるので、開いている場合を先に 2 つ返す。参照を
    読めなければ None。`--base` がマージ先のブランチそのものなら Git を起動しない（PR 5577 の r5-5・r5-6）。"""
    if target.same:
        return ("",), None
    if target.ref is None:
        return None
    try:
        head = g.rev_parse("HEAD")
        merge_base = g.merge_base(target.ref, head)
        if merge_base == head and head != target.base:
            return (head, ""), head
        return (git_merge.left_out_end(g, target.base, head, merge_base, False),), head
    except git.GitError:  # noqa: NDF401 外部コマンド: 参照を読めなければ、run が全差分を読みうる注意を添える
        return None


def _survives(g: git.Git, record: Mapping[str, Any], basis: scope_decide.Basis, every: bool, head: Optional[str]) -> bool:
    """起点のラウンドが、差し引く範囲の条件 `basis.left_out` でも `run` の起点に残るか。設計の PR は収束の再利用と同じく差し引いた
    範囲の一致（`scope_decide.same_subtraction`）、実装の PR は差し引いた変更が戻らないか（`scope_decide.returns_left_out`）で決める。"""
    if every:
        return scope_decide.same_subtraction(record, basis)
    back = scope_decide.returns_left_out(record, basis)
    if not isinstance(back, tuple):
        return not back
    if back == (record.get("head"), head):
        return True
    try:
        return g.is_ancestor(*back)
    except git.GitError:  # noqa: NDF401 外部コマンド: コミットが手元に無ければ、run と同じく起点にしない
        return False


def _with_target(
    g: git.Git,
    found: tuple[scope_decide.Scope, list[str]],
    record: Optional[Mapping[str, Any]],
    basis: scope_decide.Basis,
    target: _Target,
    every: bool,
) -> tuple[scope_decide.Scope, list[str]]:
    """ほかの条件で決めた範囲と注意 `found` を、`run` と同じくマージ先から差し引く範囲でも照らす（PR 5577 の r3-2・r4-5・r5-5・r5-6）。

    `record` は範囲の起点に選んだラウンドの記録である（head の SHA から探し直さない）。差し引く範囲の条件は起点を外すだけなので、
    ほかの条件で前のラウンドからの範囲に決まったときだけ、マージ先を読む。条件を満たさなければ全差分にする。PR の開閉で結果が
    変わるときは、開いている場合の範囲を返し `OPEN_UNKNOWN` を添える。差し引いた範囲を決められない記録（前のバージョン）は、
    `run` も今回の値によらず起点に使わないので、マージ先を読まずに全差分にする（PR 5577 の r6-3・r8-5）。

    マージ先を読めないときは、次のとおりにする（PR 5577 の r6-3）。設計の PR は今回の差し引きが変わるだけで `run` が全差分を読むので、
    いつも `TARGET_UNKNOWN` を添える。実装の PR は、
    起点のラウンドが差し引いていたときだけ添える（差し引いていなければ、今回の値によらず戻る変更は無い）。
    """
    scope, notes = found
    if scope.kind != scope_decide.SINCE or record is None:
        return scope, notes
    full = scope_decide.Scope(scope_decide.FULL, None, ())
    recorded = scope_decide.left_out_of(record)
    if recorded is None:
        # 差し引いた範囲を決められない記録（前のバージョン）は、今回の値によらず run も起点に使わない。マージ先を読まない（r8-5）
        return full, notes
    basis = basis._replace(base=target.base)
    read = _left_outs(g, target)
    if read is None:
        return scope, [*notes, TARGET_UNKNOWN] if every or recorded else notes
    outs, head = read
    kept = [_survives(g, record, basis._replace(left_out=v), every, head) for v in outs]
    chosen = scope if kept[0] else full
    return chosen, [*notes, OPEN_UNKNOWN] if len(set(kept)) > 1 else notes
