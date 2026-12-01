"""版上げの PR の本文の変更点のブロックを、含む PR の本文から組む（純粋な関数。#4882）。

ブロックは単位ごとに 1 つで、開始のマーカー `<!-- ndf:release-notes <単位> <バージョン> #<番号>… -->` から終わりのマーカーまで
である。中身は含む PR の本文の「利用者向けの変化」と「移行の手順」の箇条だけから組み、人や AI の編集を挟まない（不変条件 I1）。

| PR の本文 | ブロックでの扱い |
| --- | --- |
| 「利用者向けの変化」の箇条 | 番号の順に、1 行目の末尾へ `（#番号）` を付けて並べる。子の箇条・続きの行は字下げして残す |
| 「利用者向けの変化」が無い・「無し」「なし」だけ | `- <題名>（#番号）` の 1 行 |
| 「移行の手順」の箇条 | 番号の順に `（#番号）` つきで並べる。全 PR に無ければ見出しを置かない |
| 「置き換える箇条」の `- #<指す PR>: <文>` | 指す PR が同じブロックにあり、正規化した文が項目の 1 行目と一致すれば、その項目を変化から外す。当たらなければ `unmatched` |

セクションの見出しは `contracts/domains/pr-body.json` の行 `changes`・`migration`・`replaces` が持つ。セクションは次の `## ` の見出し・
行のマーカー・末尾の署名の前までで、コードブロックの中の行は見出しにも箇条にも数えない。closing keywords と参照だけの行は項目に入れず、
文の中や題名に混ざった closing keywords は語を外して参照だけを残す（`Fixes #12` → `#12`）。版上げの PR の本文に写ると、
本番へのマージで課題を閉じうるため。コードブロックの中の行は GitHub が closing keywords として読まないので変えない。

読む側（`blocks` から `mismatched` まで）は、版上げの PR の本文のブロックを読み戻し、版上げのコミットの行 `Ndf-Notes` の値と照らす。
マーカーは行頭に置いた行だけを数える。組んだブロックの中の行は、マーカーとは別に行頭の `- `・見出し・空行か字下げした行なので、
PR の本文がマーカーを引用しても組を取り違えない。
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.contracts import facts, limits
from ndf.contracts.closing import CLOSING
from ndf.core import release_approval
from ndf.domains.release import approval_decide, record_decide

_NS = identity.FIXED_WORDS["workflow_namespace"]
START_MARK = f"<!-- {_NS}:release-notes"
END_MARK = f"<!-- {_NS}:release-notes-end -->"
# 版上げのコミットに書く、単位ごとの変更点の SHA-256 の行の名前
TRAILER = "Ndf-Notes"
# 承認済みの head から組み直すときの知らせのコメントの目印（目印と head の SHA で、同じ知らせを足さない）
RESET_MARK = f"<!-- {_NS}:release-notes-reset -->"
# PR の本文の部品の表と、変更点に使うセクションの行
PR_BODY = "pr-body"
CHANGES, MIGRATION, REPLACES = "changes", "migration", "replaces"
# 提示のコメントの長さの上限の方針
BODY_LIMIT = "github.body-chars"
# 中身が無いことを表す語（これだけのセクションは無いのと同じ）
_NONE_WORDS = frozenset({"無し", "なし"})
_ITEM = "- "
_FENCE = re.compile(r"^\s*(```|~~~)")
_REPLACE = re.compile(r"^-\s+#(\d+)\s*[:：]\s*(\S.*?)\s*$")
# 項目の 1 行目の末尾の番号（`（#N…）`・`(#N…)`。続けて付いていればすべて）
_TAIL_REFS = re.compile(r"(?:\s*[（(]#\d+[^）)]*[）)])+\s*$")
# closing keywords の行で、語と参照のほかに残ってよい字
_CLOSING_REST = " \t-*,、"
# 行頭のマーカーの行（開始の行の単位・バージョン・番号と、終わりの行）。行末の空白と CR はマーカーの範囲に含めない
_START_LINE = re.compile(
    rf"^{re.escape(START_MARK)} (?P<unit>\S+) (?P<version>\S+) (?P<pulls>none|#\d+(?: #\d+)*) -->(?=[ \t\r]*$)", re.MULTILINE
)
_ANY_START = re.compile(rf"^{re.escape(START_MARK)} ", re.MULTILINE)
_END_LINE = re.compile(rf"^{re.escape(END_MARK)}(?=[ \t\r]*$)", re.MULTILINE)
_NOTES_LINE = re.compile(rf"^{TRAILER}: (?P<unit>\S+) (?P<version>\S+) (?P<sha256>[0-9a-f]{{64}})[ \t\r]*$", re.MULTILINE)
# 承認資料の行「当たらなかった置き換える箇条: …」の見出しの部分
_UNMATCHED_LABEL = "当たらなかった置き換える箇条: "
# 提示のコメントの形の長さを求めるときの、提示したコミットと資料の SHA-256 の仮の値
_HEAD_PLACEHOLDER, _SHA256_PLACEHOLDER = "0" * 40, "0" * 64


class NotesError(ValueError):
    """本文にあるはずのブロックが無い。"""


class Replace(NamedTuple):
    """置き換える箇条の 1 行。`source` は書いた PR（`sections` の戻り値では 0。`build` が埋める）、`target` は指す PR。"""

    source: int
    target: int
    text: str


class Sections(NamedTuple):
    """PR の本文の 3 つのセクション。項目は 1 行目が `- ` の文字列で、先頭だけは地の文（`- ` で始まらない）のことがある。"""

    changes: tuple[str, ...]
    changes_present: bool
    migration: tuple[str, ...]
    replaces: tuple[Replace, ...]


class Block(NamedTuple):
    """本文から読み戻した 1 組のブロック。`start` は開始のマーカーの行の先頭、`end` は終わりのマーカーの末尾（`text == 本文[start:end]`）。"""

    unit: str
    version: str
    pulls: tuple[int, ...]
    start: int
    end: int
    text: str


class PullBody(NamedTuple):
    number: int
    title: str
    body: str


class UnitInput(NamedTuple):
    """1 単位の入力。`pulls` は番号の小さい順で、本文はすべて取得済み。"""

    unit: str
    version: str
    pulls: tuple[PullBody, ...]


class UnitNotes(NamedTuple):
    unit: str
    version: str
    pulls: tuple[int, ...]
    block: str
    sha256: str


class Composed(NamedTuple):
    notes: tuple[UnitNotes, ...]
    unmatched: tuple[Replace, ...]


class _Line(NamedTuple):
    text: str
    code: bool
    # 項目の続きの行として行頭に空白を 2 つ足すか（字下げの無い行と、字下げの無いコードブロックの行）
    pad: bool


def _heading(section: str) -> str:
    return facts.value(PR_BODY, section, "text")


def _change_section_lines(body: str) -> dict[str, list[_Line]]:
    """本文をセクションごとの行に分ける（見出しの行・区切りの行・closing keywords の行は含まず、文の中の closing keywords は外す）。"""
    heads = {_heading(s): s for s in (CHANGES, MIGRATION, REPLACES)}
    stops = tuple(r["text"] for r in facts.rows(PR_BODY) if r["kind"] != "section")
    out: dict[str, list[_Line]] = {s: [] for s in heads.values()}
    current: str | None = None
    fence: str | None = None
    fence_pad = False
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        opener = _FENCE.match(line)
        in_code = fence is not None
        if not in_code:
            if line.startswith("## "):
                current = heads.get(line.rstrip())
                continue
            if line.startswith(stops):
                current = None
                continue
            if _closing_only(line):
                continue
        if in_code:
            fence = None if opener and opener.group(1) == fence else fence
        elif opener:
            fence, fence_pad = opener.group(1), not line[:1].isspace()
        if current is not None:
            code = in_code or opener is not None
            out[current].append(_Line(line if code else _defuse(line), code, fence_pad if code else not line[:1].isspace()))
    return out


def _closing_only(line: str) -> bool:
    rest = CLOSING.sub("", line)
    return rest != line and not rest.strip(_CLOSING_REST)


def _defuse(text: str) -> str:
    """closing keywords の語を外して参照だけを残す。外した後に新しく語と参照が並ぶこと（`fix Fixes #1`）があるので、変わらなくなるまで繰り返す。"""
    while (got := CLOSING.sub(lambda m: m.group(1), text)) != text:
        text = got
    return text


def _split_items(lines: Iterable[_Line]) -> tuple[str, ...]:
    """セクションの行を項目に分ける。`- ` の行から次の `- ` の行の前までが 1 項目で、その前の地の文は先頭の項目にする。"""
    items: list[list[str]] = []
    in_item = False
    for ln in lines:
        if not ln.code and ln.text.startswith(_ITEM):
            items.append([ln.text])
            in_item = True
        elif not items:
            if ln.text.strip():
                items.append([ln.text])
        else:
            items[-1].append("  " + ln.text if in_item and ln.pad and ln.text else ln.text)
    for item in items:
        while not item[-1].strip():
            item.pop()
    got = tuple("\n".join(item) for item in items)
    return () if _is_none(got) else got


def _is_none(items: Sequence[str]) -> bool:
    words = [w.strip().removeprefix(_ITEM).strip().rstrip("。") for item in items for w in item.split("\n") if w.strip()]
    return all(w in _NONE_WORDS for w in words)


def sections(body: str) -> Sections:
    """PR の本文から、利用者向けの変化・移行の手順・置き換える箇条の 3 つのセクションを取り出す。"""
    scanned = _change_section_lines(body)
    changes = _split_items(scanned[CHANGES])
    replaces = tuple(
        Replace(0, int(m.group(1)), m.group(2)) for ln in scanned[REPLACES] if not ln.code for m in [_REPLACE.match(ln.text)] if m
    )
    return Sections(changes, bool(changes), _split_items(scanned[MIGRATION]), replaces)


def has_notes(body: str) -> bool:
    """「利用者向けの変化」か「移行の手順」のどちらかに、「無し」「なし」以外の中身があるか。"""
    got = sections(body)
    return got.changes_present or bool(got.migration)


def _with_refs(items: Sequence[str], pull: PullBody) -> list[str]:
    """項目の 1 行目の末尾へ `（#番号）` を付ける。地の文の項目は `- <題名>（#番号）` の下へ字下げして置く。"""
    out = []
    for item in items:
        if item.startswith(_ITEM):
            first, sep, rest = item.partition("\n")
            out.append(f"{first}（#{pull.number}）{sep}{rest}")
        else:
            out.append("\n".join([_title_line(pull), *("  " + w if w else w for w in item.split("\n"))]))
    return out


def _title_line(pull: PullBody) -> str:
    return f"{_ITEM}{_defuse(pull.title)}（#{pull.number}）"


def _change_items(pull: PullBody, got: Sections) -> list[str]:
    return _with_refs(got.changes, pull) if got.changes_present else [_title_line(pull)]


def _item_key(text: str) -> str:
    """置き換える箇条と項目を比べるキー（closing keywords の語・行末の PR の参照・先頭の `- `・空白の違いを数えない）。"""
    return " ".join(_TAIL_REFS.sub("", _defuse(text).removeprefix(_ITEM)).split())


def _apply_replaces(changes: dict[int, list[str]], replaces: Iterable[Replace]) -> list[Replace]:
    """同じブロックの PR を指す置き換える箇条を当て、当たらなかった箇条を返す。比べるのは指す PR の項目だけ。"""
    unmatched = []
    for r in replaces:
        items = changes[r.target] if r.target in changes else []
        want = _item_key(r.text)
        hit = [i for i in items if _item_key(i.partition("\n")[0]) == want]
        if not hit:
            unmatched.append(r)
        for i in hit:
            items.remove(i)
    return unmatched


def _compose_unit(unit: UnitInput) -> tuple[UnitNotes, list[Replace]]:
    got = {p.number: sections(p.body) for p in unit.pulls}
    changes = {p.number: _change_items(p, got[p.number]) for p in unit.pulls}
    replaces = [r._replace(source=p.number) for p in unit.pulls for r in got[p.number].replaces]
    unmatched = _apply_replaces(changes, replaces)
    migration = [m for p in unit.pulls for m in _with_refs(got[p.number].migration, p)]
    numbers = tuple(p.number for p in unit.pulls)
    block = render_block(unit.unit, unit.version, numbers, [c for n in numbers for c in changes[n]], migration)
    return UnitNotes(unit.unit, unit.version, numbers, block, digest(block)), unmatched


def build(units: Sequence[UnitInput]) -> Composed:
    """単位ごとの入力から、置き換える箇条を当てたブロックと SHA-256、当たらなかった箇条を組む。"""
    notes, unmatched = [], []
    for unit in units:
        got, missed = _compose_unit(unit)
        notes.append(got)
        unmatched.extend(missed)
    return Composed(tuple(notes), tuple(unmatched))


def _sub_heading(section: str) -> str:
    """PR の本文の `## ` の見出しを、ブロックの中の `#### ` の見出しにする。"""
    return "#### " + _heading(section).removeprefix("## ")


def render_block(unit: str, version: str, pulls: Sequence[int], changes: Sequence[str], migration: Sequence[str]) -> str:
    """開始と終わりのマーカーで囲んだ 1 単位のブロック。番号が 0 件なら開始のマーカーの番号は `none`。"""
    numbers = " ".join(f"#{n}" for n in pulls) if pulls else "none"
    lines = [f"{START_MARK} {unit} {version} {numbers} -->", _sub_heading(CHANGES)]
    if changes:
        lines += ["", *changes]
    if migration:
        lines += ["", _sub_heading(MIGRATION), "", *migration]
    return "\n".join([*lines, END_MARK])


def digest(block: str) -> str:
    """改行を LF にそろえ、各行の末尾の空白を除いた文字列の SHA-256（GitHub の画面で保存すると改行が変わるため）。"""
    text = "\n".join(w.rstrip() for w in block.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def excess(material: str, fixed: Optional[release_approval.Fixed] = None, repo: str = "", number: int = 0) -> int:
    """本文を提示のコメントの形にした長さが上限を超えた文字数（0 以下は収まる）。"""
    shaped = approval_decide.render_request(material, _HEAD_PLACEHOLDER, _SHA256_PLACEHOLDER, fixed, repo, number)
    return len(shaped) - int(limits.value("github.body-chars", "count"))


def pull_chars(units: Sequence[UnitInput]) -> list[tuple[int, int]]:
    """PR ごとに変更点へ入る文字数（置き換える箇条を当てる前）を、大きい順に返す（上限を超えたときの `items`）。"""
    total: dict[int, int] = defaultdict(int)
    for unit in units:
        for p in unit.pulls:
            got = sections(p.body)
            total[p.number] += sum(len(t) for t in [*_change_items(p, got), *_with_refs(got.migration, p)])
    return sorted(total.items(), key=lambda kv: (-kv[1], kv[0]))


def _pull_list(numbers: Sequence[int]) -> str:
    return "、".join(f"#{n}" for n in numbers) if numbers else "無し"


def unmatched_line(unmatched: Sequence[Replace]) -> str:
    """承認資料の行「当たらなかった置き換える箇条: …」（`#<書いた PR> → #<指す PR>: <文>` を並べる）。"""
    listed = "、".join(f"#{r.source} → #{r.target}: {r.text}" for r in unmatched) if unmatched else "無し"
    return f"{_ITEM}{_UNMATCHED_LABEL}{listed}"


def placement_lines(representative: str, outside: Sequence[int], unplaced: Sequence[int], unmatched: Sequence[Replace]) -> list[str]:
    """承認資料の「利用者向けの変化」のうち、振り分けの 3 行。"""
    return [
        f"{_ITEM}どの単位のディレクトリも変えていないので {representative} に載せた PR: {_pull_list(outside)}",
        f"{_ITEM}どの単位の変更点にも載らない PR: {_pull_list(unplaced)}",
        unmatched_line(unmatched),
    ]


def blocks(text: str) -> list[Block]:
    """本文から、開始と終わりのマーカーがそろった組を読み戻す。間に別の開始のマーカーがある組と、片方だけのマーカーは返さない。"""
    marks = sorted([(m.start(), "start") for m in _ANY_START.finditer(text)] + [(m.start(), "end") for m in _END_LINE.finditer(text)])
    out = []
    for (pos, kind), (end_pos, after) in zip(marks, marks[1:]):
        start = _START_LINE.match(text, pos) if kind == "start" and after == "end" else None
        if start is None:
            continue
        end = end_pos + len(END_MARK)
        pulls = () if start["pulls"] == "none" else tuple(int(w[1:]) for w in start["pulls"].split())
        out.append(Block(start["unit"], start["version"], pulls, pos, end, text[pos:end]))
    return out


def inner_spans(text: str) -> list[tuple[int, int]]:
    """組になったマーカーごとの、開始のマーカーの行の先頭から終わりのマーカーの行の末尾までの範囲（伏せ字の規則を当てる範囲）。"""
    return [(b.start, b.end) for b in blocks(text)]


def _replace_unmatched_line(text: str, line: str) -> str:
    return re.sub(rf"^{re.escape(_ITEM + _UNMATCHED_LABEL)}[^\r\n]*", lambda _: line, text, flags=re.MULTILINE)


def replace_blocks(body: str, notes: Sequence[UnitNotes], unmatched: str) -> str:
    """本文の単位ごとのブロックと、ブロックの外の「当たらなかった置き換える箇条」の行だけを置き換える。

    `notes` の単位とバージョンのブロックが本文に無ければ `NotesError`。行が本文に無ければ足さない。
    """
    found = blocks(body)
    keys = {(b.unit, b.version) for b in found}
    missing = [f"{n.unit} {n.version}" for n in notes if (n.unit, n.version) not in keys]
    if missing:
        raise NotesError(f"本文に変更点のブロックが無い: {'、'.join(missing)}")
    new = {(n.unit, n.version): n.block for n in notes}
    out, pos = [], 0
    for b in found:
        key = (b.unit, b.version)
        out += [_replace_unmatched_line(body[pos : b.start], unmatched), new[key] if key in new else b.text]
        pos = b.end
    return "".join([*out, _replace_unmatched_line(body[pos:], unmatched)])


def release_body(block: str) -> str:
    """ブロックからマーカーの行を外し、`#### ` の見出しを `## ` にした Release の本文（改行は LF）。"""
    lines = block.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and _START_LINE.match(lines[0]):
        lines = lines[1:]
    if lines and _END_LINE.match(lines[-1]):
        lines = lines[:-1]
    heads = {_sub_heading(s): _heading(s) for s in (CHANGES, MIGRATION)}
    return "\n".join(heads[w.rstrip()] if w.rstrip() in heads else w for w in lines)


def notes_trailer(unit: str, version: str, sha256: str) -> str:
    """版上げのコミットへ書く、単位 1 つの変更点の SHA-256 の行。"""
    return f"{TRAILER}: {unit} {version} {sha256}"


def notes_of_message(message: str) -> dict[tuple[str, str], str]:
    """1 つのコミットのメッセージの `Ndf-Notes` の行の、(単位, バージョン) から SHA-256 への対応。形の崩れた行は読まない。"""
    return {(m["unit"], m["version"]): m["sha256"] for m in _NOTES_LINE.finditer(message)}


def recorded(commits: Sequence[Mapping[str, Any]], head: str) -> dict[tuple[str, str], str] | None:
    """`head` から first-parent でたどり、`Ndf-Notes` の行を持つ最も新しいコミットの全単位の値。どのコミットも持たなければ None。"""
    return next((got for m in record_decide.first_parent_messages(commits, head) if (got := notes_of_message(m))), None)


def mismatched(body: str, recorded: Mapping[tuple[str, str], str]) -> list[str]:
    """値と一致しない単位（ブロックが無い単位を含む）の `<単位> <バージョン>`。同じ単位のブロックが複数あれば、すべて一致を求める。"""
    found: dict[tuple[str, str], list[str]] = defaultdict(list)
    for b in blocks(body):
        found[(b.unit, b.version)].append(digest(b.text))
    return [f"{u} {v}" for (u, v), sha in recorded.items() if not found[(u, v)] or any(d != sha for d in found[(u, v)])]


def reset_notice(head: str) -> str:
    """承認済みの head `head` から変更点を組み直すときの知らせの 1 文（コメントと結果の要約に使う）。"""
    return f"変更点を組み直す。`{head}` への承認は組み直す前の内容へのものなので、承認し直してからマージする"


def reset_comment(head: str) -> str:
    """知らせのコメントの本文（目印の行と知らせの 1 文）。"""
    return f"{RESET_MARK}\n{reset_notice(head)}\n"
