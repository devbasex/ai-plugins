"""`worker_kinds.values_of`・`plan_values_error` の形の確かめ（`VALUES_SHAPE`・`PLAN_SHAPE`）。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ndf.contracts import worker_kinds as wk

PLAN_ERROR = "work_values は plan, values, inputs, local_tests を持つ辞書にする（lint は、あれば真偽値）"


def _held(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"plan": "p", "values": {"a": 1}, "inputs": {}, "local_tests": False, "at": "2026-11-23T00:00:00+00:00"}
    base.update(over)
    return base


def _plan(**over: Any) -> dict[str, Any]:
    held = _held(**over)
    held.pop("at")
    return held


def test_values_of_returns_the_held_values_when_the_shape_matches():
    held = _held(lint=False)
    assert wk.values_of(held) == held


def test_values_of_moves_the_product_version_held_before_the_rename():
    # PR 4358 の r4-1: 更新の前に始めた試行の工程の入力を、今の作業の定義の名前で引ける
    got = wk.values_of(_held(values={"repo": "/r"}, inputs={"version": "11.0.23", "issues": [1]}))
    assert got is not None and got["inputs"] == {"product_version": "11.0.23", "issues": [1]}
    assert wk.kind_gaps("layout-review", got["values"], got["inputs"]) == {}


def test_values_of_reads_a_missing_lint_as_false():
    """#5007 の決定 5: `lint` の無い前のバージョンの値は、静的解析のステップの無いプランとして偽で読む。"""
    assert wk.values_of(_held())["lint"] is False
    assert wk.values_of(_held(lint=True))["lint"] is True


@pytest.mark.parametrize("lint", [0, 1, "true", None])
def test_values_of_refuses_a_lint_that_is_not_a_boolean(lint):
    assert wk.values_of(_held(lint=lint)) is None


def test_plan_values_error_accepts_a_missing_lint_and_refuses_a_wrong_one():
    assert wk.plan_values_error({wk.PLAN_KEY: _plan()}) is None
    assert wk.plan_values_error({wk.PLAN_KEY: _plan(lint=True)}) is None
    assert wk.plan_values_error({wk.PLAN_KEY: _plan(lint="x")}) == PLAN_ERROR


def test_values_of_keeps_extra_keys():
    held = _held(extra=1, lint=False)
    assert wk.values_of(held) == held


@pytest.mark.parametrize("held", [None, [], "x", 1, ["plan"]])
def test_values_of_refuses_a_non_dict(held):
    assert wk.values_of(held) is None


@pytest.mark.parametrize("key", ["plan", "values", "inputs", "local_tests", "at"])
def test_values_of_refuses_a_missing_key(key):
    held = _held()
    del held[key]
    assert wk.values_of(held) is None


@pytest.mark.parametrize(
    "over",
    [{"plan": 1}, {"values": []}, {"inputs": None}, {"local_tests": 0}, {"local_tests": "true"}, {"at": None}],
)
def test_values_of_refuses_a_wrong_type(over):
    assert wk.values_of(_held(**over)) is None


def test_plan_values_error_none_without_the_key():
    assert wk.plan_values_error({}) is None
    assert wk.plan_values_error({"other": 1}) is None


def test_plan_values_error_none_for_the_matching_shape_without_at():
    assert wk.plan_values_error({wk.PLAN_KEY: _plan()}) is None
    assert wk.plan_values_error({wk.PLAN_KEY: wk.plan_values("p", {"a": 1}, True, False)}) is None


def test_plan_values_error_ignores_at_and_extra_keys():
    assert wk.plan_values_error({wk.PLAN_KEY: _held(at=1, extra=2)}) is None


@pytest.mark.parametrize("held", [None, [], "x", 1])
def test_plan_values_error_message_for_a_non_dict(held):
    assert wk.plan_values_error({wk.PLAN_KEY: held}) == PLAN_ERROR


@pytest.mark.parametrize("key", ["plan", "values", "inputs", "local_tests"])
def test_plan_values_error_message_for_a_missing_key(key):
    held = _plan()
    del held[key]
    assert wk.plan_values_error({wk.PLAN_KEY: held}) == PLAN_ERROR


@pytest.mark.parametrize("over", [{"plan": 1}, {"values": []}, {"inputs": None}, {"local_tests": 1}])
def test_plan_values_error_message_for_a_wrong_type(over):
    assert wk.plan_values_error({wk.PLAN_KEY: _plan(**over)}) == PLAN_ERROR


# --- #4513: values.json の記録済みの値 ----------------------------------------------------------------------------------------

ROW = {"target": "本番", "kind": "manual", "trigger": "手で出す", "versioned": False}


@pytest.mark.parametrize("version", ["main abc1234", "--candidate", "rev {repo}"])
def test_released_of_returns_the_recorded_value_as_it_is(version):
    held = {**_held(), "released_version": version, "released_delivery": ROW, "released_store": "none"}
    assert wk.released_of(held) == wk.Recorded(version, ROW, "none")


@pytest.mark.parametrize("version", ["", "  ", None, 3])
def test_released_of_is_none_without_a_one_word_version(version):
    assert wk.released_of({**_held(), "released_version": version}) is None
    assert wk.released_of(_held()) is None


@pytest.mark.parametrize(("delivery", "store_kind"), [(None, None), ("行", "other"), ([ROW], 3)])
def test_released_of_drops_a_delivery_that_is_not_an_object_and_an_unknown_store_kind(delivery, store_kind):
    held = {**_held(), "released_version": "v", "released_delivery": delivery, "released_store": store_kind}
    assert wk.released_of(held) == wk.Recorded("v", None, None)


def test_write_released_changes_only_the_recorded_keys(tmp_path):
    wk.write_values(tmp_path, "release", {"repo": "/r"}, {"pr": 3}, (True, False))
    before = wk.read_values(tmp_path)
    wk.write_released(tmp_path, wk.Recorded("main abc1234", ROW, "none"))
    after = wk.read_values(tmp_path)
    assert wk.released_of(after) == wk.Recorded("main abc1234", ROW, "none")
    assert {k: v for k, v in after.items() if k not in wk.RELEASED_KEYS} == before
    wk.write_released(tmp_path, wk.Recorded("x", None, None))
    assert not {"released_delivery", "released_store"} & set(wk.read_values(tmp_path))
    wk.write_released(tmp_path, None)
    assert not set(wk.RELEASED_KEYS) & set(wk.read_values(tmp_path))


def test_write_released_without_values_raises(tmp_path):
    with pytest.raises(OSError):
        wk.write_released(tmp_path, wk.Recorded("x", None, None))


def _on_disk(state_dir) -> dict[str, Any]:
    return json.loads((state_dir / wk.VALUES_FILE).read_text(encoding="utf-8"))


FULL = wk.Recorded("main abc1234", ROW, "versioned", 42)
FULL_ON_DISK = {"released_version": "main abc1234", "released_delivery": ROW, "released_store": "versioned", "released_bundle": 42}


def test_write_values_writes_the_recorded_value_under_the_four_keys(tmp_path):
    # 直す前の NDF が書いた values.json も読むので、ファイル上のキー名と値の形を変えない
    wk.write_values(tmp_path, "release", {"repo": "/r"}, {}, (False, False), released=FULL)
    held = _on_disk(tmp_path)
    assert {k: v for k, v in held.items() if k.startswith("released_")} == FULL_ON_DISK
    assert wk.released_of(held) == FULL


def test_write_values_writes_only_the_given_parts_of_the_recorded_value(tmp_path):
    wk.write_values(tmp_path, "release", {}, {}, (False, False), released=wk.Recorded("v", None, None))
    assert {k: v for k, v in _on_disk(tmp_path).items() if k.startswith("released_")} == {"released_version": "v"}
    wk.write_values(tmp_path, "release", {}, {}, (False, False))
    assert not [k for k in _on_disk(tmp_path) if k.startswith("released_")]


def test_write_released_writes_and_removes_the_bundle(tmp_path):
    wk.write_values(tmp_path, "release", {}, {}, (False, False))
    wk.write_released(tmp_path, FULL)
    held = _on_disk(tmp_path)
    assert {k: v for k, v in held.items() if k.startswith("released_")} == FULL_ON_DISK
    assert wk.released_of(held) == FULL
    wk.write_released(tmp_path, wk.Recorded("x", ROW, "none"))
    assert "released_bundle" not in _on_disk(tmp_path)
    wk.write_released(tmp_path, None)
    assert not [k for k in _on_disk(tmp_path) if k.startswith("released_")]


def test_write_released_keeps_other_keys_starting_with_released(tmp_path):
    # 消すのは 4 つの記録済みのキーだけで、似た名前のほかのキーは残す
    wk.write_values(tmp_path, "release", {}, {}, (False, False))
    path = tmp_path / wk.VALUES_FILE
    held = _on_disk(tmp_path)
    path.write_text(json.dumps({**held, "released_note": "keep"}), encoding="utf-8")
    wk.write_released(tmp_path, None)
    assert _on_disk(tmp_path)["released_note"] == "keep"


@pytest.mark.parametrize(("bundle", "number"), [(7, 7), ("12", 12), (0, None), ("07", None), (-1, None), ("x", None), (None, None)])
def test_released_of_reads_the_bundle_only_as_a_positive_number(bundle, number):
    held = {**_held(), "released_version": "v", "released_bundle": bundle}
    assert wk.released_of(held) == wk.Recorded("v", None, None, number)


def test_released_keys_are_the_four_on_disk_names():
    assert set(wk.RELEASED_KEYS) == set(FULL_ON_DISK)


UNIT_KINDS = ("impl", "fix", "ci-fix", "lint-fix", "fix-push", "fix-base")


@pytest.mark.parametrize("kind", UNIT_KINDS)
def test_unit_file_is_an_optional_input_of_the_kinds_that_change_code(kind):
    # #4369 の決定 8: あれば起動指示の入力に載せて範囲に従わせ、無くても欠けにしない
    assert "unit_file" in wk.work_kinds()[kind]["summary"]
    assert wk.kind_values(kind, {"unit_file": "/s/unit.md"}, {})["unit_file"] == "/s/unit.md"
    for empty in ({}, {"unit_file": ""}):
        assert "unit_file" not in wk.kind_values(kind, empty, {})
        assert "unit_file" not in wk.kind_gaps(kind, empty, {})


def test_kinds_without_optional_inputs_ignore_unit_file():
    others = [k for k in wk.work_kinds() if k not in UNIT_KINDS]
    assert others and all("unit_file" not in wk.kind_values(k, {"unit_file": "/s/unit.md"}, {}) for k in others)
