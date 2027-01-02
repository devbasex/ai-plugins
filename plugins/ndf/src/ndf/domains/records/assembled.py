"""まとめの文書（断片から組み立てる文書と、用語集の元データから作る文書）を、版上げで組み立てる設定で扱う口（#6835）。

設定（`doc_parts.SETTING`）が `release` のリポジトリでは、まとめの文書を Git で追跡し、版上げの PR だけが組み立てて入れる。

- `guard`: ふだんの PR がまとめの文書を変えたら知らせる。まとめの文書が断片より古いことでは知らせない。版上げの PR（ブランチの名前が
  設定の `branch_strategy.release.branch` の書式に合う）と、本番ブランチを開発のブランチへ戻す PR（head が本番ブランチ）は除く
- `view`: 読むための最新のまとめの文書を、コミットに入らない場所（保存先の表の行 `ndf-tmp` の下の `assembled/`）へ組み立てる
- `paths_at`: コミットの中身から組み立てるまとめの文書のパス。置き方の設定によらない（文書の巡回がリンク先の有無に使う。#7424）
- `carry_merge`: マージ先をマージするとき、PR がまとめの文書に直に書いた変更を断片へ移し、まとめの文書はマージ先の中身にする

追跡しない設定（`untracked`。既定）では、`paths_at` のほかは何もしない。
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.core import branch_strategy, places
from ndf.domains.records import doc_parts, glossary
from ndf.domains.records import doc_parts_decide as dp
from ndf.domains.records import glossary_decide as gd
from ndf.domains.release import names_decide

# 読むための最新のまとめの文書の保存先（保存先の表の行 `ndf-tmp` の下）
VIEW = "assembled"


def enabled(root: Path) -> bool:
    """まとめの文書を版上げで組み立てる設定か。"""
    return doc_parts.assembled_mode(root) == doc_parts.RELEASE


def _glossary_files(root: Path, lay: Optional[gd.Layout]) -> dict[str, str]:
    """用語集の元データから作る文書のパス → 本文。用語集の保存先 `lay` が無ければ空。"""
    return {} if lay is None else gd.render_files(glossary.load(root, lay), lay)


def summary_paths(root: Path) -> list[str]:
    """まとめの文書のパス（根からの相対）。"""
    lay = glossary.layout(root) if glossary.settings_file(root).is_file() else None
    return sorted({*(row["path"] for row in doc_parts.build_docs(root, check=True)), *_glossary_files(root, lay)})


def paths_at(git: Git, commit: str, tracked: Iterable[str]) -> frozenset[str]:
    """コミットの中身から組み立てるまとめの文書のパス。`tracked` はそのコミットの追跡ファイル。作業場所のファイルは見ない。"""
    built = {doc for path in tracked if (doc := doc_parts.document_of(path)) is not None}
    return frozenset({*built, *glossary.documents_at(git, commit)})


def _release_or_sync(root: Path, head: str) -> bool:
    """版上げの PR か、本番ブランチを開発のブランチへ戻す PR か（ブランチの名前で見分ける）。"""
    try:
        strategy = branch_strategy.load(root)
    except branch_strategy.StrategyError:  # ブランチ戦略の無いリポジトリは既定の書式で見分ける
        return names_decide.fits_branch_form(names_decide.DEFAULT_BRANCH, head)
    release = strategy.section["release"]
    form = release["branch"] if "branch" in release else names_decide.DEFAULT_BRANCH
    syncs = strategy.production != strategy.base and head == strategy.production
    return syncs or names_decide.fits_branch_form(form, head)


def guard(root: Path, base: str, head: str) -> list[dict[str, str]]:
    """ふだんの PR（ブランチ `head`）が `base` から変えたまとめの文書。除く PR と、追跡しない設定では空。"""
    if not enabled(root) or _release_or_sync(root, head):
        return []
    known = set(summary_paths(root))
    changed = Git(root).changed_files(base, "HEAD")
    reason = "まとめの文書は版上げの PR だけが組み立てて入れる。断片（用語集は元データ）を直し、まとめの文書はマージ先の中身に戻す"
    return [{"path": p, "reason": reason} for p in changed if p in known]


def view(root: Path, lay: Optional[gd.Layout]) -> Path:
    """断片と用語集の元データから組み立てた最新のまとめの文書を、コミットに入らない場所へ書き、その場所を返す。

    `lay` は用語集の保存先（用語集を使わなければ None）。作業場所の設定は衝突して読めないことがあるので、呼び手が渡す。"""
    out = places.prepare("ndf-tmp", root) / VIEW
    doc_parts.build_docs(root, check=False, into=out)
    for rel, text in _glossary_files(root, lay).items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text, encoding="utf-8")
    return out


def _glossary_doc(lay: Optional[gd.Layout], path: str) -> bool:
    """`path` が用語集の元データから作る文書の保存先に当たるか（元データを読まずに、設定の保存先だけで見る）。"""
    if lay is None:
        return False
    return path == lay.document or (Path(path).parent.as_posix() == lay.document_dir and path.endswith(".md"))


def _fragment_doc(root: Path, path: str) -> bool:
    """`path` が断片を持つまとめの文書か（作業場所に断片のディレクトリがある）。"""
    try:
        return doc_parts.fragments_of(root, path).is_dir()
    except dp.PartsError:  # noqa: NDF401 利用者の入力: docs/<対象>/<文書のパス>.md の形でないファイルはまとめの文書でない
        return False


class Touched(NamedTuple):
    """PR が変えた、まとめの文書になりうるファイル。`docs` は `docs/` の下の文書（断片を持つかはマージの後に見る）、`glossary` は用語集の文書。"""

    docs: list[str]
    glossary: list[str]


def touched(git: Git, since: str, ours: str, theirs: str, lay: Optional[gd.Layout]) -> Touched:
    """`since` から `ours` へ PR が変えたファイルのうち、マージ先 `theirs` にあり、まとめの文書になりうるもの。マージの前に読む。

    `lay` は用語集の保存先（用語集を使わなければ None）。"""
    changed = [p for p in git.changed_files(since, ours) if p.endswith(".md")]
    there = [p for p, blob in zip(changed, git.blobs(*(f"{theirs}:{p}" for p in changed))) if blob is not None]
    words = [p for p in there if _glossary_doc(lay, p)]
    return Touched([p for p in there if p.startswith(f"{doc_parts.ROOT}/") and p not in words], words)


def carry_merge(root: Path, found: Touched, since: str, ours: str, theirs: str) -> tuple[list[str], list[str]]:
    """マージの後（衝突の途中でもよい）に、PR が `since` から `ours` へまとめの文書に直に書いた変更を断片へ移し、まとめの文書をマージ先 `theirs` の中身にする。

    `found` はマージの前に `touched` で読んだファイル（設定はマージの前に呼び手が確かめる）。作業場所の設定は衝突して
    読めないことがあるので、ここでは読まない。用語集の文書の変更は移さずに説明へ書く。移したまとめの文書と、移せなかった変更の説明を返す。"""
    built = [p for p in found.docs if _fragment_doc(root, p)]
    docs = [*built, *found.glossary]
    if not docs:
        return [], []
    git = Git(root)
    olds = git.blobs(*(f"{since}:{p}" for p in built))
    news = git.blobs(*(f"{ours}:{p}" for p in built))
    left = [
        f"{doc}: 用語集の文書は元データから作る。語の変更は元データへ書く（PR の中身は `git show {ours}:{doc}`）" for doc in found.glossary
    ]
    for doc, old, new in zip(built, olds, news):
        moved = doc_parts.carry_doc(root, doc, (old or b"").decode("utf-8"), (new or b"").decode("utf-8"))
        left += [f"{why}（PR の中身は `git show {ours}:{doc}`）" for why in moved]
    git.run("checkout", theirs, "--", *docs)
    git.run("add", "-A", "--", *{str(doc_parts.fragments_of(root, d).relative_to(root)) for d in built}, *docs)
    return docs, left
