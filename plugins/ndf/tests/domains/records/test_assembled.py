"""まとめの文書を版上げで組み立てる設定（#6835）: ふだんの PR はまとめの文書を変えずに通り、変えたら落ちる・版上げと戻す PR は除く・
分ける前に作られた PR のまとめの文書への変更が断片へ移る・追跡しない設定では今のまま。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from strategy_fixture import section

from ndf.adapters.git import Git
from ndf.adapters.git_untracked import tracked_files
from ndf.domains.records import assembled, doc_parts, glossary
from ndf.domains.records import cli as records_cli
from ndf.domains.records import doc_parts_decide as dp

DOC = "# 設計\n\n始めの段落。\n\n| 工程 | すること |\n| --- | --- |\n| prepare | 作業場所を作る |\n| build | 書く |\n\n終わりの段落。\n"
CONTEXTS = [{"id": "c", "name": "c"}]


def _git(root: Path, *args: str) -> str:
    base = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main"]
    return subprocess.run([*base, *args], cwd=root, check=True, capture_output=True, text=True).stdout


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _repo(tmp_path: Path, mode: str, project: dict[str, Any] | None = None) -> Path:
    """`docs/app/design.md` を断片へ分け、用語集を持つリポジトリ（ブランチ main）。"""
    root = tmp_path / "repo"
    (root / ".ndf").mkdir(parents=True)
    (root / ".ndf/project.json").write_text(json.dumps({"workflow": {"assembled_docs": mode}, **(project or {})}), encoding="utf-8")
    setting = {"source": "glossary.json", "document": "docs/words.md", "terms_dir": "words"}
    (root / ".ndf/glossary.json").write_text(json.dumps(setting), encoding="utf-8")
    (root / "glossary.json").write_text(json.dumps({"contexts": CONTEXTS, "terms": []}), encoding="utf-8")
    (root / "words").mkdir()
    (root / "docs/app").mkdir(parents=True)
    (root / "docs/app/design.md").write_text(DOC, encoding="utf-8")
    _git(root, "init", "-q")
    doc_parts.split_doc(root, "docs/app/design.md")
    glossary.render(root, check=False)
    _commit(root, "断片")
    return root


def _fragments(root: Path) -> Path:
    return root / "docs/app/fragments/design"


def _add_term(root: Path) -> None:
    term = {"context": "c", "term": "まとめの文書", "meaning": "断片から組み立てた文書"}
    (root / "words/まとめの文書.json").write_text(json.dumps(term, ensure_ascii=False), encoding="utf-8")


def _guard(root: Path, head: str, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    records_cli.main(["--cwd", str(root), "docs", "guard", "--base", "main", "--head", head])
    return json.loads(capsys.readouterr().out)


def test_split_keeps_the_summary_when_it_is_built_at_release(tmp_path: Path) -> None:
    root = _repo(tmp_path, doc_parts.RELEASE)
    assert (root / "docs/app/design.md").read_text(encoding="utf-8") == DOC
    assert assembled.summary_paths(root) == ["docs/app/design.md", "docs/words.md", "docs/words/c.md"]


@pytest.mark.parametrize("mode", [doc_parts.RELEASE, doc_parts.UNTRACKED])
def test_paths_at_a_commit_match_the_documents_built_from_the_same_tree(tmp_path: Path, mode: str) -> None:
    root = _repo(tmp_path, mode)
    git = Git(root)
    assert sorted(assembled.paths_at(git, "HEAD", tracked_files(git, "HEAD"))) == assembled.summary_paths(root)


def test_ordinary_pr_that_changes_only_fragments_and_terms_passes_the_checks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """用語集とほかの文書の両方で、まとめの文書を変えない PR は、まとめの文書が古くなっても検査を通る。"""
    root = _repo(tmp_path, doc_parts.RELEASE)
    _git(root, "checkout", "-q", "-b", "run/101")
    (_fragments(root) / "00550.md").write_text("| check | 検査 |\n", encoding="utf-8")
    _add_term(root)
    _commit(root, "断片と語")
    assert _guard(root, "run/101", capsys)["status"] == "ok"
    assert glossary.render(root, check=True) == []  # 用語集の文書は古いが落とさない
    assert records_cli.main(["--cwd", str(root), "docs", "build", "--check"]) == 0
    capsys.readouterr()


@pytest.mark.parametrize("summary", ["docs/app/design.md", "docs/words.md"])
def test_ordinary_pr_that_changes_a_summary_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str], summary: str) -> None:
    root = _repo(tmp_path, doc_parts.RELEASE)
    _git(root, "checkout", "-q", "-b", "run/102")
    with (root / summary).open("a", encoding="utf-8") as f:
        f.write("\n直に足した段落。\n")
    _commit(root, "まとめの文書を直に直す")
    out = _guard(root, "run/102", capsys)
    assert out["status"] == "stopped"
    assert [i["path"] for i in out["items"]] == [summary]


def test_release_pr_and_the_pr_back_from_production_may_change_summaries(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path, doc_parts.RELEASE, {"branch_strategy": section("web-develop")})  # 本番は main、開発は develop
    for head in ("release/v1.2.3", "main"):
        _git(root, "checkout", "-q", "-B", f"work-{head.replace('/', '-')}", "main")
        with (root / "docs/app/design.md").open("a", encoding="utf-8") as f:
            f.write(f"\n{head} で組み立てた段落。\n")
        _commit(root, head)
        assert _guard(root, head, capsys)["status"] == "ok", head
    assert _guard(root, "run/103", capsys)["status"] == "stopped"  # 同じ変更でも、ふだんの PR は落ちる


def test_untracked_layout_keeps_todays_behavior(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """追跡しない形では、分けると元の文書を消し、まとめの文書を変えても guard は落とさず、用語集の古さは今の判定のまま。"""
    root = _repo(tmp_path, doc_parts.UNTRACKED)
    assert not (root / "docs/app/design.md").exists()
    _git(root, "checkout", "-q", "-b", "run/104")
    _add_term(root)
    _commit(root, "語")
    assert glossary.render(root, check=True) != []  # 追跡している用語集の文書が古ければ、今のとおり落とす
    (root / "docs/words.md").write_text("手で直した\n", encoding="utf-8")
    _commit(root, "まとめの文書を直に直す")
    assert _guard(root, "run/104", capsys)["status"] == "ok"


def test_no_setting_reads_as_untracked(tmp_path: Path) -> None:
    assert doc_parts.assembled_mode(tmp_path) == doc_parts.UNTRACKED
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf/project.json").write_text(json.dumps({"workflow": {"assembled_docs": "sometimes"}}))
    with pytest.raises(dp.PartsError):
        doc_parts.assembled_mode(tmp_path)


def test_view_builds_the_latest_summaries_outside_the_commit(tmp_path: Path) -> None:
    root = _repo(tmp_path, doc_parts.RELEASE)
    (_fragments(root) / "00550.md").write_text("| check | 検査 |\n", encoding="utf-8")
    _add_term(root)
    out = assembled.view(root, glossary.layout(root))
    assert "| build | 書く |\n| check | 検査 |\n" in (out / "docs/app/design.md").read_text(encoding="utf-8")
    assert "まとめの文書" in (out / "docs/words/c.md").read_text(encoding="utf-8")
    assert (root / "docs/app/design.md").read_text(encoding="utf-8") == DOC  # 追跡しているまとめの文書は変えない
    assert ".ndf" not in _git(root, "status", "--porcelain")  # 読むための写しはコミットに入らない


def test_changes_a_pr_made_before_the_split_wrote_into_the_summary_move_into_fragments(tmp_path: Path) -> None:
    """分ける前に作られた PR がまとめの文書へ書いた変更（段落の書き換え・表の行の追加）が、マージ先の断片へ移って失われない。"""
    root = tmp_path / "repo"
    (root / ".ndf").mkdir(parents=True)
    (root / ".ndf/project.json").write_text(json.dumps({"workflow": {"assembled_docs": "release"}}), encoding="utf-8")
    (root / "docs/app").mkdir(parents=True)
    (root / "docs/app/design.md").write_text(DOC, encoding="utf-8")
    _git(root, "init", "-q")
    _commit(root, "文書")
    _git(root, "checkout", "-q", "-b", "run/105")
    mine = DOC.replace("始めの段落。", "書き換えた始めの段落。").replace("| build | 書く |\n", "| build | 書く |\n| review | レビュー |\n")
    (root / "docs/app/design.md").write_text(mine, encoding="utf-8")
    _commit(root, "まとめの文書を直に直す")
    _git(root, "checkout", "-q", "main")
    doc_parts.split_doc(root, "docs/app/design.md")
    (_fragments(root) / "00550.md").write_text("| check | 検査 |\n", encoding="utf-8")  # マージ先も同じ表へ行を足す
    doc_parts.build_docs(root, check=False)  # 版上げで組み立て直した
    _commit(root, "断片へ分けて版上げ")
    _git(root, "checkout", "-q", "run/105")
    git = assembled.Git(root)
    ours, since = git.rev_parse("HEAD"), git.merge_base("HEAD", "main")
    found = assembled.touched(git, since, ours, "main", None)
    merge = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "merge", "-q", "--no-commit", "main"]
    merged = subprocess.run(merge, cwd=root, capture_output=True, text=True)  # 衝突してもしなくても
    assert (root / "docs/app/fragments/design").is_dir(), merged.stderr  # マージそのものは始まっている（名前の設定が無くても）
    docs, left = assembled.carry_merge(root, found, since, ours, "main")
    assert (docs, left) == (["docs/app/design.md"], [])
    assert _git(root, "diff", "--name-only", "--diff-filter=U") == ""  # 衝突は残らない
    main_summary = _git(root, "show", "main:docs/app/design.md")
    assert (root / "docs/app/design.md").read_text(encoding="utf-8") == main_summary  # まとめの文書はマージ先の中身
    built = dp.join_parts([f.read_text(encoding="utf-8") for f in doc_parts.documents(root / "docs/app/fragments")["design"]])
    assert "書き換えた始めの段落。" in built
    assert "| build | 書く |\n| review | レビュー |\n| check | 検査 |\n" in built


def test_a_change_where_the_base_also_changed_is_left_with_a_reason() -> None:
    carried = dp.carry_parts(
        "# 題\n\n古い段落。\n", "# 題\n\n直した段落。\n", [("00100.md", "# 題\n"), ("00200.md", "マージ先が直した段落。\n")]
    )
    assert carried.writes == {} and carried.removes == []
    assert "古い段落。" in carried.left[0]


# NOTE: 現状固定。`carry_parts` の構造を直す前に、足した・消した・書き換えた所ごとの移し方を固定する（#6870）。
_PARTS = ["# 題", "甲。", "乙。"]


@pytest.mark.parametrize(
    ("new", "names", "writes", "removes"),
    [
        (["# 題", "乙。"], (100, 200, 300), {}, [200]),
        (["# 題", "甲。", "新1。", "新2。", "乙。"], (100, 200, 300), {233: "新1。", 266: "新2。"}, []),
        (["新。", *_PARTS], (100, 200, 300), {50: "新。"}, []),
        ([*_PARTS, "新。"], (100, 200, 300), {400: "新。"}, []),
        (["# 題", "丙。", "丁。", "乙。"], (100, 200, 300), {166: "丙。", 232: "丁。"}, [200]),
        (["# 題", "丙。"], (100, 200, 300), {200: "丙。"}, [300]),
        (["甲。", "新。", "乙。"], (100, 200, 300), {250: "新。"}, [100]),
        (_PARTS, (100, 200, 300), {}, []),
    ],
)
def test_現状固定_まとめの文書の変更を_今の断片の書き換え_追加_削除へ移す(
    new: list[str], names: tuple[int, ...], writes: dict[int, str], removes: list[int]
) -> None:
    fragments = [(f"{n:05d}.md", f"{text}\n") for n, text in zip(names, _PARTS)]
    carried = dp.carry_parts("\n\n".join(_PARTS) + "\n", "\n\n".join(new) + "\n", fragments)
    assert carried.writes == {f"{n:05d}.md": f"{text}\n" for n, text in writes.items()}
    assert (carried.removes, carried.left) == ([f"{n:05d}.md" for n in removes], [])


@pytest.mark.parametrize(
    "fragments",
    [
        [("00100.md", "# 題\n"), ("00101.md", "甲。\n")],  # 順番の間が空いていない
        [("00100.md", "# 別\n"), ("00200.md", "別の段落。\n")],  # 前後の断片が見つからない
    ],
)
def test_現状固定_置く所の無い追加は断片を変えずに残す(fragments: list[tuple[str, str]]) -> None:
    carried = dp.carry_parts("# 題\n\n甲。\n", "# 題\n\n新。\n\n甲。\n", fragments)
    assert (carried.writes, carried.removes) == ({}, [])
    assert carried.left == ["「新。」 を足した所（前後の断片が見つからないか、順番の間が空いていない）"]


def test_現状固定_断片の無い文書には初めから足す() -> None:
    assert dp.carry_parts("", "# 題\n", []).writes == {"00100.md": "# 題\n"}
