"""当たらない判定（`exempted`）の突き合わせ `judge_exemptions` と、文に組む `exempt_lines`（#5037 の条件 14）。"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.progress import model
from ndf.progress.gate.checks import ExemptBasis, ExemptEnv, judge_exemptions

COMMIT = "c" * 40
BASIS = ExemptBasis(
    commit=COMMIT,
    environments=(ExemptEnv("dev.internal.example.test", 2, True), ExemptEnv("old", 1, False), ExemptEnv("stg", 1, True)),
)
GOOD = {
    "item": "C4",
    "environment": "dev.internal.example.test",
    "target": 1,
    "operation": "delete",
    "matched_by": "host",
    "restore": "regenerate",
}
MATCHED = {
    "item": "C4",
    "environment": 0,
    "target": 1,
    "operation": "delete",
    "matched_by": "host",
    "restore": "regenerate",
    "matched": True,
}


def test_a_row_meeting_every_condition_becomes_a_numbered_row() -> None:
    assert judge_exemptions([GOOD], BASIS) == [MATCHED]


def test_the_environment_number_is_the_position_in_the_definition() -> None:
    assert judge_exemptions([{**GOOD, "environment": "stg", "target": 0}], BASIS)[0]["environment"] == 2


def test_an_empty_array_gives_no_rows() -> None:
    assert judge_exemptions([], BASIS) == []


def test_the_last_target_is_accepted() -> None:
    assert judge_exemptions([{**GOOD, "target": 1}], BASIS)[0]["matched"] is True


@pytest.mark.parametrize(
    "change",
    [
        {"item": "C5"},
        {"item": "P1"},
        {"environment": "nope"},
        {"environment": "old"},
        {"target": 2},
        {"target": -1},
        {"target": True},
        {"target": "1"},
        {"operation": "secret_use"},
        {"matched_by": "guess"},
        {"restore": "pray"},
        {"extra": "x"},
    ],
)
def test_a_row_failing_a_condition_is_unmatched(change: dict[str, Any]) -> None:
    out = judge_exemptions([{**GOOD, **change}], BASIS)
    assert len(out) == 1
    assert out[0]["matched"] is False
    assert set(out[0]) == {"item", "matched"}


def test_a_row_missing_a_field_is_unmatched() -> None:
    assert judge_exemptions([{k: v for k, v in GOOD.items() if k != "restore"}], BASIS)[0]["matched"] is False


def test_the_item_is_kept_only_in_the_c1_to_c4_form() -> None:
    assert judge_exemptions([{**GOOD, "item": "C5"}], BASIS) == [{"item": "", "matched": False}]
    assert judge_exemptions([{**GOOD, "operation": "data_change"}], BASIS) == [{"item": "C4", "matched": False}]


@pytest.mark.parametrize("raw", ["x", None, {"item": "C4"}, ["text"], [None]])
def test_a_value_that_is_not_an_array_of_objects_is_unmatched(raw: object) -> None:
    out = judge_exemptions(raw, BASIS)
    assert out == [{"item": "", "matched": False}]


def test_every_row_is_unmatched_without_a_definition() -> None:
    assert judge_exemptions([GOOD], None) == [{"item": "C4", "matched": False}]


def test_the_input_is_not_changed_and_secret_looking_values_do_not_come_back() -> None:
    secret = "AKIA-not-a-real-key.internal.example.test"
    raw = [{**GOOD, "environment": secret, "reason": secret, "operation": secret}]
    before = repr(raw)
    out = judge_exemptions(raw, BASIS)
    assert repr(raw) == before
    assert secret not in repr(out)


def test_each_operation_belongs_to_one_item() -> None:
    for item, operations in model.EXEMPT_OPERATIONS.items():
        assert model.EXEMPT_ITEM.fullmatch(item)
        for op in operations:
            row = {**GOOD, "item": item, "operation": op}
            assert judge_exemptions([row], BASIS)[0]["matched"] is True


def test_the_text_of_a_matched_row_lists_its_six_values() -> None:
    assert model.exempt_text(MATCHED) == "当たらない判定: C4・環境 0・対象 1・`delete`・`host`・`regenerate`"


def test_the_text_of_an_unmatched_row_has_only_the_number() -> None:
    assert model.exempt_text({"item": "C4", "matched": False}) == "当たらない判定（C4）: 定義に合わない"
    assert "（" not in model.exempt_text({"item": "", "matched": False})


def test_no_lines_are_made_for_an_empty_view() -> None:
    assert model.exempt_lines(model.ExemptView.of([]), "o/r") == []
    assert model.ExemptView.of([]).groups == ()


def test_rows_of_one_commit_form_one_group() -> None:
    view = model.ExemptView.of([("a", MATCHED), ("b", MATCHED), ("a", {"item": "C3", "matched": False})])
    assert [(g.commit, len(g.rows)) for g in view.groups] == [("a", 2), ("b", 1)]


def test_lines_are_split_by_commit_under_the_definition_link() -> None:
    other = {**MATCHED, "environment": 2}
    lines = model.exempt_lines(model.ExemptView.of([("a" * 40, MATCHED), ("b" * 40, other)]), "o/r")
    text = "\n".join(lines)
    assert "当たらない判定" in lines[0]
    assert text.index("https://github.com/o/r/blob/" + "a" * 40 + "/.ndf/environments.json") < text.index(model.exempt_text(MATCHED))
    assert text.index(model.exempt_text(MATCHED)) < text.index("https://github.com/o/r/blob/" + "b" * 40 + "/.ndf/environments.json")
    assert text.index("https://github.com/o/r/blob/" + "b" * 40) < text.index(model.exempt_text(other))
