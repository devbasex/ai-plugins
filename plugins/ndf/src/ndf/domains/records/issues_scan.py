"""`issues/` の走査（#5300 の決定 3・4。詳細設計の issues_cmd の scan）。

作業場所の `issues/`（追跡しているファイルも、追跡していないファイルも）と、`HEAD`・インデックスの `issues/` の下のエントリ、
用語集の参照を読む。`check` と `migrate` の両方が使う。何も書き換えない。リンクの先のファイルは読まない。
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Optional

from ndf import cli
from ndf.adapters.git import Git
from ndf.core import issue_docs
from ndf.domains.records import glossary, jsonfile
from ndf.domains.records.issues_decide import FileSeen, GlossaryRef

TOOL = cli.tool_of(f"{__package__}.cli")


# git のシンボリックリンクのモード
_LINK_MODE = "120000"


class ScanError(Exception):
    """作業場所の `issues/` を安全に読めない。`kind` は結果の停止理由。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


@dataclasses.dataclass(frozen=True)
class Scan:
    """1 つの作業場所の走査の結果。

    `occupied` は `HEAD`・インデックス・worktreeのどこかにある `issues/` の下のパス（worktreeのファイルでない名前を含む）で、
    移し先が塞がっているかを決める。`links` はどこかでシンボリックリンクのパス、`unmerged` はインデックスで未解決の競合のパス。
    `irregular` はworktreeで旧い形の名前がファイルでもリンクでもない（利用者がディレクトリへ置き換えたなど）パスである。
    """

    files: tuple[FileSeen, ...]
    refs: tuple[GlossaryRef, ...]
    globs: tuple[str, ...]
    occupied: frozenset[str] = frozenset()
    links: frozenset[str] = frozenset()
    unmerged: frozenset[str] = frozenset()
    irregular: frozenset[str] = frozenset()
    # インデックスの `issues/` の下のステージ 0 のエントリ（パス → （モード, blob））。引き継ぐ組の確かめに、git を起動し直さずに使う
    staged: Mapping[str, tuple[str, str]] = dataclasses.field(default_factory=dict)


class _Tree:
    """worktreeの `issues/` の走査。`files` は見るファイル、`others` はファイルでもディレクトリでもない名前と
    Issue の番号の名前のファイル（移し先の途中を塞ぐ）、`links` は旧い形の名前とIssue のディレクトリの中のシンボリックリンク、
    `irregular` は旧い形の名前のうちファイルでもリンクでもないもの（ディレクトリなど）。"""

    def __init__(self) -> None:
        self.files: list[str] = []
        self.others: set[str] = set()
        self.links: set[str] = set()
        self.irregular: set[str] = set()


def _walk(folder: Path, top: str, tree: _Tree) -> None:
    """`folder` の下のファイルの `top` からのパスを `tree.files` へ足す。リンクはたどらず `tree.links` と `tree.others` に入れる。"""
    with os.scandir(folder) as entries:
        found = sorted(entries, key=lambda e: e.name)
    for entry in found:
        path = f"{top}/{entry.name}"
        if entry.is_dir(follow_symlinks=False):
            _walk(Path(entry.path), path, tree)
        elif entry.is_file(follow_symlinks=False):
            tree.files.append(path)
        else:
            tree.others.add(path)
            tree.links.update([path] if entry.is_symlink() else [])


def _worktree_paths(root: Path) -> _Tree:
    """worktree の `issues/` で見るファイル。Issue のディレクトリの中のファイルと、直下の旧い形のファイル。

    `issues/` と Issue のディレクトリがリンクなら `ScanError`（リンクの先のファイルを読まない）。"""
    top = issue_docs.folder()
    folder = root / top
    if folder.is_symlink():
        raise ScanError("precondition", f"{top} がシンボリックリンクなので読まない")
    tree = _Tree()
    if not folder.is_dir():
        return tree
    with os.scandir(folder) as entries:
        for entry in sorted(entries, key=lambda e: e.name):
            _entry_paths(entry, top, tree)
    return tree


def _entry_paths(entry: os.DirEntry[str], top: str, tree: _Tree) -> None:
    """`issues/` の直下の 1 つの名前を `tree` へ足す。"""
    path = f"{top}/{entry.name}"
    if issue_docs.issue_dir_numbers(entry.name):
        if entry.is_symlink():
            raise ScanError("precondition", f"{path} がシンボリックリンクなので読まない")
        if entry.is_dir(follow_symlinks=False):
            _walk(Path(entry.path), path, tree)
        else:
            tree.others.add(path)
    elif issue_docs.old_parts(path) is not None:
        if entry.is_file(follow_symlinks=False):
            tree.files.append(path)
        elif entry.is_symlink():
            tree.links.add(path)
        else:
            tree.irregular.add(path)


def _git_entries(git: Git, *command: str, tree: Sequence[str] = ()) -> list[tuple[str, str, str, str]]:
    """`git ls-files -s -z`・`git ls-tree -r -z <tree>` の出力の（モード, ステージ, パス, オブジェクト）（`issues/` の下）。
    `ls-tree` のステージは `0`。"""
    out = git.run_bytes(*command, "-z", *tree, "--", issue_docs.folder())
    rows = []
    for rec in out.split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            fields = meta.decode().split(" ")
            ls_files = command[0] == "ls-files"
            rows.append((fields[0], fields[2] if ls_files else "0", os.fsdecode(path), fields[1] if ls_files else fields[2]))
    return rows


def _inside(root: Path, path: Path, what: str) -> None:
    """`path` の実体（リンク・`..`・絶対パスをたどった先）が作業場所の中になければ `ScanError`（作業場所の外のファイルを読まない）。"""
    if not path.resolve().is_relative_to(root.resolve()):
        raise ScanError("precondition", f"{what} が作業場所の外を指すので読まない")


def glossary_settings(root: Path) -> tuple[list[GlossaryRef], list[str]]:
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


def scan(root: Path, *, digests: bool = False, head: Optional[str] = None) -> Scan:
    """作業場所の `issues/` のファイルと、用語集の参照と対象パスを読む。

    追跡の有無はインデックスから決める。`head`（コミット）を渡したときだけ、そのツリーも読む（移行の分類に使う。呼び出し元が
    1 回だけ求めた値を渡す）。`digests` のとき、旧い形のファイルだけの SHA-256 を読む。`issues/` か Issue のディレクトリがリンクなら `ScanError`。
    """
    tree = _worktree_paths(root)
    paths = tree.files
    git = Git(root)
    index_rows = _git_entries(git, "ls-files", "-s")
    head_rows = _git_entries(git, "ls-tree", "-r", tree=(head,)) if head else []
    indexed = frozenset(p for _, _, p, _ in index_rows)
    in_head = frozenset(p for _, _, p, _ in head_rows)
    refs, globs = glossary_settings(root)
    terms = _terms_by_path(paths, refs)
    seen = [
        FileSeen(
            path=p,
            in_head=p in in_head,
            in_index=p in indexed,
            in_worktree=True,
            sha256=_digest(root / p) if digests and issue_docs.old_parts(p) is not None else None,
            glossary_terms=tuple(terms[p]),
        )
        for p in paths
    ]
    seen += _missing_old_files(frozenset(paths), indexed, in_head, read_head=bool(head))
    links = frozenset(tree.links) | {p for mode, _, p, _ in (*index_rows, *head_rows) if mode == _LINK_MODE}
    unmerged = frozenset(p for _, stage, p, _ in index_rows if stage != "0")
    return Scan(
        tuple(seen),
        tuple(refs),
        tuple(globs),
        occupied=indexed | in_head | tree.others | tree.links,
        links=links,
        unmerged=unmerged,
        irregular=frozenset(tree.irregular),
        staged={p: (mode, sha) for mode, stage, p, sha in index_rows if stage == "0"},
    )


def _terms_by_path(paths: Sequence[str], refs: Sequence[GlossaryRef]) -> dict[str, list[str]]:
    """worktree の各ファイルが用語集の参照に残る語（参照の順）。参照の無いファイルは空。"""
    terms: dict[str, list[str]] = {p: [] for p in paths}
    for ref in refs:
        if ref.path in terms:
            terms[ref.path].append(ref.term)
    return terms


def _missing_old_files(present: frozenset[str], indexed: frozenset[str], in_head: frozenset[str], *, read_head: bool) -> list[FileSeen]:
    """worktree に無い旧い形のファイル（`present` は worktree にあるもの）。`HEAD` のもの・ステージした追加の順に並べる。"""
    missing = [p for p in in_head | indexed if p not in present and issue_docs.old_parts(p) is not None]
    # `HEAD` にだけある旧い形のファイル（worktreeから消した・ステージした削除）。移行は `HEAD` のコミットで名前を変える
    gone = [FileSeen(path=p, in_head=True, in_index=p in indexed, in_worktree=False) for p in sorted(missing) if p in in_head]
    # `HEAD` に無く、インデックスにだけある旧い形のファイル（`git add` の後に worktree から消したステージした追加）。
    # `HEAD` を読まない走査（`check`）では、`HEAD` にあるかを決められないので拾わない
    staged_only = [FileSeen(path=p, in_head=False, in_index=True, in_worktree=False) for p in sorted(missing) if p not in in_head]
    return gone + (staged_only if read_head else [])


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
