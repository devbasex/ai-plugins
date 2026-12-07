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


def test_legacy_items_lists_old_form_files_references_and_globs() -> None:
    files = [_file("issues/issue-7-design.md"), _file("issues/notes.md"), _file("issues/7/design.md")]
    refs = [GlossaryRef("語", "issues/issue-7-design.md"), GlossaryRef("新語", "issues/7/design.md")]
    got = decide.legacy_items(files, refs, "/w", globs=("issues/*-design.md", "issues/*/design.md", "issues/mvv-*.md"))
    assert [(r["category"], r["path"]) for r in got] == [
        ("legacy_layout", "issues/issue-7-design.md"),
        ("legacy_reference", "issues/issue-7-design.md"),
        ("legacy_reference", "issues/*-design.md"),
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
def test_legacy_items_reports_a_glob_narrowed_by_number_or_with_any_document_name(glob: str) -> None:
    got = decide.legacy_items([], [], None, globs=(glob, "issues/**/*.md"))
    assert [r["path"] for r in got] == [glob]


def test_legacy_items_reports_every_current_setting_in_the_migration_table() -> None:
    old = ("issues/*-requirements.md", "issues/*-design.md", "issues/*-design-decisions.md", "issues/*-design-detail.md")
    new = ("issues/*/requirements.md", "issues/*/design.md", "issues/*/design-decisions.md", "issues/*/design-detail.md")
    got = decide.legacy_items([], [], None, globs=(*old, *new))
    assert [r["path"] for r in got] == list(old)


@pytest.mark.parametrize("glob", ["issues/issue-[!0-9]*-design.md", "issues/*[0-9][0-9]*design.md"])
def test_legacy_items_does_not_report_a_glob_that_cannot_match_only_old_form_files(glob: str) -> None:
    assert decide.legacy_items([], [], None, globs=(glob,)) == []


def test_verdict_follows_the_table_from_the_top() -> None:
    item = {"category": "stale_docs"}
    assert decide.verdict([], frozenset({3})) == ("stopped", "github")
    assert decide.verdict([item], frozenset({3})) == ("stopped", "github")
    assert decide.verdict([item], frozenset()) == ("stopped", "check_failed")
    assert decide.verdict([], frozenset()) == ("ok", None)


def _seen(path: str, *, head: bool = True, index: bool = True, worktree: bool = True) -> FileSeen:
    return FileSeen(path=path, in_head=head, in_index=index, in_worktree=worktree)


def _plan(files: list[FileSeen], in_main: bool = False, unmovable: dict[str, str] | None = None) -> decide.MigrationPlan:
    return decide.migration_plan(files, in_main=in_main, unmovable=unmovable or {})


def test_migration_plan_moves_tracked_legacy_files_that_are_in_head() -> None:
    plan = _plan([_seen("issues/issue-5-design.md"), _seen("issues/issue-4061-4062-plan.md"), _seen("issues/README.md")])
    assert [(m.source, m.target) for m in plan.ready] == [
        ("issues/issue-5-design.md", "issues/5/design.md"),
        ("issues/issue-4061-4062-plan.md", "issues/4061-4062/plan.md"),
    ]
    assert plan.awaiting == () and plan.blocked == ()


def test_migration_plan_does_not_touch_tracked_files_in_the_main_directory() -> None:
    plan = _plan([_seen("issues/issue-5-design.md")], in_main=True)
    assert plan == decide.MigrationPlan((), (), ())


def test_migration_plan_leaves_a_staged_delete_in_the_commit_and_does_not_move_its_worktree_file() -> None:
    staged_delete = _seen("issues/issue-5-design.md", index=False)
    gone = _seen("issues/issue-6-design.md", index=False, worktree=False)
    plan = _plan([staged_delete, gone])
    assert [(m.source, m.index, m.worktree) for m in plan.ready] == [
        ("issues/issue-5-design.md", False, False),
        ("issues/issue-6-design.md", False, False),
    ]


def test_migration_plan_moves_the_index_and_the_worktree_of_a_tracked_file_but_not_a_worktree_deletion() -> None:
    plan = _plan([_seen("issues/issue-5-design.md"), _seen("issues/issue-6-design.md", worktree=False)])
    assert [(m.source, m.index, m.worktree) for m in plan.ready] == [
        ("issues/issue-5-design.md", True, True),
        ("issues/issue-6-design.md", True, False),
    ]


def test_migration_plan_holds_files_outside_head_for_approval() -> None:
    plan = _plan([_seen("issues/issue-5-design.md", head=False), _seen("issues/issue-6-design.md", head=False, index=False)])
    assert plan.ready == ()
    assert [(r["path"], r["reason"]) for r in plan.awaiting] == [
        ("issues/issue-5-design.md", "awaiting_approval"),
        ("issues/issue-6-design.md", "awaiting_approval"),
    ]


def test_migration_plan_blocks_an_undetermined_target_and_a_conflict() -> None:
    files = [
        _seen("issues/issue-4061-4062-requirements.md"),
        _seen("issues/issue-5-design.md"),
        FileSeen(path="issues/5/design.md", in_head=True, in_index=True, in_worktree=True),
    ]
    plan = _plan(files)
    assert [(r["path"], r["reason"]) for r in plan.blocked] == [
        ("issues/issue-4061-4062-requirements.md", "undetermined"),
        ("issues/issue-5-design.md", "conflict"),
    ]
    assert plan.ready == ()


@pytest.mark.parametrize(
    "occupied",
    [
        frozenset({"issues/5/design.md"}),  # HEAD かインデックスにある（worktreeから消した・ステージした移し先）
        frozenset({"issues/5"}),  # 途中のディレクトリの名前をファイルが塞ぐ
        frozenset({"issues/5/design.md/x"}),  # 移し先の名前がディレクトリ
    ],
)
def test_migration_plan_blocks_a_target_taken_in_head_the_index_or_by_a_file_on_the_way(occupied: frozenset[str]) -> None:
    plan = decide.migration_plan(
        [_seen("issues/issue-5-design.md"), _seen("issues/issue-6-design.md")], in_main=False, unmovable={}, occupied=occupied
    )
    assert [(r["path"], r["reason"]) for r in plan.blocked] == [("issues/issue-5-design.md", "conflict")]
    assert [m.source for m in plan.ready] == ["issues/issue-6-design.md"]


def test_migration_plan_blocks_every_old_path_that_shares_a_target() -> None:
    plan = _plan([_seen("issues/issue-5-6-plan.md"), _seen("issues/issue-6-5-plan.md"), _seen("issues/issue-6-design.md")])
    assert sorted(r["path"] for r in plan.blocked if r["reason"] == "conflict") == ["issues/issue-5-6-plan.md", "issues/issue-6-5-plan.md"]
    assert [m.source for m in plan.ready] == ["issues/issue-6-design.md"]


def test_migration_plan_leaves_a_symlink_out_of_the_commit() -> None:
    plan = decide.migration_plan(
        [_seen("issues/issue-5-design.md"), _seen("issues/issue-6-design.md")],
        in_main=False,
        unmovable={},
        links=frozenset({"issues/issue-5-design.md"}),
    )
    assert [(r["path"], r["reason"]) for r in plan.blocked] == [("issues/issue-5-design.md", "symlink")]
    assert [m.source for m in plan.ready] == ["issues/issue-6-design.md"]


def test_migration_plan_leaves_an_old_path_the_user_replaced_with_a_directory_as_a_conflict() -> None:
    plan = decide.migration_plan(
        [_seen("issues/issue-5-design.md", worktree=False), _seen("issues/issue-6-design.md")],
        in_main=False,
        unmovable={},
        irregular=frozenset({"issues/issue-5-design.md"}),
    )
    assert [(r["path"], r["reason"]) for r in plan.blocked] == [("issues/issue-5-design.md", "conflict")]
    assert [m.source for m in plan.ready] == ["issues/issue-6-design.md"]


def test_migration_plan_does_not_return_a_file_the_previous_run_could_not_move() -> None:
    plan = _plan([_seen("issues/issue-5-design.md")], unmovable={"issues/issue-5-design.md": "noreplace_unsupported"})
    assert plan.ready == () and [r["reason"] for r in plan.blocked] == ["noreplace_unsupported"]


def test_migration_plan_names_a_supplement_after_the_number() -> None:
    plan = _plan([_seen("issues/issue-159-telemetry.md")])
    assert [m.target for m in plan.ready] == ["issues/159/telemetry.md"]


def _record(stage: str) -> decide.MigrateRecord:
    return decide.MigrateRecord(head="aaa", commit="bbb", stage=stage, ref="refs/heads/feat")


@pytest.mark.parametrize(
    ("branch", "stage", "steps"),
    [
        ("aaa", "built", ("build", "branch", "index", "worktree")),
        ("bbb", "built", ("index", "worktree")),
        ("bbb", "branched", ("index", "worktree")),
        ("bbb", "indexed", ("worktree",)),
        ("bbb", "done", ()),
        ("aaa", "done", ()),
        ("bbb", "rolling_back", ("rollback",)),
        ("aaa", "rolling_back", ("rollback",)),
        ("ccc", "built", ("moved_branch",)),
        ("ccc", "branched", ("moved_branch",)),
        ("aaa", "indexed", ("moved_branch",)),
        ("ccc", "rolling_back", ("moved_branch",)),
    ],
)
def test_migrate_resume_reads_the_real_branch_before_the_recorded_stage(branch: str, stage: str, steps: tuple[str, ...]) -> None:
    assert decide.migrate_resume(branch, "refs/heads/feat", _record(stage)) == steps


def test_migrate_resume_starts_from_scratch_without_a_record() -> None:
    assert decide.migrate_resume("aaa", "refs/heads/feat", None) == ("build", "branch", "index", "worktree")


@pytest.mark.parametrize("stage", ["built", "branched", "indexed", "rolling_back"])
def test_migrate_resume_stops_on_another_branch_at_the_same_commit(stage: str) -> None:
    assert decide.migrate_resume("bbb", "refs/heads/other", _record(stage)) == ("moved_branch",)
