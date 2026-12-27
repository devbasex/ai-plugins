"""`ndf records issues check` のエントリポイント（#5300 の決定 4）。

作業場所の `issues/` の走査（`issues_scan`）と GitHub の Issue（管理先が Redmine のリポジトリではチケット）の開閉を読み、`issues_decide` へ
渡して、閉じた Issue の文書と旧い形のファイルを知らせる。何も書き換えない。開閉を読めなかったときは読めなかったことを知らせ、文書が
残っていないとは言わない。
"""

from __future__ import annotations

import argparse
import functools
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result
from ndf.core import tracker
from ndf.domains import tickets
from ndf.domains.records import issues_decide
from ndf.domains.records.issues_scan import TOOL, ScanError, scan
from ndf.domains.tickets import read as tickets_read
from ndf.domains.tickets.read import ClosedStates


def states_of(main: Path) -> Optional[Callable[[Iterable[int]], ClosedStates]]:
    """メインディレクトリ `main` の管理先が Redmine なら、チケットの開閉を読む関数。ほかは None（GitHub の Issue を読む）。

    設定が誤っていれば、すべての番号を読めなかったことにする関数を返す（文書を消す側へ進めない）。"""
    if tracker.kind_of(main) != tracker.REDMINE:
        return None

    def read(numbers: Iterable[int]) -> ClosedStates:
        wanted = frozenset(numbers)
        if not wanted:
            return ClosedStates({}, wanted, None)
        try:
            return tickets_read.closed_states(tickets.context_of(main), wanted)
        except tracker.ConfigError as exc:
            return ClosedStates({}, wanted, str(exc))

    return read


def issue_selection(number: int) -> str:
    return f"issue(number: {number}) {{ state }}"


def closed_of(node: Any) -> bool | None:
    """`issue_selection` の値が閉じた Issue か。状態を読めなければ None。"""
    if not isinstance(node, dict) or not isinstance(node.get("state"), str):
        return None
    return node["state"].upper() == "CLOSED"


def issue_states(hub: GitHub, numbers: Iterable[int]) -> tuple[dict[int, bool], frozenset[int]]:
    """番号ごとの閉じているかを `aliased_partial` 1 回で読み、読めなかった番号も返す（読めた分は途中の失敗でも失わない）。"""
    wanted = sorted(set(numbers))
    if not wanted:
        return {}, frozenset()
    got, unread = hub.aliased_partial({str(n): issue_selection(n) for n in wanted})
    missed = {int(name) for u in unread for name in u.names}
    closed: dict[int, bool] = {}
    for n in wanted:
        state = None if n in missed else closed_of(got[str(n)])
        if state is None:
            missed.add(n)
        else:
            closed[n] = state
    return closed, frozenset(missed)


def repo_hub(root: Path) -> GitHub:
    """`root` のリモートの GitHub。テストが差し替える。"""
    return GitHub(Git(root).remote_repo(), github.client())


def _repo_key(hub: GitHub) -> str:
    """リポジトリを集約するキー。GitHub は所有者とリポジトリの名前の大文字と小文字を区別しないので、小文字にそろえる。"""
    return hub.repo.casefold()


def _hubs(dirs: dict[Path, list[issues_decide.IssueDir]], hub: Callable[[Path], GitHub]) -> dict[Path, GitHub]:
    """Issue のディレクトリがある作業場所だけの GitHub。番号の無い作業場所では認証情報を取らない。

    認証情報を取れない（`GitHubError`）作業場所は含めない（その番号は読めなかったことになる）。リモートを読めなければ `GitError`。"""
    hubs: dict[Path, GitHub] = {}
    for root, found in dirs.items():
        if not found:
            continue
        try:
            hubs[root] = hub(root)
        except GitHubError:  # noqa: S112 ネットワーク: 認証情報を取れない作業場所は含めず、その番号は読めなかったことになる
            continue
    return hubs


def _hub_states(h: GitHub, numbers: set[int]) -> ClosedStates:
    try:
        return ClosedStates(*issue_states(h, numbers), None)
    except GitHubError:
        return ClosedStates({}, frozenset(numbers), None)


class _Reader(NamedTuple):
    """作業場所の番号の読み取り先。`key` が同じ作業場所の番号は 1 回で読む。"""

    key: str
    read: Callable[[set[int]], ClosedStates]


def _ticket_readers(roots: Iterable[Path]) -> dict[Path, _Reader]:
    """管理先が Redmine の作業場所の読み取り先（メインディレクトリごとに 1 つ）。管理先は作業場所ごとに、そのメインディレクトリの設定で決める。"""
    found: dict[Path, _Reader] = {}
    for root in roots:
        main = tracker.redmine_main(root)
        states = None if main is None else states_of(main)
        if states is not None:
            found[root] = _Reader(f"{tracker.REDMINE}:{main}", states)
    return found


def _repo_states(dirs: dict[Path, list[issues_decide.IssueDir]], readers: dict[Path, _Reader]) -> dict[str, ClosedStates]:
    """読み取り先ごとの、Issue の開閉と読めなかった番号。読み取り先ごとに 1 回だけ読み、全体が失敗したら全部の番号を読めなかったことにする。"""
    numbers: dict[str, set[int]] = {}
    for root, reader in readers.items():
        for d in dirs[root]:
            numbers.setdefault(reader.key, set()).update(d.numbers)
    return {key: next(r for r in readers.values() if r.key == key).read(wanted) for key, wanted in numbers.items()}


def _report(items: list[dict[str, Any]], unread: frozenset[int], reasons: Sequence[str] = ()) -> dict[str, Any]:
    """行と読めなかった番号から結果 JSON を組む（状態と停止理由は `issues_decide.verdict` が決める）。

    `reasons` は、チケットを読めなかった理由と直し方（管理先が Redmine の作業場所の番号を読めたか、無ければ空）。"""
    status, cause = issues_decide.verdict(items, unread)
    detail = "、".join(f"{c} {n} 件" for c, n in Counter(i["category"] for i in items).items())
    if cause is None:
        return result.result(TOOL, status, "閉じた Issue の文書も旧い形の文書も残っていない")
    if unread and reasons:
        why = "。".join(dict.fromkeys(reasons))
        return result.stopped(
            TOOL,
            "precondition",
            f"チケット {len(unread)} 件の開閉を Redmine から読めなかったので、閉じたチケットの文書が残っていないとは言えない（{detail}）。{why}",
            items=items,
        )
    if unread:
        return result.stopped(
            TOOL,
            cause,
            f"Issue {len(unread)} 件の開閉を GitHub から読めなかったので、閉じた Issue の文書が残っていないとは言えない（{detail}）",
            items=items,
        )
    return result.stopped(TOOL, cause, f"閉じた Issue の文書か旧い形の文書が残っている: {detail}", items=items)


def _unread_numbers(dirs: Iterable[issues_decide.IssueDir], closed: Mapping[int, bool], missed: Collection[int]) -> set[int]:
    """Issue のディレクトリ `dirs` の番号のうち、開閉を読めなかったもの。"""
    return {n for d in dirs for n in d.numbers if n in missed or n not in closed}


def check(roots: Sequence[Path], hub: Callable[[Path], GitHub] = repo_hub) -> dict[str, Any]:
    """作業場所ごとに走査し、GitHub のリポジトリごとに開閉を 1 回だけ読んで、閉じた Issue の文書と旧い形の行を返す。

    Issue の番号はリポジトリの中でしか一意でないので、別のリポジトリの作業場所の番号は 1 つの照会にまとめない。
    GitHub の認証情報を取れない作業場所の番号は、開閉の照会に失敗したときと同じく読めなかった番号にする。
    管理先が Redmine の作業場所の番号はチケットから読み、その作業場所の GitHub は作らない。
    """
    try:
        scans = {root: scan(root) for root in roots}
        dirs = {root: issues_decide.issue_dirs(scans[root].files) for root in roots}
        readers = _ticket_readers(roots)
        hubs = _hubs({root: found for root, found in dirs.items() if root not in readers}, hub)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"作業場所のリモートを読めない: {exc}")
    readers.update({root: _Reader(_repo_key(h), functools.partial(_hub_states, h)) for root, h in hubs.items()})
    states = _repo_states(dirs, readers)
    items: list[dict[str, Any]] = []
    unread: set[int] = set()
    for root in roots:
        key = readers[root].key if root in readers else ""
        closed, missed, _ = states[key] if key in states else ClosedStates({}, frozenset(), None)
        items += issues_decide.old_items(scans[root].files, scans[root].refs, str(root), scans[root].globs)
        items += issues_decide.stale_items(dirs[root], closed, missed, str(root))
        unread |= _unread_numbers(dirs[root], closed, missed)
    return _report(items, frozenset(unread), [s.reason for s in states.values() if s.reason is not None])


def _check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return check([r.resolve() for r in args.root] if args.root else [root], repo_hub)


def add_parsers(sub: Any) -> None:
    """`records issues check` の引数を登録する。"""
    c = sub.add_parser("issues").add_subparsers(dest="action", required=True).add_parser("check")
    c.add_argument(
        "--root",
        type=Path,
        action="append",
        default=[],
        help="調べる作業場所（繰り返せる。既定は --cwd のリポジトリのルート）。何も書き換えない",
    )
    c.set_defaults(handler=_check)
