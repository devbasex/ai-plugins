"""閉じた Issue の文書の判定（`ndf.domains.records.issues_decide`。#5300 の詳細設計の issues_decide）。"""

from __future__ import annotations

import dataclasses

import pytest

from ndf.adapters import markdown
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


def test_migration_plan_rows_carry_the_same_target_that_decided_the_reason() -> None:
    files = [
        _seen("issues/issue-4061-4062-requirements.md"),
        _seen("issues/issue-5-6-plan.md"),
        _seen("issues/issue-6-5-plan.md"),
        _seen("issues/issue-7-design.md", head=False),
    ]
    plan = _plan(files)
    assert list(plan.blocked) == [
        {"path": "issues/issue-4061-4062-requirements.md", "target": None, "reason": "undetermined"},
        {"path": "issues/issue-5-6-plan.md", "target": "issues/5-6/plan.md", "reason": "conflict"},
        {"path": "issues/issue-6-5-plan.md", "target": "issues/5-6/plan.md", "reason": "conflict"},
    ]
    assert list(plan.awaiting) == [{"path": "issues/issue-7-design.md", "target": "issues/7/design.md", "reason": "awaiting_approval"}]


def test_migration_plan_does_not_count_undetermined_targets_as_a_shared_target() -> None:
    plan = _plan([_seen("issues/issue-4061-4062-requirements.md"), _seen("issues/issue-4061-4062-requirements.md", head=False)])
    assert [r["reason"] for r in plan.blocked] == ["undetermined", "undetermined"]


def test_migration_plan_counts_a_shared_target_across_head_and_files_outside_head() -> None:
    plan = _plan([_seen("issues/issue-5-6-plan.md"), _seen("issues/issue-6-5-plan.md", head=False, index=False)])
    assert [(r["path"], r["reason"]) for r in plan.blocked] == [
        ("issues/issue-5-6-plan.md", "conflict"),
        ("issues/issue-6-5-plan.md", "conflict"),
    ]
    assert plan.ready == () and plan.awaiting == ()


def test_migration_plan_in_the_main_directory_does_not_count_the_target_of_a_head_file_it_skips() -> None:
    plan = _plan([_seen("issues/issue-5-6-plan.md"), _seen("issues/issue-6-5-plan.md", head=False, index=False)], in_main=True)
    assert plan.blocked == ()
    assert list(plan.awaiting) == [{"path": "issues/issue-6-5-plan.md", "target": "issues/5-6/plan.md", "reason": "awaiting_approval"}]


def test_migration_plan_does_not_count_a_file_already_in_the_new_form_as_a_candidate() -> None:
    plan = _plan([_seen("issues/5-6/plan.md", worktree=False), _seen("issues/issue-5-6-plan.md")])
    assert [(m.source, m.target) for m in plan.ready] == [("issues/issue-5-6-plan.md", "issues/5-6/plan.md")]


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


# --- 人に聞く一覧と回答（Task 7。決定 5） ------------------------------------------------------------


@pytest.mark.parametrize("path", ["issues/7/design.md", "issues/issue-7-design.md", "issues/4061-4062/plan.md", "issues/7/sub/memo.md"])
def test_candidate_condition_of_an_issue_document_always_looks_at_the_issue(path: str) -> None:
    assert decide.candidate_condition(path) == "closed_with_destination"


@pytest.mark.parametrize("path", ["issues/ai-dev-guideline/x.md", "issues/execution-plan-issue-1574.md", "issues/README.md"])
def test_candidate_condition_without_an_issue_number_looks_only_at_the_destination(path: str) -> None:
    assert decide.candidate_condition(path) == "destination_only"


_KEY = ("o/r", "/w/a", "cleanup", "issues/7/memo.md", "ab" * 32)


def test_refusal_key_matches_the_same_tuple_and_secret_only() -> None:
    key = decide.refusal_key(b"s" * 32, *_KEY)
    assert decide.refusal_found({key}, decide.refusal_key(b"s" * 32, *_KEY))
    other_root = decide.refusal_key(b"s" * 32, "o/r", "/w/b", *_KEY[2:])
    assert not decide.refusal_found({key}, other_root)  # 別の作業場所の同じファイルに当てない
    assert not decide.refusal_found({key}, decide.refusal_key(b"s" * 32, *_KEY[:4], "cd" * 32))  # 中身が変われば聞き直す
    assert not decide.refusal_found({key}, decide.refusal_key(b"t" * 32, *_KEY))  # 秘密の値が変われば聞き直す


def test_refusal_key_does_not_show_the_path_and_cannot_be_rebuilt_without_the_secret() -> None:
    key = decide.refusal_key(b"s" * 32, *_KEY)
    assert "issues" not in key and "memo" not in key and "/w/a" not in key
    assert key != decide.refusal_key(b"", *_KEY)


def test_refusal_key_does_not_confuse_fields_that_share_a_separator() -> None:
    a = decide.refusal_key(b"s", "o/r", "/w/a", "cleanup", "x\0y", "z")
    b = decide.refusal_key(b"s", "o/r", "/w/a", "cleanup", "x", "y\0z")
    assert a != b


def _answer(
    seq: int, value: str = "approved", *, via: str | None = "chat", answer_id: str | None = None, sha: str = "h", by: str = "u"
) -> decide.Answer:
    return decide.Answer(list_id="L", list_sha256=sha, value=value, by=by, via=via, answer_id=answer_id, seq=seq)


def test_approval_is_the_latest_answer_with_a_route_for_the_same_list_file() -> None:
    got = decide.latest_approval([_answer(1, via="lane", answer_id="q1")], "L", "h")
    assert got is not None and got.seq == 1


def test_approval_is_overturned_by_a_later_refusal() -> None:
    assert decide.latest_approval([_answer(1), _answer(2, "refused")], "L", "h") is None


def test_approval_needs_a_route_even_when_the_name_says_human() -> None:
    assert decide.latest_approval([_answer(1, via=None, by="human")], "L", "h") is None
    assert decide.latest_approval([_answer(1, via="human", by="human")], "L", "h") is None
    assert decide.latest_approval([_answer(1, via="lane")], "L", "h") is None  # lane は質問のリクエストの ID が必要


def test_approval_does_not_hold_after_the_list_file_was_rewritten() -> None:
    assert decide.latest_approval([_answer(1, sha="h")], "L", "rewritten") is None


def test_approval_ignores_answers_to_another_list() -> None:
    other = decide.Answer(list_id="M", list_sha256="h", value="approved", by="u", via="chat", answer_id=None, seq=1)
    assert decide.latest_approval([other], "L", "h") is None


def test_resent_finds_the_same_answer_on_the_same_route() -> None:
    first = _answer(1, via="lane", answer_id="q1")
    assert decide.resent([first], _answer(0, via="lane", answer_id="q1")) == first
    assert decide.resent([first], _answer(0, via="lane", answer_id="q2")) is None
    assert decide.resent([first], _answer(0, "refused", via="lane", answer_id="q1")) is None


def test_resent_original_approval_after_a_refusal_keeps_the_refusal_latest() -> None:
    answers = [_answer(1), _answer(2, "refused")]
    again = decide.resent(answers, _answer(0))
    assert again is not None and again.seq == 1
    assert decide.latest_approval(answers, "L", "h") is None


# --- 退避と完全な削除（#5300 の決定 5） ---------------------------------------------------------------

_A, _B = decide.FileId(1, 10, 1), decide.FileId(1, 11, 1)


@pytest.mark.parametrize(
    ("origin", "quarantine", "step"),
    [
        (_A, None, "move"),
        (None, _A, "verify"),
        (_A, _A, "preserve"),
        (_B, _A, "verify_keep_origin"),
        (None, None, "missing"),
    ],
)
def test_cleanup_resume_decides_from_the_two_names(origin: object, quarantine: object, step: str) -> None:
    assert decide.cleanup_resume(origin, quarantine) == step  # type: ignore[arg-type]


def _qrow(index: int, state: str, purge_name: str | None = None) -> decide.QuarantineRow:
    return decide.QuarantineRow(index=index, path=f"issues/7/{index}.md", sha256="s", state=state, purge_name=purge_name)


def _approval() -> decide.Answer:
    return decide.Answer("L", "h", "approved", "u", "chat", None, 1)


def test_purge_rows_splits_verified_and_purging_rows_by_the_recheck() -> None:
    rows = [_qrow(0, "verified"), _qrow(1, "verified"), _qrow(2, "purging", ".purge-x"), _qrow(3, "verified")]
    plan = decide.purge_rows(rows, _approval(), {0: "ok", 1: "broken", 2: "ok", 3: "unknown"})
    assert ([r.index for r in plan.delete], [r.index for r in plan.held], [r.index for r in plan.unknown]) == ([0, 2], [1], [3])


def test_purge_rows_ignores_rows_without_approval_and_other_states() -> None:
    checked = dict.fromkeys(range(6), "ok")
    assert decide.purge_rows([_qrow(0, "verified")], None, checked) == decide.PurgePlan((), (), ())
    others = [_qrow(i, s) for i, s in enumerate(("pending", "preserved", "held", "restored", "missing", "purged"))]
    assert decide.purge_rows(others, _approval(), checked) == decide.PurgePlan((), (), ())


@pytest.mark.parametrize(
    ("journal", "quarantine", "purging", "step"),
    [
        ("done", _A, _B, "mark_purged"),
        ("planned", None, None, "unconfirmed"),
        ("planned", None, _A, "recheck"),
        (None, _A, None, "rename"),
        ("planned", _A, None, "rename"),
        (None, None, _A, "recheck"),
        (None, _A, _A, "preserve"),
        (None, _A, _B, "preserve"),
        (None, None, None, "missing"),
        ("unconfirmed", None, None, "unconfirmed"),
        ("missing", None, None, "missing"),
    ],
)
def test_purge_resume_reads_the_journal_first(journal: str | None, quarantine: object, purging: object, step: str) -> None:
    assert decide.purge_resume(journal, quarantine, purging) == step  # type: ignore[arg-type]


def test_list_disposal_removes_migration_lists_and_cleanup_lists_that_never_reached_purging() -> None:
    assert decide.list_disposal("migrate", [], set(), {}, recorded=False) == "remove"
    assert decide.list_disposal("settings", [], set(), {}, recorded=False) == "remove"
    assert decide.list_disposal("cleanup", [], set(), {}, recorded=False) == "remove"  # 未回答・拒否
    done = [_qrow(0, "restored"), _qrow(1, "missing")]
    assert decide.list_disposal("cleanup", done, set(), {}, recorded=False) == "remove"


def test_list_disposal_keeps_while_a_document_stays_in_quarantine_or_a_record_is_missing() -> None:
    purged = [_qrow(0, "purged", ".purge-a")]
    assert decide.list_disposal("cleanup", [_qrow(0, "preserved")], {0}, {}, recorded=True) == "keep"
    assert decide.list_disposal("cleanup", purged, set(), {}, recorded=True) == "keep"
    assert decide.list_disposal("cleanup", purged, set(), {0: "planned"}, recorded=True) == "keep"
    assert decide.list_disposal("cleanup", purged, set(), {0: "done"}, recorded=False) == "keep"
    assert decide.list_disposal("cleanup", purged, set(), {0: "done"}, recorded=True) == "remove"
    assert decide.list_disposal("cleanup", purged, set(), {0: "unconfirmed"}, recorded=True) == "remove"
    # 戻すと記録して、戻し終える前に止まった行（文書は退避先・戻す途中の名前・元のパスのどれか）
    restoring = dataclasses.replace(_qrow(0, "verified"), restore_id="r")
    assert decide.list_disposal("cleanup", [restoring], set(), {}, recorded=True) == "keep"
    restored = dataclasses.replace(_qrow(0, "restored"), restore_id="r")
    assert decide.list_disposal("cleanup", [restored], set(), {}, recorded=True) == "remove"


# --- 用語集の参照・設定の対象パス・相対リンクの書き換え（#5300 の Task 9） -------------------------------------


def test_new_globs_rewrites_only_the_globs_of_the_migration_table() -> None:
    paths = ["issues/*-requirements.md", "issues/*-design.md", "issues/*-design-decisions.md", "issues/*-design-detail.md", "docs/*.md"]
    assert decide.new_globs(paths) == [
        "issues/*/requirements.md",
        "issues/*/design.md",
        "issues/*/design-decisions.md",
        "issues/*/design-detail.md",
        "docs/*.md",
    ]


def test_new_globs_leaves_a_glob_the_user_wrote_even_when_it_is_old_form() -> None:
    assert decide.new_globs(["issues/issue-5-*.md", "issues/*-plan.md"]) == ["issues/issue-5-*.md", "issues/*-plan.md"]


def test_new_globs_make_a_new_form_requirements_document_visible_to_the_glossary_check() -> None:
    """受け入れ条件 5: 書き換えた後の対象パスが、新しい配置の要求仕様書・設計書・詳細設計書に当たり、旧い形の glob を残さない。"""
    import fnmatch

    old = ["issues/*-requirements.md", "issues/*-design.md", "issues/*-design-detail.md"]
    docs = ["issues/5300/requirements.md", "issues/5300/design.md", "issues/4061-4062/design-detail.md"]
    assert not any(fnmatch.fnmatch(d, g) for d in docs for g in old)
    assert all(any(fnmatch.fnmatch(d, g) for g in decide.new_globs(old)) for d in docs)
    assert decide.legacy_items((), (), None, decide.new_globs(old)) == []


_MOVED = decide.MovedFile("issues/issue-5-design.md", "issues/5/design.md", "a" * 64)


def test_ref_rewrites_rewrites_a_reference_whose_moved_file_is_the_same_document() -> None:
    refs = [GlossaryRef("語", "issues/issue-5-design.md"), GlossaryRef("別", "docs/x.md")]
    assert decide.ref_rewrites(refs, [_MOVED], {"issues/5/design.md": "a" * 64}) == {"語": "issues/5/design.md"}


def test_ref_rewrites_does_not_rewrite_when_only_the_new_path_exists() -> None:
    refs = [GlossaryRef("語", "issues/issue-5-design.md")]
    assert decide.ref_rewrites(refs, [], {"issues/5/design.md": "a" * 64}) == {}


def test_ref_rewrites_does_not_rewrite_when_the_contents_differ_from_the_record() -> None:
    refs = [GlossaryRef("語", "issues/issue-5-design.md")]
    assert decide.ref_rewrites(refs, [_MOVED], {"issues/5/design.md": "b" * 64}) == {}
    assert decide.ref_rewrites(refs, [_MOVED], {}) == {}


_EXISTING = frozenset(
    {
        "issues/README.md",
        "issues/issue-5-requirements.md",
        "issues/issue-5-design.md",
        "plugins/ndf/src/ndf/progress/requirements_stage.py",
        "docs/guide.md",
    }
)
_PAIRS = [("issues/issue-5-requirements.md", "issues/5/requirements.md"), ("issues/issue-5-design.md", "issues/5/design.md")]


def test_link_rewrites_keeps_links_of_a_moved_document_pointing_at_the_same_files() -> None:
    text = "[r](README.md) と [s](../plugins/ndf/src/ndf/progress/requirements_stage.py#L3) と [d](issue-5-design.md)\n"
    got = decide.link_rewrites({"issues/5/requirements.md": text}, _PAIRS, _EXISTING, code_lines=markdown.code_lines)
    assert got == {
        "issues/5/requirements.md": (
            "[r](../README.md) と [s](../../plugins/ndf/src/ndf/progress/requirements_stage.py#L3) と [d](design.md)\n"
        )
    }


def test_link_rewrites_points_links_of_other_documents_at_the_new_path() -> None:
    text = "[req](../issues/issue-5-requirements.md)\n[ref]: ../issues/issue-5-design.md\n"
    got = decide.link_rewrites(
        {"docs/guide.md": text, "issues/README.md": "[x](issue-5-design.md)\n"}, _PAIRS, _EXISTING, code_lines=markdown.code_lines
    )
    assert got == {
        "docs/guide.md": "[req](../issues/5/requirements.md)\n[ref]: ../issues/5/design.md\n",
        "issues/README.md": "[x](5/design.md)\n",
    }


def test_link_rewrites_leaves_urls_anchors_broken_links_and_code() -> None:
    text = (
        "[u](https://example.com/issue-5-design.md) [a](#用語) [b](issue-404-design.md) [m](mailto:x@y)\n"
        "`[c](issue-5-design.md)`\n```\n[f](issue-5-design.md)\n```\n\n    [i](issue-5-design.md)\n"
    )
    assert decide.link_rewrites({"issues/README.md": text}, _PAIRS, _EXISTING, code_lines=markdown.code_lines) == {}


def test_link_rewrites_records_only_the_targets_of_links_it_rewrote_outside_code() -> None:
    """本文とコードブロックの両方にリンクがある文書では、コードブロックの中にだけある指し先を書き換えた先に数えない（PR 5403 の r1-16）。"""
    text = "[d](issue-5-design.md)\n```\n[r](issue-5-requirements.md)\n```\n"
    pointed: dict[str, set[str]] = {}
    got = decide.link_rewrites({"issues/README.md": text}, _PAIRS, _EXISTING, code_lines=markdown.code_lines, pointed=pointed)
    assert got == {"issues/README.md": "[d](5/design.md)\n```\n[r](issue-5-requirements.md)\n```\n"}
    assert pointed == {"issues/README.md": {"issues/5/design.md"}}


def test_link_rewrites_follows_angle_bracket_and_percent_encoded_destinations() -> None:
    """空白を含むファイル名へのリンク（山括弧で囲む形とパーセントエンコーディングの形）も、書き方を保って直す。"""
    pairs = [("issues/issue-5-a b-design.md", "issues/5/a b-design.md")]
    existing = frozenset({"issues/issue-5-a b-design.md", "docs/guide.md"})
    text = "[x](<../issues/issue-5-a b-design.md>) [y](../issues/issue-5-a%20b-design.md#用語)\n"
    got = decide.link_rewrites({"docs/guide.md": text}, pairs, existing, code_lines=markdown.code_lines)
    assert got == {"docs/guide.md": "[x](<../issues/5/a b-design.md>) [y](../issues/5/a%20b-design.md#用語)\n"}


def test_link_targets_finds_reference_definitions_after_a_lone_cr_as_the_rewrite_does() -> None:
    text = "# 実装計画\r[設計]: ../docs/design.md\r[x](../README.md)\r"
    assert decide.link_targets("issues/issue-3-plan.md", text) == {"docs/design.md", "README.md"}


def test_link_rewrites_returns_nothing_without_pairs() -> None:
    assert decide.link_rewrites({"docs/guide.md": "[x](../README.md)\n"}, [], _EXISTING, code_lines=markdown.code_lines) == {}
