"""課題の文書の名前（#4337 の決定 2）。

設計書と要求仕様書のパスの形・名前に含む課題の番号・実装計画と要求仕様書のパスの書式・要求仕様書の
「元の Issue」の行を 1 か所で持つ。`ndf loop design-tests`・リファクタリングの既定（`progress.refactor_values`）・
ドキュメント再構成（`domains.docrebuild`）・要求仕様書の解析（`core.requirements_decide`）がここを読む。
"""

from __future__ import annotations

import re

from ndf.core.plan.inputs_decide import body_lines, outside_fences

# パスの形（ディレクトリ・接尾辞・生成・名前の番号の判定）は C2 の `ndf.core.plan.issue_paths` が 1 か所で持ち、ここから読めるようにする
from ndf.core.plan.issue_paths import (  # noqa: F401
    PLAN_SUFFIX,
    UNITS_SUFFIX,
    design_issues,
    design_only_issues,
    document_issues,
    folder,
    is_design_or_detail,
    plan_issues,
    plan_doc_path,
    requirements_issue,
    requirements_path,
    units_issues,
)


def origin_issues(text: str, repo: str) -> frozenset[int]:
    """最初の `##` より前の `元の Issue: https://github.com/<repo>/issues/<N>` の行が指す番号の集合。

    `repo` の大文字と小文字の違いは同じものとして扱う。コードブロックの中の行は読まない。
    """
    line_of = re.compile(rf"元の Issue: https://github\.com/(?i:{re.escape(repo)})/issues/(\d+)\s*")
    found: set[int] = set()
    for _, line in outside_fences(body_lines(text)):
        if line.startswith("##"):
            break
        m = line_of.fullmatch(line)
        if m:
            found.add(int(m.group(1)))
    return frozenset(found)
