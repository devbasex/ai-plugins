"""Issue の管理先（`.ndf/project.json` の `issues.primary`）と、番号の書き方の決まりの文。

hook も読むので、`ndf.contracts` と外の依存を読まない。管理先の設定と参照の読み書きは `ndf.core.tracker` が持つ。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths

# 管理先の値 `redmine`
REDMINE = "redmine"
# 管理先が Redmine のリポジトリで書く番号の決まり（#7145）
TICKET_RULE = (
    "番号の書き方: このリポジトリの Issue は Redmine のチケットである。人が読む文・コミット・PR の本文・Issue では、チケットは `#R番号`"
    "（例: `#R12`）、GitHub の PR は `#番号` と書き、チケットを `#番号` だけで書かない。"
)


def project_doc(main: Path) -> Any:
    """メインディレクトリ `main` の `.ndf/project.json`。`main` から直に読み、git を起動しない（PR 5508 の指摘 r1-2）。"""
    try:
        return json.loads((main / place_paths.file_rel("project")).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない・壊れた設定は未設定として扱う
        return None


def issues_section(doc: Any) -> Mapping[str, Any]:
    """設定の本文 `doc` の `issues`。`doc` か `issues` が表でなければ空。"""
    issues = doc.get("issues") if isinstance(doc, Mapping) else None
    return issues if isinstance(issues, Mapping) else {}


def kind_of(main: Path) -> Optional[str]:
    """`.ndf/project.json` の `issues.primary`。値は丸めない（`markdown` は `markdown`）。未設定・読めない・`unknown` は None。"""
    value = issues_section(project_doc(main)).get("primary")
    return value if isinstance(value, str) and value and value != "unknown" else None


def ticket_rule_of(main: Path) -> str:
    """メインディレクトリ `main` のリポジトリで書く番号の決まりの 1 文。管理先が Redmine でなければ空。"""
    return TICKET_RULE if kind_of(main) == REDMINE else ""
