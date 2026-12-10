"""`ndf progress new` の、Issue を指す引数と PR の題（`ndf.progress.command` の行数の上限のため分けた。#5418）。

Issue は番号で渡す。管理先が Redmine のリポジトリでは、チケットを指す書き方（`redmine#<番号>`・チケットの URL・`#<番号>`・番号）を受け、
PR の題（`--pr-title`）を必須にする。PR の題と本文へチケットの題と本文を写さないためである（`issue_values`）。
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core import tracker, worker_closing

# 文脈のキー（PR の題）
PR_TITLE = "pr_title"


def add_issue_arguments(new: argparse.ArgumentParser) -> None:
    new.add_argument("--issues", nargs="+", help="Issue の番号。Redmine で管理するリポジトリでは redmine#<番号> かチケットの URL でもよい")
    new.add_argument(
        "--pr-title", help="工程が作る PR の題。Redmine で管理するリポジトリでは必須で、チケットの題をそのまま使わずに書き直して渡す"
    )


def numbers(given: Optional[Sequence[Any]], title: Optional[str], cwd: Path) -> Optional[list[int]]:
    """`--issues` の番号の並び。読めない値と、Redmine で PR の題が無い・題が番号を `#<番号>` だけで指す誤りは `tracker.ConfigError`。"""
    if not given:
        return None
    main = tracker.redmine_main(cwd)
    try:
        if main is None:
            return [int(n) for n in given]
        cfg = tracker.redmine_config(main, os.environ)
        found = [tracker.parse_ref(str(n), cfg) for n in given]
    except ValueError as exc:
        raise tracker.ConfigError(f"--issues をIssue の番号として読めない: {exc}") from None
    check_title(title, found)
    return found


def check_title(title: Optional[str], issues: Sequence[int]) -> str:
    """Redmine で管理するリポジトリの PR の題。無いか、対象の番号を `#<番号>` だけの形で含めば `tracker.ConfigError`。"""
    if title is None or not title.strip():
        raise tracker.ConfigError("--pr-title が無い（PR の題を、チケットの題をそのまま使わずに書き直して渡す）")
    hits = worker_closing.ticket_ref_hits(title, "", issues)
    if hits:
        raise tracker.ConfigError(f"--pr-title が対象の番号を # だけの形で指す（redmine#<番号> の形で書く）: {', '.join(hits)}")
    return title


def titled(title: Optional[str]) -> dict[str, str]:
    """文脈へ足す PR の題（渡したときだけ）。"""
    return {} if title is None else {PR_TITLE: title}
