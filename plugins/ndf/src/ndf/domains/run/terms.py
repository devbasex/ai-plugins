"""`ndf run` の工程で用語集を使わせる（11 系の requirements-design・design の手順を継承。#5898）。

設計・実装・失敗の直し・文書の工程の指示へ、用語集の保存先と使い方（`guide`）を載せる。AI が新しい語を用語集の元データ
（設定の `source` か `terms_dir`）へ足したら、工程の後に NDF が `ndf records glossary render` と同じ口で人が読む文書を作り直す（`render_after`）。
用語集の設定（`.ndf/glossary.json`）が無いリポジトリでは、用語集を使わずに進む。設定が読めなければ `Failed` で止まる。
マージ先と衝突してマーカーの残る設定は、作業ブランチの先頭の中身で読む（`destination.settings_or_head`。#8105）。
マージ先と衝突した元データは、読めなくても AI を呼び、解いた後に検査（`unresolved_sources`）が確かめる（#8125）。

まとめの文書を版上げで組み立てる設定（`records.assembled`。#6835）では、まとめの文書（断片から組み立てる文書と用語集の文書）を
作り直さない。版上げの PR だけが組み立てて入れる。代わりに AI を呼ぶ前に、読むための最新のまとめの文書をコミットに入らない
場所へ組み立てて（`assembled.view`）、指示に断片を直すことと、その場所を載せる。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from ndf.adapters import git_index
from ndf.adapters.git import Git
from ndf.core import places
from ndf.domains.records import assembled, doc_parts, glossary
from ndf.domains.records import doc_parts_decide as dpd
from ndf.domains.records import glossary_decide as gd
from ndf.domains.run import destination
from ndf.domains.run.outside import Failed

NONE = "用語集は無い。語は Issue と既存の文書に合わせる"


def glossary_layout(tree: Path) -> Optional[gd.Layout]:
    """用語集の保存先。設定が無ければ None（用語集を使わない）、読めなければ `Failed`。"""
    settings = destination.settings_or_head(glossary.FILE, tree)
    if settings is None:
        return None
    try:
        return glossary.layout_from_settings(settings)
    except glossary.GlossaryError as exc:
        raise Failed(f"用語集の設定が読めない: {exc}") from exc


def release_assembled(tree: Path) -> bool:
    """まとめの文書を版上げで組み立てる設定か。設定が読めなければ `Failed`。"""
    try:
        return doc_parts.mode_in(destination.project_or_head(tree)) == doc_parts.RELEASE
    except dpd.PartsError as exc:
        raise Failed(f"まとめの文書の置き方の設定が読めない: {exc}") from exc


def view_dir(tree: Path) -> str:
    """読むための最新のまとめの文書の保存先（作業場所からの相対）。"""
    return (places.resolve("ndf-tmp", tree) / assembled.VIEW).relative_to(tree).as_posix()


def guide(tree: Path) -> str:
    """工程の指示に載せる用語集の使い方（1 行）と、まとめの文書を版上げで組み立てる設定ならまとめの文書の扱い。"""
    lay = glossary_layout(tree)
    words = NONE if lay is None else _glossary_guide(tree, lay)
    if not release_assembled(tree):
        return words
    return (
        f"{words}\n断片から組み立てる文書（`docs/<対象>/<文書のパス>.md`）と用語集の文書は、版上げの PR だけが組み立てて入れるので、"
        f"直に書かない。断片（`docs/<対象>/fragments/`）と用語集の元データを直す。Git にあるそれらの文書は古いことがあるので、"
        f"最新の全体は {view_dir(tree)}/ の下の同じパスで読む（コミットに入らない）"
    )


def _glossary_guide(tree: Path, lay: gd.Layout) -> str:
    sources, add = lay.source, f"{lay.source} の terms へ既存の語と同じ形で足す"
    if lay.terms_dir:  # 同じファイルの末尾へ足すと、並行する Issue と衝突する
        sources = f"{lay.source} と {lay.terms_dir}/"
        add = f"{lay.terms_dir}/<語>.json を 1 語 1 ファイルで足す（中身は {lay.source} の terms の 1 件と同じ形の object。{lay.source} には足さない）"
    document = f"{view_dir(tree)}/{lay.document}" if release_assembled(tree) else lay.document
    return (
        f"用語集（{sources}。人が読む文書は {document}）を Grep で引き、同じ意味には用語集の語を使う。用語集にある語を言い換えず、"
        f"廃止した語（deprecated）は使わない。用語集に無い語を新しく使うときは、{add}"
        f"（{lay.document} と {lay.document_dir}/ は NDF が作り直すので手で直さない）"
    )


def _source_texts(tree: Path, lay: Optional[gd.Layout]) -> dict[Path, str]:
    """用語集の元データ（`source` と語の断片）のファイル → 本文。"""
    paths = [tree / lay.source, *glossary.term_files(tree, lay)] if lay else []
    return {p: p.read_text(encoding="utf-8") for p in paths if p.is_file()}


def unresolved_sources(tree: Path) -> Optional[str]:
    """進行中のマージで用語集の元データが衝突し、まだ読めないなら、その理由（#8125）。衝突していないか、読めれば None。"""
    lay = glossary_layout(tree)
    if lay is None:
        return None
    conflicted = git_index.conflicted_paths(Git(tree))
    if not any(path == lay.source or (lay.terms_dir and Path(path).parent == Path(lay.terms_dir)) for path in conflicted):
        return None
    try:
        glossary.load(tree, lay)
    except glossary.GlossaryError as exc:
        return str(exc)
    return None


@contextmanager
def render_after(tree: Path) -> Iterator[None]:
    """中で AI が用語集の元データを変えたら、人が読む文書を作り直す（`glossary.render`）。作り直せなければ `Failed`。

    まとめの文書を版上げで組み立てる設定では作り直さず、中に入る前に読むための最新のまとめの文書を組み立てる（`assembled.view`）。
    衝突した元データが読めない間は、用語集の文書を作らない。"""
    if release_assembled(tree):
        try:
            assembled.view(tree, None if unresolved_sources(tree) else glossary_layout(tree))
        except (glossary.GlossaryError, gd.RenderError, dpd.PartsError) as exc:
            raise Failed(f"読むためのまとめの文書を組み立てられない: {exc}") from exc
        yield
        return
    lay = glossary_layout(tree)
    before = None if destination.broken_settings(tree) else _source_texts(tree, lay)  # 壊れた設定を直したら、必ず作り直す
    yield
    if lay is None or _source_texts(tree, lay) == before or destination.broken_settings(tree):  # 壊れた設定は検査が直させる
        return
    if unresolved_sources(tree):  # 衝突を解き損ねた元データも、検査が直させる
        return
    try:
        glossary.render(tree, check=False)
    except (glossary.GlossaryError, gd.RenderError) as exc:
        raise Failed(f"AI が足した語で用語集の文書を作り直せない: {exc}") from exc
