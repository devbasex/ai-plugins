"""MVV と差分の文から決める純粋な関数。

- `redlines`: 共通原則とプロジェクト MVV の「必ず人の承認が要る操作」の表の行（番号 → 操作）。MVV の項目の一覧（`mvv_decide.items_of`）が使う
- `diff_rows`: `git diff` の出力を、GitHub の比較の `files` と同じ形の行にする（設計の検査 `design_check` が使う）
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Optional

import unidiff

# レッドラインの表の行（`| C3 | 操作 | 理由 |`・`| P1 | 操作 | 理由 |`）
_REDLINE_ROW = re.compile(r"^\|[ \t]*([A-Z][0-9]+)[ \t]*\|[ \t]*([^|\n]*?)[ \t]*\|", re.MULTILINE)


def redlines(*texts: str) -> dict[str, str]:
    """共通原則とプロジェクト MVV の「必ず人の承認が要る操作」の表の行（番号 → 操作）。先に出た番号を残す。"""
    out: dict[str, str] = {}
    for text in texts:
        for no, op in _REDLINE_ROW.findall(text):
            out.setdefault(no, op)
    return out


class DiffError(ValueError):
    """`git diff` の出力を読めない。"""


# 差分の頭で、名前の付いた行（`rename from <パス>`）
_RENAME_FROM, _RENAME_TO = "rename from ", "rename to "
# 差分の頭で、モードの変更を示す行
_MODE_LINES = ("old mode ", "new mode ")


def unquote_path(name: str) -> str:
    """git が `"` で囲んでエスケープしたパスを元のパスへ戻す。囲みが無ければそのまま。UTF-8 で読めなければ `DiffError`。

    git は既定で ASCII でないバイトを 8 進のエスケープにするが、`core.quotePath=false` では UTF-8 の文字をそのまま出し、タブなどだけを
    エスケープする。どちらでも戻せるよう、囲みの中を UTF-8 のバイト列にしてから Python の `unicode_escape` でエスケープを戻し
    （エスケープでないバイトと 8 進のエスケープは、どちらも 1 バイトの文字になる）、バイト列へ戻して UTF-8 で読む。
    """
    if len(name) < 2 or not (name.startswith('"') and name.endswith('"')):
        return name
    try:
        return name[1:-1].encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
    except UnicodeError as exc:
        raise DiffError(f"引用したパスを読めない: {name}") from exc


def _diff_path(raw: str, prefix: str) -> str:
    """`---`・`+++`・`diff --git` の名前（引用を戻し、差分の頭 `prefix` を 1 回だけ外す）。"""
    name = unquote_path(raw)
    if not name.startswith(prefix):
        raise DiffError(f"差分のパスに頭 {prefix} が無い: {raw}")
    return name[len(prefix) :]


def _rename_pair(info: Sequence[str]) -> Optional[tuple[str, str]]:
    """改名の前と後のパス（頭を付けないので外さない）。改名でなければ None。"""
    held = {
        line[: len(k)]: unquote_path(line[len(k) :].rstrip("\n")) for line in info for k in (_RENAME_FROM, _RENAME_TO) if line.startswith(k)
    }
    return (held[_RENAME_FROM], held[_RENAME_TO]) if len(held) == 2 else None


def _diff_row(pf: unidiff.PatchedFile) -> dict[str, Any]:
    info = [str(line) for line in pf.patch_info]
    # 実行権限などのモードの変更（`old mode`・`new mode`）はハンクの外にあるので、`patch` の先頭へ写す。モードだけの変更も同じ形にする
    modes = [line.rstrip("\n") for line in info if line.startswith(_MODE_LINES)]
    moved = _rename_pair(info)
    row: dict[str, Any]
    if moved is not None:
        row = {"filename": moved[1], "previous_filename": moved[0], "status": "renamed"}
    elif pf.is_removed_file:
        row = {"filename": _diff_path(pf.source_file, "a/"), "status": "removed"}
    else:
        row = {"filename": _diff_path(pf.target_file, "b/"), "status": "added" if pf.is_added_file else "modified"}
    if pf.is_binary_file:
        return {**row, "changes": 1}
    row["changes"] = pf.added + pf.removed
    patch = "\n".join([*modes, "".join(str(h) for h in pf).rstrip("\n")]).strip("\n")
    return {**row, "patch": patch} if patch else row


def diff_rows(text: str) -> list[dict[str, Any]]:
    """`git diff` の出力を、GitHub の比較の `files` と同じ形の行にする。読めなければ `DiffError`。

    バイナリのファイルは `patch` を持たず `changes` を 1 にする。
    """
    try:
        return [_diff_row(pf) for pf in unidiff.PatchSet(text)]
    except unidiff.UnidiffParseError as exc:
        raise DiffError(f"差分を読めない: {exc}") from exc
