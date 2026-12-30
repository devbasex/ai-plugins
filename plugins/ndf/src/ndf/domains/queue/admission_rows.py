"""確かめか本人の承認を待つ Issue（計画の `ADMISSION`。`admission`。#7597）の、`--status` と判断の AI の材料での見せ方。

判断の AI には、番号・題・作成した人・待っていることだけを渡す。本文・着手の条件・止まりの理由などは、どれも確かめていない本文から作られうる。
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from typing import Any

from ndf.domains.queue import authors, judge_materials, judge_needs
from ndf.domains.queue.shape import ADMISSION, waiting_checks

# 判断の材料の、確かめか承認を待つ Issue の項目
MATERIAL = "waiting_checks"
_WAITS = (authors.WAITS_CHECK, authors.WAITS_APPROVAL)
# 材料のうち、行の番号が PR の番号である項目
_PULL_ROWS = (judge_materials.MERGED_PULLS, judge_needs.UNRELEASED)


def shown_rows(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`--status` に出す、確かめか承認を待つ Issue の行。却下したものは待っていないので出さない。"""
    return [row for row in (entry[ADMISSION] if ADMISSION in entry else []) if row["why"] in _WAITS]


def _told_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"number": row["issue"], "title": row["title"], "author": row["author"], "waits": authors.WHYS[row["why"]]}


def _row_number(row: Any) -> Any:
    """材料の行が指す Issue の番号（項目 `issue`・`number` か、`#番号` の `name`）。Issue の行でなければ None。"""
    if not isinstance(row, Mapping):
        return None
    if "issue" in row or "number" in row:
        return row["issue"] if "issue" in row else row["number"]
    name = str(row["name"]) if "name" in row else ""
    return int(name[1:]) if name[:1] == "#" and name[1:].isdigit() else None


def _row_lists(materials: Mapping[str, Any]) -> Iterator[list[Any]]:
    """材料と、その中の計画の、Issue の行を並べうる項目の値。"""
    yield from (value for value in materials["plan"].values() if isinstance(value, list))
    yield from (value for key, value in materials.items() if key not in _PULL_ROWS and isinstance(value, list))


def told_issues(materials: Mapping[str, Any]) -> set[int]:
    """材料に行のある Issue の番号。"""
    return {n for rows in _row_lists(materials) for row in rows if isinstance(n := _row_number(row), int)}


def hide_waiting(materials: dict[str, Any], entry: Mapping[str, Any], waiting: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """判断の材料から、確かめか承認を待つ Issue `waiting`（番号 → 行）の行を除き、`MATERIAL` にだけ載せる。"""
    rows = {row["issue"]: row for row in (*shown_rows(entry), *(r for r in waiting.values() if r["why"] in _WAITS))}
    hidden = rows.keys() | waiting.keys() | waiting_checks(entry)
    shown = {key: value if key in _PULL_ROWS else _unhidden(value, hidden) for key, value in materials.items()}
    plan = {key: _unhidden(value, hidden) for key, value in materials["plan"].items()}
    return {**shown, "plan": plan, MATERIAL: [_told_row(rows[n]) for n in sorted(rows)]}


def _unhidden(value: Any, hidden: Collection[int]) -> Any:
    return [row for row in value if _row_number(row) not in hidden] if isinstance(value, list) else value
