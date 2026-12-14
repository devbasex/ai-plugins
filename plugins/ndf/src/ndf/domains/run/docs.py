"""`ndf run` の工程 `docs`: 変えたファイルから書き直す詳細設計書を決め、AI に文書の一式（`docs/<対象>/`）を実物に合わせさせる。

設計の工程（`design_chapters`）には、変える見込みのファイルから、実装の前に書き直す章を決めて渡す。

Issue の下書き（`issues/<番号>/`・`issues/<番号1>-<番号2>/`）があれば AI へ材料として渡し、決まったことを一式へ写させてから、
同じ PR で消す。用語集の確定前の出所（`pending_source`）が消す下書きを指す語は、出所を写し先の文書へ付け替える。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import shutil
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import MERGE_HEAD, Git
from ndf.core import issue_docs
from ndf.domains.manifests import front_matter
from ndf.domains.records import spec
from ndf.domains.records import spec_decide as sd
from ndf.domains.release.record_decide import glob_matches
from ndf.domains.run import terms
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import Failed

ROOT = "docs"
SHARED = ("requirements.md", "design.md", "plan.md", "mock")
# 設計の工程で、詳細設計書と一緒に渡す共通の文書（要求定義書・設計書）
DESIGN_SHARED = SHARED[:2]


class Match(NamedTuple):
    """書き直す章。`owned` は詳細設計書 → 受け持つ変えたファイル、`unowned` は受け持ちの無いファイル、`doubled` はファイル → 受け持つ 2 本以上。"""

    owned: dict[str, list[str]]
    unowned: list[str]
    doubled: dict[str, list[str]]


def _globs_of(chapter: Path) -> list[str]:
    try:
        head = front_matter.read(chapter.read_text(encoding="utf-8"), str(chapter))
    except front_matter.FrontMatterError:  # まだ受け持ちを書いていない。受け持ちの無いファイルとして AI に直させる
        return []
    return list(head["covers"]) if "covers" in head else []


def staged_files(git: Git, since: str, paths: Iterable[str] = ()) -> list[str]:
    """`since` から index までに変えたファイル。`paths` を渡せばその中だけ。"""
    return [p for p in git.run("diff", "--staged", "--name-only", "--no-renames", "-z", since, "--", *paths).split("\0") if p]


def staged_diff(git: Git, since: str) -> str:
    """`since` から index までの差分。"""
    return git.run("diff", "--staged", since)


def match_chapters(git: Git, tree: Path, chapters: Sequence[Path], since: str) -> Match:
    """`since` から変えたファイルを、詳細設計書の `covers` と照らす。どこも受け持たない文書（`.md`）は数えない。"""
    changed = [p for p in staged_files(git, since) if not p.startswith(f"{ROOT}/")]
    owners: dict[str, list[str]] = {p: [] for p in changed}
    for chapter in chapters:
        globs = [f":(glob){g}" for g in _globs_of(chapter)]
        for path in staged_files(git, since, globs) if globs else []:
            if path in owners:
                owners[path].append(str(chapter.relative_to(tree)))
    owned: dict[str, list[str]] = {}
    for path, names in owners.items():
        for name in names:
            owned.setdefault(name, []).append(path)
    unowned = [p for p, names in owners.items() if not names and not p.endswith(".md")]
    return Match(owned, unowned, {p: names for p, names in owners.items() if len(names) > 1})


def draft_dirs(tree: Path, number: int) -> list[Path]:
    """Issue の番号を名前に含む下書きのディレクトリ（`issues/<番号>/`・`issues/<番号1>-<番号2>/`）。"""
    folder = tree / issue_docs.folder()
    if not folder.is_dir():
        return []
    return sorted(d for d in folder.iterdir() if d.is_dir() and number in issue_docs.issue_dir_numbers(d.name))


def _draft_files(tree: Path, dirs: Iterable[Path]) -> list[str]:
    return [str(f.relative_to(tree)) for d in dirs for f in sorted(d.rglob("*")) if f.is_file()]


def _remove_drafts(git: Git, tree: Path, dirs: Sequence[Path], removed: Sequence[str], written: Sequence[str]) -> None:
    """下書き（`removed` は AI に頼む前の下書きのファイル）を指す用語集の出所を、書き直した文書へ付け替えてから、
    下書きのディレクトリを消す。付け替え先を決められなければ止める。"""
    texts = {p: (tree / p).read_text(encoding="utf-8") for p in written if p.endswith(".md") and (tree / p).is_file()}
    try:
        spec.relink_glossary(tree, set(removed), texts, {})
    except sd.SourceError as exc:
        raise Failed(f"下書きの語の出所を付け替えられない: {exc}") from exc
    git.run("rm", "-r", "-q", "--ignore-unmatch", "--", *(str(d.relative_to(tree)) for d in dirs))
    for d in dirs:
        if d.exists():  # 追跡していないファイルも下書きとして消す
            shutil.rmtree(d)


def _bullets(rows: Iterable[str]) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- 無い"


def design_chapters(tree: Path, files: Sequence[str]) -> str:
    """実装の前に書き直す章の一覧（指示に載せる箇条書き）。`files`（変える見込みのファイル）を `covers` で受け持つ詳細設計書と、
    その対象の要求定義書・設計書。受け持つものが無ければ、すべての対象の要求定義書・設計書。"""
    chapters = sorted(tree.glob(f"{ROOT}/*/detail/*.md"))
    owned = [c for c in chapters if any(glob_matches(g, f) for g in _globs_of(c) for f in files)]
    targets = sorted({c.parents[1] for c in owned or chapters})
    shared = [t / s for t in targets for s in DESIGN_SHARED if (t / s).exists()]
    return _bullets(str(p.relative_to(tree)) for p in [*owned, *shared])


def docs(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """結果は記録の `docs` に 1 行で残す（直した文書の一覧・直さなかった理由・飛ばした理由）。"""
    tree = job.tree
    git = Git(tree)
    chapters = sorted(tree.glob(f"{ROOT}/*/detail/*.md"))
    if not chapters:
        job.save(docs="文書の一式が無い")
        return
    git.run("add", "-A")
    base = f"{job.data['remote']}/{job.data['base']}"
    # マージの途中（衝突を直した後）なら、マージ先の変更を自分の変更に数えない
    since = git.run("rev-parse", MERGE_HEAD).strip() if git.has_ref(MERGE_HEAD) else git.merge_base(base, "HEAD")
    found = match_chapters(git, tree, chapters, since)
    drafts = draft_dirs(tree, job.number)
    if not found.owned and not found.unowned and not drafts:
        job.save(docs="文書だけの変更")
        return
    draft_files = _draft_files(tree, drafts)
    # 受け持ちの無いファイルと下書きは、どの対象のものか分からないので、すべての対象を渡す
    every = found.unowned or drafts
    targets = sorted({c.parents[1] for c in chapters if every or str(c.relative_to(tree)) in found.owned})
    prompt = contracts.load_text(definition_file(step["prompt"])).format(
        worktree=tree,
        since=since,
        number=job.number,
        chapters=_bullets(f"{name}（変えたファイル: {', '.join(paths)}）" for name, paths in found.owned.items()),
        shared=_bullets(str((t / s).relative_to(tree)) for t in targets for s in SHARED if (t / s).exists()),
        unowned=_bullets(found.unowned),
        doubled=_bullets(f"{path}: {', '.join(names)}" for path, names in found.doubled.items()),
        drafts=_bullets(draft_files),
        glossary=terms.guide(tree),
    )
    with terms.render_after(tree):
        answer = job.outside.ask(prompt, tree, step["seconds"])
    git.run("add", "-A")
    written = staged_files(git, since, [str(t.relative_to(tree)) for t in targets])
    if drafts:
        _remove_drafts(git, tree, drafts, draft_files, written)
        git.run("add", "-A")
        written += [f"{d.relative_to(tree)}/ を消した" for d in drafts]
    job.charge(answer.usd, answer.account, docs=", ".join(written) or answer.title, docs_asked=True)
