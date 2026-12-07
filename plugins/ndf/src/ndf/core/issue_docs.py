"""課題の文書の名前（#4337 の決定 2）。

設計書と要求仕様書のパスの形・名前に含む課題の番号・実装計画と要求仕様書のパスの書式・要求仕様書の
「元の Issue」の行を 1 か所で持つ。`ndf loop design-tests`・リファクタリングの既定（`progress.refactor_values`）・
ドキュメント再構成（`domains.docrebuild`）・要求仕様書の解析（`core.requirements_decide`）がここを読む。
"""

from __future__ import annotations

import re
from typing import Optional

from ndf.core.plan.inputs_decide import body_lines, outside_fences

# ディレクトリ・接尾辞・ユニットのファイルと設計書のパスの形は C2 の `ndf.core.plan.issue_paths` が持ち、ここから読めるようにする
from ndf.core.plan.issue_paths import (  # noqa: F401
    FOLDER,
    PLAN_SUFFIX,
    UNITS_SUFFIX,
    design_only_issues,
    document_issues,
    is_design_or_detail,
    name_numbers as _name_numbers,
    units_issues,
)

# 複数の課題を 1 つの設計で扱う `issue-7-8-design.md` も、番号のどれかが指定と合えば読む（PR 3537 の指摘）
DESIGN_FILE = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-design[^/]*\.md$")
PLAN_FILE = "issues/issue-{number}-plan.md"
# 読む側の実装計画のパス。名前の番号の並びは設計書と同じ
PLAN_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-plan\.md$")
# 要求仕様書（Issue と 1 対 1。#4735 の決定 11）のパスの書式と、読む側の形。番号は 1 つで、先頭に 0 を付けない。
# 数字は ASCII だけ（`\d` は全角数字にも当たる）で、`fullmatch` でパス全体と合うかを見る（`$` は末尾の改行の前にも当たる）
REQUIREMENTS_FILE = "issues/issue-{number}-requirements.md"
REQUIREMENTS_PATH = re.compile(r"issues/issue-([1-9][0-9]*)-requirements\.md")


def design_issues(path: str) -> frozenset[int]:
    """パスが設計書の形なら、名前の番号の並びを整数の集合で返す。違えば空集合（課題 433 は `issue-4337` に当たらない）。"""
    return _name_numbers(DESIGN_FILE, path)


def plan_issues(path: str) -> frozenset[int]:
    """パスが実装計画の形（`issues/issue-<番号の並び>-plan.md`）なら、名前の番号の集合を返す。違えば空集合。"""
    return _name_numbers(PLAN_PATH, path)


def requirements_issue(path: str) -> Optional[int]:
    """パスが要求仕様書の形（`issues/issue-<番号>-requirements.md`）なら名前の番号を返す。違えば None。

    番号を複数持つ名前（`issue-7-8-requirements.md`）と、先頭に 0 を付けた名前は要求仕様書でない。
    """
    m = REQUIREMENTS_PATH.fullmatch(path)
    return int(m.group(1)) if m else None


def requirements_path(number: int) -> str:
    """番号の要求仕様書のパス。"""
    return REQUIREMENTS_FILE.format(number=number)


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
