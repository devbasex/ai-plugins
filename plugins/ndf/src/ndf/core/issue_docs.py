"""課題の文書の名前（#4337 の決定 2）。

設計書と要求仕様書のパスの形・名前に含む課題の番号・実装計画と要求仕様書のパスの書式・要求仕様書の
「元の Issue」の行を 1 か所で持つ。`ndf loop design-tests`・リファクタリングの既定（`progress.refactor_values`）・
ドキュメント再構成（`domains.docrebuild`）・要求仕様書の解析（`core.requirements_decide`）がここを読む。
"""

from __future__ import annotations

import re
from collections.abc import Container, Iterable, Mapping
from functools import cache
from typing import Optional

from ndf.core import tracker
from ndf.core.plan.inputs_decide import body_lines, outside_fences

# パスの形（ディレクトリ・接尾辞・生成・名前の番号の判定）はプランの実行の子（#3291）の `ndf.core.plan.issue_paths` が 1 か所で持ち、ここから読めるようにする
from ndf.core.plan.issue_paths import (  # noqa: F401
    DESIGN_SUFFIX,
    DETAIL_SUFFIX,
    ISSUE_DIR,
    NAME,
    NUMBER_SEQUENCE,
    PLAN_SUFFIX,
    PREFIX,
    REQUIREMENTS_SUFFIX,
    UNITS_SUFFIX,
    _doc_pattern,
    design_issues,
    design_only_issues,
    document_issues,
    folder,
    is_design_or_detail,
    name_numbers,
    plan_issues,
    plan_doc_path,
    requirements_issue,
    requirements_path,
    units_issues,
)

# 文書の種類（旧い名前の接尾辞）と新しいファイルの名前。新しい名前は旧い接尾辞から先頭の `-` を除いたもの
# （#5300 の決定 1。分けた設計書 `design-<主題>.md` は設計書の正規表現で受ける）
KINDS = {suffix: suffix.removeprefix("-") for suffix in (REQUIREMENTS_SUFFIX, DESIGN_SUFFIX, DETAIL_SUFFIX, PLAN_SUFFIX, UNITS_SUFFIX)}


@cache
def _new_shape() -> re.Pattern[str]:
    """新しい形 `issues/<Issue のディレクトリ>/<名前>`（第 1 グループがディレクトリの番号の並び）。"""
    return _doc_pattern(NUMBER_SEQUENCE, NAME)


@cache
def legacy_shape() -> re.Pattern[str]:
    """旧い形 `issues/issue-<番号の並び>-<残りの名前>`（第 1 グループが番号の並び、第 2 グループが残りの名前）。"""
    return re.compile(f"{re.escape(folder())}/{re.escape(PREFIX)}({NUMBER_SEQUENCE})-({NAME})")


def dir_name(numbers: Iterable[int]) -> str:
    """番号を重複なく昇順に並べ、`-` でつないだ Issue のディレクトリの名前。番号が空か 0 以下なら ValueError。"""
    ordered = sorted(set(numbers))
    if not ordered or ordered[0] <= 0:
        raise ValueError(f"Issue のディレクトリの番号は 1 以上の整数を 1 つ以上渡す: {ordered}")
    return "-".join(str(n) for n in ordered)


def _check_kind(kind: str) -> None:
    """文書の名前が空か `/` を含めば ValueError（`issues/` の直下に名前の無い文書を書かない）。"""
    if not kind or "/" in kind:
        raise ValueError(f"文書の名前は `/` を含まない 1 つの名前にする: {kind!r}")


def doc_path(numbers: Iterable[int], kind: str) -> str:
    """`issues/<dir_name>/<kind>`。`kind` が空か `/` を含めば ValueError（`issues/` の直下に名前の無い文書を書かない）。"""
    _check_kind(kind)
    return f"{folder()}/{dir_name(numbers)}/{kind}"


def legacy_doc_path(numbers: Iterable[int], kind: str) -> str:
    """旧い形のパス `issues/issue-<番号の並び>-<kind>`。`migrated_path` の逆で、履歴の旧い形の候補を作るために使う。"""
    _check_kind(kind)
    return f"{folder()}/{PREFIX}{dir_name(numbers)}-{kind}"


def requirements_pair(number: int) -> tuple[str, str]:
    """番号の要求仕様書の（新しい形のパス, 旧い形のパス）。履歴を読む処理は両方を候補にして `chosen_path` で選ぶ。"""
    kind = KINDS[REQUIREMENTS_SUFFIX]
    return doc_path([number], kind), legacy_doc_path([number], kind)


def issue_dir_numbers(name: str) -> frozenset[int]:
    """ディレクトリの名前が番号の並びなら番号の集合、違えば空集合。"""
    return name_numbers(ISSUE_DIR, name)


def dir_numbers(path: str) -> frozenset[int]:
    """パスが `issues/<Issue のディレクトリ>/<名前>` なら番号の集合、違えば空集合。Issue 123 は `issues/1234/` に当たらない。"""
    return name_numbers(_new_shape(), path)


def holding_numbers(path: str) -> frozenset[int]:
    """ファイルを持つ Issue の番号: Issue のディレクトリの下（深さを問わない）か、旧い形のファイル。番号を持たなければ空集合。"""
    parts = path.split("/")
    if len(parts) >= 3 and parts[0] == folder() and issue_dir_numbers(parts[1]):
        return issue_dir_numbers(parts[1])
    legacy = legacy_parts(path)
    return legacy[0] if legacy is not None else frozenset()


def legacy_parts(path: str) -> Optional[tuple[frozenset[int], str]]:
    """旧い形のパスなら番号の集合と残りの名前、違えば None。"""
    m = legacy_shape().fullmatch(path)
    return (name_numbers(ISSUE_DIR, m.group(1)), m.group(2)) if m else None


def migrated_path(path: str) -> Optional[str]:
    """旧い形のパスを名前だけから新しい形へ対応付ける。

    対応するパスが決まらないもの（番号が 2 つ以上の要求仕様書。要求仕様書は番号が 1 つのディレクトリにだけ置く）と、
    旧い形でないパスは None。
    """
    parts = legacy_parts(path)
    if parts is None:
        return None
    numbers, rest = parts
    if rest == KINDS[REQUIREMENTS_SUFFIX] and len(numbers) > 1:
        return None
    return doc_path(numbers, rest)


def migrated_listing(listing: Mapping[str, Optional[tuple[str, str, str]]]) -> dict[str, Optional[tuple[str, str, str]]]:
    """一覧の旧い形のパスを、`ndf records issues migrate` が移す先のパス（`migrated_path`）へ写す（#5449・#5484）。

    移行の前に承認したスプリントでも、移した後の今のパスで承認の時点のコミットを読むためである。値（コミットの項目）は
    元のパスのものを保つので、`read_all` は写したパスのまま旧い形の中身を読む。移す先が同じコミットに既にあれば写さない。
    """
    out = dict(listing)
    for path, entry in listing.items():
        moved = migrated_path(path)
        if moved is not None and moved not in listing:
            del out[path]
            out[moved] = entry
    return out


def current_path(path: str) -> str:
    """記録のパスを照らすときの形。旧い形で対応するパスが決まれば新しい形、そうでなければ渡したパス。"""
    return migrated_path(path) or path


def chosen_path(new: str, legacy: str, present: Container[str]) -> tuple[Optional[str], Optional[str]]:
    """1 つのコミットにある新旧の候補から採るパスと警告の文（無ければ None）。

    新しい形があれば新しい形を採り、旧い形も残っていれば警告に旧い形のパスを入れる。旧い形だけなら旧い形を採る。
    """
    if new in present:
        warning = f"{legacy} が新しい形の {new} と並んで残っている（{new} を採った）" if legacy in present else None
        return new, warning
    return (legacy, None) if legacy in present else (None, None)


# Redmine のチケットの「元の Issue」の行（#5418）: `redmine#<N>`（設定に `url` があれば後ろに `<url>/issues/<N>`）と、
# GitHub でない `<url>/issues/<N>` だけの行
_TICKET_ORIGIN = re.compile(rf"元の Issue: {tracker.REDMINE}#(\d+)(?:\s+https://\S+/issues/(\d+))?\s*")
_TICKET_URL_ORIGIN = re.compile(r"元の Issue: https://(?!github\.com/)\S+/issues/(\d+)\s*")


def _origin_number(line: str, github: re.Pattern[str]) -> Optional[int]:
    """「元の Issue」の 1 行が指す番号。読めない形か、`redmine#<N>` と URL の番号が食い違えば None。"""
    m = github.fullmatch(line) or _TICKET_URL_ORIGIN.fullmatch(line)
    if m:
        return int(m.group(1))
    m = _TICKET_ORIGIN.fullmatch(line)
    if m and (m.group(2) is None or m.group(2) == m.group(1)):
        return int(m.group(1))
    return None


def origin_issues(text: str, repo: str) -> frozenset[int]:
    """最初の `##` より前の「元の Issue」の行が指す番号の集合。

    読む形は `元の Issue: https://github.com/<repo>/issues/<N>` と、Redmine のチケットの `元の Issue: redmine#<N>`
    （後ろに `<url>/issues/<N>` を足した形を含む）・`元の Issue: <url>/issues/<N>`（GitHub でない URL）である（#5418）。
    `repo` の大文字と小文字の違いは同じものとして扱う。コードブロックの中の行は読まない。
    """
    github = re.compile(rf"元の Issue: https://github\.com/(?i:{re.escape(repo)})/issues/(\d+)\s*")
    found: set[int] = set()
    for _, line in outside_fences(body_lines(text)):
        if line.startswith("##"):
            break
        number = _origin_number(line, github)
        if number is not None:
            found.add(number)
    return frozenset(found)
