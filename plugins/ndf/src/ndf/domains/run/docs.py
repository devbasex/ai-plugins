"""`ndf run` の工程 `docs`: 変えたファイルから書き直す詳細設計書を決め、AI に文書の一式（`docs/<対象>/`）を実物に合わせさせる。

工程が `explain`（指示に足す説明の指示）を持つモード（standard・strict）では、同じ回に、実物から設計の要約と仕様の変化の説明も書かせ、
承認の材料に残す。文書の一式が無いリポジトリや文書だけの変更でも、説明は書かせる。

Issue の下書き（`issues/<番号>/`・`issues/<番号1>-<番号2>/`）があれば AI へ材料として渡し、決まったことを一式へ写させてから、
同じ PR で消す。用語集の確定前の出所（`pending_source`）が消す下書きを指す語は、出所を写し先の文書へ付け替える。

一式を断片（`docs/<対象>/fragments/`。#6088）で置くリポジトリでは、詳細設計書は `parts/detail/<名前>/` のディレクトリで、
`covers` は先頭の断片の frontmatter から読む。AI には既存の断片へ行を足さずに新しい断片を足させる。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import shutil
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import MERGE_HEAD, Git
from ndf.core import issue_docs
from ndf.domains.manifests import front_matter
from ndf.domains.records import doc_parts, spec
from ndf.domains.records import spec_decide as sd
from ndf.domains.run import skill_files, terms
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import Answer, Failed
from ndf.testing.related import is_test_file

ROOT = doc_parts.ROOT
SHARED = ("requirements.md", "design.md", "plan.md", "mock")
# まとめの文書を版上げで組み立てる設定での、まとめの文書の扱いと読み方（PARTS_GUIDE の読み方の文を置き換える。#6835）
PARTS_READ = "組み立てた全体は `git fetch` の後に `git show {remote}/docs:docs/<対象>/<文書のパス>.md` で読む。"
RELEASE_READ = (
    "組み立てた文書は版上げの PR だけが組み立てて入れるので直に書かない。Git にあるものは古いことがあるので、"
    "組み立てた最新の全体は {view}/docs/<対象>/<文書のパス>.md で読む（コミットに入らない）。"
)
PARTS_GUIDE = (
    "文書の一式は断片（`docs/<対象>/fragments/<文書のパス>/<順番>[-<名前>].md`）で置き、組み立てた文書（`docs/<対象>/<文書のパス>.md`）は"
    "追跡しない。断片は段落・見出し・コードブロック・表の 1 行・箇条書きの 1 項目のどれか 1 つで、順番の昇順に組み立てる。"
    "書き足すときは既存の断片に行を足さず、前後の断片の順番の間の数で新しい断片 `<順番>-{number}.md` を足す（並行する Issue と同じファイルに"
    "書かず、マージで衝突しないため）。直す・消すときは、その断片のファイルを直す・消す。詳細設計書の `covers` は先頭の断片の frontmatter にある。"
    "断片のディレクトリが無い文書は、まだ分けていないので 1 本のファイルのまま直す。"
    + PARTS_READ
    + "書いた後に `ndf records docs build --check` で、組み立てられることと、断片の無いモジュール・工程が無いことを確かめる"
)
SINGLE_GUIDE = "文書は 1 本のファイルのまま直す"


class Match(NamedTuple):
    """書き直す章。`owned` は詳細設計書 → 受け持つ変えたファイル、`unowned` は受け持ちの無いファイル、`doubled` はファイル → 受け持つ 2 本以上。"""

    owned: dict[str, list[str]]
    unowned: list[str]
    doubled: dict[str, list[str]]


def chapters(tree: Path) -> list[Path]:
    """すべての対象の詳細設計書（1 本のファイルか、断片のディレクトリ）。"""
    parts = [d for d in tree.glob(f"{ROOT}/*/{doc_parts.PARTS}/detail/*") if d.is_dir()]
    # 断片を持つ文書の 1 本のファイルは、断片から組み立てたものなので数えない。断片の無い文書は、まだ分けていない（#6837）
    single = [f for f in tree.glob(f"{ROOT}/*/detail/*.md") if not (f.parents[1] / doc_parts.PARTS / "detail" / f.stem).is_dir()]
    return sorted([*single, *parts])


def chapter_name(tree: Path, chapter: Path) -> str:
    """詳細設計書の名前: 組み立てた文書のパス（`docs/<対象>/detail/<名前>.md`。断片なら組み立てた先）。"""
    built = _target(chapter) / "detail" / f"{chapter.name}.md" if chapter.is_dir() else chapter
    return built.relative_to(tree).as_posix()


def _target(chapter: Path) -> Path:
    """詳細設計書の対象（`docs/<対象>`）。"""
    return chapter.parents[2] if chapter.is_dir() else chapter.parents[1]


def _shared_docs(target: Path) -> list[Path]:
    """対象の共通の文書（断片を持つ文書なら断片のディレクトリ、まだ分けていない文書なら 1 本のファイル）。"""
    split = {s: target / doc_parts.PARTS / Path(s).with_suffix("") for s in SHARED}
    places = [split[s] if split[s].is_dir() else target / s for s in SHARED]
    return [p for p in places if p.exists()]


def covers_of(chapter: Path) -> list[str]:
    """詳細設計書の受け持ち（frontmatter の `covers` の glob）。書いていなければ空。"""
    text = doc_parts.chapter_head(chapter) if chapter.is_dir() else chapter.read_text(encoding="utf-8")
    try:
        head = front_matter.read(text, str(chapter))
    except front_matter.FrontMatterError:  # まだ受け持ちを書いていない。受け持ちの無いファイルとして AI に直させる
        return []
    return list(head["covers"]) if "covers" in head else []


def changed_files(git: Git, since: str, paths: Iterable[str] = ()) -> list[str]:
    """`since` から index までに変えたファイルのパス。消したものと、改名の前の名前も含む。"""
    return [p for p in git.run("diff", "--staged", "--name-only", "--no-renames", "-z", since, "--", *paths).split("\0") if p]


def match_chapters(git: Git, tree: Path, chapters: Sequence[Path], since: str) -> Match:
    """`since` から変えたファイルを、詳細設計書の `covers` と照らす。どこも受け持たない文書（`.md`）とテストのファイルは数えない。

    テストは詳細設計書の受け持ちにしない（AI が `covers` へ足して文書の検査で落ちるため）。`covers` で受け持っていれば `owned` には残す。"""
    changed = [p for p in changed_files(git, since) if not p.startswith(f"{ROOT}/")]
    owners: dict[str, list[str]] = {p: [] for p in changed}
    for chapter in chapters:
        globs = [f":(glob){g}" for g in covers_of(chapter)]
        for path in changed_files(git, since, globs) if globs else []:
            if path in owners:
                owners[path].append(str(chapter.relative_to(tree)))
    owned: dict[str, list[str]] = {}
    for path, names in owners.items():
        for name in names:
            owned.setdefault(name, []).append(path)
    unowned = [p for p, names in owners.items() if not names and not p.endswith(".md") and not is_test_file(p)]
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


def _explained(job: Job, answer: Answer, files: list[str]) -> dict[str, Any]:
    """記録に残す設計（要約と書き直した文書）と承認の材料。設計の回答の項目を、実装の回答のものより優先する。設計の回答が null にした項目（受け入れ条件の可否など）は実装の回答を残す。"""
    note: dict[str, Any] = {"design_note": {"summary": answer.summary, "files": files}}
    if answer.material is None:
        return note
    later = {k: v for k, v in answer.material.items() if v is not None}
    built = job.data.get("approval_material")
    return {**note, "approval_material": later if built is None else {**built, **later}}


def _targets(tree: Path, chapters: Sequence[Path], found: Match, drafts: Sequence[Path]) -> list[Path]:
    """書き直させる対象（`docs/<対象>`）。受け持ちの無いファイルと下書きは、どの対象のものか分からないので、すべての対象を渡す。"""
    every = found.unowned or drafts
    return sorted({_target(c) for c in chapters if every or str(c.relative_to(tree)) in found.owned})


def _owned_bullets(found: Match) -> str:
    """書き直す詳細設計書と、それぞれが受け持つ変えたファイルの箇条書き。"""
    return _bullets(f"{name}（変えたファイル: {', '.join(paths)}）" for name, paths in found.owned.items())


def _shared_bullets(tree: Path, targets: Sequence[Path]) -> str:
    """書き直させる対象の共通の文書の箇条書き。"""
    return _bullets(str(p.relative_to(tree)) for t in targets for p in _shared_docs(t))


def _layout(job: Job, targets: Sequence[Path]) -> str:
    """文書の置き方の案内。断片で置く対象があれば断片の書き方、無ければ 1 本のファイルのまま直す。"""
    if not any((t / doc_parts.PARTS).is_dir() for t in targets):
        return SINGLE_GUIDE
    text = PARTS_GUIDE.format(number=job.number, remote=job.data["remote"])
    if not terms.release_assembled(job.tree):
        return text
    tracked = text.replace("は追跡しない。", "は版上げの PR だけが組み立てて入れる。")
    return tracked.replace(PARTS_READ.format(remote=job.data["remote"]), RELEASE_READ.format(view=terms.view_dir(job.tree)))


def _drop_drafts(git: Git, tree: Path, drafts: Sequence[Path], draft_files: Sequence[str], written: Sequence[str]) -> list[str]:
    """下書きを消して索引へ載せ、結果に足す行（`<下書き>/ を消した`）を返す。下書きが無ければ何もしない。"""
    if not drafts:
        return []
    _remove_drafts(git, tree, drafts, draft_files, written)
    git.run("add", "-A")
    return [f"{d.relative_to(tree)}/ を消した" for d in drafts]


def docs(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """結果は記録の `docs` に 1 行で残す（直した文書の一覧・直さなかった理由・飛ばした理由）。"""
    tree = job.tree
    git = Git(tree)
    found_chapters = chapters(tree)
    explain = step.get("explain")
    if not found_chapters and not explain:
        job.skip()
        job.save(docs="文書の一式が無い")
        return
    git.run("add", "-A")
    base = f"{job.data['remote']}/{job.data['base']}"
    # マージの途中（衝突を直した後）なら、マージ先の変更を自分の変更に数えない
    since = git.run("rev-parse", MERGE_HEAD).strip() if git.has_ref(MERGE_HEAD) else git.merge_base(base, "HEAD")
    found = match_chapters(git, tree, found_chapters, since)
    drafts = draft_dirs(tree, job.number)
    if not found.owned and not found.unowned and not drafts and not explain:
        job.skip()
        job.save(docs="文書だけの変更")
        return
    draft_files = _draft_files(tree, drafts)
    targets = _targets(tree, found_chapters, found, drafts)
    prompt = skill_files.load_prompt(definition_file(step["prompt"]), job.say, tree).format(
        worktree=tree,
        since=since,
        number=job.number,
        chapters=_owned_bullets(found),
        shared=_shared_bullets(tree, targets),
        layout=_layout(job, targets),
        unowned=_bullets(found.unowned if found_chapters else []),  # 一式が無いリポジトリに一式を作らせない
        doubled=_bullets(f"{path}: {', '.join(names)}" for path, names in found.doubled.items()),
        drafts=_bullets(draft_files),
        glossary=terms.guide(tree),
    )
    if explain:
        prompt += "\n" + job.prompt({"prompt": explain}, rules=step["rules"])
    with terms.render_after(tree):
        answer = job.outside.ask(prompt, tree, job.talk_step(step))
    git.run("add", "-A")
    written = changed_files(git, since, [str(t.relative_to(tree)) for t in targets]) if targets else []
    explained = _explained(job, answer, list(written)) if explain else {}
    written += _drop_drafts(git, tree, drafts, draft_files, written)
    job.charge(answer.spent, answer.account, answer.talk, docs=", ".join(written) or answer.title, docs_asked=True, **explained)
