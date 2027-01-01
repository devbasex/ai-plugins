"""作り直した計画の始め方: 途中だった Issue を、判断に任せずにキューの先頭へ入れる（#8065）。

途中だった Issue は、この計画のロックか、このマシンの「流している」ラベルがあるか、`ndf run` の開いた PR がある、開いている Issue である。
人が名指しした Issue も、計画が持つ間しか名指しが残らないので、その後ろへ入れる。待たせている・保留した・着手の条件を待つ・ほかの計画が
受け持つ Issue は入れない。Issue の管理先か GitHub を読めない間は、開いているとみなさずに何も入れず、次の周で読み直す。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue import holds
from ndf.domains.queue.owned import keep_previous
from ndf.domains.queue.scope import AUTHORS
from ndf.domains.queue.shape import (
    INTERRUPTED,
    NAMED,
    ORDER,
    OWNERS_UNREAD,
    PARENTS,
    REBUILT,
    UNBLOCK,
    fix_of,
    held_here,
    outside_scope,
    person_held,
    taken_elsewhere,
    urgent_issues,
    waiting_issues,
)

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def queue_unfinished(world: World, main: str, entry: dict[str, Any]) -> None:
    """作り直した後の 1 回だけ、途中だった Issue と名指しした Issue をキューの先頭へ入れる。読めなければ次の周でやり直す。"""
    if not entry.get(REBUILT) or entry["leaving"] or entry[AUTHORS] is None or entry[OWNERS_UNREAD]:
        return
    with keep_previous("作り直した後の、途中だった Issue を読めない"):
        begun, named = world.unfinished(main, entry[NAMED])
        kept = {
            *held_here(entry),
            *holds.holding(entry),
            *person_held(entry),
            *waiting_issues(entry),
            *taken_elsewhere(entry),
            *entry[PARENTS],
        }
        found = [n for n in (*begun, *named) if n not in kept]
        ready = [n for n in found if n not in outside_scope(entry, found)]
        entry[UNBLOCK] += [n for n in ready if n in entry["blocked"]]  # blocked by が閉じたらキューへ戻る
        entry["queue"] = [*(n for n in ready if n not in entry["blocked"]), *entry["queue"]]
        entry[INTERRUPTED], entry[REBUILT] = [n for n in begun if n in entry["queue"]], False


def put_first(entry: dict[str, Any]) -> None:
    """途中だった Issue を、判断がキューを並べ替えた後も先頭に保つ。デフォルトブランチを直す Issue と急ぎの Issue の後ろに置き、
    人が並べ直したものは動かさない。キューから出たら、先頭に保つのをやめる。"""
    found: Optional[list[int]] = entry.get(INTERRUPTED)  # 前の形の計画の途中の周には項目が無い
    if not found:
        return
    queue, ahead = entry["queue"], {fix_of(entry), *urgent_issues(entry)}
    first = entry[INTERRUPTED] = [n for n in found if n in queue and n not in entry[ORDER]]
    lead = [n for n in queue if n in ahead and n not in first]
    entry["queue"] = [*lead, *first, *(n for n in queue if n not in {*lead, *first})]
