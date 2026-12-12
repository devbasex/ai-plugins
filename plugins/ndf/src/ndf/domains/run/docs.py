"""`ndf run` の工程 `docs`: 変えたファイルから書き直す詳細設計書を決め、AI に文書の一式（`docs/<対象>/`）を実物に合わせさせる。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import MERGE_HEAD, Git
from ndf.domains.manifests import front_matter
from ndf.domains.run.flow import Job

ROOT = "docs"
SHARED = ("requirements.md", "design.md", "plan.md", "mock")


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


def _changed(git: Git, since: str, paths: Iterable[str] = ()) -> list[str]:
    return [p for p in git.run("diff", "--staged", "--name-only", "--no-renames", "-z", since, "--", *paths).split("\0") if p]


def match_chapters(git: Git, tree: Path, chapters: Sequence[Path], since: str) -> Match:
    """`since` から変えたファイルを、詳細設計書の `covers` と照らす。どこも受け持たない文書（`.md`）は数えない。"""
    changed = [p for p in _changed(git, since) if not p.startswith(f"{ROOT}/")]
    owners: dict[str, list[str]] = {p: [] for p in changed}
    for chapter in chapters:
        globs = [f":(glob){g}" for g in _globs_of(chapter)]
        for path in _changed(git, since, globs) if globs else []:
            if path in owners:
                owners[path].append(str(chapter.relative_to(tree)))
    owned: dict[str, list[str]] = {}
    for path, names in owners.items():
        for name in names:
            owned.setdefault(name, []).append(path)
    unowned = [p for p, names in owners.items() if not names and not p.endswith(".md")]
    return Match(owned, unowned, {p: names for p, names in owners.items() if len(names) > 1})


def _bullets(rows: Iterable[str]) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- 無い"


def docs(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """結果は記録の `docs` に 1 行で残す（直した文書の一覧・直さなかった理由・飛ばした理由）。"""
    tree = Path(job.data["worktree"])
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
    if not found.owned and not found.unowned:
        job.save(docs="文書だけの変更")
        return
    # 受け持ちの無いファイルは、どの対象のものか分からないので、すべての対象を渡す
    targets = sorted({c.parents[1] for c in chapters if found.unowned or str(c.relative_to(tree)) in found.owned})
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(
        worktree=tree,
        since=since,
        number=job.number,
        chapters=_bullets(f"{name}（変えたファイル: {', '.join(paths)}）" for name, paths in found.owned.items()),
        shared=_bullets(str((t / s).relative_to(tree)) for t in targets for s in SHARED if (t / s).exists()),
        unowned=_bullets(found.unowned),
        doubled=_bullets(f"{path}: {', '.join(names)}" for path, names in found.doubled.items()),
    )
    answer = job.outside.ask(prompt, tree, step["seconds"])
    git.run("add", "-A")
    written = _changed(git, since, [str(t.relative_to(tree)) for t in targets])
    job.save(usd=round(job.data["usd"] + answer.usd, 4), docs=", ".join(written) or answer.title, docs_asked=True)
