"""`ndf records issues check`・`migrate` のエントリポイント（#5300 の決定 3・4。詳細設計の issues_cmd）。

`check` は、作業場所の `issues/` の走査（`issues_scan`）と GitHub の Issue の開閉を読み、`issues_decide` へ渡して、閉じた Issue の
文書と旧い形のファイルを知らせる。何も書き換えない。開閉を読めなかったときは読めなかったことを知らせ、文書が残っていないとは言わない。
`migrate` は `issues_migrate` にある。
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from ndf import cli
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result
from ndf.domains.records import issues_decide
from ndf.domains.records.issues_migrate import migrate
from ndf.domains.records.issues_scan import TOOL, ScanError, scan


def issue_states(hub: GitHub, numbers: Iterable[int]) -> tuple[dict[int, bool], frozenset[int]]:
    """番号ごとの閉じているかを `aliased_partial` 1 回で読み、読めなかった番号も返す（読めた分は途中の失敗でも失わない）。"""
    wanted = sorted(set(numbers))
    if not wanted:
        return {}, frozenset()
    got, unread = hub.aliased_partial({str(n): f"issue(number: {n}) {{ state }}" for n in wanted})
    missed = {int(name) for u in unread for name in u.names}
    closed: dict[int, bool] = {}
    for n in wanted:
        node = got[str(n)]
        if n in missed or not isinstance(node, dict) or not isinstance(node.get("state"), str):
            missed.add(n)
        else:
            closed[n] = node["state"].upper() == "CLOSED"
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


def _repo_states(
    dirs: dict[Path, list[issues_decide.IssueDir]], hubs: dict[Path, GitHub]
) -> dict[str, tuple[dict[int, bool], frozenset[int]]]:
    """GitHub のリポジトリごとの、Issue の開閉と読めなかった番号。リポジトリごとに 1 回だけ読み、全体が失敗したら全部の番号を読めなかったことにする。"""
    numbers: dict[str, set[int]] = {}
    for root, h in hubs.items():
        for d in dirs[root]:
            numbers.setdefault(_repo_key(h), set()).update(d.numbers)
    states: dict[str, tuple[dict[int, bool], frozenset[int]]] = {}
    for h in hubs.values():
        repo = _repo_key(h)
        if repo in states:
            continue
        try:
            states[repo] = issue_states(h, numbers[repo])
        except GitHubError:
            states[repo] = ({}, frozenset(numbers[repo]))
    return states


def _report(items: list[dict[str, Any]], unread: frozenset[int]) -> dict[str, Any]:
    """行と読めなかった番号から結果 JSON を組む（状態と停止理由は `issues_decide.verdict` が決める）。"""
    status, cause = issues_decide.verdict(items, unread)
    detail = "、".join(f"{c} {n} 件" for c, n in Counter(i["category"] for i in items).items())
    if cause is None:
        return result.result(TOOL, status, "閉じた Issue の文書も旧い形の文書も残っていない")
    if unread:
        return result.stopped(
            TOOL,
            cause,
            f"Issue {len(unread)} 件の開閉を GitHub から読めなかったので、閉じた Issue の文書が残っていないとは言えない（{detail}）",
            items=items,
        )
    return result.stopped(TOOL, cause, f"閉じた Issue の文書か旧い形の文書が残っている: {detail}", items=items)


def check(roots: Sequence[Path], hub: Callable[[Path], GitHub] = repo_hub) -> dict[str, Any]:
    """作業場所ごとに走査し、GitHub のリポジトリごとに開閉を 1 回だけ読んで、閉じた Issue の文書と旧い形の行を返す。

    Issue の番号はリポジトリの中でしか一意でないので、別のリポジトリの作業場所の番号は 1 つの照会にまとめない。
    GitHub の認証情報を取れない作業場所の番号は、開閉の照会に失敗したときと同じく読めなかった番号にする。
    """
    try:
        scans = {root: scan(root) for root in roots}
        dirs = {root: issues_decide.issue_dirs(scans[root].files) for root in roots}
        hubs = _hubs(dirs, hub)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"作業場所のリモートを読めない: {exc}")
    states = _repo_states(dirs, hubs)
    items: list[dict[str, Any]] = []
    unread: set[int] = set()
    for root in roots:
        closed, missed = states[_repo_key(hubs[root])] if root in hubs else ({}, frozenset())
        items += issues_decide.legacy_items(scans[root].files, scans[root].refs, str(root), scans[root].globs)
        items += issues_decide.stale_items(dirs[root], closed, missed, str(root))
        unread |= {n for d in dirs[root] for n in d.numbers if n in missed or n not in closed}
    return _report(items, frozenset(unread))


def _migrate_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return migrate((args.root or root).resolve(), dry_run=args.dry_run)


def _check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return check([r.resolve() for r in args.root] if args.root else [root], repo_hub)


def add_parsers(sub: Any) -> None:
    """`records issues check` の引数を登録する。"""
    issues = sub.add_parser("issues").add_subparsers(dest="action", required=True)
    c = issues.add_parser("check")
    c.add_argument(
        "--root",
        type=Path,
        action="append",
        default=[],
        help="調べる作業場所（繰り返せる。既定は --cwd のリポジトリのルート）。何も書き換えない",
    )
    c.set_defaults(handler=_check)
    m = issues.add_parser("migrate")
    m.add_argument("--root", type=Path, help="移す作業場所（既定は --cwd のリポジトリのルート）")
    m.add_argument(cli.DRY_RUN, action="store_true", help="何も書かずに、移すファイルと残すファイルだけを返す")
    m.set_defaults(handler=_migrate_cmd)
