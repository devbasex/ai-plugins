"""根拠の場所から抜粋を取る: ファイルの行・GitHub の Issue・コマンドの出力を保存したファイル（#5995）。

抜粋を AI に書かせず、ここが実物を読んで作る。写し間違いを防ぎ、参照先が無い根拠をその場で断るためである。
伏せるのは定義したシークレットの値だけで（`run_log.redact_values`）、行と URL の残りは読める。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import github, github_pulls, run_log
from ndf.contracts import limits
from ndf.safe_read import read_regular

LIMIT = "ask.excerpt"
MAX_CHARS = "max_chars"  # 上限の設定の、字の数の項目
REDACTED = "redacted"  # 本文の中の秘密を伏せたかの項目
_PLACE = re.compile(r"(?P<path>.+?)(?::(?P<start>\d+)(?:-(?P<end>\d+))?)?")
ISSUE = re.compile(r"(?:https://github\.com/(?P<url>[\w.-]+/[\w.-]+)/(?:issues|pull)/|(?P<repo>[\w.-]+/[\w.-]+)?#)(?P<number>\d+)")


class EvidenceError(Exception):
    """根拠の場所を読めない（書き方の誤り・参照先が無い）。"""


def collect_evidence(given: Mapping[str, Any], cwd: Path) -> dict[str, Any]:
    """根拠 1 つに、実物から取った抜粋を付ける。参照先が無ければ `EvidenceError`。"""
    url: dict[str, str] = {}
    if given["kind"] == "issue":
        address, text = _issue_text(given["ref"], cwd)
        url, rows = {"url": address}, None
    else:
        text, rows = _place_text(given["ref"], cwd, need_line=given["kind"] == "file")
    return {**given, **url, **excerpt_of(text, rows, tail=given["kind"] == "output")}


def split_place(ref: str) -> tuple[str, Optional[tuple[int, int]]]:
    """`<パス>:<始め>-<終わり>` を、パスと書かれたままの行の範囲（始めと終わり。1 から数える）に分ける。範囲の指定が無ければ None。"""
    found = _PLACE.fullmatch(ref)
    if found is None:
        raise EvidenceError(f"<パス>:<行> か <パス>:<始め>-<終わり> で書く: {ref}")
    if found["start"] is None:
        return found["path"], None
    return found["path"], (int(found["start"]), int(found["end"] or found["start"]))


def check_rows(text: str, rows: tuple[int, int], ref: str) -> None:
    """行の範囲がファイルの中に無ければ `EvidenceError`。"""
    count = len(text.splitlines())
    if not 1 <= rows[0] <= rows[1] <= count:
        raise EvidenceError(f"行の範囲がファイルの中に無い（{count} 行のファイル）: {ref}")


def _place_text(ref: str, cwd: Path, need_line: bool) -> tuple[str, Optional[tuple[int, int]]]:
    """ファイルの全文と、指された行の範囲（`split_place` の形）。範囲の指定が無ければ None。"""
    path, rows = split_place(ref)
    if need_line and rows is None:
        raise EvidenceError(f"<パス>:<行> か <パス>:<始め>-<終わり> で書く: {ref}")
    read = read_regular((cwd / path).resolve())
    if read is None:
        raise EvidenceError(f"ファイルが無いか読めない: {path}")
    text = read[0].decode("utf-8", errors="replace")
    if rows is not None:
        check_rows(text, rows, ref)
    return text, rows


def _issue_text(ref: str, cwd: Path) -> tuple[str, str]:
    """GitHub の Issue か PR の URL と、題と本文。"""
    found = ISSUE.fullmatch(ref)
    if found is None:
        raise EvidenceError(f"#<番号>・<所有者>/<リポジトリ>#<番号>・Issue か PR の URL で書く（コメントは指せない）: {ref}")
    repo, number = found["url"] or found["repo"] or github_pulls.default_repo(cwd, EvidenceError), int(found["number"])
    try:
        raw = read_issue(repo, number)
    except github.GitHubError as exc:
        raise EvidenceError(f"Issue を読めない: {ref}: {exc}") from None
    return numbered_url(repo, number, is_pull(raw)), issue_words(raw)


def read_issue(repo: str, number: int) -> dict[str, Any]:
    """GitHub の Issue（か PR）の応答。"""
    raw: dict[str, Any] = github.GitHub(repo, github.client()).rest("GET", f"/repos/{repo}/issues/{number}")
    return raw


def is_pull(raw: Mapping[str, Any]) -> bool:
    """Issue の API の応答が PR のものか。"""
    return "/pull/" in raw["html_url"]


def issue_words(raw: Mapping[str, Any]) -> str:
    """Issue の API の応答の、題と本文。"""
    return f"{raw['title']}\n\n{github_pulls.text_of(raw['body'])}"


def numbered_url(repo: str, number: int, pull: bool) -> str:
    """PR か Issue の URL。"""
    return github_pulls.pull_url(repo, number) if pull else github_pulls.issue_link(repo, number)


def excerpt_of(text: str, rows: Optional[tuple[int, int]] = None, tail: bool = False) -> dict[str, Any]:
    """抜粋（`excerpt`）・上限で切ったか（`clipped`）・伏せたか（`redacted`）。`rows` は始めと終わりの行（1 から数える）。
    範囲の指定が無ければ、`tail` なら終わりから、ほかは始めから上限の行まで取る。伏せる値は、切り出す前の全文で決める。"""
    lines = text.splitlines(keepends=True)
    top, chars = int(limits.value(LIMIT, "count")), int(limits.value(LIMIT, MAX_CHARS))
    start, end = (max(0, len(lines) - top) if tail else 0, len(lines)) if rows is None else (rows[0] - 1, rows[1])
    stop = min(end, start + top)
    first, last = (len("".join(lines[:row])) for row in (start, stop))
    masked = run_log.redact_values(text, first, last)
    excerpt = "\n".join(masked.splitlines())
    clipped = stop < end or (rows is None and start > 0) or len(excerpt) > chars
    return {"excerpt": excerpt[:chars], "clipped": clipped, REDACTED: masked != text[first:last]}
