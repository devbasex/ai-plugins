"""閉じた Issue の文書の判定（`ndf.domains.records.issues_decide`。#5300 の詳細設計の issues_decide）。"""

from __future__ import annotations


import pytest

from ndf.domains.records import issues_decide as decide
from ndf.domains.records.issues_decide import FileSeen, GlossaryRef


def _file(path: str, *, tracked: bool = True, terms: tuple[str, ...] = ()) -> FileSeen:
    return FileSeen(path=path, in_head=False, in_index=tracked, in_worktree=True, glossary_terms=terms)


def test_issue_dirs_groups_files_by_issue_directory() -> None:
    files = [
        _file("issues/5300/requirements.md"),
        _file("issues/5300/design.md", tracked=False),
        _file("issues/4061-4062/plan.md"),
        _file("issues/5300/notes/memo.md"),
    ]
    got = {d.path: (d.numbers, [e.path for e in d.entries]) for d in decide.issue_dirs(files)}
    assert got == {
        "issues/5300": (
            frozenset({5300}),
            ["issues/5300/design.md", "issues/5300/notes/memo.md", "issues/5300/requirements.md"],
        ),
        "issues/4061-4062": (frozenset({4061, 4062}), ["issues/4061-4062/plan.md"]),
    }


def test_issue_dirs_skips_directories_without_a_number_and_files_missing_from_the_worktree() -> None:
    gone = FileSeen(path="issues/7/design.md", in_head=True, in_index=True, in_worktree=False)
    files = [_file("issues/ai-dev-guideline/x.md"), _file("issues/notes.md"), _file("issues/012/a.md"), gone]
    assert decide.issue_dirs(files) == []


def test_stale_items_returns_a_directory_whose_numbers_are_all_closed_with_per_file_tracking() -> None:
    dirs = decide.issue_dirs(
        [
            _file("issues/7/design.md", terms=("語",)),
            _file("issues/7/requirements.md", tracked=False),
        ]
    )
    got = decide.stale_items(dirs, {7: True}, frozenset(), "/w")
    assert got == [
        {
            "category": "stale_docs",
            "numbers": [7],
            "path": "issues/7",
            "root": "/w",
            "entries": [
                {"path": "issues/7/design.md", "tracked": True, "glossary_terms": ["語"]},
                {"path": "issues/7/requirements.md", "tracked": False, "glossary_terms": []},
            ],
        }
    ]


def test_stale_items_does_not_return_a_directory_with_an_open_issue() -> None:
    dirs = decide.issue_dirs([_file("issues/7-8/design.md"), _file("issues/9/design.md")])
    assert decide.stale_items(dirs, {7: True, 8: False, 9: False}, frozenset(), None) == []


def test_stale_items_reports_unread_numbers_and_keeps_the_readable_part() -> None:
    dirs = decide.issue_dirs([_file("issues/7/a.md"), _file("issues/8-9/a.md"), _file("issues/10/a.md")])
    got = decide.stale_items(dirs, {7: True, 8: True, 10: False}, frozenset({9}), None)
    assert [(r["category"], r["path"]) for r in got] == [("stale_docs", "issues/7"), ("unreadable", "issues/8-9")]
    assert got[1]["numbers"] == [8, 9]
    assert "entries" not in got[1]


def test_stale_items_treats_a_number_without_a_state_as_unread() -> None:
    dirs = decide.issue_dirs([_file("issues/7/a.md")])
    got = decide.stale_items(dirs, {}, frozenset(), None)
    assert [r["category"] for r in got] == ["unreadable"]


def test_old_items_lists_old_form_files_references_and_globs() -> None:
    files = [_file("issues/issue-7-design.md"), _file("issues/notes.md"), _file("issues/7/design.md")]
    refs = [GlossaryRef("語", "issues/issue-7-design.md"), GlossaryRef("新語", "issues/7/design.md")]
    got = decide.old_items(files, refs, "/w", globs=("issues/*-design.md", "issues/*/design.md", "issues/mvv-*.md"))
    assert [(r["category"], r["path"]) for r in got] == [
        ("old_layout", "issues/issue-7-design.md"),
        ("old_reference", "issues/issue-7-design.md"),
        ("old_reference", "issues/*-design.md"),
    ]
    assert got[1]["term"] == "語"
    assert all(r["root"] == "/w" for r in got)


@pytest.mark.parametrize(
    "glob",
    [
        "issues/issue-53*-design.md",
        "issues/issue-*-notes.md",
        "issues/issue-5300*",
        "issues/issue-[0-9][0-9]-design.md",
        "issues/issue-*-x_~あ.md",
        "issues/issue-1-[! -~ぁ-ん].md",
    ],
)
def test_old_items_reports_a_glob_narrowed_by_number_or_with_any_document_name(glob: str) -> None:
    got = decide.old_items([], [], None, globs=(glob, "issues/**/*.md"))
    assert [r["path"] for r in got] == [glob]


def test_old_items_reports_every_current_setting_in_the_migration_table() -> None:
    old = ("issues/*-requirements.md", "issues/*-design.md", "issues/*-design-decisions.md", "issues/*-design-detail.md")
    new = ("issues/*/requirements.md", "issues/*/design.md", "issues/*/design-decisions.md", "issues/*/design-detail.md")
    got = decide.old_items([], [], None, globs=(*old, *new))
    assert [r["path"] for r in got] == list(old)


@pytest.mark.parametrize("glob", ["issues/issue-[!0-9]*-design.md", "issues/*[0-9][0-9]*design.md"])
def test_old_items_does_not_report_a_glob_that_cannot_match_only_old_form_files(glob: str) -> None:
    assert decide.old_items([], [], None, globs=(glob,)) == []


def test_verdict_follows_the_table_from_the_top() -> None:
    item = {"category": "stale_docs"}
    assert decide.verdict([], frozenset({3})) == ("stopped", "github")
    assert decide.verdict([item], frozenset({3})) == ("stopped", "github")
    assert decide.verdict([item], frozenset()) == ("stopped", "check_failed")
    assert decide.verdict([], frozenset()) == ("ok", None)


def _seen(path: str, *, head: bool = True, index: bool = True, worktree: bool = True) -> FileSeen:
    return FileSeen(path=path, in_head=head, in_index=index, in_worktree=worktree)


# --- 人に聞く一覧と回答（Task 7。決定 5） ------------------------------------------------------------


# --- 退避と完全な削除（#5300 の決定 5） ---------------------------------------------------------------


# --- 用語集の参照・設定の対象パス・相対リンクの書き換え（#5300 の Task 9） -------------------------------------
