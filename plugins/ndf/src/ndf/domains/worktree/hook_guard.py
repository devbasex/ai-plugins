"""メインディレクトリへの書き込みの guard（#5059。10 系の `hook_lib/worktree.py` の後継）。

書き込みの Tool（Write・Edit・MultiEdit・NotebookEdit・apply_patch）と Bash の書き込み先が、メインディレクトリの
許可パスの外なら、worktree で作業するよう案内する。**止めない。** 意図した操作ならそのまま続けられる。

- 判定は `ndf worktree guard` と同じ `worktree.guard_decide`（許可パス・worktree の中か・パスの畳み方）と、
  書き込み先の推定 `worktree.write_target` を使う。Bash の構文木は 1 回だけ作る（`write_target.scan`）
- 位置は git を起動せず、`.git` のファイルから求める（`hooks.strict.main_dir_of`。文脈の量の guard と同じ）。
  開発用の worktree と git の外は、設定も構文も読まずに外す
- worktree の設定（メインディレクトリの `.ndf/worktree.json`）が無い・`ndf worktree guard` が受け付けない（版が違う・旧いキーが
  残る。`core.settings_rows.worktree_usable`）リポジトリでは何も出さない。設定は hook の import の表に収まる範囲で読む
- 同じセッションで一度案内した書き込み先は、もう一度は案内しない。案内に名前を載せた宛先だけを、PreToolUse が呼び出しごとに
  覚え（セッションの数え手の `memo`）、同じ呼び出しの PostToolUse（Tool が実際に動いた後）で案内済みにする（`seen`）。
  ほかの guard が止めた呼び出しでは案内済みにしない。記録は照合用のダイジェストで、パスを平文で残さず、件数に上限を置く
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths
from ndf.core import settings_rows
from ndf.domains.hooks import tables
from ndf.domains.hooks.strict import _repo_root, main_dir_of
from ndf.domains.hooks.verdict import Verdict, advise
from ndf.domains.worktree import guard_decide, write_target

# パスを持つ書き込みの Tool と、パスを読むキー
EDIT_KEYS = {"Write": ("file_path",), "Edit": ("file_path",), "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",)}
# パッチの本文を読むキー（apply_patch）
PATCH_KEYS = ("command", "patch", "input")
# 案内した書き込み先を覚えるセッションの数え手のキーと、残す件数（呼び出しごとの控えと、案内済みの宛先）
SEEN_KEY = "main-dir-write"
MEMO_KEEP = 8
SEEN_KEEP = 200


def _main_dir(cwd: str) -> Optional[Path]:
    """`cwd` がメインディレクトリ（の下）なら、その実体のパス。開発用の worktree・git の外・求められなければ None。"""
    root = _repo_root(Path(cwd))
    if root is None:
        return None
    main = main_dir_of(root)
    return main if main == root else None


def _targets(ctx, base: str) -> tuple[list[str], bool]:
    """（実体へ解決した書き込み先, 構文を読み切れなかったか）。"""
    ti = ctx.tool_input
    if ctx.tool in EDIT_KEYS:
        raw = [ti[k] for k in EDIT_KEYS[ctx.tool] if isinstance(ti.get(k), str) and ti[k]]
    elif ctx.tool == "apply_patch":
        raw = write_target.patch_targets(next((ti[k] for k in PATCH_KEYS if isinstance(ti.get(k), str)), ""))
    else:
        found = write_target.scan(ctx.command, base) if ctx.command else []
        return (found, False) if found is not None else ([], True)
    return write_target.resolve(raw, base), False


def _worktree_settings(main: Path) -> Optional[dict[str, Any]]:
    """worktree の共有設定。無い・読めない・`ndf worktree guard` が受け付けない設定なら None。"""
    try:
        data = json.loads((main / place_paths.file_rel("worktree")).read_text(encoding="utf-8"))
        rows = tables.load(settings_rows.TABLE)["rows"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, tables.TableError, KeyError, TypeError):  # noqa: NDF401 ファイル: 設定が無い・読めないリポジトリでは案内しない（ndf worktree guard と同じ）
        return None
    if not isinstance(data, dict) or not isinstance(rows, list) or not settings_rows.worktree_usable(data, rows):
        return None
    return data


def _digest(main: Path, rel: str) -> str:
    """案内済みかを照らす識別子（パスを状態のファイルへ平文で残さない。UTF-8 で表せない名前も符号化できる）。"""
    return hashlib.sha256(f"{main}\0{rel}".encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _tool_use_id(ctx) -> Optional[str]:
    value = ctx.payload.get("tool_use_id")
    return value if isinstance(value, str) and value else None


def _post(ctx, svc) -> None:
    """PostToolUse: 同じ呼び出しの PreToolUse が案内した宛先を、案内済みにする。"""
    item = _tool_use_id(ctx)
    got = svc.counter.take(SEEN_KEY, item) if item is not None else None
    ids = got.get("ids") if got is not None else None
    if isinstance(ids, list):
        svc.counter.mark_seen(SEEN_KEY, [x for x in ids if isinstance(x, str)], SEEN_KEEP)


def check(ctx, svc) -> Verdict | None:
    if ctx.event == "PostToolUse":
        _post(ctx, svc)
        return None
    base = os.path.realpath(ctx.cwd)
    main = _main_dir(base)
    if main is None:
        return None
    targets, unread = _targets(ctx, base)
    if not targets and not unread:
        return None
    settings = _worktree_settings(main)
    if settings is None:
        return None
    wdir = place_paths.rel("worktrees")
    where = guard_decide.Location(str(main), False, guard_decide.allow_paths(settings), wdir)
    fresh = [rel for rel in guard_decide.flagged(targets, base, where) if not svc.counter.seen(SEEN_KEY, _digest(main, rel))]
    got = guard_decide.notice(fresh, wdir, unread=unread)
    if got is None:
        return None
    item = _tool_use_id(ctx)
    if item is not None and not unread:
        listed = [_digest(main, rel) for rel in guard_decide.listed_paths(fresh)]
        svc.counter.remember(SEEN_KEY, item, {"ids": listed}, MEMO_KEEP)
    return advise(f"{got.summary}\n\n{got.context}")
