"""`ndf run` の工程で用語集を使わせる（11 系の requirements-design・design の手順を継承。#5898）。

設計・実装・失敗の直し・文書の工程の指示へ、用語集の保存先と使い方（`guide`）を載せる。AI が新しい語を用語集の元データ
（設定の `source`）へ足したら、工程の後に NDF が `ndf records glossary render` と同じ口で人が読む文書を作り直す（`render_after`）。
用語集の設定（`.ndf/glossary.json`）が無いリポジトリでは、用語集を使わずに進む。設定が読めなければ `Failed` で止まる。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from ndf.domains.records import glossary
from ndf.domains.records import glossary_decide as gd
from ndf.domains.run.outside import Failed

NONE = "用語集は無い。語は Issue と既存の文書に合わせる"


def _glossary_layout(tree: Path) -> Optional[gd.Layout]:
    """用語集の保存先。設定が無ければ None（用語集を使わない）、読めなければ `Failed`。"""
    if not glossary.settings_file(tree).is_file():
        return None
    try:
        return glossary.layout(tree)
    except glossary.GlossaryError as exc:
        raise Failed(f"用語集の設定が読めない: {exc}") from exc


def guide(tree: Path) -> str:
    """工程の指示に載せる用語集の使い方（1 行）。"""
    lay = _glossary_layout(tree)
    if lay is None:
        return NONE
    return (
        f"用語集（{lay.source}。人が読む文書は {lay.document}）を Grep で引き、同じ意味には用語集の語を使う。用語集にある語を言い換えず、"
        f"廃止した語（deprecated）は使わない。用語集に無い語を新しく使うときは、{lay.source} の terms へ既存の語と同じ形で足す"
        f"（{lay.document} と {lay.document_dir}/ は NDF が作り直すので手で直さない）"
    )


def _source_text(tree: Path, lay: Optional[gd.Layout]) -> Optional[str]:
    path = tree / lay.source if lay else None
    return path.read_text(encoding="utf-8") if path and path.is_file() else None


@contextmanager
def render_after(tree: Path) -> Iterator[None]:
    """中で AI が用語集の元データを変えたら、人が読む文書を作り直す（`glossary.render`）。作り直せなければ `Failed`。"""
    lay = _glossary_layout(tree)
    before = _source_text(tree, lay)
    yield
    if lay is None or _source_text(tree, lay) == before:
        return
    try:
        glossary.render(tree, check=False)
    except (glossary.GlossaryError, gd.RenderError) as exc:
        raise Failed(f"AI が足した語で用語集の文書を作り直せない: {exc}") from exc
