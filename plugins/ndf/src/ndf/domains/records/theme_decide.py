"""テーマの文書（theme.md）を読む判断（純粋な関数。#6296）。

形の SSOT はコントラクトの表 `contracts/domains/theme.json`。人が手で直す文書なので、形が違っても読むのを止めず、
欠けた部品（頭書きのキー・名前・セクション）と、表に無い見出しと、表の値に無い頭書きの値を返す。
セクションの見出しは、表のどの言語の見出しでも同じセクションと読む。同じ ID のテーマが 2 つあれば、パスの順で先の
ものを使い、後のものに先のパスを添える。決めたことの箇条は、付いたマーカーから、だれが決めたかと、だれの理由かを読む。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from ndf.domains.records import handoff_decide as hd

_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*\S)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\s+")


@dataclass(frozen=True)
class Form:
    """theme.md の形（表の行から作る）。`headings` は見出しの字 → セクションの id、`marks` はマーカーの字 → マーカーの id（どちらも全言語）。"""

    file: str
    fields: tuple[tuple[str, str, tuple[str, ...]], ...]  # (id, 頭書きのキー, 取りうる値。空なら空でない文字)
    title: str
    sections: tuple[str, ...]
    headings: Mapping[str, str]
    decided_in: str  # 決めたことのセクションの id
    labels: tuple[str, ...]  # 理由の箇条の頭の語
    marks: Mapping[str, str]
    unmarked: str  # マーカーの無い箇条の読み


@dataclass(frozen=True)
class Theme:
    """読んだテーマ 1 つ。`sections` はセクションの id → 本文（見出しの行を除き、前後の空行を落とす）。`unknown` は表に無い見出しと本文。"""

    path: str
    id: Optional[str]
    status: Optional[str]
    title: Optional[str]
    sections: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    unknown: list[dict[str, str]] = field(default_factory=list)
    invalid: list[dict[str, Any]] = field(default_factory=list)
    duplicate_of: Optional[str] = None
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def as_item(self) -> dict[str, Any]:
        """結果 JSON の項目（`records.result.schema.json` の theme check の欄）。"""
        item = {
            "path": self.path,
            "theme_id": self.id,
            "status": self.status,
            "title": self.title,
            "sections": self.sections,
            "theme_decisions": self.decisions,
            "missing_parts": self.missing,
            "unknown_sections": self.unknown,
            "invalid_fields": self.invalid,
        }
        return item | ({"duplicate_of": self.duplicate_of} if self.duplicate_of is not None else {})


def _ids_by_text(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    return {text: r["id"] for r in rows for text in r["headings"].values()}


def form(rows: Iterable[Mapping[str, Any]]) -> Form:
    """表の行（order の昇順に並べ直す）から形を作る。"""
    ordered = sorted(rows, key=lambda r: r["order"])
    of = {kind: [r for r in ordered if r["kind"] == kind] for kind in ("file", "field", "title", "section", "label", "mark", "unmarked")}
    return Form(
        file=of["file"][0]["name"],
        fields=tuple((r["id"], r["name"], tuple(r["values"]) if "values" in r else ()) for r in of["field"]),
        title=of["title"][0]["id"],
        sections=tuple(r["id"] for r in of["section"]),
        headings=_ids_by_text(of["section"]),
        decided_in=of["label"][0]["section"],
        labels=tuple(_ids_by_text(of["label"])),
        marks=_ids_by_text(of["mark"]),
        unmarked=of["unmarked"][0]["id"],
    )


def _head_text(value: Any) -> Optional[str]:
    return None if value is None or value == "" else str(value)


def lines_without_head(text: str) -> list[str]:
    """本文の行。先頭の頭書き（`---` で囲んだ範囲）は行の数を保ったまま空にする（`---` の下の行を見出しと読ませない）。"""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
        if end is not None:
            lines[: end + 1] = [""] * (end + 1)
    return lines


def _read_fields(text: str, shape: Form) -> tuple[dict[str, Optional[str]], list[str], list[dict[str, Any]]]:
    """頭書きの値（項目の id → 値。空は None）と、欠けた項目の id と、表の値に無い値。"""
    head = hd.parse_head(text).values
    values = {fid: _head_text(head.get(key)) for fid, key, _ in shape.fields}
    missing = [fid for fid, _, _ in shape.fields if values[fid] is None]
    invalid = [
        {"field": fid, "value": values[fid], "allowed": list(allowed)}
        for fid, _, allowed in shape.fields
        if allowed and values[fid] is not None and values[fid] not in allowed
    ]
    return values, missing, invalid


def _read_sections(lines: Sequence[str], heads: Sequence[tuple[int, int, str]], shape: Form) -> tuple[dict[str, str], list[dict[str, str]]]:
    """深さ 2 の見出しで分けた本文（次の深さ 1 か 2 の見出しの前まで）。表のセクションは先に出たものを使い、表に無い見出しは本文と返す。"""
    sections: dict[str, str] = {}
    unknown: list[dict[str, str]] = []
    tops = [h for h in heads if h[1] <= 2]
    ends = [h[0] for h in tops[1:]] + [len(lines)]
    for (line, level, heading), end in zip(tops, ends):
        if level != 2:
            continue
        body = "\n".join(lines[line + 1 : end]).strip("\n")
        sid = shape.headings.get(heading.strip())
        if sid is None:
            unknown.append({"heading": heading.strip(), "text": body})
        else:
            sections.setdefault(sid, body)
    return sections, unknown


def _split_mark(text: str, shape: Form) -> tuple[str, str]:
    """先頭のマーカーを外した字と、マーカーの id（無ければ `unmarked`）。"""
    found = next((mark for mark in shape.marks if text.startswith(mark)), None)
    return (text, shape.unmarked) if found is None else (text[len(found) :].lstrip(), shape.marks[found])


def _read_reason(text: str, shape: Form) -> Optional[dict[str, str]]:
    """「理由:」で始まる箇条の理由と、だれの理由か。ほかの箇条は None。"""
    label, colon, rest = text.replace("：", ":", 1).partition(":")
    if not colon or label.strip() not in shape.labels:
        return None
    body, by = _split_mark(rest.strip(), shape)
    return {"text": body, "by": by}


def read_decisions(body: str, shape: Form) -> list[dict[str, Any]]:
    """決めたことのセクションの、字下げの無い箇条 1 つずつの、決めたこと（日付を含む）・決めた人・下の理由。箇条の 1 行目だけを読む。"""
    decisions: list[dict[str, Any]] = []
    for bullet in filter(None, map(_BULLET.match, body.splitlines())):
        indent, text = bullet.groups()
        if not indent:
            dated = _DATE.match(text)
            date = dated[0] if dated else ""
            decided, by = _split_mark(text[len(date) :], shape)
            decisions.append({"text": date + decided, "decided_by": by, "reasons": []})
        elif decisions and (reason := _read_reason(text, shape)) is not None:
            decisions[-1]["reasons"].append(reason)
    return decisions


def read_theme(path: str, text: str, heads: Sequence[tuple[int, int, str]], shape: Form) -> Theme:
    """theme.md の本文 `text` を読む。`heads` は `lines_without_head` の行の ATX の見出し（0 始まりの行の番号・深さ・字）の出た順。"""
    values, missing, invalid = _read_fields(text, shape)
    title = next((h[2].strip() for h in heads if h[1] == 1), None)
    if title is None:
        missing.append(shape.title)
    sections, unknown = _read_sections(lines_without_head(text), heads, shape)
    missing += [sid for sid in shape.sections if sid not in sections]
    decisions = read_decisions(sections[shape.decided_in], shape) if shape.decided_in in sections else []
    return Theme(path, values.get("id"), values.get("status"), title, sections, missing, unknown, invalid, decisions=decisions)


def mark_duplicates(themes: Sequence[Theme]) -> list[Theme]:
    """パスの順に並べ、同じ ID の 2 つ目からに先のパスを添える（ID の無いテーマは比べない）。"""
    first: dict[str, str] = {}
    out: list[Theme] = []
    for t in sorted(themes, key=lambda t: t.path):
        if t.id is not None and t.id in first:
            t = replace(t, duplicate_of=first[t.id])
        elif t.id is not None:
            first[t.id] = t.path
        out.append(t)
    return out
