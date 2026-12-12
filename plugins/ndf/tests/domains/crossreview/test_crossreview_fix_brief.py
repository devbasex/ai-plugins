"""修正の入力（#5304 の決定 1・2・3・5）: 設計文書の探索と承認済みの確かめ、修正担当と相手役への指示の行。"""

from __future__ import annotations

import re
from pathlib import Path

import git_sandbox
import pytest
from git_sandbox import sh

from ndf.adapters import git
from ndf.domains.crossreview import criteria_decide, fix_brief
from ndf.domains.crossreview.fix_brief import BriefArgs, BriefInput, Docs

from ._repos import commit, count_git

REQ, DESIGN, DETAIL = "issues/7/requirements.md", "issues/7/design.md", "issues/7/design-detail.md"


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """マージ先（main）に設計文書が既にあり、PR のブランチ feat を出した作業場所。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "w"
    sh(tmp_path, "init", "-q", "--initial-branch=main", str(root))
    for path in (REQ, DESIGN, DETAIL, "issues/78/design.md", "issues/178/design.md", "issues/7-8/design.md", "issues/7/notes.md"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(f"# {path}\n", encoding="utf-8")
    sh(root, "add", "issues")
    sh(root, "commit", "-q", "-m", "設計文書")
    sh(root, "checkout", "-q", "-b", "feat")
    return root


def _find(root: Path, *, design_pr: bool = False, **named) -> tuple[Docs, list[str]]:
    warnings: list[str] = []
    args = BriefArgs(issues=named.pop("issues", (7,)), design_pr=design_pr, **named)
    return fix_brief.brief_docs(git.Git(root), root, "main", args, warnings), warnings


def test_documents_of_the_issue_are_found_with_their_blobs(work: Path) -> None:
    docs, warnings = _find(work)
    # 番号の一部（78・178）は拾わず、複数番号のディレクトリ（7-8）は拾う。名前の昇順で、notes.md は設計書でない
    assert docs.requirements == (REQ,)
    assert docs.designs == tuple(sorted(docs.designs))
    assert set(docs.designs) == {DESIGN, DETAIL, "issues/7-8/design.md"}
    assert docs.blobs[DESIGN] == sh(work, "rev-parse", f"HEAD:{DESIGN}").strip()
    assert (docs.skipped, warnings) == ((), [])


def test_explicit_design_docs_follow_and_duplicates_are_kept_once(work: Path) -> None:
    docs, _ = _find(work, design_docs=("issues/7/notes.md", DESIGN))
    assert docs.designs[-1] == "issues/7/notes.md" and docs.designs.count(DESIGN) == 1


def test_a_document_changed_by_the_implementation_pr_is_skipped_but_not_in_a_design_pr(work: Path) -> None:
    commit(work, DESIGN, "# 変えた\n", "実装の PR が設計書を変えた")
    commit(work, "issues/7/design-new.md", "# 足した\n", "実装の PR が設計書を足した")
    docs, _ = _find(work)
    assert set(docs.skipped) == {DESIGN, "issues/7/design-new.md"}
    assert DESIGN not in docs.designs and DESIGN not in docs.blobs and DETAIL in docs.designs
    docs, _ = _find(work, design_pr=True)
    assert docs.skipped == () and {DESIGN, "issues/7/design-new.md"} <= set(docs.designs)


def test_only_the_worktree_file_changed_keeps_the_approved_blob(work: Path) -> None:
    (work / DESIGN).write_text("# 作業場所だけ書き換えた\n", encoding="utf-8")
    docs, _ = _find(work)
    assert docs.blobs[DESIGN] == sh(work, "rev-parse", f"main:{DESIGN}").strip()


def test_a_symlinked_candidate_is_dropped_with_a_warning_and_an_explicit_one_is_invalid(work: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.md"
    outside.write_text("外\n", encoding="utf-8")
    (work / "issues/7/design-link.md").symlink_to(outside)
    sh(work, "add", "issues/7/design-link.md")
    sh(work, "commit", "-q", "-m", "リンク")
    docs, warnings = _find(work)
    assert "issues/7/design-link.md" not in docs.designs + docs.skipped
    assert any("issues/7/design-link.md" in w and w.startswith(fix_brief.DOC_OUTSIDE) for w in warnings)
    for bad in ("issues/7/design-link.md", "issues/7/missing.md", "../secret.md", str(outside), "issues"):
        with pytest.raises(fix_brief.BriefInvalid):
            _find(work, design_docs=(bad,))


def test_untracked_explicit_document_is_invalid(work: Path) -> None:
    (work / "issues/7/draft.md").write_text("# 未追跡\n", encoding="utf-8")
    with pytest.raises(fix_brief.BriefInvalid):
        _find(work, design_docs=("issues/7/draft.md",))


def test_symlinked_issues_directory_returns_no_automatic_candidate(work: Path, tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    (work / "issues").rename(real)
    (work / "issues").symlink_to(real)
    docs, warnings = _find(work)
    assert (docs.requirements, docs.designs) == ((), ()) and warnings


def test_a_symlinked_issue_directory_is_skipped_without_listing_it(work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listed: list[Path] = []
    listdir = fix_brief.os.listdir
    monkeypatch.setattr(fix_brief.os, "listdir", lambda p: listed.append(Path(p)) or listdir(p))
    linked = work / "issues/7"
    linked.rename(tmp_path / "elsewhere")
    for target in ("elsewhere", "missing"):  # リンク先が在る・無い
        linked.symlink_to(tmp_path / target)
        docs, warnings = _find(work)
        assert (docs.requirements, docs.designs) == ((), ("issues/7-8/design.md",))
        assert any(w.startswith(f"{fix_brief.DOC_OUTSIDE}: issues/7 ") for w in warnings)
        linked.unlink()
    assert listed and linked not in listed


def test_git_is_started_a_fixed_number_of_times_and_not_without_candidates(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = count_git(monkeypatch)
    _find(work)
    few = len(calls)
    calls.clear()
    _find(work, design_docs=(DESIGN, DETAIL, "issues/78/design.md", "issues/178/design.md"))
    assert len(calls) == few == 3
    calls.clear()
    docs, _ = _find(work, issues=())
    assert (docs, calls) == (Docs((), ()), [])


def _inp(**named) -> BriefInput:
    docs = Docs((REQ,), (DESIGN,), {REQ: "a" * 40, DESIGN: "b" * 40})
    return BriefInput(docs=named.pop("docs", docs), **named)


def test_fixer_lines_for_an_implementation_pr_hand_over_the_blobs_and_hold_to_the_design() -> None:
    text = "\n".join(fix_brief.fixer_lines(_inp(scope="この PR は A だけ", threat="外部の攻撃者は範囲外")))
    assert f"{REQ}" in text and f"git show {'a' * 40}" in text and f"git show {'b' * 40}" in text
    assert "## この PR の範囲" in text and "この PR は A だけ" in text
    assert "## 脅威の範囲" in text and "外部の攻撃者は範囲外" in text
    # 順序: 設計文書 → 範囲 → 脅威 → 直してよい範囲
    marks = [text.index(s) for s in (REQ, "## この PR の範囲", "## 脅威の範囲", criteria_decide.fixer_scope(False, True))]
    assert marks == sorted(marks)
    # 設計どおりでは直せない指摘の返し方（例外を人に問う区分で返すことを含む）を最後に置く
    assert text.endswith(criteria_decide.design_gap_howto())


def test_fixer_lines_for_a_design_pr_let_the_documents_be_fixed() -> None:
    text = "\n".join(fix_brief.fixer_lines(_inp(design_pr=True)))
    assert criteria_decide.fixer_scope(True) in text
    assert criteria_decide.design_gap_howto() not in text
    assert "レビューの対象の設計文書" in text and "git show" not in text and DESIGN in text


def test_skipped_paths_are_not_in_the_lines_and_empty_input_has_no_heading() -> None:
    docs = Docs((), (DETAIL,), {DETAIL: "c" * 40}, skipped=(DESIGN,))
    assert DESIGN not in "\n".join(fix_brief.fixer_lines(BriefInput(docs=docs)))
    empty = "\n".join(fix_brief.fixer_lines(BriefInput(scope="  \n", threat="\t")))
    assert not re.search(r"^## (この PR の範囲|脅威の範囲|承認済み|レビューの対象)", empty, re.M)
    # 承認済みの文書が無ければ、設計でなく PR の範囲で直してよい範囲を決める
    assert criteria_decide.fixer_scope(False, False) in empty


def test_reviewer_lines_name_the_same_documents_as_the_fixer() -> None:
    inp = _inp(scope="範囲", threat="脅威")
    both = "\n".join(fix_brief.reviewer_lines(inp.scope, inp.threat, fix_brief.approved_designs(inp)))
    assert "## 承認済みの設計" in both and f"{DESIGN}" in both and "b" * 40 in both and "範囲" in both and "脅威" in both
    assert criteria_decide.reviewer_scope(True) in both
    bare = "\n".join(fix_brief.reviewer_lines("", "", []))
    assert criteria_decide.reviewer_scope(False) in bare and "承認済みの設計" not in bare and "##" not in bare.replace("## 指摘の範囲", "")
    # 設計の PR は承認済みの設計を持たない
    assert fix_brief.approved_designs(_inp(design_pr=True)) == []


def test_inputs_hash_is_stable_and_follows_each_input() -> None:
    base = fix_brief.inputs_hash(_inp())
    assert base == fix_brief.inputs_hash(_inp()) and set(base) == {"scope", "threat", "design_docs", "purpose"}
    assert fix_brief.inputs_hash(BriefInput())["purpose"] != fix_brief.inputs_hash(BriefInput(design_pr=True))["purpose"]
    assert fix_brief.inputs_hash(_inp(scope="x"))["scope"] != base["scope"]
    assert fix_brief.inputs_hash(_inp(docs=Docs((), ())))["design_docs"] != base["design_docs"]
    # 改行とタブを含む 1 つのパスと、2 つのパスを取り違えない
    two = Docs((), ("a", "c"), {"a": "1", "c": "2"})
    one = Docs((), ("a\t1\nc",), {"a\t1\nc": "2"})
    assert fix_brief.inputs_hash(_inp(docs=two))["design_docs"] != fix_brief.inputs_hash(_inp(docs=one))["design_docs"]
