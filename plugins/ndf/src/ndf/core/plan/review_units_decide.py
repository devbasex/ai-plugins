"""実装計画の「レビューの単位」の表の読み手（純粋な関数。docs/specifications/ndf-implement-stage-review-units-decisions.md の決定 2・7・9）。

本文から単位の並びか、読めない理由を返す。ファイルも git も読まない。読み方は docs/specifications/ndf-implement-stage-review-units.md の
「単位の表の読み方」と「順序と補った単位」にあり、決めた形でない表は行を飛ばさず `UnitsUnreadable` で止める。実装計画の見出しの語もここが持つ。
見出し・表の範囲・コードブロックは markdown-it-py で読む（判断のモジュールは `ndf.adapters.markdown` を読めない）。
表の範囲は Markdown の表のままで、行を打ち切らず飛ばさない。表の後ろの本文は空行で区切る。
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import NamedTuple, Optional

from markdown_it import MarkdownIt
from ndf.core.plan import inputs_decide

UNITS_HEADING = "レビューの単位"
TASKS_HEADING = "タスク分解"
# 「リファクタリングの時機」の表（時機 | 対象 | 理由）。工程「リファクタリング」の差し込みもこの見出しと「しない」を読む
TIMING_HEADING = "リファクタリングの時機"
BEFORE_IMPL = "実装の前"
NO_TARGET = "しない"
NAME_COLUMN = "単位"
TASKS_COLUMN = "含むタスク"
CRITERIA_COLUMN = "満たす受け入れ条件"
ORDER_COLUMN = "実行順"
REQUIRED_COLUMNS = (NAME_COLUMN, TASKS_COLUMN, CRITERIA_COLUMN)
NO_CRITERIA = "無し"

_MARKDOWN = MarkdownIt("commonmark").enable("table")
_NOTE = re.compile(r"（[^（）]*）|\([^()]*\)")
_SEPARATOR = re.compile(r"[・、,]")
_TASK_ITEM = re.compile(r"(?P<prefix>Task |T)?(?P<first>[0-9]+)(?:〜(?:Task |T)?(?P<last>[0-9]+))?")
_CRITERIA_ITEM = re.compile(r"(?:(?P<issue>[0-9]+):)?(?P<first>[0-9]+)(?:〜(?P<last>[0-9]+))?")
_TASK_TITLE = re.compile(r"Task ([0-9]+)(?![0-9])")
# 実装計画の、課題ごとの条件一覧のハッシュ値の行（#4735 の「実装計画の条件の番号」）。書くのは `ndf records requirements stamp`
# だけで、どのセクションにも属さないので、最初の `##` の見出しの前に置く
VERSION_LINE = "受け入れ条件のハッシュ値: #{issue}={digest}"
_VERSION_LINE = re.compile(r"受け入れ条件のハッシュ値: #([1-9][0-9]*)=([0-9a-f]+)")
# どの単位も扱わない条件の行（「レビューの単位」の表の後に置く）。`単位の外: #<番号>:<条件の番号>（<区分>、<記録する担当>）`
_OUTSIDE_LINE = re.compile(rf"単位の外: #([1-9][0-9]*):([1-9][0-9]*)（({'|'.join(inputs_decide.KINDS)})、([^（）]+)）")


class PlanDoc(NamedTuple):
    """実装計画 1 つ。`issues` はファイル名の番号。"""

    path: str
    issues: frozenset[int]
    text: str


class Unit(NamedTuple):
    """レビューの単位 1 つ。`issue` は代表の課題、`criteria` は (課題, 条件の番号) の並び。

    `supplemented` は単位の見出しを持たない課題と実装計画を省いた課題を、課題 1 つの 1 単位として補ったもので、`plan` は空になる。
    `after`（先に要る単位のキー。`unit_key`）・`merge`（マージの順）・`task_ids`（担当タスクと所属の課題。依存の順）は、
    単位のファイルから流すときだけ持つ（#3702）。
    """

    name: str
    issue: int
    plan: str
    tasks: tuple[int, ...]
    criteria: tuple[tuple[int, int], ...]
    supplemented: bool
    after: tuple[str, ...] = ()
    merge: int = 0
    task_ids: tuple[tuple[str, int], ...] = ()
    # 単位の条件が指す Issue ごとの条件一覧のハッシュ値（#4735 の決定 10。`legacy-refactor` の並びと補った単位は空）
    digests: tuple[tuple[int, str], ...] = ()
    # 単位の触る範囲（担当タスクの `files` の和）。実装のプランの `touches` になる（#2037）。表の並びと補った単位は空
    touches: tuple[str, ...] = ()


def unit_key(issue: int, name: str) -> str:
    """単位のキー（代表の課題と名前）。名前は単位のファイルをまたいで重なりうる。"""
    return f"{issue}:{name}"


class UnitsUnreadable(Exception):
    """単位の表を読めない。`reasons` は `<パス>: <理由>` の並び。"""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("\n".join(reasons))
        self.reasons = tuple(reasons)


class _Bad(Exception):
    """表の 1 か所が読めない理由。"""


class _Heading(NamedTuple):
    """ATX の見出し 1 つ。`at` は 0 始まりの行の番号。"""

    at: int
    level: int
    title: str


class _Table(NamedTuple):
    """表 1 つ。`at` は最初の行、`end` は最後の行の次の行の番号、`rows` は (見出しの行, データ行...) のセル。"""

    at: int
    end: int
    rows: list[list[str]]


class Slot(NamedTuple):
    """セクション 1 つの中の、表を書き換える場所。`end` はセクションの次の行の番号（文書の終わりなら行の数）。

    `table` は置き換える表の行の範囲、`at` は表を足すときの行の番号（最初の表か下位の見出しの手前。無ければ `end`）。
    """

    end: int
    at: int
    table: Optional[range]


class _Doc(NamedTuple):
    """本文の最上位（コードブロック・引用・箇条の外）の見出しと表と、段落の行の番号（0 始まり）。"""

    headings: tuple[_Heading, ...]
    tables: tuple[_Table, ...]
    paragraphs: frozenset[int]


class _Scope(NamedTuple):
    """表の 1 行を読むのに要る、実装計画とスプリントの値。"""

    plan: PlanDoc
    tasks: Sequence[int]
    criteria: Mapping[int, int]
    sprint: frozenset[int]


def _parse(text: str) -> _Doc:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tokens = _MARKDOWN.parse("\n".join(lines))
    headings: list[_Heading] = []
    tables: list[_Table] = []
    paragraphs: set[int] = set()
    for i, token in enumerate(tokens):
        if token.level != 0 or token.map is None:
            continue
        start, end = token.map
        if token.type == "heading_open" and token.markup.startswith("#"):
            headings.append(_Heading(start, int(token.tag[1:]), tokens[i + 1].content))
        elif token.type == "table_open":
            # 2 行目は区切りの行
            rows = [inputs_decide.split_row(line) for line in (lines[start], *lines[start + 2 : end])]
            tables.append(_Table(start, end, rows))
        elif token.type == "paragraph_open":
            paragraphs.update(range(start, end))
    return _Doc(tuple(headings), tuple(tables), frozenset(paragraphs))


def parse_plan(text: str) -> _Doc:
    """実装計画の本文を 1 回だけ解析した結果。`cited_criteria` と `stamped` に渡すと、同じ本文を解析し直さない。"""
    return _parse(text)


def _unit_headings(doc: _Doc) -> list[_Heading]:
    """単位の見出し（`##` 以下）。"""
    return [h for h in doc.headings if h.level >= 2 and UNITS_HEADING in h.title]


def _section(doc: _Doc, heading: _Heading) -> range:
    """見出しのセクションの行の番号（次の同じか上のレベルの見出しの手前まで）。"""
    end = next((h.at for h in doc.headings if h.at > heading.at and h.level <= heading.level), sys.maxsize)
    return range(heading.at + 1, end)


def _named_section(doc: _Doc, title: str) -> range:
    """見出しの文が `title` の最初のセクション。無ければ空。"""
    found = next((h for h in doc.headings if h.level >= 2 and h.title == title), None)
    return range(0) if found is None else _section(doc, found)


def _first_table(doc: _Doc, section: range) -> Optional[_Table]:
    """セクションの最初の表。表が無ければ None。"""
    return next((table for table in doc.tables if table.at in section), None)


def _headed_table(doc: _Doc, section: range, columns: Sequence[str]) -> Optional[_Table]:
    """下位の見出しより手前にあり、列の見出しに `columns` のすべてを持つ最初の表。無ければ None。読み手と書き手が同じ表を選ぶ。"""
    sub = next((h.at for h in doc.headings if h.at in section), section.stop)
    body = range(section.start, sub)
    return next((table for table in doc.tables if table.at in body and set(columns) <= set(table.rows[0])), None)


def task_numbers(text: str) -> list[int]:
    """「タスク分解」の `### Task N` の番号を、出てくる順に返す（重なりも残す）。"""
    return _task_numbers(_parse(text))


def _task_numbers(doc: _Doc) -> list[int]:
    section = _named_section(doc, TASKS_HEADING)
    titles = (_TASK_TITLE.match(h.title) for h in doc.headings if h.at in section and h.level == 3)
    return [int(m.group(1)) for m in titles if m]


def task_bodies(text: str) -> dict[int, Optional[str]]:
    """「タスク分解」の `### Task N` ごとの本文（見出しの行を含み、次の同じか上のレベルの見出しの手前まで）。

    同じ番号の見出しが 2 つ以上あれば、どの本文を採るか決められないので None にする。
    """
    doc = _parse(text)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    section = _named_section(doc, TASKS_HEADING)
    out: dict[int, Optional[str]] = {}
    for h in doc.headings:
        found = _TASK_TITLE.match(h.title) if h.at in section and h.level == 3 else None
        if found:
            body = lines[h.at : min(_section(doc, h).stop, len(lines))]
            number = int(found.group(1))
            out[number] = None if number in out else "\n".join(body).rstrip()
    return out


def table_slot(text: str, title: str, columns: Sequence[str]) -> Optional[Slot]:
    """`title` のセクション（`UNITS_HEADING` は単位の見出し）の表を書き換える場所。セクションが無ければ None。

    置き換える表は `_headed_table` が選ぶ。
    """
    doc = _parse(text)
    found = _unit_headings(doc) if title == UNITS_HEADING else [h for h in doc.headings if h.level >= 2 and h.title == title]
    if not found:
        return None
    section = _section(doc, found[0])
    end = min(section.stop, len(text.split("\n")))
    sub = next((h.at for h in doc.headings if h.at in section), end)
    table = _headed_table(doc, section, columns)
    first = _first_table(doc, section)
    at = sub if first is None else min(sub, first.at)
    return Slot(end, at, None if table is None else range(table.at, table.end))


def _cell_elements(cell: str) -> list[str]:
    """括弧の注記を除き、区切りで分けたセルの要素。"""
    left = _NOTE.sub("", cell)
    while left != cell:
        cell, left = left, _NOTE.sub("", left)
    return [part.strip() for part in _SEPARATOR.split(left)]


def _span(found: re.Match[str]) -> range:
    """要素の番号か範囲。始めが終わりより大きければ空。"""
    first = int(found["first"])
    return range(first, int(found["last"] or found["first"]) + 1)


def _task_items(cell: str) -> Optional[list[re.Match[str]]]:
    """「含むタスク」の形のセルの要素。形が違えば None。"""
    out: list[re.Match[str]] = []
    for element in _cell_elements(cell):
        found = _TASK_ITEM.fullmatch(element)
        if not found or (not out and not found["prefix"]) or not _span(found):
            return None
        out.append(found)
    return out


def _tasks_cell(cell: str, known: Sequence[int]) -> tuple[int, ...]:
    items = _task_items(cell)
    if items is None:
        # 表の直後に空行の無い本文は表の行になり、このセルが空になる
        hint = "" if cell else "（表の直後の本文は空行で区切る）"
        raise _Bad(f"{TASKS_COLUMN}の形が違う: {cell!r}{hint}")
    out: dict[int, None] = {}
    for found in items:
        # 大きな範囲を展開しない。見出しに無い最初の番号で止める
        for number in _span(found):
            if number not in known:
                raise _Bad(f"{TASKS_COLUMN}の Task {number} の見出し（### Task {number}）が「{TASKS_HEADING}」に無い")
            out[number] = None
    return tuple(out)


def _cited_item(element: str, issue: Optional[int]) -> tuple[int, range]:
    """条件のセルの要素 1 つの形を読んだ (課題, 条件の番号)。`issue` は課題を省いた要素が受け継ぐ課題。"""
    found = _CRITERIA_ITEM.fullmatch(element)
    if not found or not _span(found):
        raise _Bad(f"{CRITERIA_COLUMN}の要素の形が違う: {element!r}")
    if found["issue"]:
        issue = int(found["issue"])
    if issue is None:
        raise _Bad(f"{CRITERIA_COLUMN}の最初の要素に課題が無い（課題が 1 つの実装計画だけ省ける）: {element!r}")
    return issue, _span(found)


def _criteria_item(element: str, issue: Optional[int], scope: _Scope) -> tuple[int, range]:
    """条件のセルの要素 1 つの (課題, 条件の番号)。スプリントの課題と条件の数に照らす。"""
    issue, numbers = _cited_item(element, issue)
    if issue not in scope.sprint:
        raise _Bad(f"{CRITERIA_COLUMN}の課題 #{issue} はスプリントの課題に無い")
    if numbers.start < 1 or numbers.stop - 1 > scope.criteria[issue]:
        raise _Bad(f"{CRITERIA_COLUMN}の {element!r} は #{issue} の受け入れ条件（{scope.criteria[issue]} 件）に無い")
    return issue, numbers


def _cell_spans(cell: str, plan: PlanDoc, item: Callable[[str, Optional[int]], tuple[int, range]]) -> list[tuple[int, range]]:
    """条件のセルの要素ごとの (課題, 条件の番号の範囲)。要素は `item` で読み、課題を省いた要素は前の要素の課題を受け継ぐ。"""
    elements = _cell_elements(cell)
    if elements == [NO_CRITERIA]:
        return []
    issue = min(plan.issues) if len(plan.issues) == 1 else None
    out: list[tuple[int, range]] = []
    for element in elements:
        issue, numbers = item(element, issue)
        out.append((issue, numbers))
    return out


def expand_spans(spans: Sequence[tuple[int, range]]) -> tuple[tuple[int, int], ...]:
    """(課題, 条件の番号の範囲) の並びを (課題, 条件の番号) に展開する（同じ組は 1 回）。範囲の端は呼び手が先に照らす。"""
    out: dict[tuple[int, int], None] = {}
    for issue, numbers in spans:
        out.update(dict.fromkeys((issue, n) for n in numbers))
    return tuple(out)


def _criteria_cell(cell: str, scope: _Scope) -> tuple[tuple[int, int], ...]:
    # 範囲の端を条件の数に照らしてから展開する（_criteria_item）
    return expand_spans(_cell_spans(cell, scope.plan, lambda element, issue: _criteria_item(element, issue, scope)))


def _order_cell(row: Mapping[str, str]) -> int:
    """「実行順」の値。列が無ければ 0（並びは表の順のまま）。"""
    if ORDER_COLUMN not in row:
        return 0
    value = row[ORDER_COLUMN]
    if not re.fullmatch("[0-9]+", value) or int(value) < 1:
        raise _Bad(f"{ORDER_COLUMN}が 1 以上の整数でない: {value!r}")
    return int(value)


def _row_unit(row: Mapping[str, str], scope: _Scope) -> tuple[int, Unit]:
    name = row[NAME_COLUMN]
    unit = Unit(
        name,
        min(scope.plan.issues),
        scope.plan.path,
        _tasks_cell(row[TASKS_COLUMN], scope.tasks),
        _criteria_cell(row[CRITERIA_COLUMN], scope),
        False,
    )
    return _order_cell(row), unit


def _unit_rows(doc: _Doc) -> list[dict[str, str]]:
    """単位の表のデータ行を {列の名前: セル} にしたもの。足りないセルは空。"""
    headings = _unit_headings(doc)
    if not headings:
        raise _Bad(f"「{UNITS_HEADING}」のセクションが無い")
    if len(headings) > 1:
        raise _Bad(f"「{UNITS_HEADING}」の見出しが 2 つ以上ある")
    section = _section(doc, headings[0])
    # 必須の列を持つ表が無ければ最初の表を読み、足りない列を理由にする
    table = _headed_table(doc, section, REQUIRED_COLUMNS) or _first_table(doc, section)
    if table is None:
        raise _Bad(f"「{UNITS_HEADING}」のセクションに表が無い")
    head, *rows = table.rows
    lack = [column for column in REQUIRED_COLUMNS if column not in head]
    if lack:
        raise _Bad(f"単位の表に列が無い: {'、'.join(lack)}")
    # 同じ名前の列は、行を辞書にすると後のセルが前のセルを上書きする
    repeated = [column for column in (*REQUIRED_COLUMNS, ORDER_COLUMN) if head.count(column) > 1]
    if repeated:
        raise _Bad(f"単位の表に同じ列が 2 つ以上ある: {'、'.join(repeated)}")
    if not rows:
        raise _Bad("単位の表に行が無い")
    return [dict(zip(head, [*cells, *[""] * len(head)])) for cells in rows]


def _assignment_lacks(tasks: Sequence[int], found: Sequence[Unit]) -> list[str]:
    """どの単位にも無いタスクと、2 つ以上の単位にあるタスク。"""
    out = []
    for number in tasks:
        owners = [unit.name for unit in found if number in unit.tasks]
        if not owners:
            out.append(f"Task {number} がどの単位にも無い")
        elif len(owners) > 1:
            out.append(f"Task {number} が 2 つ以上の単位にある: {'、'.join(owners)}")
    return out


def _pre_refactoring(doc: _Doc) -> bool:
    """「リファクタリングの時機」の表で、実装の前の行の対象が「しない」で始まらないか。表か行が無ければ偽。"""
    table = _first_table(doc, _named_section(doc, TIMING_HEADING))
    rows = [] if table is None else table.rows[1:]
    return any(len(row) > 1 and row[0].startswith(BEFORE_IMPL) and not row[1].startswith(NO_TARGET) for row in rows)


def _ordered(doc: _Doc, tasks: Sequence[int], rows: Sequence[tuple[int, Unit]], by_column: bool) -> list[Unit]:
    """実装計画の中の流す順。"""
    if by_column:
        return [unit for _, unit in sorted(rows, key=lambda row: row[0])]
    found = [unit for _, unit in rows]
    if tasks and _pre_refactoring(doc):
        found.sort(key=lambda unit: tasks[0] not in unit.tasks)
    return found


def _plan_units(plan: PlanDoc, criteria: Mapping[int, int], sprint: frozenset[int]) -> tuple[list[Unit], list[str]]:
    """実装計画 1 つの (流す順の単位, 読めない理由)。"""
    doc = _parse(plan.text)
    tasks = list(dict.fromkeys(_task_numbers(doc)))
    scope = _Scope(plan, tasks, criteria, sprint)
    try:
        table = _unit_rows(doc)
    except _Bad as exc:
        return [], [str(exc)]
    rows: list[tuple[int, Unit]] = []
    reasons: list[str] = []
    names: set[str] = set()
    for number, row in enumerate(table, start=1):
        name = row[NAME_COLUMN]
        if not name or name in names:
            reasons.append(f"{number} 行目の単位の名前が空" if not name else f"単位の名前が重なる: {name}")
        names.add(name)
        try:
            rows.append(_row_unit(row, scope))
        except _Bad as exc:
            reasons.append(f"{number} 行目の{exc}")
    # 行が欠けた状態で割り当てを数えると、読めない行のタスクが「どの単位にも無い」と重ねて出る
    if len(rows) == len(table):
        reasons += _assignment_lacks(tasks, [unit for _, unit in rows])
    return _ordered(doc, tasks, rows, ORDER_COLUMN in table[0]), reasons


def has_units(text: str) -> bool:
    """コードブロックの外に単位の見出しがあるか。"""
    return bool(_unit_headings(_parse(text)))


def cited_criteria(plan: PlanDoc, parsed: Optional[_Doc] = None) -> tuple[tuple[int, range], ...]:
    """単位の表の「満たす受け入れ条件」の要素ごとの (課題, 条件の番号の範囲) を表の順に返す。

    範囲は展開しない。呼び手は範囲の端を要求仕様書の条件の数に照らしてから `expand_spans` で展開する（桁の多い番号を
    誤って書いた範囲を、照らす前に展開してメモリを使い切らないため）。スプリントの課題と条件の数には照らさない
    （照らすのは `lineup`）。単位の見出しが無いか、表を読めなければ `UnitsUnreadable`。`parsed` は `parse_plan` の結果で、
    渡せば本文を解析し直さない。
    """
    try:
        rows = _unit_rows(_parse(plan.text) if parsed is None else parsed)
    except _Bad as exc:
        raise UnitsUnreadable([f"{plan.path}: {exc}"]) from None
    out: list[tuple[int, range]] = []
    reasons: list[str] = []
    for number, row in enumerate(rows, start=1):
        try:
            out.extend(_cell_spans(row[CRITERIA_COLUMN], plan, _cited_item))
        except _Bad as exc:
            reasons.append(f"{plan.path}: {number} 行目の{exc}")
    if reasons:
        raise UnitsUnreadable(reasons)
    return tuple(out)


def _first_section(doc: _Doc, count: int) -> int:
    """最初の `##` 以下の見出しの行の番号。無ければ `count`（行の数）。"""
    return next((h.at for h in doc.headings if h.level >= 2), count)


def _version_lines(doc: _Doc, lines: Sequence[str]) -> list[tuple[int, re.Match[str]]]:
    """冒頭のメタデータの領域（最初の `##` 以下の見出しより前）の最上位の段落にある、ハッシュ値の行の (添字, 一致)。

    本文の囲み・HTML のブロック（`<pre>` など）・箇条・引用に書いた書式の例は、領域の中でも読まない。行末の空白と CR は数えない。
    """
    end = _first_section(doc, len(lines))
    found = ((i, _VERSION_LINE.fullmatch(lines[i].rstrip())) for i in sorted(doc.paragraphs) if i < end)
    return [(i, m) for i, m in found if m]


def criteria_versions(text: str) -> dict[int, str]:
    """`受け入れ条件のハッシュ値: #<番号>=<値>` の行を課題ごとの値にする。同じ課題の行が 2 つ以上あれば後の行の値。"""
    return {int(m[1]): m[2] for _, m in _version_lines(_parse(text), inputs_decide.body_lines(text))}


def stamped(text: str, digests: Mapping[int, str], parsed: Optional[_Doc] = None) -> str:
    """ハッシュ値の行を `digests` の行（課題の番号の順）に置き換えた実装計画の文。ほかの行は変えない。

    読み書きするのは冒頭のメタデータの領域（`_version_lines`）のハッシュ値の行だけである。あれば、最初の行の位置に置き、
    ほかのハッシュ値の行は消す。無ければ最初の `##` 以下の見出しの前に、空行で区切って置く。`parsed` は `parse_plan` の結果で、
    渡せば本文を解析し直さない。
    """
    doc = _parse(text) if parsed is None else parsed
    lines = text.split("\n")
    block = [VERSION_LINE.format(issue=issue, digest=digests[issue]) for issue in sorted(digests)]
    hits = [i for i, _ in _version_lines(doc, lines)]
    if hits:
        kept = [line for i, line in enumerate(lines) if i not in set(hits)]
        return "\n".join([*kept[: hits[0]], *block, *kept[hits[0] :]])
    at = _first_section(doc, len(lines))
    lead = [""] if at > 0 and lines[at - 1].strip() else []
    return "\n".join([*lines[:at], *lead, *block, "", *lines[at:]])


def outside_units(text: str) -> tuple[tuple[int, int, str, str], ...]:
    """`単位の外: #<番号>:<条件の番号>（<区分>、<記録する担当>）` の行を (Issue, 条件の番号, 区分, 担当) で返す。囲みの中は読まない。"""
    lines = inputs_decide.body_lines(text)
    found = (_OUTSIDE_LINE.fullmatch(line.strip()) for _, line in inputs_decide.outside_fences(lines))
    return tuple((int(m[1]), int(m[2]), m[3], m[4].strip()) for m in found if m)


def _digest_lacks(
    plans: Sequence[PlanDoc], ordered: Sequence[Unit], criteria: Mapping[int, int], sprint: frozenset[int], digests: Mapping[int, str]
) -> list[str]:
    """実装計画のハッシュ値の行が今の条件一覧と違う Issue と、どの単位にも単位の外にも無い条件の理由。"""
    reasons: list[str] = []
    assigned = {pair for unit in ordered for pair in unit.criteria}
    for plan in plans:
        assigned |= {(issue, number) for issue, number, _, _ in outside_units(plan.text)}
    for plan in plans:
        held = criteria_versions(plan.text)
        targets = sorted((plan.issues | {i for u in ordered if u.plan == plan.path for i, _ in u.criteria}) & sprint)
        for issue in targets:
            now = digests[issue] if issue in digests else None
            if now is not None and (held[issue] if issue in held else None) != now:
                state = "無い" if issue not in held else f"今の値と違う（実装計画は {held[issue]}）"
                reasons.append(
                    f"{plan.path}: #{issue} の受け入れ条件のハッシュ値の行が{state}。今の値は {now}。"
                    f"番号を確かめて `ndf records requirements stamp --plan {plan.path}` を打ち直す"
                )
    covered = frozenset(i for plan in plans for i in plan.issues)
    left = [
        f"#{i}:{n}" for i in sorted(covered & sprint) for n in range(1, (criteria[i] if i in criteria else 0) + 1) if (i, n) not in assigned
    ]
    if left:
        reasons.append(f"どの単位にも「単位の外」の行にも無い受け入れ条件: {'・'.join(left)}")
    return reasons


def _with_digests(unit: Unit, digests: Mapping[int, str]) -> Unit:
    issues = sorted({issue for issue, _ in unit.criteria})
    return unit._replace(digests=tuple((issue, digests[issue]) for issue in issues if issue in digests))


def with_checked_digests(
    plans: Sequence[PlanDoc], units: Sequence[Unit], criteria: Mapping[int, int], issues: Sequence[int], digests: Mapping[int, str]
) -> tuple[Unit, ...]:
    """単位のファイルから作った並び（#3702）を、`lineup` と同じく実装計画のハッシュ値の行と「単位の外」の行で照らし、
    単位に条件一覧のハッシュ値を持たせる（#4735）。照らすのはレビューの単位の欄を持つ実装計画で、合わなければ `UnitsUnreadable`。
    """
    with_units = [p for p in plans if has_units(p.text)]
    reasons = _digest_lacks(with_units, units, criteria, frozenset(issues), digests)
    if reasons:
        raise UnitsUnreadable(reasons)
    return tuple(_with_digests(unit, digests) for unit in units)


def lineup(
    plans: Sequence[PlanDoc], criteria: Mapping[int, int], issues: Sequence[int], digests: Optional[Mapping[int, str]] = None
) -> tuple[Unit, ...]:
    """全実装計画の表を読み、表の無い課題を 1 単位として補い、流す順に並べる。

    `plans` はスプリントの課題の実装計画、`criteria` はスプリントの課題ごとの受け入れ条件の数。`digests` は課題ごとの今の
    条件一覧のハッシュ値（要求仕様書から作る。`legacy-refactor` は None）で、渡せば実装計画のハッシュ値の行と照らし、どの単位にも
    「単位の外」の行にも無い条件を断り、単位に値を持たせる。読めない所があれば、すべての実装計画を読み終えてから理由をまとめて
    `UnitsUnreadable` にする。
    """
    sprint = frozenset(issues)
    with_units = sorted((p for p in plans if has_units(p.text)), key=lambda p: (min(p.issues), p.path))
    covered = frozenset(number for plan in with_units for number in plan.issues)
    groups = [(number, [Unit(f"issue-{number}", number, "", (), (), True)]) for number in sprint - covered]
    reasons: list[str] = []
    for plan in with_units:
        found, lacks = _plan_units(plan, criteria, sprint)
        groups.append((min(plan.issues), found))
        reasons += [f"{plan.path}: {lack}" for lack in lacks]
    ordered = tuple(unit for _, group in sorted(groups, key=lambda g: g[0]) for unit in group)
    seen: dict[tuple[int, str], str] = {}
    for unit in ordered:
        first = seen.setdefault((unit.issue, unit.name), unit.plan)
        if first != unit.plan:
            reasons.append(f"{unit.plan}: 単位 {unit.name} の代表の課題と名前が {first} の単位と重なる（ブランチ名が重なる）")
    if digests is not None and not reasons:
        reasons += _digest_lacks(with_units, ordered, criteria, sprint, digests)
    if reasons:
        raise UnitsUnreadable(reasons)
    return ordered if digests is None else tuple(_with_digests(unit, digests) for unit in ordered)


def acceptance_args(unit: Unit, run: str, mode: str = "") -> list[str]:
    """単位の `ndf loop acceptance check` の引数の並び（#4369 の決定 9・#4735 の決定 10）。

    `run` は実行を指す値、`mode` は工程の入力のモード（空なら渡さない）。条件で絞る単位は、条件が指す Issue ごとの
    `--criteria-digest` を持つ。"""
    tail = ["--run", run, *(["--mode", mode] if mode else [])]
    if unit.supplemented:
        return ["--issue", str(unit.issue), *tail]
    if not unit.criteria:
        return ["--issue", str(unit.issue), "--no-criteria", *tail]
    args = [arg for number in sorted({issue for issue, _ in unit.criteria}) for arg in ("--issue", str(number))]
    args += [arg for issue, number in unit.criteria for arg in ("--criteria", f"{issue}:{number}")]
    return [*args, *[arg for issue, digest in unit.digests for arg in ("--criteria-digest", f"{issue}:{digest}")], *tail]
