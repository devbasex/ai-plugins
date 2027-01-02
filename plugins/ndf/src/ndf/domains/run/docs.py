"""`ndf run` の工程 `docs`: 変えたファイルから書き直す詳細設計書を決め、AI に文書の一式（`docs/<対象>/`）を実物に合わせさせる。

工程が `explain`（指示に足す説明の指示）を持つモード（standard・strict）では、同じ回に、実物から設計の要約と仕様の変化の説明も書かせ、
承認の材料に残す。文書の一式が無いリポジトリや文書だけの変更でも、説明は書かせる。

Issue の下書き（`issues/<番号>/`・`issues/<番号1>-<番号2>/`）があれば AI へ材料として渡し、決まったことを一式へ写させてから、
同じ PR で消す。用語集の確定前の出所（`pending_source`）が消す下書きを指す語は、出所を写し先の文書へ付け替える。

工程が `keep_unchanged` を持てば、コード（テストを除く）が前に文書を書いたときから変わっていない限り、戻ってきても AI を呼ばない
（マージの衝突を解いて差分の行が変わっても、自分の変更の中身が同じなら呼ばない。`same_change`。#8129。実装からやり直すか
モードを切り替えた後は、変わっていなくても書き直す。`flow.restart_docs`）。
直す工程（`fix_docs`）として呼ばれたら、直す理由（文書の検査の失敗・簡易レビューの指摘・CI の失敗）を渡す（#7032）。
文書は Issue の受け入れ条件と合わせて書かせる。コードが受け入れ条件と違う所は、文書を合わせずに返させ、記録の `MISMATCHES` に残して
文書のレビューへ渡す（#7033）。

フィーチャートグル `features.design_first` が On なら、設計書の章と画面モックを整えた結果も返させる（`design_docs`。#7279）。

画面か人の操作する手順が変わっていれば、非エンジニアが読むテスト手順書とマニュアルも書かせる（`guides`。#7193）。

一式を断片（`docs/<対象>/fragments/`。#6088）で置くリポジトリでは、詳細設計書は `parts/detail/<名前>/` のディレクトリで、
`covers` は先頭の断片の frontmatter から読む。AI には既存の断片へ行を足さずに新しい断片を足させる。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence, Set
import shutil
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.core import issue_docs
from ndf.domains.manifests import front_matter
from ndf.domains.records import doc_parts, spec
from ndf.domains.records import spec_decide as sd
from ndf.domains.run import design_docs, guides, skill_files, terms
from ndf.domains.run.flow import DESIGN_NOTE, DOCS_REDO, RERUN_REASON, Job, definition_file
from ndf.domains.run.outside import Answer, Failed
from ndf.domains.run.same_change import Point, same_change
from ndf.testing.related import is_test_file

ROOT = doc_parts.ROOT
# 変えても動作が変わらない文書の拡張子（`requirements.txt` のように動作を決めるものがある `.txt` などは数えない）
DOC_SUFFIX = ".md"
# 文書の工程の結果を残す記録の項目: `files`（書いたファイル）・`unchecked`（そのうち文書の検査をまだ通していないもの）・
# `code`（書いたときのコードの差分の `changes_hash`）・`base` と `tree`（書いたときの分岐元のコミットと index の tree。`same_change` が比べる）
STATE = "docs_state"
# 文書の AI を呼ぶ前の index の tree を持つ記録の項目。AI が途中で落ちて書き残した文書も、次の回で書いたものに数える
STARTED = "docs_from"
# 文書の工程が、直す理由を受けて直した中身の一覧を残す記録の項目（PR の本文に載せる）
FIXES = "docs_fixes"
# 文書を書いた AI が見つけた、コードが受け入れ条件と違う所の一覧を残す記録の項目（#7033）
MISMATCHES = "docs_mismatches"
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


def changes_hash(diff: str) -> str:
    """差分の、足した行と消した行（ファイルの名前を含む）だけのハッシュ値。マージ先をマージして文脈の行がずれても変わらない。"""
    changed = "\n".join(line for line in diff.splitlines() if line.startswith(("+", "-")))
    return hashlib.sha256(changed.encode()).hexdigest()


def doc_files(files: Iterable[str]) -> list[str]:
    """`files` のうち文書（文書の一式の下か、Markdown）。"""
    return [f for f in files if f.startswith(f"{ROOT}/") or f.endswith(DOC_SUFFIX)]


def written_docs(data: Mapping[str, Any]) -> set[str]:
    """文書の工程が書いた文書。まだ書いていなければ空。"""
    return set(doc_files(data[STATE]["files"])) if STATE in data else set()


def _code_files(changed: Iterable[str], written: Iterable[str]) -> list[str]:
    """`changed` から、文書の一式・文書の工程が書いた文書 `written`・テストを除いたもの。テストは文書に書かず、AI にも読ませない。"""
    skipped = set(doc_files(written))
    return [f for f in changed if not (f.startswith(f"{ROOT}/") or f in skipped or is_test_file(f))]


def _code_hash(job: Job, written: Iterable[str]) -> str:
    """この Issue のコード（`_code_files`）の差分のハッシュ値。"""
    code = _code_files(changed_files(Git(job.tree), job.changed_since()), written)
    return changes_hash(job.worktree_diff(only=code) if code else "")


def _tree_changes(git: Git, before: str, after: str) -> list[str]:
    """`before` から tree `after` までに変えたファイル。"""
    return [f for f in git.run("diff", "--name-only", "--no-renames", "-z", before, after).split("\0") if f]


def _code_unchanged(job: Job) -> bool:
    """コードが、前に文書を書いたときから変わっていないか。まだ書いていなければ偽。"""
    state = job.data.get(STATE)
    return state is not None and (state["code"] == _code_hash(job, state["files"]) or _only_base_moved(job, state))


def _only_base_moved(job: Job, state: Mapping[str, Any]) -> bool:
    """差分の行は変わったが、マージ先が進んだためで、自分の変更の中身は文書を書いたときと同じか。比べるものが残っていなければ偽。"""
    git = Git(job.tree)
    if "tree" not in state or git.missing_objects([state["base"], state["tree"]]):
        return False
    old, new = Point(state["base"], state["tree"]), Point(job.changed_since(), git.run("write-tree").strip())
    changed = {*_tree_changes(git, *old), *_tree_changes(git, *new)}
    return same_change(git, old, new, _code_files(sorted(changed), state["files"]))


def note_written(job: Job, git: Git, before: str) -> None:
    """文書の工程が、始める前の index の tree `before` から変えたファイルと、書いたときのコードを記録に残す。"""
    tree = git.run("write-tree").strip()
    now = _tree_changes(git, before, tree)
    past = job.data[STATE] if STATE in job.data else {"files": [], "unchecked": []}
    files = sorted({*past["files"], *now})
    unchecked = sorted({*past["unchecked"], *now})
    state = {"files": files, "unchecked": unchecked, "code": _code_hash(job, files), "base": job.changed_since(), "tree": tree}
    job.save(**{STATE: state, STARTED: None})


def _owners(git: Git, tree: Path, chapters: Sequence[Path], since: str, changed: Sequence[str]) -> dict[str, list[str]]:
    """変えたファイル `changed` → `covers` で受け持つ詳細設計書（`chapters` の順。無ければ空）。"""
    owners: dict[str, list[str]] = {p: [] for p in changed}
    for chapter in chapters:
        globs = [f":(glob){g}" for g in covers_of(chapter)]
        for path in changed_files(git, since, globs) if globs else []:
            if path in owners:
                owners[path].append(str(chapter.relative_to(tree)))
    return owners


def match_chapters(git: Git, tree: Path, chapters: Sequence[Path], since: str) -> Match:
    """`since` から変えたファイルを、詳細設計書の `covers` と照らす。どこも受け持たない文書（`.md`）とテストのファイルは数えない。

    テストは詳細設計書の受け持ちにしない（AI が `covers` へ足して文書の検査で落ちるため）。`covers` で受け持っていれば `owned` には残す。"""
    changed = [p for p in changed_files(git, since) if not p.startswith(f"{ROOT}/")]
    owners = _owners(git, tree, chapters, since, changed)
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


def _remove_drafts(git: Git, tree: Path, dirs: Sequence[Path], removed: Sequence[str], written: Sequence[str], kept: Set[str]) -> None:
    """下書き（`removed` は AI に頼む前の下書きのファイル）を指す用語集の出所を、書き直した文書へ付け替えてから、
    下書きのディレクトリを消す。`kept` のファイルは残す。付け替え先を決められなければ止める。"""
    texts = {p: (tree / p).read_text(encoding="utf-8") for p in written if p.endswith(".md") and (tree / p).is_file()}
    try:
        spec.relink_glossary(tree, set(removed) - kept, texts, {})
    except sd.SourceError as exc:
        raise Failed(f"下書きの語の出所を付け替えられない: {exc}") from exc
    for path in _draft_files(tree, dirs):
        if path not in kept:
            (tree / path).unlink()
    emptied = [d for d in dirs if not _draft_files(tree, [d])]
    if emptied:
        git.run("rm", "-r", "-q", "--ignore-unmatch", "--", *(str(d.relative_to(tree)) for d in emptied))
    for d in emptied:
        if d.exists():  # 追跡していないファイルも下書きとして消す
            shutil.rmtree(d)


def _bullets(rows: Iterable[str]) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- 無い"


def _explained(job: Job, answer: Answer, files: list[str]) -> dict[str, Any]:
    """記録に残す設計（要約と書き直した文書）と承認の材料。設計の回答の項目を、実装の回答のものより優先する。設計の回答が null にした項目（受け入れ条件の可否など）は実装の回答を残す。"""
    note: dict[str, Any] = {DESIGN_NOTE: {"summary": answer.summary, "files": files}}
    if answer.material is None:
        return note
    later = {k: v for k, v in answer.material.items() if v is not None}
    built = job.data.get("approval_material")
    return {**note, "approval_material": later if built is None else {**built, **later}}


def explanation(data: Mapping[str, Any]) -> Optional[str]:
    """設計の要約と、承認の材料のうち文書の工程が実物から書く項目（受け入れ条件の可否を除く）。説明を書いていなければ None。"""
    note = data.get(DESIGN_NOTE)
    if note is None:
        return None
    material = data.get("approval_material")
    told = {} if material is None else {k: v for k, v in material.items() if k != "criteria"}
    return f"{note['summary']}\n\n```json\n{json.dumps(told, ensure_ascii=False, indent=2)}\n```"


def unmet_here(data: Mapping[str, Any]) -> str:
    """Issue の受け入れ条件のうち、この作業で満たさないと決まっているもの（分けた Issue の範囲の外と、実装の AI が返した残り）。"""
    scope = data["split"].get("scope")
    rows = [f"この Issue は分けたので、この作業で作るのは次の範囲だけ: {scope}"] if scope else []
    return _bullets([*rows, *(data["unmet"] if "unmet" in data else [])])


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


def _drop_drafts(
    git: Git, tree: Path, drafts: Sequence[Path], draft_files: Sequence[str], written: Sequence[str], kept: Set[str]
) -> list[str]:
    """下書きを消して索引へ載せ、結果に足す行（`<下書き>/ を消した`）を返す。`kept` のファイルは残す。下書きが無ければ何もしない。"""
    if not drafts:
        return []
    _remove_drafts(git, tree, drafts, draft_files, written, kept)
    git.run("add", "-A")
    return [f"{d.relative_to(tree)}/ を消した" for d in drafts if not d.exists()]


def _targets_text(job: Job, found: Match, targets: Sequence[Path], documented: bool) -> dict[str, str]:
    """指示へ差し込む、書き直させる文書の一覧と置き方。`documented` は文書の一式があるか。"""
    return dict(
        chapters=_owned_bullets(found),
        shared=_shared_bullets(job.tree, targets),
        layout=_layout(job, targets),
        unowned=_bullets(found.unowned if documented else []),  # 一式が無いリポジトリに一式を作らせない
        doubled=_bullets(f"{path}: {', '.join(names)}" for path, names in found.doubled.items()),
    )


def _writing_prompt(job: Job, step: Mapping[str, Any], failure: Optional[str], **listed: str) -> str:
    """文書の AI へ渡す指示。テスト手順書とマニュアルの章と、説明を書く工程なら説明の指示を、直す工程なら前の説明と直す理由を後ろに足す。`listed` は指示へ差し込む一覧。"""
    tree, explain = job.tree, step.get("explain")
    prompt = job.prompt(step, worktree=tree, left=unmet_here(job.data), glossary=terms.guide(tree), **listed)
    if explain:
        prompt += "\n" + job.prompt({"prompt": explain}, rules=step["rules"])
    if design_docs.tidies(job, step):
        prompt += "\n" + design_docs.tidying_prompt(job, step)
    prompt += "\n" + guides.writing_prompt(job)
    if failure is not None:
        told = explanation(job.data) if explain else None
        prompt += "" if told is None else f"\n# 前に書いた設計と仕様の変化の説明\n\n{told}\n"
        prompt += "\n" + skill_files.load_prompt(definition_file(step["reason"]), job.say, tree).format(failure=failure)
    return prompt


def _note_answer(job: Job, answer: Answer, failure: Optional[str], fixed: str, rerun: Optional[str]) -> None:
    """コードが受け入れ条件と違う所と、直す工程なら直した中身 `fixed`・CI の再実行を求める理由 `rerun` を記録に残す。

    説明を書く工程の回答の要約は、直した中身でなく設計の要約なので、`fixed` には題を渡す。"""
    if failure is None:
        job.save(**{MISMATCHES: list(answer.unmet), DOCS_REDO: False})
        return
    fixes, known = (job.data[k] if k in job.data else [] for k in (FIXES, MISMATCHES))
    found = [*known, *(m for m in answer.unmet if m not in known)]
    job.save(**{FIXES: [*fixes, fixed], MISMATCHES: found, RERUN_REASON: rerun})


def _kept_unchanged(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> bool:
    """文書を書いた後にコードが変わっていないので、書き直さなくてよいか。直す工程（`failure` がある）と、書き直しを求めた記録があるときは偽。"""
    return failure is None and bool(step.get("keep_unchanged")) and not job.data.get(DOCS_REDO) and _code_unchanged(job)


def _rerun_reason(git: Git, answer: Answer, failure: Optional[str], before: str) -> Optional[str]:
    """直す工程が何も変えずに（作業場所が `before` のまま）返した、CI の再実行を求める理由。ほかは None。"""
    return answer.ci_rerun if failure is not None and git.run("write-tree").strip() == before else None


def _changed_docs(git: Git, tree: Path, since: str, targets: Sequence[Path]) -> list[str]:
    """書き直させた対象のうち、`since` から変わったファイル。対象が無ければ空。"""
    return changed_files(git, since, [str(t.relative_to(tree)) for t in targets]) if targets else []


def _must_write(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> bool:
    """書き直す章が無くても AI を呼ぶか: 説明を書く工程・直す工程・画面か人の操作を変えた Issue・設計書の章を整える工程。"""
    return bool(step.get("explain") or failure is not None or job.data.get(guides.CHANGED) or design_docs.tidies(job, step))


def _note_documents(job: Job, step: Mapping[str, Any], answer: Answer, failure: Optional[str]) -> None:
    """整えた設計書の章と、テスト手順書・マニュアルを記録に残す。直す工程は、前に書いたものの一覧と意図を変えず、返さなかった設計書の章は前の結果を残す。"""
    if design_docs.tidies(job, step) and (failure is None or answer.design_docs is not None):
        design_docs.note_answer(job, answer.design_docs)
    if failure is None:
        job.save(**guides.answer_record(job, answer.guides))


def docs(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """結果は記録の `docs` に 1 行で残す（直した文書の一覧・直さなかった理由・飛ばした理由）。

    `failure` は直す工程として呼ばれたときの直す理由で、あれば書き直す所が無くても AI を呼ぶ。"""
    tree = job.tree
    git = Git(tree)
    found_chapters = chapters(tree)
    explain = step.get("explain")
    needed = _must_write(job, step, failure)
    if not found_chapters and not needed:
        job.skip()
        job.save(docs="文書の一式が無い", **guides.unwritten(guides.UNTOUCHED))
        return
    git.run("add", "-A")
    before = git.run("write-tree").strip()
    if _kept_unchanged(job, step, failure):
        job.skip()
        return
    since = job.changed_since()
    found = match_chapters(git, tree, found_chapters, since)
    drafts = draft_dirs(tree, job.number)
    if not (found.owned or found.unowned or drafts or needed):
        job.skip()
        job.save(docs="文書だけの変更", **guides.unwritten(guides.UNTOUCHED))
        return
    draft_files = _draft_files(tree, drafts)
    targets = _targets(tree, found_chapters, found, drafts)
    listed = _targets_text(job, found, targets, bool(found_chapters))
    prompt = _writing_prompt(job, step, failure, since=since, drafts=_bullets(draft_files), **listed)
    job.save(**{STARTED: job.data.get(STARTED) or before})
    with terms.render_after(tree):
        answer = job.outside.ask(prompt, tree, job.talk_step(step))
    git.run("add", "-A")
    rerun = _rerun_reason(git, answer, failure, before)
    written = _changed_docs(git, tree, since, targets)
    explained = _explained(job, answer, list(written)) if explain and rerun is None else {}  # 再実行を求めた回答は、設計の説明ではない
    kept = design_docs.kept_files(job, answer.design_docs) if design_docs.tidies(job, step) else set()
    written += _drop_drafts(git, tree, drafts, draft_files, written, kept)
    job.charge(answer.spent, answer.account, answer.talk, docs=", ".join(written) or answer.title, docs_asked=True, **explained)
    _note_documents(job, step, answer, failure)
    note_written(job, git, job.data[STARTED])
    _note_answer(job, answer, failure, answer.title if explain else answer.summary, rerun)
