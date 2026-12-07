"""課題の文書の名前（#4337 の決定 2）。

設計書と要求仕様書のパスの形・名前に含む課題の番号・実装計画と要求仕様書のパスの書式・要求仕様書の
「元の Issue」の行を 1 か所で持つ。`ndf loop design-tests`・リファクタリングの既定（`progress.refactor_values`）・
ドキュメント再構成（`domains.docrebuild`）・要求仕様書の解析（`core.requirements_decide`）がここを読む。
"""

from __future__ import annotations

import re
from typing import Optional

from ndf.core.plan.inputs_decide import body_lines, outside_fences

# 課題の文書を置くディレクトリ（根からの相対パス）。パスの書式はここの定数が持ち、読み手は関数か定数を呼ぶ
FOLDER = "issues"
UNITS_SUFFIX = "-plan.units.json"
PLAN_SUFFIX = "-plan.md"
# 複数の課題を 1 つの設計で扱う `issue-7-8-design.md` も、番号のどれかが指定と合えば読む（PR 3537 の指摘）
DESIGN_FILE = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-design[^/]*\.md$")
PLAN_FILE = "issues/issue-{number}-plan.md"
# 読む側の実装計画のパス。名前の番号の並びは設計書と同じ
PLAN_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-plan\.md$")
# 要求仕様書（Issue と 1 対 1。#4735 の決定 11）のパスの書式と、読む側の形。番号は 1 つで、先頭に 0 を付けない。
# 数字は ASCII だけ（`\d` は全角数字にも当たる）で、`fullmatch` でパス全体と合うかを見る（`$` は末尾の改行の前にも当たる）
# 単位のファイルと、詳細設計書を含めない設計書（名前の番号の並びが課題）
UNITS_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-plan\.units\.json$")
DESIGN_ONLY_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-design\.md$")
# 単位のファイル・実装計画・要求仕様書・設計書・詳細設計書のどれか
DOCUMENT_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-(?:plan\.units\.json|plan\.md|requirements\.md|design\.md|design-detail\.md)$")
# 設計書と詳細設計書（番号の並びは読まず、形だけを見る）
DESIGN_OR_DETAIL_PATH = re.compile(r"^issues/issue-\d+(?:-\d+)*-(?:design|design-detail)\.md$")
REQUIREMENTS_FILE = "issues/issue-{number}-requirements.md"
REQUIREMENTS_PATH = re.compile(r"issues/issue-([1-9][0-9]*)-requirements\.md")


def _name_numbers(pattern: re.Pattern[str], path: str) -> frozenset[int]:
    m = pattern.match(path)
    return frozenset(int(n) for n in m.group(1).split("-")) if m else frozenset()


def design_issues(path: str) -> frozenset[int]:
    """パスが設計書の形なら、名前の番号の並びを整数の集合で返す。違えば空集合（課題 433 は `issue-4337` に当たらない）。"""
    return _name_numbers(DESIGN_FILE, path)


def plan_issues(path: str) -> frozenset[int]:
    """パスが実装計画の形（`issues/issue-<番号の並び>-plan.md`）なら、名前の番号の集合を返す。違えば空集合。"""
    return _name_numbers(PLAN_PATH, path)


def units_issues(path: str) -> frozenset[int]:
    """パスが単位のファイルの形なら、名前の番号の集合を返す。違えば空集合。"""
    return _name_numbers(UNITS_PATH, path)


def design_only_issues(path: str) -> frozenset[int]:
    """パスが設計書（詳細設計書を含めない）の形なら、名前の番号の集合を返す。違えば空集合。"""
    return _name_numbers(DESIGN_ONLY_PATH, path)


def document_issues(path: str) -> frozenset[int]:
    """パスが課題の文書（単位のファイル・実装計画・要求仕様書・設計書・詳細設計書）の形なら、名前の番号の集合を返す。違えば空集合。"""
    return _name_numbers(DOCUMENT_PATH, path)


def is_design_or_detail(path: str) -> bool:
    """パスが設計書か詳細設計書の形か。"""
    return DESIGN_OR_DETAIL_PATH.match(path) is not None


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
