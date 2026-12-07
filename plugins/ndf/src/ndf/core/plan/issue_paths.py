"""Issue の文書のパスの形（ディレクトリ・名前の接尾辞・名前の番号を読む正規表現）。

`ndf.core.issue_docs`（C3）と `ndf.core.plan`（C2）の両方が読むため、先に要る側の C2 に置く。
パスの書式を変えるときはここだけを直す。
"""

from __future__ import annotations

import re

from ndf.core import places

# Issue の文書を置くディレクトリ（保存先の表の行 `issues`。根からの相対パス）
FOLDER = places.relpath("issues")
UNITS_SUFFIX = "-plan.units.json"
PLAN_SUFFIX = "-plan.md"
# ユニットのファイルと、詳細設計書を含めない設計書（名前の番号の並びが Issue）
UNITS_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-plan\.units\.json$")
DESIGN_ONLY_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-design\.md$")
# ユニットのファイル・実装計画・要求仕様書・設計書・詳細設計書のどれか
DOCUMENT_PATH = re.compile(r"^issues/issue-(\d+(?:-\d+)*)-(?:plan\.units\.json|plan\.md|requirements\.md|design\.md|design-detail\.md)$")
# 設計書と詳細設計書（番号の並びは読まず、形だけを見る）
DESIGN_OR_DETAIL_PATH = re.compile(r"^issues/issue-\d+(?:-\d+)*-(?:design|design-detail)\.md$")


def name_numbers(pattern: re.Pattern[str], path: str) -> frozenset[int]:
    """`pattern` の第 1 グループ（`-` 区切りの番号の並び）を整数の集合で返す。合わなければ空集合。"""
    m = pattern.match(path)
    return frozenset(int(n) for n in m.group(1).split("-")) if m else frozenset()


def units_issues(path: str) -> frozenset[int]:
    """パスがユニットのファイルの形なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(UNITS_PATH, path)


def design_only_issues(path: str) -> frozenset[int]:
    """パスが設計書（詳細設計書を含めない）の形なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(DESIGN_ONLY_PATH, path)


def document_issues(path: str) -> frozenset[int]:
    """パスが Issue の文書（ユニットのファイル・実装計画・要求仕様書・設計書・詳細設計書）の形なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(DOCUMENT_PATH, path)


def is_design_or_detail(path: str) -> bool:
    """パスが設計書か詳細設計書の形か。"""
    return DESIGN_OR_DETAIL_PATH.match(path) is not None
