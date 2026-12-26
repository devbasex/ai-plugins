"""`ndf supervisor` が、NDF の新しいバージョンに合わせていない設定が残るリポジトリに、対応の Issue を 1 件作る（#6855）。AI は呼ばない。

`queue.upgrades` の間隔ごとに計画のリポジトリのベースブランチの先頭を見て、残る項目（`ndf.core.upgrades`）があれば、まとめて 1 件の Issue に
載せる。PR はそのリポジトリのふつうの検査と承認を通る。次のどれかに当たれば作らず、理由を計画の `UPGRADES` の `said` に残す
（`--status` の `settings_upgrades`）。

- 残る項目が無い
- 対応の Issue が開いている（ほかのマシンが作ったものも含む。題の先頭で見分ける）
- 前の Issue に載せた項目だけが残る（記録せずに Issue を閉じた項目を、繰り返し起票しない）

文書の断片への切り替え（`split-docs`）は `doc_split` が Issue を作るので、載せない。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Optional

from ndf import contracts, identity
from ndf.contracts import limits
from ndf.core import tracker, upgrades
from ndf.domains.queue import periodic_file

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画のリポジトリの項目。形は `periodic_file` にある
UPGRADES = "settings_upgrades"
PATROL = periodic_file.Patrol(UPGRADES, "NDF の新しいバージョンに合わせていない設定")
BODY = "workflow/queue/upgrade_issue.md"
# 対応の Issue の題の先頭。開いている Issue を見分ける
TITLE_HEAD = "NDF の新しいバージョンに設定を合わせる"


def _upgrade_text(left: Sequence[upgrades.Item]) -> tuple[str, str]:
    """対応の Issue の題と本文。"""
    version = identity.version_of(identity.ROOT)
    rows = "\n".join(f"| `{i.id}` | {i.since} | {i.gain} | {'必要' if i.approval else '不要'} |" for i in left)
    return f"{TITLE_HEAD}（{version}）", contracts.load_text(BODY).format(version=version, rows=rows)


def _file_upgrades(world: World, main: str, issues: dict[str, int]) -> tuple[str, Optional[int]]:
    left = world.upgrades_left(main)
    if not left:
        return "残る項目は無い", None
    if (number := world.titled_open(main, TITLE_HEAD)) is not None:
        return f"対応の Issue {tracker.shown_ref(main, number)} が開いている", None
    if all(i.id in issues for i in left):
        return (
            f"前の Issue で記録しなかった項目だけが残っている: {'・'.join(f'{i.id}（{tracker.shown_ref(main, issues[i.id])}）' for i in left)}",
            None,
        )
    number = world.umbrella(main, *_upgrade_text(left))
    issues.update({i.id: number for i in left})
    return f"{len(left)} 件の項目の対応の Issue {tracker.shown_ref(main, number)} を作った", number


def observe_upgrades(world: World, main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """間隔がたっていれば設定を見て、必要なら対応の Issue を作る。判断へ渡す出来事を返す。"""
    every = limits.value("queue.upgrades", "interval")
    number = periodic_file.observe_and_file(PATROL, main, every, entry, paused, lambda issues: _file_upgrades(world, main, issues))
    if number is None:
        return []
    return [
        f"NDF の新しいバージョンに設定を合わせる Issue {tracker.shown_ref(main, number)} を作った（ほかの Issue と同じく、待機へ入れるかを決める）"
    ]
