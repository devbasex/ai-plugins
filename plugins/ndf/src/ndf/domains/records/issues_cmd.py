"""`ndf records issues check`（#5300 の決定 4。詳細設計の issues_cmd）。

作業場所の `issues/`（追跡しているファイルも、追跡していないファイルも）と GitHub の Issue の開閉を読み、`issues_decide` へ渡して、閉じた
Issue の文書と旧い形のファイルを知らせる。何も書き換えない。開閉を読めなかったときは読めなかったことを知らせ、文書が残っていないとは言わない。
"""

from __future__ import annotations

import argparse
import hashlib
import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

from ndf import cli
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result
from ndf.core import issue_docs
from ndf.domains.records import glossary, issues_decide, jsonfile
from ndf.domains.records.issues_decide import FileSeen, GlossaryRef

TOOL = cli.tool_of(f"{__package__}.cli")


class ScanError(Exception):
    """作業場所の `issues/` を安全に読めない。`kind` は結果の停止理由。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


class Scan:
    """1 つの作業場所の走査の結果。"""

    def __init__(self, files: Sequence[FileSeen], refs: Sequence[GlossaryRef], globs: Sequence[str]) -> None:
        self.files = tuple(files)
        self.refs = tuple(refs)
        self.globs = tuple(globs)


def _walk(folder: Path, top: str) -> Iterator[str]:
    """`folder` の下のファイルの、`top` からのパス。リンクはたどらず、ファイルの実体だけを返す。"""
    with os.scandir(folder) as entries:
        for entry in sorted(entries, key=lambda e: e.name):
            if entry.is_dir(follow_symlinks=False):
                yield from _walk(Path(entry.path), f"{top}/{entry.name}")
            elif entry.is_file(follow_symlinks=False):
                yield f"{top}/{entry.name}"


def _worktree_paths(root: Path) -> list[str]:
    """worktree の `issues/` で見るファイル。Issue のディレクトリの中のファイルと、直下の旧い形のファイル。

    `issues/` と Issue のディレクトリがリンクなら `ScanError`（リンクの先のファイルを読まない）。"""
    top = issue_docs.folder()
    folder = root / top
    if folder.is_symlink():
        raise ScanError("precondition", f"{top} がシンボリックリンクなので読まない")
    if not folder.is_dir():
        return []
    with os.scandir(folder) as entries:
        return [path for entry in sorted(entries, key=lambda e: e.name) for path in _entry_paths(entry, top)]


def _entry_paths(entry: os.DirEntry[str], top: str) -> list[str]:
    """`issues/` の直下の 1 つの名前の、見るファイルのパス。"""
    path = f"{top}/{entry.name}"
    if issue_docs.issue_dir_numbers(entry.name):
        if entry.is_symlink():
            raise ScanError("precondition", f"{path} がシンボリックリンクなので読まない")
        return list(_walk(Path(entry.path), path)) if entry.is_dir(follow_symlinks=False) else []
    return [path] if entry.is_file(follow_symlinks=False) and issue_docs.legacy_parts(path) is not None else []


def _git_paths(git: Git, *command: str, tree: Sequence[str] = ()) -> frozenset[str]:
    """`git ls-files -s -z`・`git ls-tree -r -z <tree>` の出力のパス（`issues/` の下）。"""
    out = git.run_bytes(*command, "-z", *tree, "--", issue_docs.folder())
    return frozenset(os.fsdecode(rec.split(b"\t", 1)[1]) for rec in out.split(b"\0") if b"\t" in rec)


def _inside(root: Path, path: Path, what: str) -> None:
    """`path` の実体（リンク・`..`・絶対パスをたどった先）が作業場所の中になければ `ScanError`（作業場所の外のファイルを読まない）。"""
    if not path.resolve().is_relative_to(root.resolve()):
        raise ScanError("precondition", f"{what} が作業場所の外を指すので読まない")


def _glossary_settings(root: Path) -> tuple[list[GlossaryRef], list[str]]:
    """用語集の `pending_source` に残った参照と、検査の対象パス（`check.paths`）。設定が無ければどちらも空。

    設定と `source` は作業場所の中にあるときだけ読む。設定は 1 回だけ解析し、保存先と対象パスの両方をそこから求める。"""
    settings = glossary.settings_file(root)
    if not settings.is_file():
        return [], []
    _inside(root, settings, "用語集の設定")
    try:
        raw = jsonfile.read_object(settings)
        lay = glossary.layout_from_settings(raw)
        _inside(root, root / lay.source, "用語集の source")
        source = glossary.load(root, lay)
    except (jsonfile.JsonFileError, glossary.GlossaryError) as exc:
        raise ScanError("precondition", f"用語集の設定を読めない: {exc}") from None
    refs = [GlossaryRef(str(t["term"]), t["pending_source"]) for t in source["terms"] if isinstance(t.get("pending_source"), str)]
    check = raw.get("check")
    paths = check.get("paths") if isinstance(check, dict) else None
    return refs, [p for p in paths if isinstance(p, str)] if isinstance(paths, list) else []


def scan(root: Path, *, digests: bool = False, head: bool = False) -> Scan:
    """作業場所の `issues/` のファイルと、用語集の参照と対象パスを読む。

    追跡の有無はインデックスから決める。`head` のときだけ `HEAD` のツリーも読む（移行の分類に使う）。`digests` のとき、旧い形の
    ファイルだけの SHA-256 を読む。`issues/` か Issue のディレクトリがリンクなら `ScanError`。
    """
    paths = _worktree_paths(root)
    git = Git(root)
    indexed = _git_paths(git, "ls-files", "-s")
    in_head = _git_paths(git, "ls-tree", "-r", tree=("HEAD",)) if head and git.commit_or_none("HEAD") else frozenset()
    refs, globs = _glossary_settings(root)
    terms: dict[str, list[str]] = {p: [] for p in paths}
    for ref in refs:
        if ref.path in terms:
            terms[ref.path].append(ref.term)
    seen = [
        FileSeen(
            path=p,
            in_head=p in in_head,
            in_index=p in indexed,
            in_worktree=True,
            sha256=_digest(root / p) if digests and issue_docs.legacy_parts(p) is not None else None,
            glossary_terms=tuple(terms[p]),
        )
        for p in paths
    ]
    return Scan(seen, refs, globs)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
