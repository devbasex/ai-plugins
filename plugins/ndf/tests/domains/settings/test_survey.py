"""設定の調べ（#7909）: 渡した定義・値・記録・事実から、設定の不備・食い違い・前提の変化を見つける。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from ndf import contracts
from ndf.core import setting_decisions as core
from ndf.core import settings, upgrades
from ndf.core.setting_digest import definition_digest
from ndf.domains.project import phase_facts as pf
from ndf.domains.settings import survey as sv

TABLE = contracts.load_json(sv.TABLE)
RULES = {rule["id"]: rule for rule in TABLE["mismatches"]}
PLAIN, CAPACITY, PHASE = "queue.debt_days", "backlog.capacity", "project.phase"
# GitHub の事実は数、ファイルの事実は種類 → 始めのファイル
NOTHING = {
    **{name: pf.Fact(0) for name in (*pf.TRACES, pf.OUTSIDE_USERS)},
    **{name: pf.Fact({}) for name in pf.FOR_SETTINGS},
}
UNREAD = {name: pf.Fact(why="読めない") for name in NOTHING}


def now(key: str, *value: Any) -> core.Now:
    """キーの今の値（渡さなければ既定のまま）。"""
    found = settings.definition(key)
    seen = core.Value(True, value[0]) if value else core.Value(False, settings.default_of(found))
    return core.Now(seen, definition_digest(found), bool(value) and bool(core.value_errors(value[0], found)))


def decided(at: core.Now, **premises: Any) -> dict[str, Any]:
    """今の値 `at` に決めた記録。"""
    return {
        "set": at.value.set,
        "value": at.value.value,
        "by": {"kind": core.AI, "name": "ndf run"},
        "reason": "根拠",
        "at": "2027-01-10T03:00:00+00:00",
        "ndf_version": "13.0.0",
        "definition": at.definition,
        "premises": premises,
    }


def found_in(given: sv.Given, *kinds: str) -> list[sv.Finding]:
    return [one for one in sv.survey_settings(given) if one.kind in kinds]


# --- 表 ---


def test_table_fits_schema_and_names_known_keys_and_facts() -> None:
    assert contracts.schema_errors(TABLE, contracts.schema_path("setting-mismatches")) == []
    named = {*TABLE["matched_paths"], *TABLE["repos"], *(key for rule in RULES.values() for key in rule["keys"])}
    assert named <= settings.definitions().keys()
    assert {name for rule in RULES.values() for name in rule["facts"]} <= TABLE["facts"].keys()
    assert {fact for source in TABLE["facts"].values() for fact in source["from"]} == NOTHING.keys()


# --- 途中で終わった設定・古いキー・新しいキー・値の誤り ---


def test_key_without_decision_is_undecided_and_decided_key_is_not() -> None:
    values = {PLAIN: now(PLAIN), CAPACITY: now(CAPACITY, 20), "project.analysis": now("project.analysis")}
    given = sv.Given(now=values, rows={CAPACITY: decided(values[CAPACITY])})
    assert [(one.kind, one.keys) for one in sv.survey_settings(given)] == [(sv.UNDECIDED, (PLAIN,))]


def test_key_declined_by_an_upgrade_item_is_not_undecided() -> None:
    assert sv.survey_settings(sv.Given(now={PLAIN: now(PLAIN)}, elsewhere={PLAIN: {"reason": "使わない"}})) == []


def test_open_upgrade_item_is_unfinished() -> None:
    item = next(i for i in upgrades.all_items() if i.id == "worktree-deps")
    (one,) = found_in(sv.Given(now={}, open_items=[item]), sv.UNFINISHED)
    assert set(one.keys) == set(item.keys)


def test_question_with_only_some_keys_decided_is_unfinished() -> None:
    values = {PLAIN: now(PLAIN), CAPACITY: now(CAPACITY, 20), PHASE: now(PHASE)}
    questions = {"pace": [PLAIN, CAPACITY], "purpose": [PHASE]}
    given = sv.Given(now=values, rows={CAPACITY: decided(values[CAPACITY])}, questions=questions)
    half, new = sv.survey_settings(given)
    assert [(one.kind, one.keys) for one in (half, new)] == [(sv.UNFINISHED, (PLAIN,)), (sv.UNDECIDED, (PHASE,))]
    assert [trace.value for trace in half.evidence] == [[CAPACITY]]


def test_current_unfinished_items_and_questions_come_before_undecided_keys() -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    values = {PLAIN: now(PLAIN), CAPACITY: now(CAPACITY, 20), PHASE: now(PHASE)}
    item = next(i for i in upgrades.all_items() if i.id == "worktree-deps")
    questions = {"done": [CAPACITY], "pace": [PLAIN, CAPACITY], "none": []}
    given = sv.Given(now=values, rows={CAPACITY: decided(values[CAPACITY])}, questions=questions, open_items=[item])
    assert [(one.kind, one.keys, one.text) for one in sv.survey_settings(given)] == [
        (sv.UNFINISHED, tuple(item.keys), f"対応の項目 worktree-deps が残っている: {item.gain}"),
        (sv.UNFINISHED, (PLAIN,), "同じ質問（pace）のキーの一部だけを決めてある"),
        (sv.UNDECIDED, (PHASE,), f"{PHASE} をまだ決めていない"),
    ]


def test_missing_required_item_is_unfinished() -> None:
    steps = [{"name": "作る", "stage": "production"}]
    given = sv.Given(now={"release.steps": now("release.steps", steps)}, files={"release.json": {"steps": steps}})
    found = found_in(given, sv.UNFINISHED, sv.INVALID)
    assert {(one.kind, one.keys, one.evidence[0].name) for one in found} == {
        (sv.UNFINISHED, ("release.version",), "release.version"),
        (sv.UNFINISHED, ("release.steps",), "release.steps.0.command"),
    }


def test_renamed_gone_and_unknown_keys_in_repo_files_are_told_apart() -> None:
    files = {
        "release.json": {"version": 1, "changelog": "CHANGELOG.md"},
        "review.json": {"version": 1, "limits": {"rounds": 3}},
        "backlog.json": {"version": 1, "capasity": 20},
    }
    found = found_in(sv.Given(now={}, files=files), sv.OLD_KEY, sv.GONE_KEY, sv.UNKNOWN_KEY)
    assert {(one.kind, one.keys[0], one.evidence[0].where) for one in found if "limits." not in one.keys[0]} == {
        (sv.OLD_KEY, "release.changelog", ".ndf/release.json"),
        (sv.GONE_KEY, "review.limits", ".ndf/review.json"),
        (sv.UNKNOWN_KEY, "backlog.capasity", ".ndf/backlog.json"),
    }


def test_gone_and_unknown_keys_of_the_pc_are_found() -> None:
    gone = settings.gone_keys()["queue.history_days"]
    given = sv.Given(
        now={},
        gone=[settings.GoneValue(gone, settings.Written(scope, 3, "user.json"), None) for scope in (settings.USER, settings.REPO)],
        unknown=[settings.Unused(settings.Written(settings.PC, "queue.nope", "pc.json"), settings.UNKNOWN)],
    )
    assert [(one.kind, one.keys) for one in sv.survey_settings(given)] == [
        (sv.GONE_KEY, ("queue.history_days",)),
        (sv.UNKNOWN_KEY, ("queue.nope",)),
    ]


@pytest.mark.parametrize("files", [{"backlog.json": {"version": 1, "capacity": "多い"}}, {}], ids=["repo-file", "elsewhere"])
def test_value_against_schema_is_invalid_once(files: Mapping[str, Any]) -> None:
    (one,) = found_in(sv.Given(now={CAPACITY: now(CAPACITY, "多い")}, files=files), sv.INVALID)
    assert one.keys == (CAPACITY,)


def test_path_without_file_is_invalid_and_unread_files_are_not_judged() -> None:
    patterns = ["src/auth/**", "src/gone/**", "**/.env*", "!src/x"]
    values = {"run.review_paths": now("run.review_paths", patterns)}
    (one,) = found_in(sv.Given(now=values, tracked=["src/auth/login.py"]), sv.INVALID)
    assert one.evidence[0].value == "src/gone/**"
    assert found_in(sv.Given(now=values, tracked=None), sv.INVALID) == []


@pytest.mark.parametrize(("exists", "count"), [(True, 0), (False, 1), (None, 0)])
def test_only_repo_known_to_be_missing_is_invalid(exists: bool | None, count: int) -> None:
    values = {"queue.sub_patrols": now("queue.sub_patrols", {"o/r": "same_as_main"})}
    assert len(found_in(sv.Given(now=values, repo_exists=lambda name: exists), sv.INVALID)) == count


# --- 開発の状況との食い違い ---

CASES = [(rule["id"], fact) for rule in RULES.values() for name in rule["facts"] for fact in TABLE["facts"][name]["from"]]


def _against(rule: str, facts: Mapping[str, pf.Fact], **rows: Any) -> sv.Given:
    """規則 `rule` の値の条件に当たる設定と、事実。"""
    when = RULES[rule]["when"]
    return sv.Given(now={key: now(key, *([when["value"]] if "value" in when else [])) for key in RULES[rule]["keys"]}, facts=facts, **rows)


@pytest.mark.parametrize(("rule", "fact"), CASES)
def test_mismatch_is_found_with_evidence_even_if_other_facts_are_unread(rule: str, fact: str) -> None:
    by_kind = fact in pf.FOR_SETTINGS
    trace = pf.Fact({"kind": "a/file"}) if by_kind else pf.Fact(2)
    (one,) = found_in(_against(rule, {**UNREAD, fact: trace}), sv.MISMATCH)
    assert one.keys == tuple(RULES[rule]["keys"])
    where = "a/file" if by_kind else next(s["from"][fact] for s in TABLE["facts"].values() if fact in s["from"])
    assert [(seen.value, seen.where) for seen in one.evidence] == [("kind" if by_kind else sv.SOME, where)]


@pytest.mark.parametrize("rule", RULES)
@pytest.mark.parametrize("facts", [NOTHING, UNREAD, {}], ids=["none", "unread", "not-given"])
def test_no_mismatch_without_a_trace_or_when_unread(rule: str, facts: Mapping[str, pf.Fact]) -> None:
    assert found_in(_against(rule, facts), sv.MISMATCH) == []


def test_no_mismatch_when_the_setting_matches_the_work() -> None:
    given = sv.Given(now={PHASE: now(PHASE, "early")}, facts={**NOTHING, pf.RELEASES: pf.Fact(3)})
    assert found_in(given, sv.MISMATCH) == []


def test_mismatch_known_when_decided_is_not_repeated_but_a_new_trace_is() -> None:
    facts = {**NOTHING, pf.RELEASES: pf.Fact(3)}
    rows = {PHASE: decided(now(PHASE, "initial"), release=sv.SOME)}
    assert found_in(_against("phase-initial", facts, rows=rows), sv.MISMATCH) == []
    (one,) = found_in(_against("phase-initial", {**facts, pf.OUTSIDE_USERS: pf.Fact(1)}, rows=rows), sv.MISMATCH)
    assert [trace.where for trace in one.evidence] == ["GitHub の Issue と PR を書いた人"]


def test_current_mismatch_names_only_keys_decided_without_knowing_the_trace() -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    facts = {**NOTHING, pf.LOCK_FILES: pf.Fact({"uv": "uv.lock", "npm": "package-lock.json"})}
    keys = RULES["no-worktree-deps"]["keys"]
    rows = {key: decided(now(key), locks=["npm", "uv"]) for key in keys[:2]} | {keys[2]: decided(now(keys[2]), locks=["uv"])}
    (one,) = found_in(_against("no-worktree-deps", facts, rows=rows), sv.MISMATCH)
    assert (one.keys, [(seen.value, seen.where) for seen in one.evidence]) == (
        tuple(keys[2:]),
        [("uv", "uv.lock"), ("npm", "package-lock.json")],
    )


def test_current_rule_is_skipped_unless_every_key_is_given_and_meets_the_condition() -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    facts = {**NOTHING, pf.LOCK_FILES: pf.Fact({"uv": "uv.lock"})}
    given = _against("no-worktree-deps", facts)
    last = RULES["no-worktree-deps"]["keys"][-1]
    assert found_in(sv.Given(now={k: v for k, v in given.now.items() if k != last}, facts=facts), sv.MISMATCH) == []
    assert found_in(sv.Given(now={**given.now, last: now(last, ["--all-extras"])}, facts=facts), sv.MISMATCH) == []


# --- 前提の変化 ---

BY_PHASE = "queue.discover_below"
PYTHON_TESTS = {pf.TEST_FILES: pf.Fact({"python": "tests/test_a.py"})}


@pytest.mark.parametrize(
    ("changed", "phase", "reviewed"),
    [
        ({}, "initial", set()),
        ({pf.RELEASES: pf.Fact(1)}, "initial", {PLAIN}),
        ({pf.TEST_FILES: pf.Fact({"go": "a_test.go", "python": "tests/test_a.py"})}, "initial", {CAPACITY}),
        ({}, "early", {BY_PHASE}),
        ({pf.TEST_FILES: pf.Fact({"python": "tests/test_b.py"})}, "initial", set()),
        ({pf.RELEASES: pf.Fact(why="読めない"), pf.TEST_FILES: pf.Fact(why="読めない")}, "initial", set()),
    ],
    ids=["same", "release", "tests", "setting", "same-kind", "unread"],
)
def test_only_the_key_whose_premise_changed_is_reviewed(changed: dict[str, pf.Fact], phase: str, reviewed: set[str]) -> None:
    values = {PLAIN: now(PLAIN), CAPACITY: now(CAPACITY, 20), BY_PHASE: now(BY_PHASE), PHASE: now(PHASE, phase)}
    rows = {
        PLAIN: decided(values[PLAIN], release=sv.NONE),
        CAPACITY: decided(values[CAPACITY], tests=["python"]),
        BY_PHASE: decided(values[BY_PHASE], **{f"{core.SETTING_PREMISE}{PHASE}": "initial"}),
        PHASE: decided(values[PHASE]),
    }
    given = sv.Given(now=values, rows=rows, facts={**NOTHING, **PYTHON_TESTS, **changed})
    assert {key for one in found_in(given, *(set(sv.KINDS) - {sv.MISMATCH})) for key in one.keys} == reviewed
    assert {one.kind for one in sv.survey_settings(given)} <= {sv.REVIEW, sv.MISMATCH}


def test_premise_keeps_only_a_coarse_level() -> None:
    few = {pf.RELEASES: pf.Fact(1), pf.TAGS: pf.Fact(0)}
    many = {pf.RELEASES: pf.Fact(9), pf.TAGS: pf.Fact(9)}
    assert sv.premise_values(few) == sv.premise_values(many) == {"release": sv.SOME}
    assert sv.premise_values({pf.RELEASES: pf.Fact(0), pf.TAGS: pf.Fact(why="読めない")}) == {}


def test_changed_definition_is_reviewed() -> None:
    row = {**decided(now(PLAIN)), "definition": "0" * 12}
    (one,) = sv.survey_settings(sv.Given(now={PLAIN: now(PLAIN)}, rows={PLAIN: row}))
    assert (one.kind, one.keys, [trace.value for trace in one.evidence]) == (sv.REVIEW, (PLAIN,), ["0" * 12])


# --- 記録と値の違い ---


def test_value_changed_without_a_record_is_found_with_both_values() -> None:
    values = {CAPACITY: now(CAPACITY, 30), PLAIN: now(PLAIN)}
    given = sv.Given(now=values, rows={CAPACITY: decided(now(CAPACITY, 20)), PLAIN: decided(values[PLAIN])})
    (one,) = sv.survey_settings(given)
    assert (one.kind, one.keys, [trace.value for trace in one.evidence]) == (sv.UNRECORDED, (CAPACITY,), [20, 30])
