"""再開の比較・作業場所の合わせ方・記録の組と退避の参照の分類（`resume_decide`。#4879）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import pytest

from ndf.core.converge import worktree
from ndf.domains.crossrefactor import resume_decide
from ndf.domains.crossrefactor.resume_decide import Facts, Move, Resume

VALUES: dict[str, Any] = {
    "branch": "feature/x",
    "base": "main",
    "scope": (),
    "symbols": ("a.py:f",),
    "participants": ("codex", "kiro"),
    "max_fix": 2,
    "budget": 30,
    "candidates": "候補の本文",
    "required": ("test", "lint"),
    "ci_test": ("test",),
    "local_test": False,
}
GATE_CHANGES = {"required": ("test",), "ci_test": (), "local_test": True}


def _identity(**changed: Any) -> dict[str, Any]:
    return resume_decide.rerun_identity({**VALUES, **changed})


def _saved(**changed: Any) -> dict[str, Any]:
    """状態ファイルから読み直した記録（JSON を 1 度通す）。"""
    return json.loads(json.dumps(_identity(**changed)))


@pytest.mark.parametrize("finished", [True, False])
def test_the_same_arguments_match_the_record_read_back_from_the_state_file(finished: bool) -> None:
    assert resume_decide.rerun_mismatches(_saved(), _identity(), finished=finished) == ()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("branch", "feature/y"),
        ("base", "develop"),
        ("scope", ("src/a.py",)),
        ("symbols", ()),
        ("participants", ("codex",)),
        ("max_fix", 3),
        ("budget", 60),
        ("candidates", "別の候補"),
    ],
)
def test_a_changed_argument_is_named_whether_the_run_finished_or_not(key: str, value: Any) -> None:
    for finished in (True, False):
        assert resume_decide.rerun_mismatches(_saved(), _identity(**{key: value}), finished=finished) == (key,)


def test_gate_arguments_are_compared_only_with_a_finished_run() -> None:
    assert resume_decide.rerun_mismatches(_saved(), _identity(**GATE_CHANGES), finished=False) == ()
    assert set(resume_decide.rerun_mismatches(_saved(), _identity(**GATE_CHANGES), finished=True)) == set(GATE_CHANGES)


def test_a_key_missing_from_the_record_is_a_difference() -> None:
    saved = _saved()
    del saved["budget"]
    assert resume_decide.rerun_mismatches(saved, _identity(), finished=False) == ("budget",)


@pytest.mark.parametrize(("recorded", "current"), [("main", "origin/main"), ("origin/main", "main")])
def test_two_spellings_of_one_base_branch_match(recorded: str, current: str) -> None:
    saved, now = (_identity(base=worktree.base_branch(b, "origin")) for b in (recorded, current))
    assert resume_decide.rerun_mismatches(saved, now, finished=True) == ()


# 前のバージョンが `VALUES` と同じ引数で保存した並び（`--scope a.py` を渡した起動）
LEGACY_TAIL = ["--symbols", "a.py:f", "--participants", "codex", "kiro", "--max-fix", "2", "--budget-minutes", "30"]
LEGACY_TAIL += ["--candidates-sha256", _identity()["candidates"]]
LEGACY_ARGS = ["origin/main", "a.py", "--required", "test", "lint", "--ci-test", "test", *LEGACY_TAIL]


def _migrated(state: dict[str, Any], *, scope_given: bool = True) -> dict[str, Any]:
    return resume_decide.migrate_state({"branch": "feature/x", **state}, base="main", scope_given=scope_given, head="h")


@pytest.mark.parametrize(("scope_given", "scope"), [(True, ("a.py",)), (False, ())])
def test_a_record_of_the_previous_version_matches_the_same_arguments(scope_given: bool, scope: tuple[str, ...]) -> None:
    got = _migrated({"args": LEGACY_ARGS, "done": {"head": "h", "args": LEGACY_ARGS}}, scope_given=scope_given)
    assert got["identity"] == got["done"]["identity"] == _identity(scope=scope)
    assert "args" not in got and "args" not in got["done"]


def test_a_record_of_the_previous_version_still_names_a_changed_argument() -> None:
    got = _migrated({"args": LEGACY_ARGS})["identity"]
    assert resume_decide.rerun_mismatches(got, _identity(scope=("b.py",), budget=60), finished=False) == ("scope", "budget")


def test_a_record_of_the_previous_local_path_matches_the_same_arguments() -> None:
    got = _migrated({"args": ["main", "a.py", "--local-test", *LEGACY_TAIL]})["identity"]
    assert got == _identity(scope=("a.py",), required=(), ci_test=(), local_test=True)


@pytest.mark.parametrize(
    ("state", "start_head", "running"),
    [
        pytest.param({}, "h", None, id="項目を始めていない"),
        pytest.param({"items": [{"status": "adopted", "start": "s1"}, {"status": "open"}]}, "s1", None, id="終えた項目だけ"),
        pytest.param({"items": [{"status": "adopted", "start": "s1"}, {"status": "open", "start": "s2"}]}, "s1", "s2", id="項目の途中"),
        pytest.param({"items": [{"status": "adopted", "start": "s1"}], "onto": "o"}, "o", None, id="手元の経路の載せ直しの後"),
    ],
)
def test_migrated_state_resumes_from_where_the_previous_version_stopped(state: dict[str, Any], start_head: str, running: Any) -> None:
    got = _migrated({"args": LEGACY_ARGS, **state})
    assert got["start_head"] == start_head and "segments" not in got
    assert (got["running"]["start"] if "running" in got else None) == running


def test_a_state_in_the_current_form_is_not_migrated() -> None:
    state = {"branch": "feature/x", "identity": _saved(), "start_head": "s", "done": {"identity": _saved()}}
    assert _migrated(state) == state


def test_identity_holds_the_digest_of_candidates_and_drops_values_that_do_not_change_the_result() -> None:
    got = _identity(safety_net_minutes=5, pushed_out="/tmp/sha", derived_scope=["src/a.py"])
    assert got == _identity() and set(got) == set(VALUES)
    assert "候補の本文" not in json.dumps(got, ensure_ascii=False) and len(got["candidates"]) == 64
    assert _identity(candidates="")["candidates"] == ""


def test_done_args_do_not_depend_on_the_order_of_keys() -> None:
    identity = _identity()
    got = resume_decide.done_args(identity)
    assert got == resume_decide.done_args(dict(reversed(list(_saved().items()))))
    assert got != resume_decide.done_args(_identity(budget=60))
    assert "max_fix=2" in got and 'base="main"' in got


def _facts(**changed: Any) -> Facts:
    """状態も作業場所の変更も無い（`DISCARD` になる）事実から、`changed` だけを変えたもの。"""
    nothing: dict[str, Any] = {
        "in_progress": None,
        "dirty": False,
        "running_start": None,
        "reverting": False,
        "merging": False,
        "start_is_ancestor": False,
        "merged_before_start": False,
    }
    return Facts(**{**nothing, **changed})


# 各行の事実に、後の行の条件も足してある。上の行が先に当たることも合わせて確かめる
@pytest.mark.parametrize(
    ("facts", "want"),
    [
        pytest.param(_facts(in_progress="MERGE_HEAD", merging=True, start_is_ancestor=True), Resume(Move.STOP), id="解き終えていない操作"),
        pytest.param(_facts(dirty=True, reverting=True, start_is_ancestor=True), Resume(Move.STOP), id="人の未コミットの変更"),
        pytest.param(
            _facts(dirty=True, running_start="s1", reverting=True, merging=True, start_is_ancestor=True),
            Resume(Move.REVERT, "s1", save_changes=True),
            id="打ち消しの途中",
        ),
        pytest.param(_facts(merging=True, start_is_ancestor=True), Resume(Move.MERGE), id="マージの途中"),
        pytest.param(_facts(start_is_ancestor=True), Resume(Move.CONTINUE), id="開始時の先頭が祖先"),
        pytest.param(_facts(merged_before_start=True), Resume(Move.CONTINUE), id="開始のマージを送る前の停止"),
        pytest.param(_facts(), Resume(Move.DISCARD), id="状態が無いか履歴の書き換え"),
    ],
)
def test_decide_workspace_takes_the_first_matching_row(facts: Facts, want: Resume) -> None:
    assert resume_decide.decide_workspace(facts) == want


@pytest.mark.parametrize("dirty", [True, False])
def test_changes_left_after_an_interrupted_agent_are_saved_before_restoring(dirty: bool) -> None:
    got = resume_decide.decide_workspace(_facts(dirty=dirty, running_start="s1", start_is_ancestor=True))
    assert got == Resume(Move.CONTINUE, "s1", save_changes=dirty)


def test_an_unfinished_operation_stops_even_while_an_agent_was_running() -> None:
    assert resume_decide.decide_workspace(_facts(in_progress="REVERT_HEAD", running_start="s1")).move is Move.STOP


def test_add_segment_appends_a_range_and_ignores_an_empty_one() -> None:
    first = resume_decide.add_segment([], "item", "I-001", "a", "b")
    assert first == [{"kind": "item", "item": "I-001", "start": "a", "end": "b", "reverted": False}]
    both = resume_decide.add_segment(first, "final-fix", None, "b", "c")
    assert [s["end"] for s in both] == ["b", "c"] and len(first) == 1
    assert resume_decide.add_segment(both, "item", "I-002", "c", "c") == both


def test_kept_segments_drop_ranges_whose_end_is_gone() -> None:
    segments = resume_decide.add_segment(resume_decide.add_segment([], "item", "I-001", "a", "b"), "item", "I-002", "b", "c")
    assert [s["item"] for s in resume_decide.kept_segments(segments, {"a", "b"})] == ["I-001"]


def test_own_commits_exclude_commits_people_made() -> None:
    merges = [
        {"source": "base", "commit": "b1", "merge": "m1", "by": "ndf"},
        {"source": "base", "commit": "b2", "merge": "m2", "by": "human"},
        # 早送りはマージのコミットを作らないので、`merge` は相手側のコミットそのもの
        {"source": "pr_head", "commit": "p1", "merge": "p1", "by": "ndf"},
    ]
    assert resume_decide.segment_own_commits({"s1", "h1"}, merges, {"h1"}) == {"s1", "m1"}


def test_ref_name_separates_refs_that_hold_someone_elses_commit() -> None:
    assert resume_decide.ref_name(12, ["a", "b"], {"a", "b", "c"}, "T") == "refs/ndf/refactor/pr12/own/T"
    assert resume_decide.ref_name(12, ["a", "x"], {"a", "b"}, "T") == "refs/ndf/refactor/pr12/other/T"


SAVED_AT = datetime(2026, 12, 1, 3, 4, 5, 250000, tzinfo=timezone.utc)
KEEP_SECONDS = 100.0


def _ref(own: bool) -> str:
    return resume_decide.ref_name(12, ["a"], {"a"} if own else set(), SAVED_AT.strftime(resume_decide.STAMP))


@pytest.mark.parametrize(
    ("name", "contained", "age", "want"),
    [
        pytest.param(_ref(own=True), True, 0.0, "delete", id="含まれる own はすぐ消す"),
        pytest.param(_ref(own=False), True, 0.0, "delete", id="含まれる other もすぐ消す"),
        pytest.param(_ref(own=True), False, KEEP_SECONDS, "keep", id="own は期限ちょうどなら残す"),
        pytest.param(_ref(own=True), False, KEEP_SECONDS + 1, "delete", id="own は期限を過ぎたら消す"),
        pytest.param(_ref(own=False), False, KEEP_SECONDS + 1, "keep", id="other は期限を過ぎても残す"),
        pytest.param("refs/ndf/refactor/pr12/own/unknown", False, KEEP_SECONDS + 1, "keep", id="時刻の読めない own は残す"),
    ],
)
def test_ref_action(name: str, contained: bool, age: float, want: str) -> None:
    assert resume_decide.ref_action(name, contained, SAVED_AT.timestamp() + age, KEEP_SECONDS) == want
