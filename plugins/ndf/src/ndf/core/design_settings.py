"""設計書の章「移す先の設定」を、書く設定の値の並びにする（#7711）。文を読むだけで、外は読まない。

章は 4 列の表を 1 つ持ち、1 行に、書く先のリポジトリ・設定のキー・ブランチ戦略の中の位置（JSON Pointer）・値（JSON）を書く。
人が表で見た値だけを書けるようにするので、形の違う行が 1 つでもあれば、表の全体を使わない。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.core import branch_strategy, json_pointer
from ndf.core.approval_route import PHASE, STRATEGY
from ndf.core.canonical_digest import canonical_json
from ndf.core.issue_sections import outside_fences
from ndf.core.settings import choices_of

CHAPTER = "移す先の設定"
# 質問の `decide` の項目: 承認すると書ける値・章があるのに読めない理由
SETTINGS, UNREAD = "settings", "settings_unread"
_COLUMNS = ["リポジトリ", "キー", "項目", "値"]
_WHOLE = "—"  # `phase` の行の「項目」
_HEADING = re.compile(rf"##\s+{CHAPTER}\s*")
_NEXT_HEADING = re.compile(r"#{1,2}\s")
_RULE = re.compile(r":?-+:?")
_SEPARATOR = re.compile(r"(?<!\\)\|")
_CODE = re.compile(r"(`+)(.*)\1")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class Unusable(Exception):
    """章があるのに、値を読めない。"""


class SettingRow(NamedTuple):
    """`decide.settings` の行: 書く先のリポジトリ・設定のキー・書く値の全体。"""

    repository: str
    key: str
    value: Any


class _Cell(NamedTuple):
    """表の 1 行。`pointer` はブランチ戦略の中の位置（`phase` は空）。"""

    repository: str
    key: str
    pointer: str
    value: Any

    def overlaps(self, other: _Cell) -> bool:
        """同じ設定の同じ位置か、一方がもう一方の中か。"""
        same = (self.repository.lower(), self.key) == (other.repository.lower(), other.key)
        mine, theirs = f"{self.pointer}/", f"{other.pointer}/"
        return same and (mine.startswith(theirs) or theirs.startswith(mine))


def read_settings(texts: Mapping[str, str], source: str) -> Optional[dict[str, Any]]:
    """設計書（パス → 本文）の章を、質問の `decide.settings` の形にする。章が無ければ None。読めなければ `Unusable`。
    `source` は設計の PR のリポジトリ（移す元）。"""
    found = [(path, chapter) for path, text in texts.items() for chapter in _chapters(text)]
    if not found:
        return None
    if len(found) > 1:
        raise Unusable(f"章「{CHAPTER}」が {len(found)} つある")
    ((path, chapter),) = found
    return {"path": path, "rows": _whole_values(_table_cells(chapter), source)}


def settings_row(settings: Mapping[str, Any], repository: str, key: str) -> Optional[SettingRow]:
    """`settings` の、リポジトリ `repository` のキー `key` の行。無ければ None。GitHub の名前は大文字小文字を区別しない。"""
    rows = (SettingRow(**row) for row in settings["rows"])
    return next((r for r in rows if r.key == key and r.repository.lower() == repository.lower()), None)


def same_value(one: Any, other: Any) -> bool:
    """JSON の値として同じか（真偽と数を取り違えない）。"""
    return canonical_json(one) == canonical_json(other)


def told_lines(decided: Mapping[str, Any]) -> list[str]:
    """承認する人に見せる、書ける値の行。質問の `decide` から組む。章の無い設計では空。"""
    if UNREAD in decided:
        return [f"「{CHAPTER}」を読めない（{decided[UNREAD]}）。承認しても、移す先で質問が出る"]
    return [_told_setting(SettingRow(**row)) for row in decided[SETTINGS]["rows"]] if SETTINGS in decided else []


def _told_setting(row: SettingRow) -> str:
    head, value = f"承認すると、{row.repository} の", row.value
    if row.key == PHASE:
        return f"{head}段階（phase）に「{choices_of(PHASE)[value].partition(':')[0]}（{value}）」を 1 回だけ書ける"
    branches, approval = value["branches"], value["approval"]
    return (
        f"{head}ブランチ戦略を 1 回だけ書ける: 種類 {value['kind']}・本番 {branches['production']}・起点 {branches['base']}・"
        f"承認 {approval['target']} / {approval['via']}・マージする主体 {value['merge']['actor']}。ほかの項目は設計書の「{CHAPTER}」にある"
    )


def _chapters(text: str) -> list[list[tuple[int, str]]]:
    """章ごとの行（行の番号・文）。コードの囲みの中は見本なので読まない。"""
    chapters: list[list[tuple[int, str]]] = []
    inside = False
    for number, line in outside_fences(text.splitlines()):
        if _HEADING.fullmatch(line):
            chapters.append([])
            inside = True
        elif _NEXT_HEADING.match(line):
            inside = False
        elif inside:
            chapters[-1].append((number, line.strip()))
    return chapters


def _table_cells(chapter: Sequence[tuple[int, str]]) -> list[_Cell]:
    """章の表の行。同じ位置の行が重なれば `Unusable`。"""
    cells: list[_Cell] = []
    for number, row in _setting_rows(chapter):
        cell = _table_cell(row, f"{number + 1} 行目")
        if any(cell.overlaps(c) for c in cells):
            raise Unusable(f"{number + 1} 行目: 同じ位置の行が重なる")
        cells.append(cell)
    return cells


def _setting_rows(chapter: Sequence[tuple[int, str]]) -> list[tuple[int, list[str]]]:
    """章の表の、見出しと罫線の後の行（行の番号・セル）。表の形が違えば `Unusable`。"""
    table = [(number, line) for number, line in chapter if line.startswith("|")]
    numbers = {number for number, _ in table}
    if any(line and number not in numbers and number - 1 in numbers for number, line in chapter):
        raise Unusable("表の行の始めに縦棒が無い")
    rows = [_split_cells(line) for _, line in table]
    if len(rows) < 3 or rows[0] != _COLUMNS or not all(_RULE.fullmatch(c) for c in rows[1]):
        raise Unusable(f"列が {'・'.join(_COLUMNS)} の表と、その行が無い")
    return [(number, row) for (number, _), row in zip(table[2:], rows[2:])]


def _split_cells(line: str) -> list[str]:
    """表の 1 行のセル。値の中の縦棒は `\\|` と書く。"""
    cells = _SEPARATOR.split(line)[1:]
    if cells and not cells[-1].strip():
        cells.pop()
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _table_cell(row: Sequence[str], where: str) -> _Cell:
    if len(row) != len(_COLUMNS):
        raise Unusable(f"{where}: 列が {len(_COLUMNS)} つでない")
    repository, key, item, raw = (_uncoded(cell) for cell in row)
    if _REPOSITORY.fullmatch(repository) is None:
        raise Unusable(f"{where}: リポジトリが owner/name の形でない")
    if key not in (PHASE, STRATEGY):
        raise Unusable(f"{where}: キーが {PHASE}・{STRATEGY} のどちらでもない")
    if item != _WHOLE if key == PHASE else not item.startswith("/"):
        raise Unusable(f"{where}: {key} の項目の書き方が違う")
    try:
        value = json.loads(raw)
    except ValueError:
        raise Unusable(f"{where}: 値が JSON でない") from None
    if isinstance(value, dict) and value:
        raise Unusable(f"{where}: オブジェクトの値は、項目ごとの行に分ける")
    pointer = "" if key == PHASE else json_pointer.join(json_pointer.tokens(item))
    return _Cell(repository, key, pointer, value)


def _uncoded(cell: str) -> str:
    """コードの囲みの記号を外したセル。"""
    found = _CODE.fullmatch(cell)
    return cell if found is None else found[2].strip()


def _whole_values(cells: Sequence[_Cell], source: str) -> list[dict[str, Any]]:
    """表の行を、リポジトリとキーごとの値の全体に組み、設定の検査を通す。"""
    rows: dict[tuple[str, str], SettingRow] = {}
    for cell in cells:
        if cell.repository.lower() == source.lower():
            raise Unusable(f"移す元（{source}）の設定は書けない")
        at = (cell.repository.lower(), cell.key)
        if cell.key == PHASE:
            rows[at] = SettingRow(cell.repository, cell.key, cell.value)
        else:
            json_pointer.put(rows.setdefault(at, SettingRow(cell.repository, cell.key, {})).value, cell.pointer, cell.value)
    for row in rows.values():
        if wrong := _value_problem(row.key, row.value):
            raise Unusable(f"{row.repository} の {row.key} が設定の検査を通らない: {wrong}")
    return [row._asdict() for row in rows.values()]


def _value_problem(key: str, value: Any) -> str:
    """書く値の全体が設定の検査に合わない所。空なら合う。"""
    if key == PHASE:
        return "" if isinstance(value, str) and value in choices_of(PHASE) else f"値は {'・'.join(choices_of(PHASE))}"
    return "・".join(f"{f['rule']} {f['pointer'] or '/'}" for f in branch_strategy.validate(value))
