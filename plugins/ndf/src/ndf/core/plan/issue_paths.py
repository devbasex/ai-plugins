"""Issue の文書のパスの形（ディレクトリ・ファイルの名前・パスの生成・ディレクトリの番号を読む正規表現）。

`ndf.core.issue_docs`（#3292 の子）と `ndf.core.plan`（#3291 の子）の両方が読むため、先に要る側の `ndf.core.plan` に置く。
文書は `issues/<番号の並び>/<ファイルの名前>` に置く（#5300 の決定 1）。ディレクトリは保存先の表の行 `issues` から得て、
列挙（`folder`）・判定（`*_issues`）・生成（`*_path`）がどれも同じ `folder` とファイルの名前の定数から組み立てる。
パスの書式を変えるときはここだけを直す。

表を引くのはパスを初めて組み立てる・判定するときで、モジュールを読むだけでは引かない（パスを使わないエントリポイントの起動を重くしない）。
"""

from __future__ import annotations

import re
from functools import cache
from typing import Optional

from ndf.core import places

# 旧い名前の接頭辞と接尾辞（`issue-<番号の並び><接尾辞>`。旧い形のパスを読む側（`issue_docs`）が新しい名前へ対応付ける）
PREFIX = "issue-"
UNITS_SUFFIX = "-plan.units.json"
PLAN_SUFFIX = "-plan.md"
REQUIREMENTS_SUFFIX = "-requirements.md"
_DESIGN_STEM, _MARKDOWN = "-design", ".md"
DESIGN_SUFFIX = _DESIGN_STEM + _MARKDOWN
DETAIL_SUFFIX = _DESIGN_STEM + "-detail" + _MARKDOWN
# 新しい形のファイルの名前。旧い接尾辞から先頭の `-` を除いたもの（分けた設計書 `design-<主題>.md` は設計書の正規表現で受ける）
UNITS_FILE, PLAN_FILE, REQUIREMENTS_FILE, DESIGN_FILE, DETAIL_FILE = (
    s.removeprefix("-") for s in (UNITS_SUFFIX, PLAN_SUFFIX, REQUIREMENTS_SUFFIX, DESIGN_SUFFIX, DETAIL_SUFFIX)
)
# 番号の 1 つ（ASCII の数字だけで、先頭に 0 を付けない。`\d` は全角数字にも当たる）と、その並び（昇順を `-` でつなぐ）
_ONE_NUMBER = r"[1-9][0-9]*"
NUMBER_SEQUENCE = rf"{_ONE_NUMBER}(?:-{_ONE_NUMBER})*"
# Issue のディレクトリの名前（番号の並びだけ。`\Z` で末尾の改行を受けない）
ISSUE_DIR = re.compile(rf"({NUMBER_SEQUENCE})\Z")
# ディレクトリを持たない 1 つの名前（改行を含めない。`$` が末尾の改行の前に当たるのと同じ取りこぼしを避ける）
NAME = r"[^/\r\n]+"


@cache
def folder() -> str:
    """Issue の文書を置くディレクトリ（保存先の表の行 `issues`。根からの相対パス）。"""
    return places.relpath("issues")


def _doc_path(numbers: str | int, name: str) -> str:
    """番号（`-` 区切りの並びの字か、1 つの番号）の Issue のディレクトリの、ファイルの名前のパス。"""
    return f"{folder()}/{numbers}/{name}"


def plan_doc_path(number: str | int) -> str:
    """番号の実装計画のパス。"""
    return _doc_path(number, PLAN_FILE)


def requirements_path(number: int) -> str:
    """番号の要求仕様書のパス。"""
    return _doc_path(number, REQUIREMENTS_FILE)


def plan_of_units(units_path: str) -> str:
    """ユニットのファイルのパスと組になる実装計画（同じ Issue のディレクトリ）のパス。"""
    return units_path.removesuffix(UNITS_FILE) + PLAN_FILE


def _any_name(*names: str) -> str:
    """ファイルの名前のどれかに当たる正規表現。"""
    return "(?:" + "|".join(re.escape(n) for n in names) + ")"


def _doc_pattern(numbers: str, name: str) -> re.Pattern[str]:
    """`<folder>/<numbers>/<name>` の正規表現（第 1 グループが番号。`fullmatch` で使う）。"""
    return re.compile(f"{re.escape(folder())}/({numbers})/{name}")


def _named_doc(*names: str) -> re.Pattern[str]:
    return _doc_pattern(NUMBER_SEQUENCE, _any_name(*names))


# 文書の種類ごとの正規表現。文字列の組み立てから取得までを初回の呼び出しで 1 回だけ行い、以後はパスの判定だけを走らせる
@cache
def _units_shape() -> re.Pattern[str]:
    return _named_doc(UNITS_FILE)


@cache
def _plan_shape() -> re.Pattern[str]:
    return _named_doc(PLAN_FILE)


@cache
def _design_shape() -> re.Pattern[str]:
    stem = DESIGN_FILE.removesuffix(_MARKDOWN)
    return _doc_pattern(NUMBER_SEQUENCE, re.escape(stem) + "[^/]*" + re.escape(_MARKDOWN))


@cache
def _design_only_shape() -> re.Pattern[str]:
    return _named_doc(DESIGN_FILE)


@cache
def _document_shape() -> re.Pattern[str]:
    return _named_doc(UNITS_FILE, PLAN_FILE, REQUIREMENTS_FILE, DESIGN_FILE, DETAIL_FILE)


@cache
def _design_or_detail_shape() -> re.Pattern[str]:
    return _named_doc(DESIGN_FILE, DETAIL_FILE)


@cache
def _requirements_shape() -> re.Pattern[str]:
    return _doc_pattern(_ONE_NUMBER, re.escape(REQUIREMENTS_FILE))


def name_numbers(pattern: re.Pattern[str], path: str) -> frozenset[int]:
    """`pattern` の第 1 グループ（`-` 区切りの番号の並び）を整数の集合で返す。パス全体と合わなければ空集合。"""
    m = pattern.fullmatch(path)
    return frozenset(int(n) for n in m.group(1).split("-")) if m else frozenset()


def units_issues(path: str) -> frozenset[int]:
    """パスがユニットのファイルの形（`issues/<番号の並び>/plan.units.json`）なら、ディレクトリの番号の集合を返す。違えば空集合。"""
    return name_numbers(_units_shape(), path)


def plan_issues(path: str) -> frozenset[int]:
    """パスが実装計画の形（`issues/<番号の並び>/plan.md`）なら、ディレクトリの番号の集合を返す。違えば空集合。"""
    return name_numbers(_plan_shape(), path)


def design_issues(path: str) -> frozenset[int]:
    """パスが設計書の形（`issues/<番号の並び>/design*.md`。詳細設計書も含む）なら、ディレクトリの番号を整数の集合で返す。違えば空集合。

    複数の Issue を 1 つの設計で扱う `issues/7-8/design.md` も、番号のどれかが指定と合えば読む（PR 3537 の指摘）。
    Issue 433 は `issues/4337/` に当たらない。
    """
    return name_numbers(_design_shape(), path)


def design_only_issues(path: str) -> frozenset[int]:
    """パスが設計書（詳細設計書を含めない）の形なら、ディレクトリの番号の集合を返す。違えば空集合。"""
    return name_numbers(_design_only_shape(), path)


def document_issues(path: str) -> frozenset[int]:
    """パスが Issue の文書（ユニットのファイル・実装計画・要求仕様書・設計書・詳細設計書）の形なら、ディレクトリの番号の集合を返す。違えば空集合。"""
    return name_numbers(_document_shape(), path)


def is_design_or_detail(path: str) -> bool:
    """パスが設計書か詳細設計書の形か。"""
    return _design_or_detail_shape().fullmatch(path) is not None


def requirements_issue(path: str) -> Optional[int]:
    """パスが要求仕様書の形（`issues/<番号>/requirements.md`）なら番号を返す。違えば None。

    番号を複数持つディレクトリ（`issues/7-8/requirements.md`）と、先頭に 0 を付けたディレクトリは要求仕様書でない。
    `fullmatch` でパス全体と合うかを見る（`$` は末尾の改行の前にも当たる）。
    """
    m = _requirements_shape().fullmatch(path)
    return int(m.group(1)) if m else None
