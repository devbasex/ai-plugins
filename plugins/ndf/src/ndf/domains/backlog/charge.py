"""棚卸しが扱う Issue を担当者で絞る（#7118）。

ふだんの棚卸しは、本人の担当と、担当者のいない Issue だけを見て、ほかの人だけが担当する Issue を書き換えない。引数で制約を外せる。
本人を読めない管理先では絞らず、そのことを知らせる。担当者のいない Issue を本人に付けるのは、流せるかを知る計画の側（`queue.take_ready`）。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from types import ModuleType
from typing import Any, NamedTuple

# 担当者の制約を外す引数
OPTION = "--all-assignees"
UNREAD = "本人を管理先から読めないので、担当者で絞っていない（ほかの人の担当の Issue も扱う）"
SHARED_TABLE = f"ほかの人の担当の Issue があるマイルストーンの順位の表は書かない（その行が消えるため。書くなら rank に {OPTION} を付ける）"
# 順位の記録の、ほかの人の担当の Issue があるマイルストーンの題のキー
SHARED = "shared_milestones"


class View(NamedTuple):
    """棚卸しが見てよい Issue と、ほかの人の担当なので見ない Issue があるマイルストーンの題と、知らせる文。"""

    issues: list[dict[str, Any]]
    shared: list[str]
    notes: list[str]


def _is_others(issue: dict[str, Any], me: int) -> bool:
    """棚卸しの形の Issue `issue` に担当者がいて、本人 `me` が含まれないか。"""
    return bool(issue["holders"]) and me not in issue["holders"]


def view_of(module: ModuleType, target: Any, issues: Sequence[dict[str, Any]], everyone: bool) -> View:
    """開いている Issue `issues` を担当者で絞る。`module` と `target` は管理先の読み書き、`everyone` は担当者の制約を外す指示。"""
    me = None if everyone else module.my_id(target)
    if me is None:
        return View(list(issues), [], [] if everyone else [UNREAD])
    hidden = [i for i in issues if _is_others(i, me)]
    notes = [f"ほかの人の担当の Issue {len(hidden)} 件は見ていない（すべて見るなら {OPTION} を付ける）"] if hidden else []
    return View([i for i in issues if not _is_others(i, me)], sorted({i["milestone"] for i in hidden if i["milestone"]}), notes)


def held_by_others(module: ModuleType, target: Any, numbers: Iterable[int]) -> list[int]:
    """`numbers` のうち、今ほかの人だけが担当している Issue。本人を読めなければ空（絞らない）。"""
    me = module.my_id(target)
    return [] if me is None else [n for n in numbers if _is_others(module.issue(target, n), me)]
