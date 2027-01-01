"""設定の質問の回答から、キーごとの値と、決まらないキーを返す（#7908。設計は issues/7718/design.md の「回答から値を決める」）。

設定も事実も読まず、呼び手が渡す。値の決め方は質問の表（`ndf.core.setting_questions`）、前からある値を先に当てる決まりはここが持つ。

- 選択肢の `loosens` が偽（厳しい側と標準）なら、前からある値を残し、表の値より緩い所だけを表の値まで厳しくする
- 真（消える守りと緩む守りを見せて選んでもらう選択肢）なら、表の値をそのまま当てる
- どちらが厳しいかを比べられない値は、変えない。表の値が既定なら今の値に決め、ほかは決まらないキーにする
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple, Optional

from ndf.core import setting_questions as table
from ndf.core import settings
from ndf.core.setting_decisions import AI, Now, Value, decider_of, value_errors

# どの質問にもある選択肢「今のままにする」
KEEP = "keep"
# キーの値が決まらない理由: 選択肢でない文の回答・表に決め方が無い（AI が決めるキー）・事実を読めない・案が無い・今の値と比べられない・
# 今の値か決めた値がスキーマに合わない
FREE_TEXT, NO_RULE, NO_FACT, NO_DRAFT, INCOMPARABLE, INVALID = "free_text", "no_rule", "fact", "draft", "incomparable", "invalid"
# 回答のほかの、値が決まらない理由: 決めるはずの Issue が、記録せずに閉じた
UNRECORDED = "issue_unrecorded"
# 変わり方（一覧に並べる順）: 守りが消える・緩む（比べられない変更を含む）・ほか
REMOVED, LOOSENED, CHANGED = "removed", "loosened", "changed"
KINDS = (REMOVED, LOOSENED, CHANGED)


class Given(NamedTuple):
    """決めるキーの今の値と、材料。`facts` は読めた事実だけ（無いと確かめたものは None）、`drafts` は選択肢に見せたキーごとの案。"""

    now: Mapping[str, Now]
    facts: Mapping[str, Any]
    drafts: Mapping[str, Any]


class Change(NamedTuple):
    """「今の値 → 新しい値」の 1 件。"""

    key: str
    now: Value
    new: Value
    kind: str


class Answered(NamedTuple):
    """決まった値、決まらないキーと理由（今の値のまま残す）、値が変わるキー（消える守りと緩む守りが先頭）。"""

    values: dict[str, Value]
    undecided: dict[str, str]
    changes: list[Change]


class UndecidedError(Exception):
    """キーの値が決まらない。文は理由。"""


def values_for(question_id: str, option: Optional[str], given: Given) -> Answered:
    """質問 `question_id` に `option` と回答したときの、`given.now` のキーの値。選択肢でない文での回答は `option` を None で渡す。

    選ぶ前に見せる一覧も、同じ呼び出しの `changes` を使う。"""
    questions = table.question_table()
    question = questions[question_id]
    options = {o["id"]: o for o in question["options"]} | {KEEP: {}}
    if option is not None and option not in options:
        raise ValueError(f"質問 {question_id} に選択肢 {option} は無い")
    values: dict[str, Value] = {}
    undecided: dict[str, str] = {}
    changes: list[Change] = []
    for key, now in given.now.items():
        if table.owning_questions(key, questions.values()) != [question_id]:
            raise ValueError(f"設定のキー {key} は質問 {question_id} に属さない")
        found = settings.definition(key)
        try:
            source = _source_for(question, key, option)
            if now.broken:
                raise UndecidedError(INVALID)
            comparing = question["values"][key]["stricter"] if key in question["values"] else "written"
            loosens = option is not None and options[option].get("loosens") is True
            new = _with_existing(_Row(found, comparing, now.value), _table_value(found, source, given), loosens)
            if new.set and new != now.value and value_errors(new.value, found):
                raise UndecidedError(INVALID)
        except UndecidedError as why:
            undecided[key] = str(why)
            continue
        values[key] = new
        changes += value_changes(key, now.value, new)
    return Answered(values, undecided, in_shown_order(changes))


def value_changes(key: str, now: Value, new: Value) -> list[Change]:
    """値が変わるときだけ 1 件。どちらが厳しいかは、キーが属する質問の表の比べ方で決める。AI が決めるキーは守りでないので「ほか」にする。"""
    if new == now:
        return []
    found = settings.definition(key)
    if decider_of(found) == AI:
        return [Change(key, now, new, CHANGED)]
    questions = table.question_table()
    (owner,) = table.owning_questions(key, questions.values())
    return [Change(key, now, new, _change_kind(_Row(found, questions[owner]["values"][key]["stricter"], now), new))]


def in_shown_order(changes: Iterable[Change]) -> list[Change]:
    """消える守り・緩む守り・ほかの順。"""
    return sorted(changes, key=lambda c: KINDS.index(c.kind))


def _source_for(question: table.Question, key: str, option: Optional[str]) -> Mapping[str, Any]:
    """選んだ回答の、キー `key` の値の決め方。"""
    if option is None:
        raise UndecidedError(FREE_TEXT)
    if option == KEEP:
        return {"use": "current"}
    if key not in question["values"]:
        raise UndecidedError(NO_RULE)
    return question["values"][key]["options"][option]


def _table_value(found: settings.Definition, source: Mapping[str, Any], given: Given) -> Value:
    """今の値を当てる前の、表の値。無いと確かめた事実から作る値は、既定にする。"""
    use, default = source["use"], Value(False, settings.default_of(found))
    if use == "current":
        return given.now[found.key].value
    if use == "default":
        return default
    if use == "draft":
        draft = given.drafts.get(found.key)
        if draft in (None, [], {}, ""):
            raise UndecidedError(NO_DRAFT)
        return Value(True, draft)
    name = source["fact"] if use == "fact" else source.get("when")
    if name is not None and name not in given.facts:
        raise UndecidedError(NO_FACT)
    if name is not None and given.facts[name] in (None, False):
        return default
    return Value(True, given.facts[name] if use == "fact" else source["value"])


# --- 前からある値と、表の値 ---


class _Row(NamedTuple):
    """比べるキー 1 つ。`comparing` は表の `stricter`。"""

    found: settings.Definition
    comparing: Any
    now: Value


class _IncomparableError(Exception):
    """どちらの値が厳しいかを比べられない。"""


def _with_existing(row: _Row, new: Value, loosens: bool) -> Value:
    """前からある値 `row.now` に、表の値 `new` を当てた値。"""
    now = row.now
    if not now.set or (_measured(now) is None and new.set):
        return new
    if _measured(now) in (None, new.value):
        return now
    if loosens:
        return _with_other_fields(row, new)
    try:
        value = _tightened(row, now.value, new.value)
    except _IncomparableError:
        if new.set:
            raise UndecidedError(INCOMPARABLE) from None
        return now
    if value == now.value:
        return now
    return new if not new.set and value in ({}, new.value) else Value(True, value)


def _with_other_fields(row: _Row, new: Value) -> Value:
    """書く値 `new` に、表が比べ方を持たない今の項目（検査の例外の一覧など）を残した値。"""
    if not new.set or not _has_fields(row.comparing):
        return new
    kept = {k: v for k, v in row.now.value.items() if k not in row.comparing["fields"]}
    return Value(True, {**kept, **new.value})


def _change_kind(row: _Row, new: Value) -> str:
    """今の値から `new` への変わり方。比べられない変更は、緩まないと言えないので「緩む」に入れる。"""
    before, after = _measured(row.now), _measured(new)
    try:
        weaker = _tightened(row, after, before) != after
    except _IncomparableError:
        weaker = True
    if not weaker:
        return CHANGED
    return LOOSENED if new.set else REMOVED


def _measured(value: Value) -> Any:
    """効いている値。解析が測れなかったマーカー（`{"unknown": 理由}`）は、値が無いのと同じに扱う。"""
    return None if isinstance(value.value, Mapping) and set(value.value) == {"unknown"} else value.value


def _has_fields(comparing: Any) -> bool:
    return isinstance(comparing, Mapping) and "fields" in comparing


def _tightened(row: _Row, base: Any, other: Any) -> Any:
    """`base` のうち、`other` より緩い所だけを `other` まで厳しくした値。緩い所が無ければ `base` と等しい。"""
    if not _has_fields(row.comparing):
        return _stricter(row.comparing, base, other)
    before = {} if base is None else base
    other = {} if other is None else other
    fields = row.comparing["fields"]
    if any(k not in fields and (k not in before or before[k] != v) for k, v in other.items()):
        raise _IncomparableError
    defaults = _field_defaults(row.found.schema, fields)
    ours, others = {**defaults, **before}, {**defaults, **other}
    out = dict(before)
    for name, comparing in fields.items():
        value = _stricter(comparing, ours[name], others[name])
        if value == ours[name]:
            continue
        if name in other:
            out[name] = value
        else:
            del out[name]
    return base if out == before else out


def _field_defaults(schema: Mapping[str, Any], names: Iterable[str]) -> dict[str, Any]:
    """項目 `names` ごとの、書いていないときに効く値。スキーマに既定が無ければ None。"""
    known = schema["properties"] if "properties" in schema else {}
    return {name: known[name].get("default") if name in known else None for name in names}


def _stricter(comparing: Any, base: Any, other: Any) -> Any:
    """2 つの値の両方の守りを満たす値。`base` のほうが厳しければ `base`。"""
    if isinstance(comparing, Mapping):
        return max(base, other, key=comparing["order"].index)
    if base is None or other is None or base == other:
        return other if base is None else base
    return _BY_NAME[comparing](base, other)


def _more(base: list[Any], other: list[Any]) -> list[Any]:
    """両方の行。`!` で始まる行（外すパス）は守りを緩めるので、違えば比べられない。"""
    if base and other and _negated_rows(base) != _negated_rows(other):
        raise _IncomparableError
    return [*base, *(one for one in other if one not in base)]


def _negated_rows(rows: list[Any]) -> list[Any]:
    return [one for one in rows if isinstance(one, str) and one.startswith("!")]


def _fewer(base: Any, other: Any) -> Any:
    """`other` にもある行だけの `base`。互いに相手に無い行があるか、同じ名前の項目の中身が違えば比べられない。"""
    named = isinstance(base, Mapping)
    if named and any(base[name] != other[name] for name in base if name in other):
        raise _IncomparableError
    shared = [one for one in base if one in other]
    if len(shared) < min(len(base), len(other)):
        raise _IncomparableError
    return {name: base[name] for name in shared} if named else shared


def _different(base: Any, other: Any) -> Any:
    raise _IncomparableError


# 表の `stricter` の名前 → 両方の守りを満たす値を返す関数（値が無いときと、同じ値のときは呼ばない）
_BY_NAME: Mapping[str, Callable[[Any, Any], Any]] = {
    "higher": max,
    "lower": min,
    "more": _more,
    "fewer": _fewer,
    "written": _different,
}
