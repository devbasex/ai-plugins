"""根拠の場所から抜粋を取る: ファイルの行・GitHub の Issue・コマンドの出力を保存したファイル（#5995）。

抜粋を AI に書かせず、ここが実物を読んで作る。写し間違いを防ぎ、参照先が無い根拠をその場で断るためである。
秘密らしい値は、全文を伏せてから行を切り出す（キーのブロックの途中だけを切り出しても伏せ漏らさない）。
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
        url, span = {"url": address}, None
    else:
        text, span = _place_text(given["ref"], cwd, need_line=given["kind"] == "file")
    excerpt, clipped, redacted = _excerpt(text, span, tail=given["kind"] == "output")
    return {**given, **url, "excerpt": excerpt, "clipped": clipped, REDACTED: redacted}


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
    """ファイルの全文と、指された行の範囲（始まりは 0 から数え、終わりは含まない）。範囲の指定が無ければ None。"""
    path, rows = split_place(ref)
    if need_line and rows is None:
        raise EvidenceError(f"<パス>:<行> か <パス>:<始め>-<終わり> で書く: {ref}")
    read = read_regular((cwd / path).resolve())
    if read is None:
        raise EvidenceError(f"ファイルが無いか読めない: {path}")
    text = read[0].decode("utf-8", errors="replace")
    if rows is None:
        return text, None
    check_rows(text, rows, ref)
    return text, (rows[0] - 1, rows[1])


def _issue_text(ref: str, cwd: Path) -> tuple[str, str]:
    """GitHub の Issue か PR の URL と、題と本文。"""
    found = ISSUE.fullmatch(ref)
    if found is None:
        raise EvidenceError(f"#<番号>・<所有者>/<リポジトリ>#<番号>・Issue か PR の URL で書く（コメントは指せない）: {ref}")
    repo = found["url"] or found["repo"] or github_pulls.default_repo(cwd, EvidenceError)
    try:
        title, body = read_issue(repo, int(found["number"]))
    except github.GitHubError as exc:
        raise EvidenceError(f"Issue を読めない: {ref}: {exc}") from None
    return github_pulls.issue_link(repo, int(found["number"])), f"{title}\n\n{body}"


def read_issue(repo: str, number: int) -> tuple[str, str]:
    """GitHub の Issue（か PR）の題と本文。"""
    title, authored = github.GitHub(repo, github.client()).issue_text(number)
    return title, authored.body


def _excerpt(text: str, span: Optional[tuple[int, int]], tail: bool) -> tuple[str, bool, bool]:
    """抜粋・上限で切ったか・伏せたか。範囲の指定が無ければ、`tail` なら終わりから、ほかは始めから上限の行まで取る。"""
    lines = text.splitlines()
    masked = run_log.redact_output("\n".join(lines)).split("\n") if lines else []
    if len(masked) != len(lines):  # 行をまたぐ値を伏せて行がずれたら、行ごとに伏せ直す
        masked = [run_log.redact_output(line) for line in lines]
    top = int(limits.value(LIMIT, "count"))
    start, end = span or (max(0, len(lines) - top) if tail else 0, len(lines))
    stop = min(end, start + top)
    excerpt, chars = "\n".join(masked[start:stop]), int(limits.value(LIMIT, MAX_CHARS))
    clipped = stop < end or (span is None and start > 0) or len(excerpt) > chars
    return excerpt[:chars], clipped, masked[start:stop] != lines[start:stop]
