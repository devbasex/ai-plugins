"""文書の断片の分け方・組み立て方・網羅の判定（純粋な関数。#6088）。

文書の一式を、リポジトリには細かい断片（`docs/<対象>/fragments/<文書のパス>/<順番>[-<名前>].md`）で置き、
組み立てた文書（`docs/<対象>/<文書のパス>.md`。まとめの文書）は追跡しないか、版上げの PR だけが組み立てて入れる（#6835）。
並行する Issue が同じセクションへ書き足すとき、同じファイルに行を足さずに別名のファイルを足すので、マージで衝突しない。

断片は段落・見出し・コードブロック・表の 1 行・箇条書きの 1 項目のどれか 1 つである。組み立ては断片を順番の
昇順に並べ、空行を挟んでつなぐ。表の行と箇条書きの項目は、前の断片と同じ表・同じ箇条書きの続きなら空行を挟まない。
表の見出しの 2 行は新しい表の始まりなので、前が表でも空行を挟む。frontmatter の直後に空行の無い文書は、frontmatter と
次のかたまりを 1 つの断片にする。組み立て直して元と 1 字でも違う文書は分けない（`roundtrip_gap`）。

`carry` は、まとめの文書に直に書いた変更（分ける前に作られた PR など）を断片の変更へ移す。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Optional

# 分けるときの順番の間隔。間に断片を足せるように空ける
STEP = 100
# 順番の桁数の最小
WIDTH = 5
# 箇条書きの項目の始まり（記号の箇条書き・番号の箇条書き）
LIST_ITEM = re.compile(r"^(?:([-*+])|(\d+)\.) ")
# 断片のファイル名（順番・任意の名前）
NAME = re.compile(r"^(\d+)(?:-[^/]+)?\.md$")
FENCE = re.compile(r"^(```|~~~)")
# 表の見出しの区切りの行（`| --- | :-: |`）
TABLE_RULE = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+\s*$")


class PartsError(ValueError):
    """断片の名前が決まりに合わない・網羅の設定が読めない。"""


def _front_matter(lines: Sequence[str]) -> tuple[list[list[str]], list[str], int]:
    """先頭の frontmatter の扱い（済んだかたまり・続くかたまりの始まり・読み終えた行の数）。

    直後に空行が無ければ、次のかたまりと 1 つにする（組み立てで空行を足さない）。"""
    if not (lines and lines[0] == "---" and "---" in lines[1:]):
        return [], [], 0
    i = lines.index("---", 1) + 1
    head = list(lines[:i])
    return ([], head, i) if i < len(lines) and lines[i].strip() else ([head], [], i)


def _fenced_blocks(lines: Sequence[str]) -> list[list[str]]:
    """空行で区切ったかたまり。コードブロックと先頭の frontmatter は中の空行で切らない。"""
    blocks, cur, i = _front_matter(lines)
    fence = ""
    for line in lines[i:]:
        if fence:
            cur.append(line)
            if line.startswith(fence):
                fence = ""
            continue
        m = FENCE.match(line)
        if m:
            fence = m.group(1)
            cur.append(line)
            continue
        if line.strip():
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def _block_parts(block: list[str]) -> list[list[str]]:
    """表は見出しの 2 行と各行に、箇条書きは項目ごとに分ける。ほかは 1 つ。"""
    if len(block) > 2 and all(line.startswith("|") for line in block):
        return [block[:2]] + [[row] for row in block[2:]]
    if LIST_ITEM.match(block[0]):
        items: list[list[str]] = []
        for line in block:
            if LIST_ITEM.match(line) or not items:
                items.append([line])
            else:
                items[-1].append(line)
        return items
    return [block]


def split_parts(text: str) -> list[str]:
    """文書を断片の並びに分ける。各断片は末尾に改行を 1 つ持つ。"""
    return ["\n".join(p) + "\n" for b in _fenced_blocks(text.splitlines()) for p in _block_parts(b)]


def _tight(prev: str, nxt: str) -> bool:
    """`nxt` が `prev` と同じ表・同じ箇条書きの続きか（空行を挟まない）。"""
    last = prev.rstrip("\n").splitlines()[-1] if prev.strip() else ""
    lines = nxt.splitlines()
    first = lines[0] if nxt.strip() else ""
    if first.startswith("|") and last.startswith("|"):
        return not (len(lines) > 1 and TABLE_RULE.match(lines[1]))  # 見出しの 2 行は新しい表
    a, b = LIST_ITEM.match(prev.splitlines()[0] if prev.strip() else ""), LIST_ITEM.match(first)
    # 記号の箇条書きと番号の箇条書きは別の箇条書き
    return a is not None and b is not None and (a.group(1) is None) == (b.group(1) is None)


def join_parts(parts: Sequence[str]) -> str:
    """断片の並びを 1 つの文書にする。"""
    out: list[str] = []
    prev = ""
    for part in parts:
        body = part.strip("\n")
        if not body:
            continue
        if out and not _tight(prev, body):
            out.append("")
        out.append(body)
        prev = body
    return "\n".join(out) + "\n" if out else ""


def roundtrip_gap(text: str) -> Optional[str]:
    """分けて組み立て直すと元と違うなら、最初に違う行の説明。同じなら None。"""
    again = join_parts(split_parts(text))
    if again == text:
        return None
    a, b = text.splitlines(keepends=True), again.splitlines(keepends=True)
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    where = repr(a[at]) if at < len(a) else "文書の末尾"
    return f"{at + 1} 行目（{where}）が組み立て直すと元に戻らない（空行の数・空白だけの行・末尾の改行など）"


def part_names(count: int) -> list[str]:
    """分けた断片のファイル名（`00100.md` から間隔 `STEP` で）。"""
    width = max(WIDTH, len(str(count * STEP)))
    return [f"{(i + 1) * STEP:0{width}d}.md" for i in range(count)]


def order_key(name: str) -> tuple[int, str]:
    """断片のファイル名の並べ順（順番の数・名前）。決まりに合わなければ `PartsError`。"""
    m = NAME.match(name)
    if m is None:
        raise PartsError(f"断片のファイル名が `<順番>[-<名前>].md` でない: {name}")
    return int(m.group(1)), name


def ordered(file_names: Iterable[str]) -> list[str]:
    return sorted(file_names, key=order_key)


@dataclass(frozen=True)
class Rule:
    """網羅の決まり。`document` の断片のどれかが、先頭の行に `names` の 1 つずつを持つこと。"""

    what: str
    chapter: str
    names: tuple[str, ...]


def _head_names(line: str, name: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", line) is not None


def uncovered_names(rule: Rule, parts: Mapping[str, Sequence[str]]) -> list[str]:
    """断片の無い名前。`parts` は文書のパス → 断片の本文の並び。"""
    heads = [p.splitlines()[0] for p in (parts[rule.chapter] if rule.chapter in parts else ()) if p.strip()]
    return [n for n in rule.names if not any(_head_names(h, n) for h in heads)]


@dataclass
class Carried:
    """まとめの文書への変更を断片へ移した結果。`writes` は断片のファイル名 → 本文、`removes` は消す断片、`left` は移せない変更の説明。"""

    writes: dict[str, str] = field(default_factory=dict)
    removes: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)


def _first_line_of(parts: Sequence[str]) -> str:
    first = next((p.strip().splitlines()[0] for p in parts if p.strip()), "")
    return f"「{first[:60]}」"


def _between(lo: int, hi: int, count: int) -> list[int]:
    """`lo` と `hi` の間（両端を含まない）に等しく空けた `count` 個の順番。空きが足りなければ空。"""
    gap = (hi - lo) // (count + 1)
    return [lo + gap * (k + 1) for k in range(count)] if gap >= 1 else []


def _anchor(a_len: int, i1: int, hit: Sequence[int], where: Mapping[int, int], count: int) -> Optional[tuple[int, int]]:
    """足す断片を置く所（前の断片と次の断片の、今の断片の並びの位置）。`hit` は置き換える今の断片。前後が見つからなければ None。"""
    if hit:
        return hit[0] - 1, hit[-1] + 1
    if i1 > 0 and i1 - 1 in where:
        return where[i1 - 1], where[i1 - 1] + 1
    if i1 < a_len and i1 in where:
        return where[i1] - 1, where[i1]
    return (count - 1, count) if a_len == 0 else None


def _fresh_names(names: Sequence[str], at: tuple[int, int], count: int, taken: Iterable[str]) -> list[str]:
    """位置 `at` の前後の断片の順番の間に足す `count` 個の断片の名前。空きが足りない・残る断片の名前（`taken`）と重なれば空。"""
    prev, nxt = at
    lo = order_key(names[prev])[0] if prev >= 0 else 0
    hi = order_key(names[nxt])[0] if nxt < len(names) else lo + STEP * (count + 1)
    numbers = _between(lo, hi, count)
    width = max([WIDTH, *(len(str(order_key(n)[0])) for n in names)])
    fresh = [f"{n:0{width}d}.md" for n in numbers]
    return [] if set(fresh) & set(taken) else fresh


def _put_between(out: Carried, names: Sequence[str], at: Optional[tuple[int, int]], added: Sequence[str]) -> None:
    """足した断片の本文 `added` を、位置 `at`（`_anchor`）の前後の断片の間へ置く。置く所が無ければ `left` へ書く。"""
    fresh = _fresh_names(names, at, len(added), set(names) - set(out.removes)) if at else []
    if not fresh:
        out.left.append(f"{_first_line_of(added)} を足した所（前後の断片が見つからないか、順番の間が空いていない）")
    out.writes.update(dict(zip(fresh, added)))


def _same_places(a: Sequence[str], b: Sequence[str]) -> dict[int, int]:
    """`a` の断片の位置 → 並びで照らして同じ `b` の断片の位置。"""
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return {m.a + k: m.b + k for m in blocks for k in range(m.size)}


def carry_parts(old: str, new: str, fragments: Sequence[tuple[str, str]]) -> Carried:
    """まとめの文書を `old` から `new` へ変えた変更を、今の断片（並べた順のファイル名と本文）の変更へ移す。

    `old` の断片が今の断片のどれと同じかを並びで照らし、変えた所・消した所はその断片を書き換え・消し、足した所は前後の
    断片の順番の間に新しい断片を足す。今の断片に見つからない所（マージ先も変えた所）は移さずに `left` へ書く。"""
    a, b = split_parts(old), split_parts(new)
    names = [n for n, _ in fragments]
    where = _same_places(a, [t for _, t in fragments])
    out = Carried()
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if any(i not in where for i in range(i1, i2)):
            out.left.append(f"{_first_line_of(a[i1:i2])} の変更（マージ先も変えた所）")
            continue
        hit = [where[i] for i in range(i1, i2)]
        if tag == "replace" and len(hit) == j2 - j1:
            out.writes.update({names[f]: b[j] for f, j in zip(hit, range(j1, j2))})
            continue
        out.removes += [names[f] for f in hit]
        if j1 < j2:
            _put_between(out, names, _anchor(len(a), i1, hit, where, len(names)), b[j1:j2])
    out.removes = [n for n in dict.fromkeys(out.removes) if n not in out.writes]
    return out
