"""Issue の文書のパスの形（ディレクトリ・名前の接頭辞と接尾辞・パスの生成・名前の番号を読む正規表現）。

`ndf.core.issue_docs`（C3）と `ndf.core.plan`（C2）の両方が読むため、先に要る側の C2 に置く。
ディレクトリは保存先の表の行 `issues` から得て、列挙（`folder`）・判定（`*_issues`）・生成（`*_path`）がどれも
同じ `folder` と接尾辞の定数から組み立てる。パスの書式を変えるときはここだけを直す。

表を引くのはパスを初めて組み立てる・判定するときで、モジュールを読むだけでは引かない（パスを使わないエントリポイントの起動を重くしない）。
"""

from __future__ import annotations

import re
from functools import cache
from typing import Optional

from ndf.core import places

# 名前の接頭辞と、文書の種類ごとの接尾辞
PREFIX = "issue-"
UNITS_SUFFIX = "-plan.units.json"
PLAN_SUFFIX = "-plan.md"
REQUIREMENTS_SUFFIX = "-requirements.md"
_DESIGN_STEM, _MARKDOWN = "-design", ".md"
DESIGN_SUFFIX = _DESIGN_STEM + _MARKDOWN
DETAIL_SUFFIX = _DESIGN_STEM + "-detail" + _MARKDOWN
# 名前の番号の並び（`-` 区切り）と、要求仕様書の 1 つの番号（ASCII の数字だけで、先頭に 0 を付けない。`\d` は全角数字にも当たる）
_NUMBERS = r"(\d+(?:-\d+)*)"
_ONE_NUMBER = r"([1-9][0-9]*)"


@cache
def folder() -> str:
    """Issue の文書を置くディレクトリ（保存先の表の行 `issues`。根からの相対パス）。"""
    return places.relpath("issues")


def doc_path(numbers: str | int, suffix: str) -> str:
    """番号（`-` 区切りの並びの字か、1 つの番号）と接尾辞の文書のパス。"""
    return f"{folder()}/{PREFIX}{numbers}{suffix}"


def plan_doc_path(number: str | int) -> str:
    """番号の実装計画のパス。"""
    return doc_path(number, PLAN_SUFFIX)


def requirements_path(number: int) -> str:
    """番号の要求仕様書のパス。"""
    return doc_path(number, REQUIREMENTS_SUFFIX)


def plan_of_units(units_path: str) -> str:
    """ユニットのファイルのパスと組になる実装計画（同じ番号の並び）のパス。"""
    return units_path.removesuffix(UNITS_SUFFIX) + PLAN_SUFFIX


def _any_suffix(*suffixes: str) -> str:
    """接尾辞のどれかに当たる正規表現。"""
    return "(?:" + "|".join(re.escape(s) for s in suffixes) + ")"


@cache
def _doc_pattern(numbers: str, tail: str) -> re.Pattern[str]:
    """`<folder>/issue-<numbers><tail>` の正規表現（第 1 グループが番号）。"""
    return re.compile(f"{re.escape(folder())}/{re.escape(PREFIX)}{numbers}{tail}")


def _named_doc(tail: str) -> re.Pattern[str]:
    return _doc_pattern(_NUMBERS, tail + "$")


def name_numbers(pattern: re.Pattern[str], path: str) -> frozenset[int]:
    """`pattern` の第 1 グループ（`-` 区切りの番号の並び）を整数の集合で返す。合わなければ空集合。"""
    m = pattern.match(path)
    return frozenset(int(n) for n in m.group(1).split("-")) if m else frozenset()


def units_issues(path: str) -> frozenset[int]:
    """パスがユニットのファイルの形なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(_named_doc(_any_suffix(UNITS_SUFFIX)), path)


def plan_issues(path: str) -> frozenset[int]:
    """パスが実装計画の形（`issues/issue-<番号の並び>-plan.md`）なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(_named_doc(_any_suffix(PLAN_SUFFIX)), path)


def design_issues(path: str) -> frozenset[int]:
    """パスが設計書の形（`-design*.md`。詳細設計書も含む）なら、名前の番号の並びを整数の集合で返す。違えば空集合。

    複数の Issue を 1 つの設計で扱う `issue-7-8-design.md` も、番号のどれかが指定と合えば読む（PR 3537 の指摘）。
    Issue 433 は `issue-4337` に当たらない。
    """
    return name_numbers(_named_doc(re.escape(_DESIGN_STEM) + "[^/]*" + re.escape(_MARKDOWN)), path)


def design_only_issues(path: str) -> frozenset[int]:
    """パスが設計書（詳細設計書を含めない）の形なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(_named_doc(_any_suffix(DESIGN_SUFFIX)), path)


def document_issues(path: str) -> frozenset[int]:
    """パスが Issue の文書（ユニットのファイル・実装計画・要求仕様書・設計書・詳細設計書）の形なら、名前の番号の集合を返す。違えば空集合。"""
    return name_numbers(_named_doc(_any_suffix(UNITS_SUFFIX, PLAN_SUFFIX, REQUIREMENTS_SUFFIX, DESIGN_SUFFIX, DETAIL_SUFFIX)), path)


def is_design_or_detail(path: str) -> bool:
    """パスが設計書か詳細設計書の形か。"""
    return bool(name_numbers(_named_doc(_any_suffix(DESIGN_SUFFIX, DETAIL_SUFFIX)), path))


def requirements_issue(path: str) -> Optional[int]:
    """パスが要求仕様書の形（`issues/issue-<番号>-requirements.md`）なら名前の番号を返す。違えば None。

    番号を複数持つ名前（`issue-7-8-requirements.md`）と、先頭に 0 を付けた名前は要求仕様書でない。
    `fullmatch` でパス全体と合うかを見る（`$` は末尾の改行の前にも当たる）。
    """
    m = _doc_pattern(_ONE_NUMBER, _any_suffix(REQUIREMENTS_SUFFIX)).fullmatch(path)
    return int(m.group(1)) if m else None
