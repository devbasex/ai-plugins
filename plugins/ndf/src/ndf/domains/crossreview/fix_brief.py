"""修正の入力（#5304 の決定 1・2・3・5）: 設計文書の探索と、修正担当・相手役へ渡す指示の行。

行を組む `fixer_lines`・`reviewer_lines` は入力の値だけで決まる純粋な関数で、`brief` と `run` が同じ行を出す（不変条件 I1）。
ファイルと git を読むのは `brief_docs` だけ。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters import git
from ndf.core import issue_docs
from ndf.domains.crossreview import criteria_decide

# 結果の `warnings` の先頭に付ける名前
DOC_OUTSIDE = "DOC_OUTSIDE"
DOC_CHANGED_BY_PR = "DOC_CHANGED_BY_PR"


class BriefInvalid(ValueError):
    """渡された設計文書のパスが使えない。"""


class Docs(NamedTuple):
    """見つかった要求仕様書と設計書の、作業場所からの相対パス（`/` 区切り）。`blobs` は渡した文書の HEAD の blob の id、
    `skipped` は実装の PR が足したか変えたので承認済みとして渡さなかったパス。"""

    requirements: tuple[str, ...]
    designs: tuple[str, ...]
    blobs: Mapping[str, str] = {}
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True)
class BriefArgs:
    """同期の前に決まる引数と設定の値。"""

    issues: tuple[int, ...] = ()
    design_docs: tuple[str, ...] = ()
    scope: str = ""
    threat: str = ""
    design_pr: bool = False


@dataclass(frozen=True)
class BriefInput:
    """修正の入力の値（読み取り専用。`dataclasses.replace` で差し替える）。"""

    docs: Docs = Docs((), ())
    scope: str = ""
    threat: str = ""
    design_pr: bool = False


def _within_worktree(worktree: Path, rel: str) -> bool:
    """作業場所から `rel` までのどの要素もリンクでなく、通常ファイルで、実体が作業場所の下にある。"""
    here = worktree
    for part in rel.split("/"):
        here = here / part
        if here.is_symlink():
            return False
    return here.is_file() and Path(os.path.realpath(here)).is_relative_to(os.path.realpath(worktree))


def _auto_candidates(worktree: Path, issues: Sequence[int], warnings: Optional[list[str]]) -> tuple[list[str], list[str]]:
    """番号の文書の自動の候補（要求仕様書・設計書）。`issues/` がリンクなら、1 つも返さず警告に載せる。"""
    wanted = set(issues)
    requirements = [issue_docs.requirements_path(n) for n in issues]
    root = worktree / issue_docs.folder()
    designs: list[str] = []
    if root.is_symlink():
        if warnings is not None and wanted:
            warnings.append(f"{DOC_OUTSIDE}: {issue_docs.folder()} がリンクなので、設計文書を探さない")
        return [], []
    if wanted and root.is_dir():
        directories = [d for d in os.listdir(root) if issue_docs.design_issues(f"{issue_docs.folder()}/{d}/design.md") & wanted]
        names = [f"{issue_docs.folder()}/{d}/{n}" for d in directories for n in os.listdir(root / d)]
        designs = [p for p in names if issue_docs.design_issues(p) & wanted]
    return requirements, sorted(designs)


def _explicit(worktree: Path, rel: str) -> str:
    """`--design-doc` のパス。作業場所の外・存在しない・通常ファイルでない・リンクを通るなら `BriefInvalid`。"""
    path = Path(rel)
    if not rel or path.is_absolute() or ".." in path.parts or not _within_worktree(worktree, path.as_posix()):
        raise BriefInvalid(f"設計文書のパスを使えない: {rel}")
    return path.as_posix()


def _tracked_blobs(g: git.Git, commit: str, paths: Sequence[str]) -> dict[str, str]:
    """`commit` の木で通常ファイルとして追跡されているパスと blob の id。"""
    return {p: oid for mode, kind, oid, p in g.tree_entries(commit, *paths) if kind == "blob" and mode in git.REGULAR_MODES}


def brief_docs(g: git.Git, worktree: Path, base: str, args: BriefArgs, warnings: Optional[list[str]] = None) -> Docs:
    """`--issue` の番号の文書と `--design-doc` のパスを集め、範囲と承認済みかを確かめる。

    実装の PR は、マージ先との merge-base と HEAD で blob が同じ文書だけを承認済みとして渡す（違えば `skipped`）。
    設計の PR は設計書そのものがレビューの対象なので確かめない。候補が空なら git を起動しない。
    """
    auto_req, auto_design = _auto_candidates(worktree, args.issues, warnings)
    explicit = [_explicit(worktree, rel) for rel in args.design_docs]
    ordered = list(dict.fromkeys([*auto_req, *auto_design, *explicit]))
    found = [p for p in ordered if p in explicit or os.path.lexists(worktree / p)]
    inside = [p for p in found if p in explicit or _within_worktree(worktree, p)]
    if warnings is not None:
        warnings += [f"{DOC_OUTSIDE}: {p}" for p in found if p not in inside]
    if not inside:
        return Docs((), ())
    tracked = _tracked_blobs(g, "HEAD", inside)
    for p in inside:
        if p in explicit and p not in tracked:
            raise BriefInvalid(f"設計文書のパスが HEAD で通常ファイルとして追跡されていない: {p}")
    kept = [p for p in inside if p in tracked]
    if warnings is not None:
        warnings += [f"{DOC_OUTSIDE}: {p}" for p in inside if p not in tracked]
    skipped: list[str] = []
    if not args.design_pr:
        origin = _tracked_blobs(g, g.merge_base(base, "HEAD"), kept)
        skipped = [p for p in kept if origin.get(p) != tracked[p]]
        if warnings is not None:
            warnings += [f"{DOC_CHANGED_BY_PR}: {p}" for p in skipped]
    given = [p for p in kept if p not in skipped]
    designs = tuple(p for p in given if p in auto_design or p in explicit)
    return Docs(
        tuple(p for p in given if p in auto_req and p not in designs),
        designs,
        {p: tracked[p] for p in given},
        tuple(skipped),
    )


def _section(title: str, body: str) -> list[str]:
    return [f"## {title}", body.strip()] if body.strip() else []


def scope_lines(scope: str) -> list[str]:
    """見出し「この PR の範囲」と本文。空なら空の並び。"""
    return _section("この PR の範囲", scope)


def threat_lines(threat: str) -> list[str]:
    """見出し「脅威の範囲」と本文。空なら空の並び。"""
    return _section("脅威の範囲", threat)


def _doc_paths(docs: Docs) -> tuple[str, ...]:
    return docs.requirements + docs.designs


def approved_designs(inp: BriefInput) -> list[tuple[str, str]]:
    """承認済みの設計として渡す文書のパスと blob の組（設計の PR では空）。修正担当と相手役で同じ組を使う。"""
    if inp.design_pr:
        return []
    return [(p, inp.docs.blobs[p]) for p in _doc_paths(inp.docs) if p in inp.docs.blobs]


def fixer_lines(inp: BriefInput) -> list[str]:
    """修正担当と worker へ渡す行の全体（設計文書・範囲・脅威・直してよい範囲・設計の不足の返し方の順）。"""
    lines: list[str] = []
    if inp.design_pr:
        if _doc_paths(inp.docs):
            lines += ["## レビューの対象の設計文書", *(f"- {p}" for p in _doc_paths(inp.docs))]
    elif approved_designs(inp):
        lines += [
            "## 承認済みの設計",
            *(f"- {p}（内容は `git show {oid}` で読む）" for p, oid in approved_designs(inp)),
            "上の文書は承認済みの設計として扱う。内容は書かれた `git show` で読み、作業場所のファイルは読まない。",
        ]
    lines += scope_lines(inp.scope) + threat_lines(inp.threat)
    lines.append(criteria_decide.fixer_scope(inp.design_pr))
    if not inp.design_pr:
        lines.append(criteria_decide.design_gap_howto())
    return lines


def reviewer_lines(scope: str, threat: str, designs: Sequence[tuple[str, str]]) -> list[str]:
    """相手役へ渡す範囲・脅威の行と、範囲を重くしない 1 文。`designs` は承認済みの設計の文書のパスと blob の組。"""
    lines = scope_lines(scope) + threat_lines(threat)
    if designs:
        lines += ["## 承認済みの設計", *(f"- {p}（`git show {oid}`）" for p, oid in designs)]
    lines.append(criteria_decide.reviewer_scope(bool(designs)))
    return lines


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def inputs_hash(inp: BriefInput) -> dict[str, str]:
    """前回の結果を返す条件と差分の起点の条件に使う、修正の入力ごとの sha256。"""
    docs = "\n".join(f"{p}\t{inp.docs.blobs[p]}" if p in inp.docs.blobs else p for p in _doc_paths(inp.docs))
    return {
        "scope": _sha(inp.scope),
        "threat": _sha(inp.threat),
        "design_docs": _sha(docs),
        "purpose": _sha("design" if inp.design_pr else "code"),
    }
