"""課題の文書の名前（`ndf.core.issue_docs`）のテスト（#4337 の詳細設計の「課題の文書の名前」）。"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf.core import issue_docs, tracker
from ndf.core.requirements_decide import Doc
from ndf.progress import issue_values


@pytest.mark.parametrize(
    ("path", "numbers"),
    [
        ("issues/75/design.md", {75}),
        ("issues/7-8/design-detail.md", {7, 8}),
        ("issues/7/design-runtime.md", {7}),
        ("issues/7/sub/design.md", set()),
        ("issues/75/requirements.md", set()),
        ("issues/issue-75-design.md", set()),
        ("issues/07/design.md", set()),
        ("issues/1\uff12/design.md", set()),
        ("issues/ai-dev-guideline/design.md", set()),
        ("docs/75/design.md", set()),
    ],
)
def test_design_issues_reads_the_numbers_in_the_directory(path: str, numbers: set[int]) -> None:
    assert issue_docs.design_issues(path) == frozenset(numbers)


def test_design_issues_compares_numbers_not_prefixes() -> None:
    assert 7 not in issue_docs.design_issues("issues/75/design.md")


def test_plan_file_formats_the_issue_number() -> None:
    assert issue_docs.plan_doc_path(12) == "issues/12/plan.md"


@pytest.mark.parametrize(
    ("path", "numbers"),
    [
        ("issues/7-8/plan.md", {7, 8}),
        ("issues/78/plan.md", {78}),
        ("issues/7/design.md", set()),
        ("issues/7/sub/plan.md", set()),
        ("issues/7/plan-detail.md", set()),
        ("issues/issue-7-plan.md", set()),
        ("issues/7-8/plan.md\n", set()),
    ],
)
def test_plan_issues_reads_the_numbers_in_the_directory(path: str, numbers: set[int]) -> None:
    assert issue_docs.plan_issues(path) == frozenset(numbers)


@pytest.mark.parametrize(
    ("path", "number"),
    [
        ("issues/75/requirements.md", 75),
        ("issues/78/requirements.md", 78),
        ("issues/7-8/requirements.md", None),
        ("issues/007/requirements.md", None),
        ("issues/0/requirements.md", None),
        ("issues/7/design.md", None),
        ("issues/7/plan.md", None),
        ("issues/7/sub/requirements.md", None),
        ("docs/7/requirements.md", None),
        ("issues/1\uff12/requirements.md", None),
        ("issues/12/requirements.md\n", None),
        ("issues/issue-12-requirements.md", None),
    ],
)
def test_requirements_issue_reads_the_single_number_in_the_directory(path: str, number: Optional[int]) -> None:
    assert issue_docs.requirements_issue(path) == number


def test_requirements_path_is_read_back_as_the_same_number() -> None:
    assert issue_docs.requirements_path(12) == "issues/12/requirements.md"
    assert issue_docs.requirements_issue(issue_docs.requirements_path(12)) == 12


@pytest.mark.parametrize(
    ("path", "numbers"),
    [
        ("issues/7-8/plan.units.json", {7, 8}),
        ("issues/7-8/plan.md", {7, 8}),
        ("issues/7-8/design-detail.md", {7, 8}),
        ("issues/7/requirements.md", {7}),
        ("issues/7/telemetry.md", set()),
        ("issues/issue-7-plan.md", set()),
    ],
)
def test_document_issues_reads_the_numbers_of_a_known_document_in_the_directory(path: str, numbers: set[int]) -> None:
    assert issue_docs.document_issues(path) == frozenset(numbers)


def test_units_issues_and_design_only_issues_read_the_directory() -> None:
    assert issue_docs.units_issues("issues/7-8/plan.units.json") == frozenset({7, 8})
    assert issue_docs.units_issues("issues/issue-7-8-plan.units.json") == frozenset()
    assert issue_docs.design_only_issues("issues/7/design.md") == frozenset({7})
    assert issue_docs.design_only_issues("issues/7/design-detail.md") == frozenset()


def test_is_design_or_detail_reads_the_directory() -> None:
    assert issue_docs.is_design_or_detail("issues/7/design.md")
    assert issue_docs.is_design_or_detail("issues/7/design-detail.md")
    assert not issue_docs.is_design_or_detail("issues/issue-7-design.md")


def _origin(number: int, repo: str = "o/r") -> str:
    return f"元の Issue: https://github.com/{repo}/issues/{number}"


def test_origin_issues_reads_every_line_before_the_first_section() -> None:
    text = f"# 題\r\n\r\n{_origin(7)}\r\n{_origin(8, 'O/R')}  \r\n\r\n## 種類\r\n{_origin(9)}\r\n"
    assert issue_docs.origin_issues(text, "o/r") == frozenset({7, 8})


@pytest.mark.parametrize(
    "line",
    [
        _origin(7, "o/other"),
        "元の Issue: https://github.com/o/r/pull/7",
        "- 元の Issue: https://github.com/o/r/issues/7",
        _origin(7) + " ほか",
        "元の Issue: #7",
        f"```\n{_origin(7)}\n```",
    ],
)
def test_origin_issues_ignores_other_repositories_and_other_forms(line: str) -> None:
    assert issue_docs.origin_issues(f"# 題\n\n{line}\n", "o/r") == frozenset()


# 新しい形（`issues/<番号の並び>/<種類>`）のパス（#5300 の詳細設計の「issue_docs」）
# 例のパスは追跡している文書と重ならない番号と名前にする。重なると文書への依存と見なされる（scripts/tests/test_docs_decl.py）


def test_dir_name_sorts_and_dedupes_the_numbers() -> None:
    assert issue_docs.dir_name([9062, 9061, 9064]) == "9061-9062-9064"
    assert issue_docs.dir_name([7, 7]) == "7"


@pytest.mark.parametrize("numbers", [[], [0], [5, -1]])
def test_dir_name_refuses_empty_or_non_positive_numbers(numbers: list[int]) -> None:
    with pytest.raises(ValueError):
        issue_docs.dir_name(numbers)


@pytest.mark.parametrize(
    ("numbers", "kind", "path"),
    [
        ([9300], "design.md", "issues/9300/design.md"),
        ([8, 7], "design-cli.md", "issues/7-8/design-cli.md"),
        ([7], "plan.units.json", "issues/7/plan.units.json"),
    ],
)
def test_doc_path_joins_the_directory_and_the_kind(numbers: list[int], kind: str, path: str) -> None:
    assert issue_docs.doc_path(numbers, kind) == path


@pytest.mark.parametrize(("numbers", "kind"), [([7], "sub/design.md"), ([7], ""), ([], "design.md")])
def test_doc_path_refuses_a_kind_with_a_slash_or_no_number(numbers: list[int], kind: str) -> None:
    with pytest.raises(ValueError):
        issue_docs.doc_path(numbers, kind)


@pytest.mark.parametrize(
    ("name", "numbers"),
    [
        ("9300", {9300}),
        ("9061-9062-9064", {9061, 9062, 9064}),
        ("ai-dev-guideline", set()),
        ("old", set()),
        ("0", set()),
        ("012", set()),
        ("1２", set()),
        ("12\n", set()),
        ("7-", set()),
    ],
)
def test_issue_dir_numbers_reads_only_a_number_sequence(name: str, numbers: set[int]) -> None:
    assert issue_docs.issue_dir_numbers(name) == frozenset(numbers)


@pytest.mark.parametrize(
    ("path", "numbers"),
    [
        ("issues/7-8/design.md", {7, 8}),
        ("issues/1234/design.md", {1234}),
        ("issues/ai-dev-guideline/x.md", set()),
        ("issues/index.md", set()),
        ("issues/old/x.md", set()),
        ("issues/7/sub/x.md", set()),
        ("docs/7/design.md", set()),
        ("issues/1２/design.md", set()),
        ("issues/012/design.md", set()),
        ("issues/12/design.md\n", set()),
        ("issues/issue-12-design.md", set()),
    ],
)
def test_dir_numbers_reads_the_issue_directory(path: str, numbers: set[int]) -> None:
    assert issue_docs.dir_numbers(path) == frozenset(numbers)


def test_dir_numbers_compares_numbers_not_prefixes() -> None:
    assert 123 not in issue_docs.dir_numbers("issues/1234/design.md")


@pytest.mark.parametrize(
    ("path", "numbers"),
    [
        # ディレクトリの名前が番号の並びなら、並びの順・重複を問わず番号の集合
        ("issues/9061-9062-9064/plan.md", {9061, 9062, 9064}),
        ("issues/8-7/x.md", {7, 8}),
        ("issues/7-7/design.md", {7}),
        # ファイルの名前は `/` と改行を含まない 1 つの名前なら何でもよい
        ("issues/7/design-api.md", {7}),
        ("issues/7/a b.md", {7}),
        ("issues/7/.md", {7}),
        # 番号の並びでないディレクトリの名前
        ("issues/0/x.md", set()),
        ("issues/1-0/x.md", set()),
        ("issues/007/x.md", set()),
        ("issues/7-/x.md", set()),
        ("issues/-7/x.md", set()),
        ("issues/7--8/x.md", set()),
        ("issues//x.md", set()),
        ("issues/12\n/design.md", set()),
        # ファイルの名前が無いか、改行を含む
        ("issues/7", set()),
        ("issues/7/", set()),
        ("issues/7/x\n.md", set()),
        ("issues/7/x\r.md", set()),
        # パス全体が `issues/` から始まらない
        ("./issues/7/x.md", set()),
        ("/issues/7/x.md", set()),
        ("xissues/7/x.md", set()),
    ],
)
def test_dir_numbers_matches_the_whole_path(path: str, numbers: set[int]) -> None:
    assert issue_docs.dir_numbers(path) == frozenset(numbers)


@pytest.mark.parametrize(
    ("path", "parts"),
    [
        ("issues/issue-9300-design.md", ({9300}, "design.md")),
        ("issues/issue-9061-9062-9064-requirements.md", ({9061, 9062, 9064}, "requirements.md")),
        ("issues/issue-9879-design-detail-2.md", ({9879}, "design-detail-2.md")),
        ("issues/issue-7-plan.units.json", ({7}, "plan.units.json")),
        ("issues/9300/design.md", None),
        ("issues/index.md", None),
        ("issues/sub/issue-7-plan.md", None),
        ("issues/issue-007-plan.md", None),
        ("issues/issue-7-plan.md\n", None),
    ],
)
def test_legacy_parts_splits_the_numbers_and_the_rest(path: str, parts: Optional[tuple[set[int], str]]) -> None:
    expected = None if parts is None else (frozenset(parts[0]), parts[1])
    assert issue_docs.legacy_parts(path) == expected


@pytest.mark.parametrize(
    ("path", "new"),
    [
        ("issues/issue-9300-design.md", "issues/9300/design.md"),
        ("issues/issue-9300-design-detail.md", "issues/9300/design-detail.md"),
        ("issues/issue-9300-requirements.md", "issues/9300/requirements.md"),
        ("issues/issue-7-8-plan.units.json", "issues/7-8/plan.units.json"),
        ("issues/issue-959-telemetry.md", "issues/959/telemetry.md"),
        ("issues/issue-9061-9062-9064-requirements.md", None),
        ("issues/9300/design.md", None),
        ("issues/index.md", None),
    ],
)
def test_migrated_path_maps_the_legacy_name_to_the_new_shape(path: str, new: Optional[str]) -> None:
    assert issue_docs.migrated_path(path) == new


def test_migrated_path_keeps_the_numbers_and_the_rest_of_the_name() -> None:
    path = "issues/issue-9062-9061-design-cli.md"
    new = issue_docs.migrated_path(path)
    assert new is not None
    numbers, rest = issue_docs.legacy_parts(path) or (frozenset(), "")
    assert issue_docs.dir_numbers(new) == numbers
    assert new.rsplit("/", 1)[1] == rest


@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("issues/issue-9300-requirements.md", "issues/9300/requirements.md"),
        ("issues/9300/requirements.md", "issues/9300/requirements.md"),
        ("issues/issue-7-8-requirements.md", "issues/issue-7-8-requirements.md"),
        ("issues/index.md", "issues/index.md"),
    ],
)
def test_current_path_maps_only_when_the_destination_is_known(path: str, current: str) -> None:
    assert issue_docs.current_path(path) == current


_NEW, _LEGACY = "issues/7/requirements.md", "issues/issue-7-requirements.md"


@pytest.mark.parametrize(
    ("present", "chosen"),
    [
        ({_NEW}, _NEW),
        ({_LEGACY}, _LEGACY),
        (set(), None),
    ],
)
def test_chosen_path_takes_the_one_present_without_a_warning(present: set[str], chosen: Optional[str]) -> None:
    assert issue_docs.chosen_path(_NEW, _LEGACY, present) == (chosen, None)


def test_chosen_path_takes_the_new_shape_and_warns_when_both_are_present() -> None:
    chosen, warning = issue_docs.chosen_path(_NEW, _LEGACY, {_NEW, _LEGACY})
    assert chosen == _NEW
    assert warning is not None and _LEGACY in warning


# Redmine のチケットを指す参照（#5418 の詳細設計の「GitHub に書く参照」）


@pytest.mark.parametrize(
    "line",
    [
        "元の Issue: redmine#123",
        "元の Issue: redmine#123 https://redmine.example.com/redmine/issues/123",
        "元の Issue: https://redmine.example.com/redmine/issues/123",
    ],
)
def test_origin_issues_reads_the_redmine_forms(line: str) -> None:
    assert issue_docs.origin_issues(f"# 題\n\n{line}\n", "o/r") == frozenset({123})


@pytest.mark.parametrize(
    "line",
    [
        "元の Issue: redmine#123 https://redmine.example.com/redmine/issues/124",
        "元の Issue: https://github.com/o/other/issues/123",
        "元の Issue: #123",
    ],
)
def test_origin_issues_does_not_take_mismatched_or_bare_forms(line: str) -> None:
    assert issue_docs.origin_issues(f"# 題\n\n{line}\n", "o/r") == frozenset()


def _doc(issue: int) -> Doc:
    return Doc(f"issues/{issue}/requirements.md", "head", "c" * 40, issue, "", (), "")


def _cfg(url: Optional[str]) -> tracker.RedmineConfig:
    return tracker.RedmineConfig(url, url is not None, None, "ndf", {"done": 5, "rejected": 6, "reopen": 2}, "feature/")


def test_requirements_refs_of_github_keep_the_bare_refs() -> None:
    assert issue_values.requirements_refs([_doc(7)], [7], "o/r").splitlines()[-1] == "Refs #7"


def test_requirements_refs_of_redmine_write_the_ticket_ref_and_the_url_when_public() -> None:
    text = issue_values.requirements_refs([_doc(123)], [123], "o/r", _cfg("https://redmine.example.com/redmine"))
    assert "Refs redmine#123" in text.splitlines()
    assert "https://redmine.example.com/redmine/issues/123" in text
    assert not tracker.bare_refs(text, [123])


def test_requirements_refs_of_redmine_without_a_public_url_write_no_url() -> None:
    text = issue_values.requirements_refs([_doc(123)], [123], "o/r", _cfg(None))
    assert "Refs redmine#123" in text.splitlines()
    assert "redmine" not in text.replace("Refs redmine#123", "") and not tracker.bare_refs(text, [123])
