"""メインディレクトリへの書き込みの guard（#5059。10 系の `hook_lib/worktree.py` の後継）。

書き込みの Tool（Write・Edit・MultiEdit・NotebookEdit・apply_patch）と Bash の書き込み先が、メインディレクトリの
許可パスの外なら、worktree で作業するよう案内する。**止めない。** 意図した操作ならそのまま続けられる。

- 判定は `ndf worktree guard` と同じ `worktree.guard_decide`（許可パス・worktree の中か・パスの畳み方）と、
  書き込み先の推定 `worktree.write_target` を使う。Bash の構文木は 1 回だけ作る（`write_target.scan`）
- 位置は git を起動せず、`.git` のファイルから求める（`hooks.strict.main_dir_of`。文脈の量の guard と同じ）。
  開発 worktree と git の外は、設定も構文も読まずに外す
- worktree の設定（メインディレクトリの `.ndf/worktree.json`）が無い・`ndf worktree guard` が受け付けない（バージョンが違う・旧いキーが
  残る。`core.guard_decide.worktree_usable`）リポジトリでは何も出さない。設定は hook の import の表に収まる範囲で読む
- 同じセッションで一度案内した書き込み先は、もう一度は案内しない（セッションの数え手の `seen`）。案内を出すときに、会話へ
  名前を載せた書き込み先だけを案内済みにする。そのため案内の文は、前の guard の案内とつないでも注入の上限に収まる件数だけ名前を
  載せ（上限を超えた文は全文がノートのファイルへ書かれ、名前が会話から切れる）、残りは件数にまとめて後の呼び出しで案内する。
  名前を 1 つも載せられず件数だけで案内した書き込み先は別に覚え（`COUNTED_KEY`）、同じ書き込み先だけなら件数だけの案内を
  繰り返さない。名前が収まる呼び出しでは、名前を載せて案内する
- この guard は PreToolUse の表の最後に置き、前の guard が止めた呼び出し（`svc.decided`）では案内も記録もしない。
  案内した後に Tool が失敗しても、案内は会話に入っているので案内済みのままにする
- 記録は突き合わせ用のダイジェストで、パスを平文で残さず、件数に上限を置く
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths, values
from ndf.domains.hooks import budget, tables
from ndf.domains.hooks.strict import _repo_root, main_dir_of
from ndf.domains.hooks.verdict import Verdict, advise
from ndf.domains.worktree import guard_decide, write_target

# パスを持つ書き込みの Tool と、パスを読むキー
EDIT_KEYS = {"Write": ("file_path",), "Edit": ("file_path",), "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",)}
# パッチの本文を読むキー（apply_patch）
PATCH_KEYS = ("command", "patch", "input")
# 案内した書き込み先を覚えるセッションの数え手のキーと、残す件数
SEEN_KEY = "main-dir-write"
SEEN_KEEP = 200
# 名前を載せられず件数だけで案内した書き込み先を覚えるキー（同じ件数だけの案内を繰り返さない）
COUNTED_KEY = "main-dir-write-counted"
# 判定の文をつなぐ区切り（`dispatch.combine`）の字数
JOINER = 2


def _cwd_main_dir(cwd: str) -> Optional[Path]:
    """`cwd` がメインディレクトリ（の下）なら、その実体のパス。開発 worktree・git の外・求められなければ None。"""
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
        rows = tables.load(values.SETTINGS_RENAMES_TABLE)["rows"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, tables.TableError, KeyError, TypeError):  # noqa: NDF401 ファイル: 設定が無い・読めないリポジトリでは案内しない（ndf worktree guard と同じ）
        return None
    if not isinstance(data, dict) or not isinstance(rows, list) or not guard_decide.worktree_usable(data, rows):
        return None
    return data


def _digest(main: Path, rel: str) -> str:
    """案内済みかを照らす識別子（パスを状態のファイルへ平文で残さない。UTF-8 で表せない名前も符号化できる）。"""
    return values.text_digest(f"{main}\0{rel}")[:24]


def _room(ctx, svc) -> Optional[int]:
    """この guard の案内に使える字数（注入の上限から、前の guard の案内と区切りを引いた残り）。上限が無ければ None。"""
    found = budget.budget_for(ctx.runtime, ctx.event)
    if found is None:
        return None
    return found.inject_chars - (svc.advised + JOINER if svc.advised else 0)


def check(ctx, svc) -> Verdict | None:
    if svc.decided:
        return None
    base = os.path.realpath(ctx.cwd)
    main = _cwd_main_dir(base)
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
    got = guard_decide.notice(fresh, wdir, unread=unread, room=_room(ctx, svc))
    if got is None:
        return None
    if fresh and not got.listed:
        # 件数だけの案内。同じ書き込み先には 1 度だけ出す。名前は案内済みにしないので、名前が収まる呼び出しで改めて案内する
        counted = [_digest(main, rel) for rel in fresh]
        if all(svc.counter.seen(COUNTED_KEY, d) for d in counted):
            return None
        svc.counter.mark_seen(COUNTED_KEY, counted, SEEN_KEEP)
    svc.counter.mark_seen(SEEN_KEY, [_digest(main, rel) for rel in got.listed], SEEN_KEEP)
    return advise(got.text)
