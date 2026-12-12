"""修正の入力の引数の読み取りと、サブコマンド `brief`（`cli.py` から分けた。#5304 の決定 2・3・11）。"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from ndf.adapters import git
from ndf.core.converge import worktree
from ndf.domains.crossreview import fix_brief, settings
from ndf.domains.records import mvv

# `brief` が書くファイルの先頭の行。この行で始まる既存のファイルだけを作り直す
MARK = "<!-- ndf-cross-review-brief -->"


class Host(NamedTuple):
    """`cli` から受け取る口。`main` は実行者のメインディレクトリ（`run` と同じ確かめ）、`target` は PR の今のマージ先。"""

    stopping: Callable[[Callable[[], Any]], Any]  # `cli._or_stop`
    ok: Callable[..., int]
    stop: Callable[..., int]
    every_section: Callable[[str], bool]
    main: Callable[[Path], Path]
    target: Callable[[Path], str]


def brief_args(args: argparse.Namespace, threat: str, design_pr: bool) -> fix_brief.BriefArgs:
    """引数と信頼する設定から、同期の前に決まる入力を作る（作業場所は読まない）。`--scope-file` を読めなければ `ValueError`
    （範囲なしでレビューを始めない）。"""
    scope = ""
    if args.scope_file:
        try:
            scope = Path(args.scope_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ValueError(f"--scope-file {args.scope_file} を読めない: {exc}") from exc
    issues = () if args.issue is None else tuple(args.issue)
    docs = () if args.design_doc is None else tuple(args.design_doc)
    return fix_brief.BriefArgs(issues, docs, scope, threat, design_pr)


def _approval_base(g: git.Git, wt: Path, base: str | None, host: Host) -> str:
    """承認済みかを比べるマージ先。`--base` がブランチならそのリモート追跡の先頭、無いかコミットなら PR のマージ先（`run` と
    同じ。PR の途中のコミットを基点にすると、PR が足した文書が承認済みに見える）。決まらなければ `ValueError`。"""
    remote = g.remote()
    if base is not None:
        tracked = f"refs/remotes/{remote}/{worktree.base_branch(base, remote)}"
        if g.commit_or_none(tracked) is not None:
            return tracked
        if g.commit_or_none(base) is None:
            raise ValueError(f"--base {base} のブランチもコミットも無い")
    try:
        return f"{remote}/{host.target(wt)}"
    except Exception as exc:  # ネットワーク: 認証・通信・応答のどの失敗でも、既定のブランチで代えない
        raise ValueError(f"PR のマージ先を読めないので、マージ先を決められない（--base を渡す）: {exc}") from exc


def _refuse_out(out: Path, inputs: list[Path]) -> None:
    """書き先がリンク・入力と同じ実体・NDF のマーカーの無い既存のファイルなら `ValueError`（利用者のファイルを上書きしない）。"""
    if out.is_symlink():
        raise ValueError(f"--out {out} はシンボリックリンク")
    real = os.path.realpath(out)
    if any(os.path.realpath(p) == real for p in inputs):
        raise ValueError(f"--out {out} は入力のファイルと同じ")
    if not os.path.lexists(out):
        return
    head = (MARK + "\n").encode()
    if not out.is_file():
        raise ValueError(f"--out {out} は通常のファイルでない")
    with out.open("rb") as f:
        if f.read(len(head)) != head:
            raise ValueError(f"--out {out} は brief が書いたファイルでないので上書きしない")


def _write(args: argparse.Namespace, wt: Path, host: Host) -> tuple[Path, list[str]] | int:
    """修正の入力を `--out` へ書き、パスと注意を返す。書き先へ書けなければ、止まった結果を出した終了コードを返す。"""
    main = host.main(wt)
    read = settings.read_settings(main, wt, defaults=False)
    given = brief_args(args, read.threat_scope, host.every_section(args.purpose))
    g = git.Git(wt)
    warnings = [settings.THREAT_IGNORED] if read.threat_ignored else []
    try:
        base = _approval_base(g, wt, args.base, host)
        docs = fix_brief.brief_docs(g, wt, base, given, warnings)
    except git.GitError as exc:
        raise ValueError(f"マージ先との比較に失敗した（--base を確かめる）: {exc}") from exc
    out = Path(args.out).absolute()
    scope = [Path(args.scope_file)] if args.scope_file else []
    paths = [*docs.requirements, *docs.designs, *docs.skipped, *given.design_docs]
    _refuse_out(out, [*scope, *(wt / p for p in paths)])
    inp = fix_brief.BriefInput(docs, given.scope, given.threat, given.design_pr)
    lines = [MARK, f"# PR #{args.pr} の修正の入力", *fix_brief.fixer_lines(inp)]
    try:
        mvv.write_private(out, "\n".join(lines) + "\n")
    except OSError as exc:
        return host.stop("precondition", f"修正の入力を {out} へ書けない: {exc}")
    return out, warnings


def emit_brief(args: argparse.Namespace, wt: Path, host: Host) -> int:
    """修正の入力をファイルへ書き、パスを `outputs.brief` で返す。"""
    got = host.stopping(lambda: _write(args, wt, host))
    if isinstance(got, int):
        return got
    out, warnings = got
    return host.ok(f"修正の入力を {out} へ書いた", outputs={"brief": str(out)}, warnings=warnings)
