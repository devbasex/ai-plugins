"""文書の巡回（`doc_patrol_run`。#7224）が作る Issue の本文。見つけたもの 1 つを、根拠の行と受け入れ条件の行の組で書く。

同じ題の Issue が開いていれば、新しく作らずにその本文へ足す（`with_findings`）。`ndf run` は NDF の書いたコメントを AI へ渡さないので、コメントには書かない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ndf import contracts
from ndf.core import issue_sections
from ndf.domains.queue.doc_catalog import Catalog, Finding
from ndf.domains.run import start_conditions

# 題に時刻や件数を入れない（開いている同じ Issue を題で見分ける）
TITLE = "文書の巡回: 利用者向けの文書と目次の古くなった所を直す"
BODY = "workflow/queue/doc_patrol_issue.md"
FOUND = "## 見つけたもの"
CAPTURE_LINE = "`{path}` の画面のキャプチャが今の画面である: {captures}"


def _single_line(text: str) -> str:
    return " ".join(text.split())


def _page_line(action: str, told: Mapping[str, str]) -> str:
    """AI の回答の、文書の扱い（`action`）の受け入れ条件の文。"""
    lines = {
        "new_page": "`{path}` が新しくあり、「{title}」を説明している: {what}",
        "add_section": "`{path}` に「{title}」のセクションがある: {what}",
        "revise": "`{path}` の「{title}」の説明と手順が今の動きに合っている: {what}",
        "remove": "`{path}` に、無くなった「{title}」の説明が残っていない: {what}",
    }
    return lines[action].format(**told)


def _catalog_row_line(path: str, row: Mapping[str, str]) -> str:
    """AI の回答の、目次の行の扱いの受け入れ条件の文。"""
    lines = {
        "add": "目次に `{path}` の行がある（題「{title}」・説明「{summary}」）",
        "revise": "目次の `{path}` の行が今の中身に合っている（題「{title}」・説明「{summary}」）",
        "remove": "目次に `{path}` の行が無い",
    }
    return lines[row["action"]].format(path=path, title=_single_line(row["title"]), summary=_single_line(row["summary"]))


def change_findings(change: Mapping[str, Any]) -> list[Finding]:
    """AI が返した利用者に見える変化 1 つから、文書と目次の直す所。新しいページに目次の行が無ければ、機能の名前と書くことで足す。"""
    told = {k: _single_line(change[k]) for k in ("path", "title", "what")}
    ground = f"`{told['path']}`: {_single_line(change['ground'])}（{'・'.join(f'#{n}' for n in change['pulls'])}）"
    out = [Finding(_page_line(change["action"], told), ground)]
    if change["captures"]:
        captures = "・".join(map(_single_line, change["captures"]))
        out.append(Finding(CAPTURE_LINE.format(path=told["path"], captures=captures), ground))
    row = change["row"]
    if change["action"] == "new_page":
        words = {"title": told["title"], "summary": told["what"]} if row is None else row
        row = {**words, "action": "add"}
    if row is not None:
        out.append(Finding(_catalog_row_line(told["path"], row), ground, True))
    return out


def with_findings(body: str, findings: Iterable[Finding]) -> str:
    """Issue の本文 `body` に、まだ載っていない直す所の根拠と受け入れ条件を足した本文。"""
    fresh = [f for f in dict.fromkeys(findings) if f.what not in body]
    if not fresh:
        return body
    body = _with_lines(body, FOUND, [f"- {ground}" for ground in dict.fromkeys(f.ground for f in fresh)])
    return _with_lines(body, issue_sections.HEADING, [f"- [ ] {f.what}" for f in fresh])


def _with_lines(body: str, heading: str, lines: Sequence[str]) -> str:
    """本文の見出し `heading` の章の末尾に行を足す。章が無ければ作る。"""
    kept = start_conditions.section_text(body, heading)
    rows = [*([kept] if kept else []), *lines]
    return start_conditions.put_section(body, f"{heading}\n\n" + "\n".join(rows) + "\n", heading)


def new_body(catalog: Catalog, findings: Iterable[Finding]) -> str:
    """新しい Issue の本文。"""
    return with_findings(contracts.load_text(BODY).format(catalog=catalog.shown), findings)
