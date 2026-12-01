"""メインディレクトリへの書き込みの guard（#5059。10 系の `hook_lib/worktree.py` の後継）。

書き込みの Tool（Write・Edit・MultiEdit・NotebookEdit・apply_patch）と Bash の書き込み先が、メインディレクトリの
許可パスの外なら、worktree で作業するよう案内する。**止めない。** 意図した操作ならそのまま続けられる。

- 判定は `ndf worktree guard` と同じ `worktree.guard_decide`（許可パス・worktree の中か・パスの畳み方）と、
  書き込み先の推定 `worktree.write_target` を使う
- worktree の設定（メインディレクトリの `.ndf/worktree.json`）が無い・読めないリポジトリと、git の外では何も出さない。
  設定は hook の import の表に収まる範囲（`place_paths` と標準ライブラリ）で読む（`ndf_settings` は `jsonschema` を読む）
- 書き込み先が無い呼び出しでは git を起動しない
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths
from ndf.adapters.git import GitError, main_worktree_of, repo_roots
from ndf.domains.hooks.verdict import Verdict, advise
from ndf.domains.worktree import guard_decide, write_target

# パスを持つ書き込みの Tool と、パスを読むキー
EDIT_KEYS = {"Write": ("file_path",), "Edit": ("file_path",), "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",)}
# パッチの本文を読むキー（apply_patch）
PATCH_KEYS = ("command", "patch", "input")


def _targets(ctx) -> tuple[list[str], bool]:
    """（書き込み先, 構文を読み切れなかったか）。"""
    ti = ctx.tool_input
    if ctx.tool in EDIT_KEYS:
        return [ti[k] for k in EDIT_KEYS[ctx.tool] if isinstance(ti.get(k), str) and ti[k]], False
    if ctx.tool == "apply_patch":
        text = next((ti[k] for k in PATCH_KEYS if isinstance(ti.get(k), str)), "")
        return write_target.patch_targets(text), False
    command = ctx.command
    if not command:
        return [], False
    if not write_target.readable(command):
        return [], True
    return write_target.shell_targets(command, os.path.realpath(ctx.cwd)), False


def _worktree_settings(main: Path) -> Optional[dict[str, Any]]:
    """worktree の共有設定。無い・読めない・オブジェクトでなければ None（バージョンと旧いキーは `ndf worktree guard` が確かめる）。"""
    try:
        data = json.loads((main / place_paths.file_rel("worktree")).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):  # noqa: NDF401 ファイル: 設定が無い・読めないリポジトリでは案内しない（ndf worktree guard と同じ）
        return None
    return data if isinstance(data, dict) else None


def check(ctx, svc) -> Verdict | None:
    targets, unread = _targets(ctx)
    if not targets and not unread:
        return None
    cwd = Path(ctx.cwd)
    try:
        main = main_worktree_of(cwd)
        top = repo_roots(cwd).top
    except (GitError, OSError):  # noqa: NDF401 外部コマンド: git の外・メインディレクトリを求められない所では案内しない
        return None
    settings = _worktree_settings(main)
    if settings is None or top != main:
        return None
    wdir = place_paths.rel("worktrees")
    where = guard_decide.Location(str(main), False, guard_decide.allow_paths(settings), wdir)
    got = guard_decide.notice(guard_decide.flagged(targets, os.path.realpath(ctx.cwd), where), wdir, unread=unread)
    return advise(f"{got.summary}\n\n{got.context}") if got is not None else None
