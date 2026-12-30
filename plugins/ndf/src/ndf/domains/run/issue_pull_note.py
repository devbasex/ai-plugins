"""PR の本文に載せる、ほかの人の文の扱い（#7683）: 本人の承認を待たずに取り入れた文・使わずに進めた書き換え・渡していないコメントの件数。

取り入れた文の頼みは、確かめの AI の要約だけを文字のまま載せる（リンクにも書式にもしない）。渡していないコメントは、件数だけを載せる。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import groupby
from typing import Any

from ndf.domains.run import issue_trail
from ndf.domains.run.issue_admission import as_literal, day_of
from ndf.domains.run.issue_authorship import Baseline

_PARTS = {issue_trail.TITLE: "題", issue_trail.BODY: "本文"}


def note_text(base: Baseline, requests: Mapping[str, str], comments: Sequence[Mapping[str, Any]], left: str) -> str:
    """`requests` は取り入れたバージョンの識別値ごとの頼みの要約、`comments` は取り入れて渡したコメントの記録の行、`left` は渡していないコメントの件数。"""
    adopted = [*_adopted_lines(base, requests), *(_comment_line(row) for row in comments)]
    unused = [
        f"- {_author_and_day(u.version.name, u.version.at)}: {_PARTS[u.part]}（見分けた人: {'スクリプト' if u.is_mechanical else '確かめの AI'}）"
        for u in base.unused
    ]
    sections = [
        ("承認を待たずに取り入れた、メンバーの文:", adopted),
        ("使わずに進めた、ほかの人の書き換え（開発には、書き換える前の文を使った。差分は Issue の編集の履歴にある）:", unused),
    ]
    shown = ["\n".join([head, "", *rows, "", ""]) for head, rows in sections if rows]
    return "".join([*shown, *([f"開発する AI へ渡していない Issue のコメント: {left}\n\n"] if left else [])])


def _adopted_lines(base: Baseline, requests: Mapping[str, str]) -> list[str]:
    """取り入れた題と本文の行。同じ人が同じ時刻に書いた題と本文（Issue の作成）は 1 行にする。"""
    lines = []
    for (name, at), rows in groupby(base.adopted, key=lambda row: (row[1].name, row[1].at)):
        found = [(part, issue_trail.version_digest(part, str(v.text))) for part, v in rows]
        what = next((requests[digest] for _, digest in found if digest in requests), "")
        lines.append(f"- {_author_and_day(name, at)}: {'と'.join(_PARTS[part] for part, _ in found)}{_asked_for(what)}")
    return lines


def _comment_line(row: Mapping[str, Any]) -> str:
    return f"- {_author_and_day(row['by']['login'], row['at'])}: コメント {row['comment']}{_asked_for(row['request'] if 'request' in row else '')}"


def _author_and_day(name: str, at: str) -> str:
    return f"{as_literal(name) or '不明な人'}・{day_of(at)}"


def _asked_for(what: str) -> str:
    return f"（頼み: {what}）" if what else ""
