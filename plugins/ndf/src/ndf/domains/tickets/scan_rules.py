"""対象のチケットの抽出条件の候補を作り、1 つを選ぶ純粋な関数（#7179）。HTTP も設定のファイルも読まない。

プロジェクト → フィールド → 題と説明の語の順に試し、前で決まれば後ろを使わない。条件に当たるかの判定は持たず、
`read.fits_filter`（`ticket_filter`）に任せる。

- 見本: このリポジトリの PR とコミットが指すチケット
- ほかのチケット: 閉じたのに見本でないもの。開いていて見本でないものは、これから扱うものかもしれないので数えない
- 見本の `HIT` 以上が当たり、当たるもののうち見本が `SHARE` 以上の候補を、使える候補とする

チケットの題・本文・人の名前は候補に入れない。設定のファイルに残るためである（`Pool.leaks`）。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from itertools import combinations
from typing import Any, NamedTuple, Optional

from ndf.core.tracker import FILTER_KEY, Ticket
from ndf.domains.tickets import read, ticket_filter
from ndf.domains.tickets.clues import Clues, plain_name
from ndf.domains.tickets.ticket_filter import CUSTOM, INCLUDE, WORDS, Item

HIT, SHARE = 0.9, 0.8
# 候補の点（`rate` と `share` の積）の差がこれより小さく、当たるチケットが違えば、割れたとみなす
CLOSE = 0.05
# 見本がこれより少なければ、根拠が弱いとする
FEW = 5
# カスタムフィールドの値がこれより長ければ、本文とみなして使わない
_LONG = 50

Doc = dict[str, Any]
Key = tuple[str, Optional[int]]

# ID で決める条件の項目 → 読んだチケットの項目の頭と、人が読む名前。親チケットは 1 つのまとまりしか指さないので候補にしない
_FIELDS: dict[str, tuple[str, str]] = {
    Item.trackers: ("tracker", "トラッカー"),
    Item.categories: ("category", "カテゴリ"),
}
# バージョンは次のバージョンが当たらなくなるので、ほかのフィールドの後に試す
_VERSIONS: dict[str, tuple[str, str]] = {Item.versions: ("fixed_version", "対象バージョン")}
_ALL_FIELDS = {**_FIELDS, **_VERSIONS}


class Pool(NamedTuple):
    """候補を比べる材料。どれも `base`（プロジェクトの条件）の中のチケット。`total` は `base` の外も含む見本の数。"""

    base: Doc
    own: tuple[Ticket, ...]
    others: tuple[Ticket, ...]
    opened: tuple[Ticket, ...]
    total: int

    def everyone(self) -> tuple[Ticket, ...]:
        return (*self.own, *self.others, *self.opened)

    def leaks(self, text: str) -> bool:
        """`text` がチケットの文か人の名前か（設定に書かない）。"""
        if len(text) > _LONG or "\n" in text:
            return True
        for t in self.everyone():
            people = [str(n) for n in (t.raw.get("author_name"), t.raw.get("assigned_to_name")) if n and len(n) > 1]
            if text.strip() in (t.subject.strip(), t.description.strip()) or any(plain_name(n) in plain_name(text) for n in people):
                return True
        return False


class Candidate(NamedTuple):
    """条件の候補。`doc` は設定に書く形、`label` は人が読む条件の名前、`hits` は当たるチケットの番号。"""

    doc: Doc
    label: str
    own: int
    others: int
    total: int
    hits: frozenset[int]
    opened: frozenset[int]

    @property
    def rate(self) -> float:
        """見本のうち当たる割合。"""
        return self.own / self.total if self.total else 0.0

    @property
    def share(self) -> float:
        """当たる閉じたものと見本のうち、見本の割合。"""
        return self.own / (self.own + self.others) if self.own else 0.0

    @property
    def good(self) -> bool:
        return self.rate >= HIT and self.share >= SHARE

    @property
    def score(self) -> float:
        return self.rate * self.share


class Picked(NamedTuple):
    """選んだ結果。`best` が無ければ決められず、`options` が人に聞く候補（点の高い順）。`weak` は根拠が弱いか。"""

    best: Optional[Candidate]
    options: tuple[Candidate, ...]
    weak: bool


def rule_of(doc: Doc) -> ticket_filter.TicketFilter:
    return ticket_filter.read_filter(doc, FILTER_KEY)


def _hit_numbers(rule: ticket_filter.TicketFilter, found: Iterable[Ticket]) -> frozenset[int]:
    return frozenset(int(t.number) for t in found if read.fits_filter(rule, t))


def measure_candidate(pool: Pool, extra: Doc, label: str) -> Candidate:
    """プロジェクトの条件に `extra` を足した候補を、読んだチケットで確かめる。"""
    doc = {**pool.base, **extra}
    rule = rule_of(doc)
    own, others, opened = (_hit_numbers(rule, found) for found in (pool.own, pool.others, pool.opened))
    return Candidate(doc, label, len(own), len(others), pool.total, own | others | opened, opened)


# --- フィールド ---


def _values_of_key(t: Ticket, key: Key) -> set[str]:
    name, number = key
    value = t.raw[CUSTOM].get(number) if number is not None else t.raw.get(f"{_ALL_FIELDS[name][0]}_id")
    return {v for v in ticket_filter.as_words(value) if v.strip()}


def _value_name(pool: Pool, key: Key, value: str) -> Optional[str]:
    """ID `value` の名前。人の名前を含むなど、設定に書けなければ None。"""
    head = _ALL_FIELDS[key[0]][0]
    name = next((t.raw.get(f"{head}_name") for t in pool.everyone() if str(t.raw.get(f"{head}_id")) == value), None)
    return None if not name or pool.leaks(name) else str(name)


def _field_name(pool: Pool, number: int) -> Optional[str]:
    names = (t.raw["custom_field_names"].get(number) for t in pool.everyone())
    name = next((n for n in names if n), None)
    return None if name is None or pool.leaks(name) else str(name)


def _put_name(row: Doc, name: Optional[str]) -> Doc:
    return row if name is None else {**row, "name": name}


def _id_with_name(value: str, name: Optional[str]) -> str:
    return value if name is None else f"{value}（{name}）"


def _field_part(pool: Pool, key: Key, values: Sequence[str]) -> Optional[tuple[Doc, str]]:
    """フィールド `key` が `values` のどれかである条件と、その名前。設定に書けない値があれば None。"""
    if key[1] is not None:
        if any(map(pool.leaks, values)):
            return None
        name = _field_name(pool, key[1])
        row = {**_put_name({"id": key[1]}, name), INCLUDE: [{"value": v} for v in values]}
        return {CUSTOM: [row]}, f"カスタムフィールド {_id_with_name(str(key[1]), name)} が {'・'.join(values)}"
    named = [(v, _value_name(pool, key, v)) for v in values]
    rows = [_put_name({"id": int(v)}, name) for v, name in named]
    return {key[0]: {INCLUDE: rows}}, f"{_ALL_FIELDS[key[0]][1]}が {'・'.join(_id_with_name(v, name) for v, name in named)}"


def _keys(pool: Pool) -> list[Key]:
    """試すフィールド（試す順）。"""
    custom = sorted({n for t in pool.everyone() for n in t.raw[CUSTOM]})
    return [*((name, None) for name in _FIELDS), *((CUSTOM, n) for n in custom), *((name, None) for name in _VERSIONS)]


def _own_values(pool: Pool, key: Key) -> list[str]:
    """見本に多く、ほかのチケットに少ない値（見本に多い順。起票には先頭の値が付く）。見本ごとに違う値を持つ項目は空。"""
    own = Counter(v for t in pool.own for v in _values_of_key(t, key))
    others = Counter(v for t in pool.others for v in _values_of_key(t, key))
    found = [v for v, n in sorted(own.items(), key=lambda row: (-row[1], row[0])) if n >= others[v]]
    return found if len(found) * 2 <= max(sum(own.values()), 2) else []


def _fields_by_own(pool: Pool) -> list[Candidate]:
    """見本の値から作るフィールドの候補。1 つで足りなければ 2 つを合わせる。"""
    parts = [part for key in _keys(pool) if (values := _own_values(pool, key)) and (part := _field_part(pool, key, values))]
    single = [measure_candidate(pool, *part) for part in parts]
    if any(c.good for c in single):
        return single
    pairs = [(a, b) for a, b in combinations(parts, 2) if not (CUSTOM in a[0] and CUSTOM in b[0])]
    return [*single, *(measure_candidate(pool, {**a[0], **b[0]}, f"{a[1]}、かつ{b[1]}") for a, b in pairs)]


def _fields_by_name(pool: Pool, words: Collection[str]) -> list[Candidate]:
    """値の名前がリポジトリの名前か README の語と同じフィールドの候補。"""
    wanted = set(map(plain_name, words))
    out = []
    for key in _keys(pool):
        head = _ALL_FIELDS[key[0]][0] if key[1] is None else ""
        seen = {v: v if key[1] is not None else str(t.raw.get(f"{head}_name")) for t in pool.everyone() for v in _values_of_key(t, key)}
        values = sorted(v for v, name in seen.items() if plain_name(name) in wanted)
        part = _field_part(pool, key, values) if values else None
        out += [] if part is None else [measure_candidate(pool, *part)]
    return out


# --- 題と説明の語 ---


def _word_part(words: Sequence[str]) -> tuple[Doc, str]:
    return {WORDS: {INCLUDE: list(words)}}, f"題か説明の語が {'・'.join(words)}"


def _word_candidates(pool: Pool, words: Iterable[str]) -> list[Candidate]:
    """1 語ずつの候補と、見本に多い語を合わせた候補。語はリポジトリの側の文から作ったものだけを受ける。"""
    usable = [w for w in words if not pool.leaks(w)]
    single = [(w, measure_candidate(pool, *_word_part([w]))) for w in usable]
    single = [(w, c) for w, c in single if c.hits]
    sharp = [w for w, c in single if c.share >= SHARE]
    return [*(c for _, c in single), *([measure_candidate(pool, *_word_part(sharp))] if len(sharp) > 1 else [])]


# --- 選ぶ ---


def _best_of(good: Sequence[Candidate], near: float) -> Optional[Candidate]:
    """最も点の高い候補。点の近い候補が違うチケットに当たるなら、割れているので None。"""
    top = max(c.score for c in good)
    close = [c for c in good if top - c.score < near]
    return close[0] if len({c.hits for c in close}) == 1 else None


def _by_own(pool: Pool, clues: Clues) -> Picked:
    stages = (
        lambda: [measure_candidate(pool, {}, "プロジェクトだけ")],
        lambda: _fields_by_own(pool),
        lambda: _word_candidates(pool, (*clues.names, *clues.words)),
    )
    tried: list[Candidate] = []
    for stage in stages:
        found = stage()
        tried += found
        good = [c for c in found if c.good]
        if good:
            best = _best_of(good, CLOSE)
            return Picked(best, _ranked(good if best is None else tried), pool.total < FEW)
    return Picked(None, _ranked(tried), pool.total < FEW)


def _by_name(pool: Pool, clues: Clues, project: Collection[str]) -> Picked:
    """見本が無いときの選び方。プロジェクト・フィールドの値・語のうち、リポジトリの名前と README に合うものを選ぶ。"""
    whole = measure_candidate(pool, {}, "プロジェクトだけ")
    if set(map(plain_name, clues.names)) & set(map(plain_name, project)):
        return Picked(whole, (whole,), True)
    names = [n for n in clues.names if not pool.leaks(n)]
    for found in (
        _fields_by_name(pool, clues.names),
        _fields_by_name(pool, clues.words),
        _word_candidates(pool, names),
        _word_candidates(pool, clues.words),
    ):
        if found:
            return Picked(_best_of(found, 1.0), (*_ranked(found), whole), True)
    return Picked(None, (whole,), True)


def _ranked(found: Sequence[Candidate]) -> tuple[Candidate, ...]:
    """当たるチケットが同じ候補を 1 つにして、点の高い順に並べる。"""
    first: Mapping[frozenset[int], Candidate] = {c.hits: c for c in reversed(found) if c.hits}
    return tuple(sorted((c for c in found if first.get(c.hits) is c), key=lambda c: -c.score))


def choose_filter(pool: Pool, clues: Clues, project: Collection[str]) -> Picked:
    """候補から条件を選ぶ。`project` は設定のプロジェクトの識別子と名前。"""
    return _by_own(pool, clues) if pool.total else _by_name(pool, clues, project)
