"""Redmine のどのチケットをこのリポジトリの対象にするかの抽出条件（設定 `issues.redmine.filter`）の形と判定（#7178）。

条件の形と判定だけを持つ純粋な関数だけを置き、HTTP も設定のファイルも読まない。形の誤りは、項目名で始まる `ConfigError`
（例: `issues.redmine.filter.trackers.include[0].id は …`）にする。条件に当たるかを決めるのは `misses` だけで、一覧の読み取り（`read.py`）と
起票（`write.py`）の両方がこれを呼ぶ。プロジェクトだけは、子プロジェクトを含むかを Redmine に決めさせるため、一覧の条件で絞る。

違う条件どうしはすべて、1 つの条件の `include` の中はどれかを満たすものを対象にする。`exclude` のどれかに当たるものは外す。
値は Redmine の ID で持つ。設定に添えた名前（`name`）は人が読むためのもので、判定に使わない。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from datetime import date
from enum import StrEnum, auto
from typing import Any, NamedTuple, Optional

from ndf.core.canonical_digest import sha256_of
from ndf.core.tracker import ConfigError

INCLUDE, EXCLUDE = "include", "exclude"
# 本文に語が無い起票の先頭に、条件に当たる語を書く行の頭
WORD_MARK = "対象の目印: "
# 決めた記録の、走査（`ndf tickets scan`。#7179）が書いた条件のハッシュの項目
SCAN = "scan"


class Item(StrEnum):
    """条件の項目の名前。"""

    projects = auto()
    trackers = auto()
    categories = auto()
    versions = auto()
    parents = auto()
    custom_fields = auto()
    words = auto()
    decided = auto()


PROJECTS, CUSTOM, WORDS, DECIDED = Item.projects, Item.custom_fields, Item.words, Item.decided


class _Sent(StrEnum):
    """起票で送る項目の名前。"""

    tracker_id = auto()
    category_id = auto()
    fixed_version_id = auto()
    parent_issue_id = auto()


# ID で決める条件の項目 → 起票で送る項目。親チケットは直接の親だけを見る
FIELDS: dict[str, _Sent] = {
    Item.trackers: _Sent.tracker_id,
    Item.categories: _Sent.category_id,
    Item.versions: _Sent.fixed_version_id,
    Item.parents: _Sent.parent_issue_id,
}


def _read_name(sent: str) -> str:
    """起票で送る項目の名前を、読んだチケット（`adapters/redmine.to_ticket`）の項目の名前にする。"""
    return sent.replace("issue_", "")


class Choice(NamedTuple):
    """1 つの条件。`include` のどれかに当たり（空なら問わない）、`exclude` のどれにも当たらないものを通す。"""

    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    def passes(self, hit: Callable[[str], bool]) -> bool:
        return (not self.include or any(map(hit, self.include))) and not any(map(hit, self.exclude))


class Project(NamedTuple):
    """対象のプロジェクトの ID と、子プロジェクトを含めるか。"""

    id: int
    include_subprojects: bool


class TicketFilter(NamedTuple):
    """抽出条件。`projects` が空なら、設定の `project` と `include_subprojects` を使う。`fields` のキーは `FIELDS`、`custom_fields` のキーは ID。"""

    projects: tuple[Project, ...]
    fields: Mapping[str, Choice]
    custom_fields: Mapping[int, Choice]
    words: Choice


# --- 設定の読み取り ---


def _checked_table(raw: Any, where: str, keys: Collection[str]) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{where} は表で書く: {raw!r}")
    for key in raw:
        if key not in keys:
            raise ConfigError(f"{where}.{key} という項目は無い（書ける項目: {'・'.join(keys)}）")
    return raw


def _filled_list(raw: Any, where: str) -> list[Any]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError(f"{where} は 1 つ以上の並びで書く: {raw!r}")
    return raw


def _redmine_id(raw: Mapping[str, Any], where: str) -> int:
    value = raw.get("id")
    if type(value) is not int or value <= 0:
        raise ConfigError(f"{where}.id は Redmine の ID（1 以上の整数）で書く: {value!r}")
    return value


def _filled_text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} は空でない文字列で書く: {value!r}")
    return value


def _with_name(raw: Any, where: str, *keys: str) -> Mapping[str, Any]:
    """読む人のための名前（`name`。任意）を添えられる表。"""
    row = _checked_table(raw, where, (*keys, "name"))
    if "name" in row:
        _filled_text(row["name"], f"{where}.name")
    return row


def _id_entry(raw: Any, where: str) -> str:
    return str(_redmine_id(_with_name(raw, where, "id"), where))


def _value_entry(raw: Any, where: str) -> str:
    return _filled_text(_with_name(raw, where, "value").get("value"), f"{where}.value")


def _sides(raw: Mapping[str, Any], where: str, entry: Callable[[Any, str], str]) -> Choice:
    def values(side: str) -> tuple[str, ...]:
        if side not in raw:
            return ()
        return tuple(entry(v, f"{where}.{side}[{i}]") for i, v in enumerate(_filled_list(raw[side], f"{where}.{side}")))

    found = Choice(values(INCLUDE), values(EXCLUDE))
    if not any(found):
        raise ConfigError(f"{where} に {INCLUDE} か {EXCLUDE} が必要")
    both = set(found.include) & set(found.exclude)
    if both:
        raise ConfigError(f"{where} の {INCLUDE} と {EXCLUDE} に同じ値がある: {'・'.join(sorted(both))}")
    return found


def _project(raw: Any, where: str) -> Project:
    row = _with_name(raw, where, "id", "include_subprojects")
    include = row.get("include_subprojects")
    if not isinstance(include, bool):
        raise ConfigError(f"{where}.include_subprojects は true か false で書く: {include!r}")
    return Project(_redmine_id(row, where), include)


def _custom_choices(raw: Any, where: str) -> dict[int, Choice]:
    found: dict[int, Choice] = {}
    for i, item in enumerate(_filled_list(raw, where)):
        at = f"{where}[{i}]"
        row = _with_name(item, at, "id", INCLUDE, EXCLUDE)
        number = _redmine_id(row, at)
        if number in found:
            raise ConfigError(f"{at}.id の {number} が 2 つある（1 つの項目にまとめる）")
        found[number] = _sides(row, at, _value_entry)
    return found


def _check_decided(raw: Any, where: str) -> None:
    """決めた記録（決めた日・理由・そのとき当たった件数・走査が書いた条件のハッシュ）の形を確かめる。判定には使わない。"""
    row = _checked_table(raw, where, ("on", "reason", "matched", SCAN))
    if SCAN in row:
        _filled_text(row[SCAN], f"{where}.{SCAN}")
    try:
        date.fromisoformat(row.get("on"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ConfigError(f"{where}.on は決めた日を YYYY-MM-DD で書く: {row.get('on')!r}") from None
    _filled_text(row.get("reason"), f"{where}.reason")
    matched = row.get("matched")
    if type(matched) is not int or matched < 0:
        raise ConfigError(f"{where}.matched は決めたときに当たった件数を 0 以上の整数で書く: {matched!r}")


def read_filter(raw: Any, where: str) -> TicketFilter:
    """設定の `where`（`issues.redmine.filter`）の値 `raw` を読んで確かめる。誤りは項目名を添えた `ConfigError`。"""
    doc = _checked_table(raw, where, (PROJECTS, *FIELDS, CUSTOM, WORDS, DECIDED))
    if not set(doc) - {DECIDED}:
        raise ConfigError(f"{where} に条件が 1 つも無い（書ける条件: {'・'.join((PROJECTS, *FIELDS, CUSTOM, WORDS))}）")
    if DECIDED in doc:
        _check_decided(doc[DECIDED], f"{where}.{DECIDED}")

    def side(name: str, entry: Callable[[Any, str], str]) -> Choice:
        at = f"{where}.{name}"
        return _sides(_checked_table(doc[name], at, (INCLUDE, EXCLUDE)), at, entry)

    projects = _filled_list(doc[PROJECTS], f"{where}.{PROJECTS}") if PROJECTS in doc else []
    return TicketFilter(
        tuple(_project(p, f"{where}.{PROJECTS}[{i}]") for i, p in enumerate(projects)),
        {name: side(name, _id_entry) for name in FIELDS if name in doc},
        _custom_choices(doc[CUSTOM], f"{where}.{CUSTOM}") if CUSTOM in doc else {},
        side(WORDS, _filled_text) if WORDS in doc else Choice(),
    )


# --- 走査が書いた条件か ---


def conditions_digest(raw: Mapping[str, Any]) -> str:
    """決めた記録を除いた条件のハッシュ。"""
    return sha256_of({k: v for k, v in raw.items() if k != DECIDED})


def by_scan(raw: Mapping[str, Any]) -> bool:
    """形の正しい条件 `raw` が、走査が書いたままのものか。人が書いた条件と、走査の後に人が直した条件は偽。"""
    return DECIDED in raw and raw[DECIDED].get(SCAN) == conditions_digest(raw)


# --- 判定 ---


def _has_word(text: str) -> Callable[[str], bool]:
    lowered = text.casefold()
    return lambda word: word.casefold() in lowered


def as_words(value: Any) -> set[str]:
    """チケットの項目の値（複数の値を持つカスタムフィールドは並び）を、条件の値と比べる文字列の集まりにする。"""
    found = value if isinstance(value, (list, tuple)) else [value]
    return {str(v) for v in found if v is not None}


def misses(rule: TicketFilter, raw: Mapping[str, Any], text: str) -> list[str]:
    """チケット `raw`（`adapters/redmine.to_ticket` の項目）が満たさない条件の名前。空なら対象。`text` は題と人が書いた本文。

    プロジェクトは見ない（一覧の条件が絞る）。"""
    custom = raw[CUSTOM]
    out = [name for name, choice in rule.fields.items() if not choice.passes(as_words(raw.get(_read_name(FIELDS[name]))).__contains__)]
    out += [f"{CUSTOM}[{n}]" for n, choice in rule.custom_fields.items() if not choice.passes(as_words(custom.get(n)).__contains__)]
    return out if rule.words.passes(_has_word(text)) else [*out, WORDS]


# --- 起票 ---


def filing_fields(rule: Optional[TicketFilter], given: Mapping[str, Any]) -> dict[str, Any]:
    """起票で送る項目 `given` に、条件に当たる値（`include` の先頭）を足したもの。`given` が持つ項目は変えない。"""
    if rule is None:
        return dict(given)
    wanted = {FIELDS[name]: int(choice.include[0]) for name, choice in rule.fields.items() if choice.include}
    out = {**wanted, **{k: v for k, v in given.items() if v is not None}}
    fields = list(given[CUSTOM]) if CUSTOM in given else []
    known = {int(f["id"]) for f in fields}
    fields += [{"id": n, "value": c.include[0]} for n, c in rule.custom_fields.items() if c.include and n not in known]
    return {**out, CUSTOM: fields} if fields else out


def filing_text(rule: Optional[TicketFilter], subject: str, description: str) -> str:
    """題にも本文にも `words.include` の語が無ければ、先頭の語を本文の 1 行目に書く。"""
    if rule is None or not rule.words.include or any(map(_has_word(f"{subject}\n{description}"), rule.words.include)):
        return description
    return f"{WORD_MARK}{rule.words.include[0]}\n\n{description}"


def filing_misses(rule: TicketFilter, sent: Mapping[str, Any], text: str) -> list[str]:
    """起票で送る項目 `sent` のままでは満たさない条件の名前。"""
    raw = {_read_name(name): sent.get(name) for name in FIELDS.values()}
    custom = {int(f["id"]): f["value"] for f in sent[CUSTOM]} if CUSTOM in sent else {}
    return misses(rule, {**raw, CUSTOM: custom}, text)
