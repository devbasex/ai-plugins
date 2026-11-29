"""受け入れ条件の確認の区分の記録の読み書き（#2144・#1682・#4735。GitHub を呼ばない）。

受け入れ条件は要求仕様書（`ndf.core.requirements_decide.Criterion`）が持ち、記録は Issue の本文の `## 受け入れ条件の確認` の
セクションに、実行と要求仕様書の組ごとの表（`### 実行 <実行を指す値> / <パス>`）で置く。表の読み方は `ndf.core.plan.inputs_decide`
が持ち、ここは表の書き出しと書き換え、対応の記録との比較を持つ。

区分は `マージ前`（マージ前に確かめた。手段にテスト名か実行したコマンドを書く）か `リリース後`（リリースの後でしか確かめられない）
である。行は条件のハッシュ値を持ち、文を直した条件の行は数えない。手段の無い `マージ前` の行は確かめていないので読まない。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import DIGEST_CHARS, Criterion, Doc

# 数えない行の理由
STALE = "条件の文が変わった（行の条件のハッシュ値が今の条件と合わない）"

# リリース後の行の手段の欄
NO_MEANS = "—"
PRE_MERGE, POST_RELEASE = inputs.KINDS


class AcceptanceError(Exception):
    """記録の引数の誤り（要求仕様書に無い条件の番号・両方の区分に出る番号）。"""


# 確認の記録の 1 行（区分・手段・条件のハッシュ値・表示用の番号）
Check = inputs.TableRow


def _head_lines(columns: Sequence[str]) -> list[str]:
    """表の見出しの行と、その下の区切りの行。"""
    return ["| " + " | ".join(columns) + " |", "| " + " | ".join(":---" for _ in columns) + " |"]


def new_rows(criteria: Sequence[Criterion], pre_merge: Mapping[int, str], post_release: Iterable[int]) -> dict[int, Check]:
    """渡した番号の {番号: 書く行}。要求仕様書に無い番号・両方の区分に出る番号は `AcceptanceError`。"""
    post = list(dict.fromkeys(post_release))
    both = sorted(set(post) & set(pre_merge))
    if both:
        raise AcceptanceError(f"マージ前とリリース後の両方に渡した番号: {both}")
    unknown = sorted(n for n in [*pre_merge, *post] if not 1 <= n <= len(criteria))
    if unknown:
        known = f"1〜{len(criteria)}" if criteria else "無し"
        raise AcceptanceError(f"要求仕様書の受け入れ条件に無い番号: {unknown}（条件は {known}）")
    rows = {n: Check(PRE_MERGE, m, criteria[n - 1].digest, n) for n, m in pre_merge.items()}
    rows.update({n: Check(POST_RELEASE, "", criteria[n - 1].digest, n) for n in post})
    return rows


def _merged_rows(old: Optional[inputs.RunTable], criteria: Sequence[Criterion], rows: Mapping[int, Check]) -> tuple[Check, ...]:
    """今の表の行に渡した行を重ねた行の並び。今の条件の行を番号の順に並べ、ハッシュ値の合わない行はその後に元の順で残す。"""
    by_version = {row.version: row for row in old.rows} if old is not None else {}
    by_version.update({row.version: row for row in rows.values()})
    current = {c.digest: c.number for c in criteria}
    live = sorted((row._replace(number=current[v]) for v, row in by_version.items() if v in current), key=lambda r: r.number)
    return (*live, *(row for v, row in by_version.items() if v not in current))


def recorded_body(
    body: str, run: str, path: str, criteria: Sequence[Criterion], pre_merge: Mapping[int, str], post_release: Iterable[int]
) -> str:
    """`(run, path)` の組の表だけを書き換えた本文。ハッシュ値の合わない行は消さずに残し、ほかの組の表とセクションの外は変えない。

    `## 受け入れ条件の確認` のセクションが無ければ末尾へ足し、組の表が無ければセクションの終わりへ足す。"""
    rows = new_rows(criteria, pre_merge, post_release)
    old = inputs.read_tables(body).get((run, path))
    text = table_text(inputs.RunTable(run, path, _merged_rows(old, criteria, rows)))
    lines = inputs.body_lines(body)
    span = inputs.run_table_spans(lines).get((run, path))
    if span is not None:
        return "\n".join([*lines[: span[0]], *text.split("\n"), "", *lines[span[1] :]])
    section = inputs.section_span(lines, inputs.CHECKS_HEADING)
    if section is None:
        return body.rstrip("\n") + f"\n\n{inputs.CHECKS_HEADING}\n\n{text}\n"
    head = lines[: section[1]]
    while head and not head[-1].strip():
        head.pop()
    rest = lines[section[1] :]
    return "\n".join([*head, "", *text.split("\n"), *(["", *rest] if rest else [""])])


def read_back(run: str, path: str, rows: Mapping[int, Check]) -> dict[int, Optional[Check]]:
    """渡した行だけで書いた表を単独で読み戻した {番号: 行}（読めない行は None）。手段が `—` だけの行などの入力の誤りを、
    本文の古い記録で隠さない（#3886 の r3-1）。"""
    table = inputs.RunTable(run, path, tuple(rows[n] for n in sorted(rows)))
    back = inputs.read_tables(f"{inputs.CHECKS_HEADING}\n\n{table_text(table)}\n").get((run, path))
    got = inputs.counted(back, [(n, row.version) for n, row in rows.items()])
    return {n: got.get(n) for n in rows}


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


def doc_item(doc: Doc, table: Optional[inputs.RunTable], run: str) -> dict[str, Any]:
    """要求仕様書 1 本の、読むコマンドと同じ要素と、数えた記録（`checks`）・数えない行（`skipped`）。"""
    checks = inputs.counted(table, [(c.number, c.digest) for c in doc.criteria])
    current = {c.digest for c in doc.criteria}
    stale = [row for row in table.rows if row.version not in current] if table is not None else []
    return {
        "path": doc.path,
        "source": doc.source,
        "commit": doc.commit,
        "issue": doc.issue,
        "criteria_digest": doc.criteria_digest,
        "run": run,
        "checks": [{"number": n, "kind": c.kind, "means": c.means, "digest": c.version} for n, c in sorted(checks.items())],
        "skipped": [{"number": r.number, "kind": r.kind, "digest": r.version, "reason": STALE} for r in stale],
    }
