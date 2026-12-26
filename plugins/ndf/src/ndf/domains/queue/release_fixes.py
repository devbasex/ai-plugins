"""リリースの承認で一部の Issue だけに変更要求が付いたときの扱い（#7280）。

回答を受けたら「まだ出さない」と同じ止め（`RELEASE_STOP`）に、変更要求の付いた Issue と直す所（`FIXES`）を持たせる（`hold_for_fixes`）。
止めは計画だけを変えるので、受け取ったその場から、直しがすべて閉じるまでそのリリースは出ない。外の操作は次の読み取り（`observe_fixes`）が行う。

1. 承認を求めた版上げを取り下げる（PR を閉じ、承認の記録を消す）。直しを含まない PR・コミットを、後で承認されたことにしないためである
2. 直しの Issue を 1 件ずつ起票し、キューの先頭へ入れる。閉じるまで急ぎの Issue として扱う（`shape.urgent_issues`）ので、判断の後も先頭に残る
3. すべて閉じたら止めを外し、同じバージョン種別で版上げを起動する。版上げは直しを含む PR（コミット）を新しく作り、もう一度承認を待つ

途中で失敗しても、済んだ所を `RELEASE_STOP` に残し、次の周が続きから行う。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf.domains.ask import window
from ndf.domains.queue import filed
from ndf.domains.queue.shape import (
    FILED,
    FIXES,
    RELEASE_ANSWER,
    RELEASE_HELD,
    RELEASE_RUN,
    RELEASE_STOP,
    issue_name,
    release_changes,
)
from ndf.domains.run import release_change

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 止めが持つ、取り下げる版上げ（バージョン種別・名前・先頭・PR かコミットの URL）と、取り下げを済ませたか
_ASKED, _WITHDRAWN = "asked", "withdrawn"


def hold_for_fixes(entry: dict[str, Any], changes: Sequence[Mapping[str, Any]], evidence: str) -> None:
    """承認を待つ版上げへの回答の変更要求 `changes`（`issue`・`text`）を、直しが閉じるまでの止めにする。前の回答を承認と数えない。"""
    run = entry[RELEASE_RUN]
    material = run["approval"]
    asked = {
        "level": run["level"],
        "name": f"バージョン {material['version']}" if material.get("version") else str(material["what"]),
        "head": str(material["head"]) if "head" in material else "",
        "pr": material["pr"],
        "where": material["pr"] or str(window.pinned_commit(material)),  # PR を作らない形は、タグを作るコミットを挙げる
    }
    fixes = [{"issue": c["issue"], "text": c["text"], FILED: None} for c in changes]
    entry[RELEASE_RUN] = entry["release"] = entry[RELEASE_HELD] = entry[RELEASE_ANSWER] = None
    entry[RELEASE_STOP] = {"until": None, "evidence": evidence, FIXES: fixes, _ASKED: asked, _WITHDRAWN: False}


def fixes_text(entry: Mapping[str, Any]) -> str:
    """直しを待ってリリースを出さないことと、待っている Issue。"""
    changed = "・".join(dict.fromkeys(issue_name(entry, f["issue"]) for f in release_changes(entry)))
    fixes = "・".join(issue_name(entry, f[FILED]) for f in release_changes(entry) if f[FILED] is not None)
    return (
        f"リリースの承認で {changed} に変更要求が付いたので、直しの Issue（{fixes or 'これから起票する'}）がすべて閉じるまで出さない。"
        "閉じると、直しを含むリリースの承認をもう一度求める"
    )


def observe_fixes(world: World, main: str, entry: dict[str, Any]) -> None:
    """変更要求の付いた版上げを取り下げ、直しの Issue を起票して先頭で流す。すべて閉じたら、直しを含む版上げを起動させる。"""
    fixes = release_changes(entry)
    if not fixes:
        return
    stop = entry[RELEASE_STOP]
    if not stop[_WITHDRAWN]:
        world.withdraw_release(main, stop[_ASKED]["pr"])
        stop[_WITHDRAWN] = True
    for fix in [f for f in fixes if f[FILED] is None]:
        fix[FILED] = _file_fix(world, main, entry, stop[_ASKED], fix)
        filed.note_filed(entry, [fix[FILED]], origin=fix["issue"])
    made = [f[FILED] for f in fixes]
    if all(world.issue_closed(main, n) for n in made):
        level = stop[_ASKED]["level"]
        entry[RELEASE_STOP], entry[RELEASE_HELD] = None, None
        entry["release"] = entry[RELEASE_ANSWER] = level  # 起動する前の判断が、待たせたり別の種別に変えたりしない


def _file_fix(world: World, main: str, entry: dict[str, Any], asked: Mapping[str, Any], fix: Mapping[str, Any]) -> int:
    """直しの Issue を 1 件起票してキューに入れ、番号を返す。"""
    name = issue_name(entry, fix["issue"])
    title = release_change.fix_title(name, asked["name"], asked["head"])
    number = world.umbrella(main, title, release_change.fix_body(name, asked["name"], asked["where"], fix["text"]))
    entry["queue"] = [number, *(n for n in entry["queue"] if n != number)]
    return number


def move_fixes(entry: dict[str, Any], olds: Sequence[int], news: Sequence[int]) -> None:
    """直しの Issue `olds` を `news` へ分けたかまとめたら、待つ相手を `news` に替える（元の Issue が閉じただけで、直ったことにしない）。"""
    moved = [f for f in release_changes(entry) if f[FILED] in olds]
    if moved:
        kept = [f for f in release_changes(entry) if f not in moved]
        entry[RELEASE_STOP][FIXES] = [*kept, *({**f, FILED: n} for f in moved for n in news)]
