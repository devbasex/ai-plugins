"""`migrate --dry-run` の結果の分類（`ndf.domains.records.issues_cmd.migration_rows`）。

1 回の走査へ書き直す前の振る舞い（各欄の中身・順序・理由の無い行・未知の分類の扱い）を固定する。
"""

from __future__ import annotations

from typing import Any

from ndf.domains.records import issues_cmd, issues_refs


def _moved(path: str) -> dict[str, Any]:
    return {"category": "moved", "path": path}


def _left(path: str, reason: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"category": "left", "path": path}
    if reason is not None:
        item["reason"] = reason
    return item


def test_items_absent_gives_empty_rows() -> None:
    assert issues_cmd.migration_rows({}) == issues_cmd.MigrationRows([], [], [], False, [])


def test_empty_items_gives_empty_rows() -> None:
    assert issues_cmd.migration_rows({"items": []}) == issues_cmd.MigrationRows([], [], [], False, [])


def test_rows_are_sorted_into_each_field_keeping_order() -> None:
    a = _moved("issues/a.md")
    b = _left("issues/b.md", "awaiting_approval")
    c = _left("issues/c.md", issues_refs.USER_CHANGED)
    d = _left("issues/d.md")
    e = _left("issues/e.md", issues_refs.WITH_SETTINGS)
    f = _left("issues/f.md", issues_refs.SETTINGS_UNAPPROVED)
    g = _moved("issues/g.md")
    h = _left("issues/h.md", "awaiting_approval")
    i = _left("issues/i.md", "other")
    got = issues_cmd.migration_rows({"items": [a, b, c, d, e, f, g, h, i]})
    assert got.ready == [a, g]
    assert got.awaiting == [b, h]
    assert got.blocked == [c, d, i]
    assert got.with_settings is True
    assert got.settings_awaiting == [f]


def test_with_settings_false_without_such_row() -> None:
    got = issues_cmd.migration_rows({"items": [_left("x", "awaiting_approval"), _left("y", issues_refs.SETTINGS_UNAPPROVED)]})
    assert got.with_settings is False
    assert got.blocked == []


def test_with_settings_row_is_not_listed_anywhere() -> None:
    e = _left("issues/e.md", issues_refs.WITH_SETTINGS)
    assert issues_cmd.migration_rows({"items": [e]}) == issues_cmd.MigrationRows([], [], [], True, [])


def test_with_settings_reason_on_moved_row_is_ignored() -> None:
    m = {"category": "moved", "path": "p", "reason": issues_refs.WITH_SETTINGS}
    assert issues_cmd.migration_rows({"items": [m]}) == issues_cmd.MigrationRows([m], [], [], False, [])


def test_unknown_category_is_dropped() -> None:
    other = {"category": "skipped", "path": "p", "reason": "awaiting_approval"}
    assert issues_cmd.migration_rows({"items": [other]}) == issues_cmd.MigrationRows([], [], [], False, [])


def test_rows_are_the_same_objects() -> None:
    a, b = _moved("a"), _left("b")
    got = issues_cmd.migration_rows({"items": [a, b]})
    assert got.ready[0] is a
    assert got.blocked[0] is b
