"""計画のリポジトリの流してよい範囲: マイルストーンかラベル 1 つを、それぞれの clone の個人設定のキー `queue.scope`
（`milestone:<題>`・`label:<名前>`）に持ち、範囲の中の Issue を見分ける（#5958・#6247）。

前のバージョンが状態の保存先に覚えた値（`queue/scope.json`。メインディレクトリ → 範囲）は `adopt_old_scopes` がそれぞれの clone へ移して消す。
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import settings
from ndf.core.json_files import read_json
from ndf.domains.queue.priority import repo_settings
from ndf.domains.settings import write

KEY = settings.ISSUE_SCOPE
# 設定 `queue.assignee` の、本人が担当者の Issue だけを流す値（絞らない値は `ALL`。#7113）
ME = "me"
# 前のバージョンが状態の保存先に覚えた範囲のファイル（メインディレクトリ → 範囲。`kind` は MILESTONE か LABEL、`name` は題か名前）
OLD_FILE = "scope.json"
MILESTONE, LABEL = "milestone", "label"
# 範囲を外す（すべての開いている Issue を流してよい）ときに渡す値
ALL = "all"
# 計画のリポジトリの、人が決めた範囲・作成者の絞り方（`authors.Inside`。#6000）・直近に読んだ範囲の中の開いている Issue・
# 範囲の外の開いている Issue（外にある理由 → 番号。`authors.WHYS`。#6134）の項目
SCOPE, AUTHORS, INSIDE, OUTSIDE_WHY = "scope", "authors", "in_scope", "outside_why"
# 計画のリポジトリの、人が要望で名指しして流すと決めた Issue の項目。範囲の外でも範囲に入れる（#6134）
NAMED = "named"
# 計画のリポジトリの、担当者で絞るか（ME か ALL）と、照らす本人を管理先から読めないので絞っていないかの項目（#7113）
ASSIGNEE, ASSIGNEE_UNREAD = "assignee", "assignee_unread"
# 計画のリポジトリの、Issue の一覧が管理先の対象の抽出条件（`issues.redmine.filter`）で絞られているかの項目（#7178）
FILTERED = "filtered"
# 計画のリポジトリがサブリポジトリなので、本文に必要な理由（`need_reason`）の無い Issue を流さないかの項目（#7104）
NEEDS_REASON = "needs_reason"
# 判断の材料に載せる、流してよい範囲の項目
JUDGE_KEYS = (SCOPE, AUTHORS, ASSIGNEE, ASSIGNEE_UNREAD, FILTERED, NEEDS_REASON, INSIDE, OUTSIDE_WHY, NAMED)


def parse_scope(text: str) -> Optional[dict[str, str]]:
    """`--scope` の値（`milestone:<題>`・`label:<名前>`・`all`）を読む。`all` は None（範囲を決めない）。"""
    if text == ALL:
        return None
    kind, _, name = text.partition(":")
    if kind not in (MILESTONE, LABEL) or not name.strip():
        raise argparse.ArgumentTypeError(f"{MILESTONE}:<題>・{LABEL}:<名前>・{ALL} のどれかを渡す: {text}")
    return {"kind": kind, "name": name.strip()}


def scope_of(main: str, env: Mapping[str, str]) -> Optional[dict[str, str]]:
    """リポジトリの流してよい範囲。決めていなければ None。設定のファイルが読めなければ `settings.SettingsError`。"""
    got = repo_settings(main, env).resolve(KEY)
    return None if got.scope == settings.DEFAULT else parse_scope(str(got.value))


def assignee_of(main: str, env: Mapping[str, str]) -> str:
    """リポジトリの計画の対象を担当者で絞るか（ME か ALL）。設定のファイルが読めなければ `settings.SettingsError`。"""
    return str(repo_settings(main, env).resolve(settings.ISSUE_ASSIGNEE).value)


def limits_of(entry: Mapping[str, Any]) -> tuple[Any, str]:
    """人が決めた、計画のリポジトリの範囲と担当者の絞り方。変わったかを比べるのに使う。前の形の計画は担当者で絞っていない。"""
    return entry.get(SCOPE), entry[ASSIGNEE] if ASSIGNEE in entry else ALL


def narrowed(entry: Mapping[str, Any]) -> bool:
    """計画のリポジトリが、人の決めた範囲・作成者・担当者・対象の抽出条件・サブリポジトリの必要な理由のどれかで絞られているか。絞られていなければ `INSIDE` は使わない。
    作成者の絞り方をまだ読めていない（None）間は絞られているとみなす。前の形の計画の途中の周には項目が無い。"""
    scope, assignee = limits_of(entry)
    by_author = AUTHORS in entry and entry[AUTHORS] != ALL
    return (
        scope is not None
        or by_author
        or bool(entry.get(FILTERED) or entry.get(NEEDS_REASON))
        or (assignee == ME and not entry.get(ASSIGNEE_UNREAD))
    )


def _text(scope: Mapping[str, str]) -> str:
    return f"{scope['kind']}:{scope['name']}"


def set_scope(main: str, scope: Optional[Mapping[str, str]], env: Mapping[str, str]) -> None:
    """リポジトリの流してよい範囲を、その clone の個人設定に書く（None なら消す）。回っている計画は次の読み直しで使う。"""
    write.change_key(repo_settings(main, env), KEY, settings.LOCAL, write.UNSET if scope is None else _text(scope))


def adopt_old_scopes(folder: Path, env: Mapping[str, str]) -> None:
    """前のバージョンが覚えた範囲を、それぞれの clone の個人設定へ移して消す。移す先に値があれば移す先を残し、無くなった clone の値は捨てる。"""
    found = read_json(folder / OLD_FILE)
    for main, scope in ({} if found is None else found).items():
        if Path(main).is_dir():
            write.adopt(repo_settings(main, env), KEY, settings.LOCAL, _text(scope))
    (folder / OLD_FILE).unlink(missing_ok=True)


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
