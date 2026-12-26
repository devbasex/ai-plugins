"""外す時機を過ぎたフィーチャートグルを数えて起票する（`ndf run --release` の負債の測定の一部。#6710）。

フラグは、出したユニットの設定のスキーマ（`SCHEMA`）の区分 `features` から、版上げのマージのコミットの中身で読む。動いている NDF 自身の
スキーマは読まない。NDF を使うほかのリポジトリの版上げで、NDF のフラグを起票しないためである。このファイルを持たないユニットではフラグは無い。

数えるのは次の 2 つ（`KINDS`）で、フラグごとに 1 件の Issue にする。同じ題の開いた Issue があれば作らない。

- 既定を On にしたバージョン（`on_since`）から 2 つ目の MINOR の版上げに達した: フラグと Off の側を外すリファクタリングの Issue
- 既定で On にしないまま、入れたバージョン（`since`）から 3 つ目の MINOR の版上げに達した: On にするか機能ごと消すかを決める Issue
  （`decide:` の着手の条件を付け、決まるまで流さない）
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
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
    minors: int  # この数の MINOR の版上げに達したら数える（仮の値。最初のフラグを外すまでの実測で決め直す）
    title: str
    body_file: str
    waits: Optional[str] = None  # 着手の条件


REMOVE = Kind("remove", "on_since", 2, refactoring.TITLE_HEAD + " フィーチャートグル {key} を外す", "flag_remove_issue.md")
DECIDE = Kind(
    "decide",
    "since",
    3,
    "フィーチャートグル {key} を既定で On にするか機能ごと消すかを決める",
    "flag_decide_issue.md",
    "decide: フィーチャートグル {key} をどうするか（既定を On にする・機能ごと消す）",
)


class Due(NamedTuple):
    """外す時機を過ぎたフラグ。`since` は数え始めたバージョン、`minors` はそこから過ぎた MINOR の版上げの数。"""

    kind: Kind
    key: str
    since: str
    minors: int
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


def minors_after(since: str, version: str, released: Iterable[str]) -> int:
    """`since` より後、`version` までに出した MINOR の版上げの数。`released` は出したバージョン。MAJOR の版上げも 1 つと数える。"""

    def line(text: str) -> tuple[int, int]:
        found = version_decide.parse(text)
        return found.major, found.minor

    return len({at for at in map(line, (*released, version)) if line(since) < at <= line(version)})


def due_flags(flags: Mapping[str, Mapping[str, Any]], version: str, released: Iterable[str]) -> list[Due]:
    """`version` を出した時点で、外す時機を過ぎたフラグ。"""
    known, out = tuple(released), []
    for key, rules in flags.items():
        kind = DECIDE if rules.get("on_since") is None else REMOVE
        minors = minors_after(rules[kind.since], version, known)
        if minors >= kind.minors:
            out.append(Due(kind, key, rules[kind.since], minors, int(rules["issue"])))
    return out


def file_due(filed: Tracker, found: Sequence[Due], version: str, after: str) -> list[dict[str, Any]]:
    """数えたフラグごとに Issue を起票し、結果に載せる行を返す。同じ題の開いた Issue があれば、作らずにその URL を載せる。
    `after` は版上げのマージの時刻（ISO 8601）。"""
    if not found:
        return []
    opened = {str(row["title"]): str(row["html_url"]) for row in debt.only_issues(filed.open_rows())}
    rows = []
    for due in found:
        title = due.kind.title.format(key=due.key)
        url = opened[title] if title in opened else _file_one(filed, due, title, version, after)
        rows.append({"flag": due.key, "kind": due.kind.id, "since": due.since, "minors": due.minors, "issue": url})
    return rows


def _file_one(filed: Tracker, due: Due, title: str, version: str, after: str) -> str:
    """`due` の Issue を起票し、着手の条件があれば付けて、URL を返す。"""
    text = contracts.load_text(definition_file(due.kind.body_file)).format(
        key=due.key, since=due.since, version=version, minors=due.minors, limit=due.kind.minors, issue=filed.ref(due.issue)
    )
    url = filed.file(title, text, after)
    if due.kind.waits is not None:
        filed.wait_on(int(url.rstrip("/").rsplit("/", 1)[-1]), [due.kind.waits.format(key=due.key)])
    return url
