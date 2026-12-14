"""計画のリポジトリの流してよい範囲: マイルストーンかラベル 1 つをマシンごとに `scope.json` に持ち、範囲の中の Issue を見分ける（#5958）。"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core.plan.files import read_json, write_json

# リポジトリのメインディレクトリごとの流してよい範囲（`kind` は MILESTONE か LABEL、`name` は題か名前）
FILE = "scope.json"
MILESTONE, LABEL = "milestone", "label"
# 範囲を外す（すべての開いている Issue を流してよい）ときに渡す値
ALL = "all"
# 計画のリポジトリの、人が決めた範囲・作成者の絞り方（`authors.Inside`。#6000）・直近に読んだ範囲の中の開いている Issue・外の件数の項目
SCOPE, AUTHORS, INSIDE, OUTSIDE = "scope", "authors", "in_scope", "outside"
# 計画のリポジトリの、人が要望で名指しして流すと決めた Issue の項目。範囲の外でも範囲に入れる（#6134）
NAMED = "named"


def parse_scope(text: str) -> Optional[dict[str, str]]:
    """`--scope` の値（`milestone:<題>`・`label:<名前>`・`all`）を読む。`all` は None（範囲を決めない）。"""
    if text == ALL:
        return None
    kind, _, name = text.partition(":")
    if kind not in (MILESTONE, LABEL) or not name.strip():
        raise argparse.ArgumentTypeError(f"{MILESTONE}:<題>・{LABEL}:<名前>・{ALL} のどれかを渡す: {text}")
    return {"kind": kind, "name": name.strip()}


def scopes(folder: Path) -> dict[str, dict[str, str]]:
    """リポジトリの流してよい範囲（メインディレクトリ → 範囲）。決めていないリポジトリは入らない。"""
    found = read_json(folder / FILE)
    return {} if found is None else found


def set_scope(folder: Path, main: str, scope: Optional[Mapping[str, str]]) -> None:
    """リポジトリの流してよい範囲を決める（None なら外す）。回っている計画は次の読み直しで使う。"""
    rest = {m: s for m, s in scopes(folder).items() if m != main}
    write_json(folder / FILE, rest if scope is None else {**rest, main: dict(scope)})


def is_issue(row: Mapping[str, Any]) -> bool:
    """REST の Issue の一覧の 1 件が Issue か（一覧は PR も返す）。"""
    return str(row["html_url"]).rsplit("/", 2)[-2] == "issues"


def milestone_title(issue: Mapping[str, Any]) -> Optional[str]:
    """Issue の一覧の 1 件のマイルストーンの題。無ければ None。"""
    found = issue.get("milestone")
    return None if found is None else str(found["title"])


def scope_covers(scope: Mapping[str, str], issue: Mapping[str, Any]) -> bool:
    """Issue の一覧の 1 件が範囲の中か。"""
    if scope["kind"] == MILESTONE:
        return milestone_title(issue) == scope["name"]
    return scope["name"] in [label["name"] for label in issue["labels"]]
