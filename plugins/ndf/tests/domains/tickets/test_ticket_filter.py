"""対象のチケットの抽出条件（設定 `issues.redmine.filter`。#7178）の形と判定（`ndf.domains.tickets.ticket_filter`）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import jsonschema
import pytest
from tickets_world import project

from ndf import contracts
from ndf.core import tracker
from ndf.domains.tickets import context_of
from ndf.domains.tickets import ticket_filter as tf

FULL: dict[str, Any] = {
    "projects": [{"id": 9, "name": "web", "include_subprojects": True}],
    "trackers": {"include": [{"id": 1, "name": "不具合"}, {"id": 2}]},
    "categories": {"exclude": [{"id": 30}]},
    "versions": {"include": [{"id": 4}]},
    "parents": {"include": [{"id": 100}]},
    "custom_fields": [{"id": 7, "name": "リポジトリ", "include": [{"value": "web", "name": "画面"}]}],
    "words": {"include": ["画面"], "exclude": ["見積"]},
    "decided": {"on": "2026-12-25", "reason": "カスタムフィールドで分かれる", "matched": 42},
}
HIT: dict[str, Any] = {"tracker_id": 2, "category_id": None, "fixed_version_id": 4, "parent_id": 100, "custom_fields": {7: "web"}}
KEY = "issues.redmine.filter"


def _schema_errors(rule: Any) -> list[str]:
    doc = contracts.load_json("schemas/ndf-settings/project.schema.json")
    schema = {"$defs": doc["$defs"], "$ref": "#/$defs/IssuesRedmineFilter"}
    return [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(rule)]


def test_すべての条件を満たすチケットだけが対象になり_外れた条件の名前が分かる() -> None:
    rule = tf.read_filter(FULL, KEY)
    assert _schema_errors(FULL) == []
    assert tf.misses(rule, HIT, "一覧の画面") == []
    cases = [
        ({"tracker_id": 3}, "trackers"),
        ({"category_id": 30}, "categories"),
        ({"fixed_version_id": None}, "versions"),
        ({"parent_id": 101}, "parents"),
        ({"custom_fields": {7: "api"}}, "custom_fields[7]"),
        ({"custom_fields": {}}, "custom_fields[7]"),
    ]
    for over, name in cases:
        assert tf.misses(rule, {**HIT, **over}, "一覧の画面") == [name]
    assert tf.misses(rule, HIT, "一覧") == tf.misses(rule, HIT, "画面の見積") == ["words"]


def test_値を複数持つカスタムフィールドはどれかが当たればよく_語は大文字と小文字を区別しない() -> None:
    rule = tf.read_filter({"custom_fields": FULL["custom_fields"], "words": {"include": ["Web"]}}, KEY)
    assert tf.misses(rule, {"custom_fields": {7: ["api", "web"]}}, "WEB の修正") == []


@pytest.mark.parametrize(
    ("rule", "item"),
    [
        ([], ""),
        ({}, ""),
        ({"decided": FULL["decided"]}, ""),
        ({"tracker": {}}, ".tracker"),
        ({"projects": []}, ".projects"),
        ({"projects": [{"id": 9}]}, ".projects[0].include_subprojects"),
        ({"projects": [{"id": "web", "include_subprojects": False}]}, ".projects[0].id"),
        ({"trackers": {}}, ".trackers"),
        ({"trackers": {"include": []}}, ".trackers.include"),
        ({"trackers": {"include": [{"id": 1}, {"id": True}]}}, ".trackers.include[1].id"),
        ({"versions": {"include": [{"id": 1, "label": "v1"}]}}, ".versions.include[0].label"),
        ({"custom_fields": [{"id": 7}]}, ".custom_fields[0]"),
        ({"custom_fields": [{"id": 7, "include": [{"value": 3}]}]}, ".custom_fields[0].include[0].value"),
        ({"words": {"include": [""]}}, ".words.include[0]"),
        ({"trackers": FULL["trackers"], "decided": {**FULL["decided"], "matched": -1}}, ".decided.matched"),
        ({"trackers": FULL["trackers"], "decided": {**FULL["decided"], "on": "昨日"}}, ".decided.on"),
    ],
)
def test_形の誤りは項目名を添えて断り_スキーマも落とす(tmp_path: Path, rule: Any, item: str) -> None:
    project(tmp_path, filter=rule)
    with pytest.raises(tracker.ConfigError) as caught:
        context_of(tmp_path, env={}, state=tmp_path)
    assert str(caught.value).split(" ")[0] == KEY + item
    assert _schema_errors(rule)


def test_同じ値を含むと除くの両方に書くと断る() -> None:
    with pytest.raises(tracker.ConfigError, match=r"filter\.trackers "):
        tf.read_filter({"trackers": {"include": [{"id": 1}], "exclude": [{"id": 1}]}}, KEY)


def test_条件の無い設定は_条件を持たない(tmp_path: Path) -> None:
    project(tmp_path)
    assert context_of(tmp_path, env={}, state=tmp_path).filter is None and not tracker.has_filter(tmp_path)
