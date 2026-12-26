"""計画が動いていないときに、検証リクエストの回答で対象の Issue を変える（`ndf supervisor --reflect-answers`。#7247）。

`ndf ask answer` が子プロセスで起動する。Issue を変える処理は、計画のサイクルと同じ `verifications` を使う。

- リポジトリを受け持つ計画が動いていれば、何も変えずに計画へ任せる
- 計画が渡している運用の Issue の回答は、動いていなくても残す（計画が回答を読んで次の手順へ進めるため）
- 前に反映できなかった回答が残っていれば、一緒にやり直す
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import result
from ndf.domains.ask import reflect, verify
from ndf.domains.queue import filed, operations, verifications
from ndf.domains.queue.shape import handed_issues
from ndf.domains.queue.world import World

TOOL, OPTION = "supervisor", reflect.OPTION


def main(main_dir: Path, entry: Optional[Mapping[str, Any]], is_live: bool) -> dict[str, Any]:
    """リポジトリ `main_dir` の、まだ反映していない回答で Issue を変え、結果 JSON を返す。
    `entry` は計画のリポジトリの項目（無ければ None）、`is_live` は計画が動いているか。"""
    if is_live and entry is not None and not entry["leaving"]:
        return result.result(TOOL, result.OK, "計画が動いているので、次のサイクルで Issue に反映する")
    world, main = World(1), str(main_dir)
    kept = set() if entry is None else {*operations.marked_issues(entry), *handed_issues(entry)}
    done, failures = 0, []
    for question in verifications.unapplied(main):
        if verify.target_issue(question) in kept:
            continue
        try:
            done += _reflect(world, main, question)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件を反映できなくても、ほかの回答は続ける
            failures.append(f"{question['id']} の回答で Issue を変えられない: {type(exc).__name__}: {exc}")
    if failures:
        return result.stopped(TOOL, "precondition", " / ".join(failures))
    return result.result(TOOL, result.OK, f"検証リクエストの回答 {done} 件を Issue に反映した")


def _reflect(world: World, main: str, question: Mapping[str, Any]) -> bool:
    """回答 1 件で Issue を変え、起票した不具合を流してよい範囲へ入れる（計画が動いていれば `filed.put_filed` が行う分）。変えたか。"""
    got = verifications.apply_once(main, question, world.apply_verification)
    number = filed.filed_number(got["filed"]) if got is not None and got["filed"] is not None else None
    if number is not None and not world.is_sub_repository(main) and (scope := world.scope(main)) is not None:
        try:
            world.put_in_scope(main, number, scope)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 範囲へ入れられなくても、反映は済んでいる
            print(f"{main} の #{number} を流してよい範囲へ入れられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return got is not None
