"""外す時機を過ぎたフィーチャートグルを数えて起票する（`ndf run --release` の負債の測定の一部。#6710）。

フラグは、出したユニットの設定のスキーマ（`SCHEMA`）の区分 `features` から、版上げのマージのコミットの中身で読む。動いている NDF 自身の
スキーマは読まない。NDF を使うほかのリポジトリの版上げで、NDF のフラグを起票しないためである。このファイルを持たないユニットではフラグは無い。

数えるのは次の 2 つ（`KINDS`）で、フラグごとに 1 件の Issue にする。同じ題の開いた Issue があれば作らない。

- 既定を On にしたバージョン（`on_since`）を出した日から 14 日に達した: フラグと Off の側を外すリファクタリングの Issue
- 既定で On にしないまま、入れたバージョン（`since`）を出した日から 21 日に達した: On にするか機能ごと消すかを決める Issue
  （`decide:` の着手の条件を付け、決まるまで流さない）

日数は、出したバージョンのコミットの時刻どうしで数える。MINOR の回数で数えないのは、PATCH だけが続くと外す時機が来ないためである（#7345）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import contracts, place_paths
from ndf.adapters import git
from ndf.core import settings
from ndf.domains.release import version_decide
from ndf.domains.run import debt, refactoring
from ndf.domains.run.flow import definition_file

if TYPE_CHECKING:
    from ndf.domains.run.trackers import Tracker

# ユニットの保存先からの、設定のスキーマのパス
SCHEMA = f"{place_paths.CONTRACTS_DIR.name}/schemas/ndf-settings/scoped-settings.schema.json"


class Kind(NamedTuple):
    """外す時機の 1 種類。`{key}` はフラグのキー（`features.<名前>`）。"""

    id: str
    since: str  # 数え始めるバージョンを持つ `x-ndf` の項目
    days: int  # バージョンを出した日からこの日数に達したら数える（仮の値。最初のフラグを外すまでの実測で決め直す）
    title: str
    body_file: str
    waits: Optional[str] = None  # 着手の条件


REMOVE = Kind("remove", "on_since", 14, refactoring.TITLE_HEAD + " フィーチャートグル {key} を外す", "flag_remove_issue.md")
DECIDE = Kind(
    "decide",
    "since",
    21,
    "フィーチャートグル {key} を既定で On にするか機能ごと消すかを決める",
    "flag_decide_issue.md",
    "decide: フィーチャートグル {key} をどうするか（既定を On にする・機能ごと消す）",
)


class Due(NamedTuple):
    """外す時機を過ぎたフラグ。`since` は数え始めたバージョン、`days` はそれを出してから過ぎた日数。"""

    kind: Kind
    key: str
    since: str
    days: int
    issue: int  # フラグを入れた Issue


def removal_title(title: str) -> bool:
    """`title` が、フラグと Off の側を外すリファクタリングの Issue の題か。"""
    head, tail = REMOVE.title.split("{key}")
    return title.startswith(f"{head}{settings.FEATURES}.") and title.endswith(tail)


def read_flags(repo_git: git.Git, commit: str, unit_dir: str) -> dict[str, dict[str, Any]]:
    """`commit` のユニット（保存先 `unit_dir`）の設定のスキーマにある、フラグのキー → 注釈 `x-ndf`。スキーマが無ければ空。"""
    (blob,) = repo_git.blobs(f"{commit}:{PurePosixPath(unit_dir, SCHEMA)}")
    if blob is None:
        return {}
    flags = json.loads(blob)["properties"][settings.FEATURES]["properties"]
    return {f"{settings.FEATURES}.{name}": found["x-ndf"] for name, found in flags.items()}


def released_as(since: str, version: str, released: Iterable[str]) -> Optional[str]:
    """`since` と書いたフラグが、実際に出たバージョン。`since` 以上で `version` までのうち最も古いもの。まだ出ていなければ None。

    フラグを書くときに見込んだバージョンは、違うバージョン種別で出て飛ばされることがあるので、同じ番号だけを探さない。"""
    start, end = version_decide.parse(since), version_decide.parse(version)
    return min((v for v in released if start <= version_decide.parse(v) <= end), key=version_decide.parse, default=None)


def due_flags(
    flags: Mapping[str, Mapping[str, Any]], version: str, released: Iterable[str], released_at: Callable[[str], str]
) -> list[Due]:
    """`version` を出した時点で、外す時機を過ぎたフラグ。`released` は `version` を含む出したバージョン、`released_at` はそれを出した時刻（ISO 8601）。"""
    known, out = tuple(released), []
    for key, rules in flags.items():
        kind = DECIDE if rules.get("on_since") is None else REMOVE
        first = released_as(rules[kind.since], version, known)
        if first is None:
            continue
        days = (datetime.fromisoformat(released_at(version)) - datetime.fromisoformat(released_at(first))).days
        if days >= kind.days:
            out.append(Due(kind, key, rules[kind.since], days, int(rules["issue"])))
    return out


def file_due(filed: Tracker, found: Sequence[Due], version: str, after: str) -> list[dict[str, Any]]:
    """数えたフラグごとに Issue を起票し、結果に載せる行を返す。本人が作成した同じ題の開いた Issue があれば、作らずにその URL を載せる。
    `after` は版上げのマージの時刻（ISO 8601）。"""
    if not found:
        return []
    opened = {str(row["title"]): str(row["html_url"]) for row in debt.only_issues(filed.open_rows()) if filed.is_mine(row)}
    rows = []
    for due in found:
        title = due.kind.title.format(key=due.key)
        url = opened[title] if title in opened else _file_one(filed, due, title, version, after)
        rows.append({"flag": due.key, "kind": due.kind.id, "since": due.since, "days": due.days, "issue": url})
    return rows


def _file_one(filed: Tracker, due: Due, title: str, version: str, after: str) -> str:
    """`due` の Issue を起票し、着手の条件があれば付けて、URL を返す。"""
    text = contracts.load_text(definition_file(due.kind.body_file)).format(
        key=due.key, since=due.since, version=version, days=due.days, limit=due.kind.days, issue=filed.ref(due.issue)
    )
    url = filed.file(title, text, after)
    if due.kind.waits is not None:
        filed.wait_on(int(url.rstrip("/").rsplit("/", 1)[-1]), [due.kind.waits.format(key=due.key)])
    return url
