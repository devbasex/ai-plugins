"""課題の本文の受け入れ条件と、その確認の区分の記録の読み書き（#2144・#1682。GitHub を呼ばない）。

受け入れ条件のセクション・確認の表の見出し・区分の語と、セクションと表の行の読み方は `ndf.core.plan.inputs_decide` が持ち、ここは
その上に手段の列と記録の書き込みを足す。

確認の区分の記録は `## 受け入れ条件の確認` のセクションの表（`| 条件 | 区分 | 手段 |`）で、区分は `マージ前`（マージ前に
確かめた。手段にテスト名か実行したコマンドを書く）か `リリース後`（リリースの後でしか確かめられない）である。
手段の無い `マージ前` の行は確かめていないので読まない。

実装のプランは worker の後に検証（`unrecorded`）を打ち、区分の記録の無い条件が残れば完了で返さない（#1682）。
要求の手動確認（マージ前）を行えなかった worker は手段を書けないので、その条件は記録の無いまま残る。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple, Optional

from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import DIGEST_CHARS

# 確認の表の手段の列の見出しと、リリース後の行の手段の欄
MEANS = "手段"
NO_MEANS = "—"
PRE_MERGE, POST_RELEASE = inputs.KINDS


class AcceptanceError(Exception):
    """記録の引数の誤り（受け入れ条件に無い番号・両方の区分に出る番号・本文に受け入れ条件が無い）。"""


class Criterion(NamedTuple):
    number: int
    text: str


class Check(NamedTuple):
    """1 つの受け入れ条件の確認の区分。means はマージ前に確かめた手段（リリース後なら空）。"""

    kind: str
    means: str


def criteria(body: str) -> list[Criterion]:
    """受け入れ条件の番号（上から 1 始まり）とチェックボックスの後の文。セクションが無ければ空。"""
    return [Criterion(i, text) for i, text in enumerate(inputs.criteria(body), start=1)]


# 今の確認の表の列（番号・区分・手段）
_HEAD = (*inputs.CHECKS_HEAD, MEANS)


def _parse_row(kind: str, means: str) -> Optional[Check]:
    """区分と手段のセルから Check を作る。区分の語が違う行と、手段の無いマージ前の行は読まない。"""
    if kind not in inputs.KINDS:
        return None
    stripped = means.strip("`").strip()
    if kind == PRE_MERGE and (not stripped or stripped == NO_MEANS):
        return None
    return Check(kind, "" if kind == POST_RELEASE else means)


def read_checks(body: str) -> dict[int, Check]:
    """`## 受け入れ条件の確認` の表を {条件の番号: Check} で返す。セクション・表・列が無ければ空。"""
    return inputs.check_values(body, _HEAD, lambda row: _parse_row(row[1], row[2]))


def unrecorded(body: str) -> list[Criterion]:
    """確認の区分の記録が無い受け入れ条件（手段の無いマージ前の行も記録が無いとみなす）。"""
    checks = read_checks(body)
    return [c for c in criteria(body) if c.number not in checks]


def merged(body: str, pre_merge: Mapping[int, str], post_release: Iterable[int]) -> dict[int, Check]:
    """本文の今の記録へ渡した区分を重ねた記録。受け入れ条件に無い番号・両方に出る番号は `AcceptanceError`。"""
    numbers = {c.number for c in criteria(body)}
    if not numbers:
        raise AcceptanceError(f"本文に受け入れ条件（`{inputs.HEADING}` のチェックボックス）が無い")
    post = set(post_release)
    both = sorted(post & set(pre_merge))
    if both:
        raise AcceptanceError(f"マージ前とリリース後の両方に渡した番号: {both}")
    unknown = sorted((post | set(pre_merge)) - numbers)
    if unknown:
        raise AcceptanceError(f"受け入れ条件に無い番号: {unknown}（本文の条件は 1〜{max(numbers)}）")
    checks = read_checks(body)
    checks.update({n: Check(PRE_MERGE, m) for n, m in pre_merge.items()})
    checks.update({n: Check(POST_RELEASE, "") for n in post})
    return checks


def checks_table(checks: Mapping[int, Check]) -> str:
    """`## 受け入れ条件の確認` のセクションの表（番号の順）。手段の `|` と改行は `inputs.cell` で書き、`read_checks` が元へ戻す。"""
    rows = [f"| {n} | {c.kind} | {inputs.cell(c.means) if c.kind == PRE_MERGE else NO_MEANS} |" for n, c in sorted(checks.items())]
    return "\n".join([*_head_lines(_HEAD), *rows])


def _head_lines(columns: Sequence[str]) -> list[str]:
    """表の見出しの行と、その下の区切りの行。"""
    return ["| " + " | ".join(columns) + " |", "| " + " | ".join(":---" for _ in columns) + " |"]


def recorded_rows(body: str, pre_merge: Mapping[int, str], post_release: Iterable[int]) -> dict[int, Optional[Check]]:
    """渡した番号の行だけで書いた表を単独で読み戻した {番号: Check}（読めない行は None）。本文の別の表や既存の行が
    混ざらないので、手段が `—` だけの行などの入力の誤りを本文の古い記録で隠さない（#3886 の r3-1）。"""
    checks = merged(body, pre_merge, post_release)
    numbers = [*pre_merge, *post_release]
    back = read_checks(f"{inputs.CHECKS_HEADING}\n\n{checks_table({n: checks[n] for n in numbers})}\n")
    return {n: back.get(n) for n in numbers}


def recorded_body(body: str, pre_merge: Mapping[int, str], post_release: Iterable[int]) -> str:
    """記録を書いた本文。セクションが無ければ末尾へ足し、あればセクションの中の表だけを置き換える（表が無ければ見出しの直後へ置く）。
    セクションの中の説明文・小見出しと、セクションの外は変えない。"""
    table = checks_table(merged(body, pre_merge, post_release))
    lines = inputs.body_lines(body)
    section = inputs.section_span(lines, inputs.CHECKS_HEADING)
    if section is None:
        return body.rstrip("\n") + f"\n\n{inputs.CHECKS_HEADING}\n\n{table}\n"
    start = section[0]
    # 置き換える表は read_checks が読む表と同じ（`inputs.checks_table_span`。#3886 の r4-1）
    span = inputs.checks_table_span(lines)
    if span is not None:
        # 置き換える最後の行がコメントを開いていれば、開きを残してコメントを保つ
        opening = inputs.opened_comment(lines, span[1] - 1)
        return "\n".join([*lines[: span[0]], *table.split("\n"), *opening, *lines[span[1] :]])
    rest = lines[start:]
    return "\n".join([*lines[:start], "", *table.split("\n"), *([""] if rest and rest[0].strip() else []), *rest])


class CopyRow(NamedTuple):
    """対応の記録の `tables` の 1 行（`criterion` は条件のハッシュ値）。表示用の番号と書式は持たない。"""

    criterion: str
    kind: str
    means: str


def table_text(table: inputs.RunTable) -> str:
    """表 1 つを `### 実行 <実行を指す値> / <パス>` の見出しつきの Markdown にする（行は表の順。`inputs.read_tables` が元へ戻す）。"""
    rows = [f"| {r.number} | {r.kind} | {inputs.cell(r.means) if r.kind == PRE_MERGE else NO_MEANS} | {r.version} |" for r in table.rows]
    return "\n".join([f"{inputs.RUN_HEADING} {table.run} / {table.path}", "", *_head_lines(inputs.RUN_HEAD), *rows])


def table_digest(text: str) -> str:
    """退避するコメントの識別子に使う、表の文の SHA-256 の先頭 `DIGEST_CHARS` 桁。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:DIGEST_CHARS]


def _row_set(rows: Iterable[tuple[str, str, str]]) -> set[tuple[str, str, str]]:
    """（条件のハッシュ値・区分・手段）の集合。リリース後の行の手段は比べない。"""
    return {(version, kind, "" if kind == POST_RELEASE else means) for version, kind, means in rows}


def same_rows(table: inputs.RunTable, copy: Sequence[CopyRow]) -> bool:
    """本文の表の行と対応の記録のコピーの行が、（条件のハッシュ値・区分・手段）の集合として同じか。番号・行の順・書式は比べない。"""
    return _row_set((r.version, r.kind, r.means) for r in table.rows) == _row_set(copy)


def _cut_markdown(lines: Sequence[str], span: tuple[int, int]) -> str:
    """範囲の行を、末尾の空行を除いてつないだ元の文。"""
    found = list(lines[span[0] : span[1]])
    while found and not found[-1].strip():
        found.pop()
    return "\n".join(found)


def table_sources(body: str) -> dict[tuple[str, str], str]:
    """{(実行を指す値, 要求仕様書のパス): 本文から切り出した表の元の Markdown（見出しから、末尾の空行を除く）}。退避する文に使う。"""
    lines = inputs.body_lines(body)
    return {key: _cut_markdown(lines, span) for key, span in inputs.run_table_spans(lines).items()}


def without_tables(
    body: str, same: Mapping[tuple[str, str], Sequence[CopyRow]], saved: Mapping[tuple[str, str], str]
) -> tuple[str, list[tuple[str, str]]]:
    """`same` の組は `same_rows` が真の表を、`saved` の組は元の Markdown（`table_sources`）が同じ表を消した本文と、消せなかった組。

    本文に無い組は消し終えたものとして扱い、消せなかった組に入れない。消すのは組の見出しから次の見出しの前までで、ほかは変えない。"""
    lines = inputs.body_lines(body)
    spans = inputs.run_table_spans(lines)
    tables = inputs.read_tables(body) if same else {}
    drop: list[tuple[int, int]] = []
    left: list[tuple[str, str]] = []
    for key in dict.fromkeys([*same, *saved]):
        span = spans.get(key)
        if span is None:
            continue
        if (key in same and same_rows(tables[key], same[key])) or (key in saved and _cut_markdown(lines, span) == saved[key]):
            drop.append(span)
        else:
            left.append(key)
    removed = {i for start, end in drop for i in range(start, end)}
    return "\n".join(line for i, line in enumerate(lines) if i not in removed), left
