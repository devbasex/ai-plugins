"""`ndf ci ask`・`ndf ci merge` の承認の提示のファイル: 承認の対象（JSON）と、その隣の承認資料（Markdown）の書き出しと読み取り。`ci_cli` から分けた。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from ndf.core import approval_words, merge_approval


def approval_material(target: merge_approval.MergeTarget, production: bool) -> str:
    """承認資料。本番へ反映され得るなら、その行を書く（承認する人が本番への反映を知らずに承認しない）。"""
    lines = [
        f"# PR {target.number} のマージの承認",
        "",
        f"- リポジトリ: {target.repo}",
        f"- マージ先: {target.base}",
        f"- {approval_words.HEAD_LINE} {target.head}",
    ]
    if production:
        lines.append(f"- {merge_approval.PRODUCTION_MATERIAL_LINE}")
    return "\n".join(lines) + "\n"


def material_beside(path: Path) -> Path:
    """承認の対象のファイル `path` の隣の承認資料のパス。`path` が `.md` でも同じパスにならない（対象を資料で上書きしない）。"""
    return path.with_suffix(".md") if path.suffix != ".md" else path.with_name(f"{path.stem}.material.md")


def _swap_in(path: Path, text: str) -> None:
    """`path` を一時ファイルからの置き換えで書く（`path` がシンボリックリンクでも参照先を書き換えない）。"""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.unlink(missing_ok=True)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def write_presented(path: Path, body: dict, target: merge_approval.MergeTarget, production: bool) -> Path:
    """承認の対象の中身 `body` を `path` へ、承認資料を隣（`material_beside`）へ書いて、資料のパスを返す。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    material = material_beside(path)
    _swap_in(material, approval_material(target, production))
    _swap_in(path, json.dumps(body, ensure_ascii=False))
    return material


def shown_target(shown: dict) -> Optional[merge_approval.MergeTarget]:
    """承認の対象のファイルの中身（`write_presented` が書く形）から読んだ承認の対象。形が違えば None。"""
    try:
        return merge_approval.MergeTarget(str(shown["repo"]), int(shown["number"]), str(shown["base"]), str(shown["head"]))
    except (KeyError, TypeError, ValueError):  # noqa: NDF401 ファイル: 形の違う中身は承認の対象が無いとして呼び手が扱う
        return None
