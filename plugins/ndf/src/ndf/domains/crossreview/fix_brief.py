"""修正の入力（#5304 の決定 1・2・3・5）: 設計文書の探索と、修正担当・相手役へ渡す指示の行。

行を組む `fixer_lines`・`reviewer_lines` は入力の値だけで決まる純粋な関数で、`brief` と `run` が同じ行を出す（不変条件 I1）。
ファイルと git を読むのは `brief_docs` と `brief_docs_at` だけ。
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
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


def _entry_mode(worktree: Path, rel: str) -> Optional[int]:
    """作業場所の `rel` の種類（`lstat` の `st_mode`）。無ければ None、途中の要素が通常のディレクトリでなければ 0。

    要素を 1 つずつ確かめてから次へ進むので、PR が途中のディレクトリをリンクにしても、作業場所の外をたどらない。
    """
    here, mode = worktree, stat.S_IFDIR
    for part in rel.split("/"):
        if not stat.S_ISDIR(mode):
            return 0
        here = here / part
        try:
            mode = os.lstat(here).st_mode
        except FileNotFoundError:  # noqa: NDF401 ファイル: 無い候補は正常で、呼び出し側が None を見て除く
            return None
    return mode


def _is_file(worktree: Path, rel: str) -> bool:
    """`rel` が、リンクを通らずに届く通常ファイルか。"""
    mode = _entry_mode(worktree, rel)
    return mode is not None and stat.S_ISREG(mode)


def _auto_candidates(worktree: Path, issues: Sequence[int], warnings: Optional[list[str]]) -> tuple[list[str], list[str]]:
    """番号の文書の自動の候補（要求仕様書・設計書）。リンクなど通常のディレクトリでないものは、中を読まずに警告に載せる。"""
    wanted, folder = set(issues), issue_docs.folder()
    if not wanted or not _listable(worktree, folder, warnings):
        return [], []
    found = sorted(f"{folder}/{d}" for d in os.listdir(worktree / folder) if issue_docs.issue_dir_numbers(d) & wanted)
    directories = [d for d in found if _listable(worktree, d, warnings)]
    names = [f"{d}/{n}" for d in directories for n in os.listdir(worktree / d)]
    designs = sorted(p for p in names if issue_docs.design_issues(p) & wanted)
    return [issue_docs.requirements_path(n) for n in issues], designs


def _listable(worktree: Path, rel: str, warnings: Optional[list[str]]) -> bool:
    """`rel` が、リンクを通らずに届くディレクトリか。在るのに違えば警告に載せる。"""
    mode = _entry_mode(worktree, rel)
    if mode is None or stat.S_ISDIR(mode):
        return mode is not None
    if warnings is not None:
        warnings.append(f"{DOC_OUTSIDE}: {rel} が通常のディレクトリでないので、中の設計文書を探さない")
    return False


def _explicit(worktree: Path, rel: str) -> str:
    """`--design-doc` のパス。作業場所の外・存在しない・通常ファイルでない・リンクを通るなら `BriefInvalid`。"""
    path = Path(rel)
    if not rel or path.is_absolute() or ".." in path.parts or not _is_file(worktree, path.as_posix()):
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
    found = [p for p in ordered if p in explicit or _entry_mode(worktree, p) is not None]
    inside = [p for p in found if p in explicit or _is_file(worktree, p)]
    if warnings is not None:
        warnings += [f"{DOC_OUTSIDE}: {p}" for p in found if p not in inside]
    if not inside:
        return Docs((), ())
    return _judged(g, (base, "HEAD"), args, _Candidates(auto_req, auto_design, explicit, inside), warnings)


def brief_docs_at(g: git.Git, base: str, head: str, args: BriefArgs, warnings: Optional[list[str]] = None) -> Docs:
    """`run` が確定したコミットの組（マージ先の先頭 `base` と `head`）だけで決める `brief_docs`。作業場所のファイルを読まないので、
    その後に HEAD やマージ先が進んでも `run` と同じ文書になる。"""
    for rel in args.design_docs:
        if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise BriefInvalid(f"設計文書のパスを使えない: {rel}")
    explicit = [Path(rel).as_posix() for rel in args.design_docs]
    wanted, folder = set(args.issues), issue_docs.folder()
    names: list[str] = []
    if wanted:
        raw = g.run_bytes("ls-tree", "-r", "-z", "--name-only", git.FULL_TREE, head, "--", f"{folder}/")
        names = [p for p in raw.decode("utf-8", git.SURROGATE).split("\0") if p]
    auto_design = sorted(p for p in names if issue_docs.dir_numbers(p) & wanted and issue_docs.design_issues(p) & wanted)
    auto_req = [p for p in (issue_docs.requirements_path(n) for n in args.issues) if p in names]
    inside = list(dict.fromkeys([*auto_req, *auto_design, *explicit]))
    if not inside:
        return Docs((), ())
    return _judged(g, (base, head), args, _Candidates(auto_req, auto_design, explicit, inside), warnings)


class _Candidates(NamedTuple):
    """候補のパス。`inside` は確かめる候補の並び（要求仕様書・設計書・明示の順で重複なし）。"""

    auto_req: list[str]
    auto_design: list[str]
    explicit: list[str]
    inside: list[str]


def _judged(g: git.Git, pair: tuple[str, str], args: BriefArgs, found: _Candidates, warnings: Optional[list[str]]) -> Docs:
    """候補を、コミットの組 `pair`（マージ先と HEAD）の blob で確かめて `Docs` に分ける。"""
    base, head = pair
    auto_req, auto_design, explicit, inside = found
    tracked = _tracked_blobs(g, head, inside)
    for p in inside:
        if p in explicit and p not in tracked:
            raise BriefInvalid(f"設計文書のパスが HEAD で通常ファイルとして追跡されていない: {p}")
    kept = [p for p in inside if p in tracked]
    if warnings is not None:
        warnings += [f"{DOC_OUTSIDE}: {p}" for p in inside if p not in tracked]
    skipped: list[str] = []
    if not args.design_pr:
        origin = _tracked_blobs(g, g.merge_base(base, head), kept)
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
    """修正担当と worker へ渡す行の全体（設計文書・範囲・脅威・直してよい範囲の順）。

    設計の不足の返し方（`criteria_decide.design_gap_howto`）は、結果の読み込みが区分 design_gap を受け付けるようになるまで入れない。
    """
    lines: list[str] = []
    designs = approved_designs(inp)
    if inp.design_pr:
        if _doc_paths(inp.docs):
            lines += ["## レビューの対象の設計文書", *(f"- {p}" for p in _doc_paths(inp.docs))]
    elif designs:
        lines += [
            "## 承認済みの設計",
            *(f"- {p}（内容は `git show {oid}` で読む）" for p, oid in designs),
            "上の文書は承認済みの設計として扱う。内容は書かれた `git show` で読み、作業場所のファイルは読まない。",
        ]
    lines += scope_lines(inp.scope) + threat_lines(inp.threat)
    lines.append(criteria_decide.fixer_scope(inp.design_pr, bool(designs)))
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
    # git はファイル名に改行とタブを許すので、区切り文字でつながず、組の境界が残る JSON にする
    docs = json.dumps([[p, inp.docs.blobs.get(p)] for p in _doc_paths(inp.docs)])
    return {
        "scope": _sha(inp.scope),
        "threat": _sha(inp.threat),
        "design_docs": _sha(docs),
        "purpose": _sha("design" if inp.design_pr else "code"),
    }
