"""`ndf supervisor` が流す `ndf run` を選ぶ: 起動するものの順・起動の結果の計画への写し。

アカウントの使用率（5 時間・7 日の窓。`World.usage`）は休みの読み直しのたびに読み、計画の `usage` に残す（#5891）。登録した
すべてのアカウントが上限なら、新しい `ndf run`（続きとバージョンを出すものを含む）を始めず、いちばん早いリセットの時刻を
`usage.reset_at` に出して休む。すべてが `ndf run` の呼び出しの見込みの量（中継の `relay.launch-need` の call）を残りに入れられないなら、同時に流す数を
`account_usage.NEAR_SLOTS` に減らす。リセットを過ぎると窓は 0% として読まれるので、次の読み直しで止めずに続きから流す。流している `ndf run` は止めない。

判断の AI が NDF の不具合と回答し（`ndf_bugs`）、記録から確かめられた止まりは、NDF のリポジトリへ起票し（同じ題か同じ原因なら本文に追記）、止まった Issue の
blocked by に足してキューから外す（計画の `blocked` に入り、ほかの blocked by と同じく流さない）。起票元のラベルのある Issue（`foreign`）は、
起票したリポジトリをこのマシンの計画が持てばキューの先頭へ出し、持たなければ後ろに置いて、ほかに流す Issue が無くスロットが空いたときだけ
流す。起票から `queue.foreign` の秒を過ぎても開いていれば、ほかの Issue と同じ順で流す（#5897）。

リポジトリの優先（clone の個人設定の `queue.priority`。小さいほど先。`ndf supervisor --priority`）は、周の読み直しで計画の `priority` に写す。
空いたスロットは優先の高いリポジトリのキューから埋め、流せる Issue が尽きたら次のリポジトリで埋める。優先の無いリポジトリは最後に置く。
優先はリポジトリの間の順だけを決め、ロック・blocked by・起票元の並べ方は変えない（#5947）。

流してよい範囲（clone の個人設定の `queue.scope`。`ndf supervisor --scope`）の外の Issue はキューから飛ばす。流していた Issue の続きと承認の回答は止めない（#5958）。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import (
    concurrency,
    connections,
    debt_first,
    discover,
    holds,
    open_pulls,
    operations,
    pairs,
    priority,
    proposals,
    release_run,
    split_places,
    stocktake,
    theme_files,
    verify_cycle,
)
from ndf.domains.queue.account_usage import LIMITED
from ndf.domains.queue.shape import (
    AGAIN,
    ANSWERS,
    APPROVED,
    BASE_RED,
    BUSY,
    CHECKS_BUSY,
    CI_WAITING,
    DISK,
    FAILED,
    FILTER_FAULT,
    GONE_KEYS,
    INTERRUPTED,
    LAUNCH,
    OWNERS_UNREAD,
    PATROL,
    RELEASE_ASK,
    RELEASE_HELD,
    RELEASE_RETRY,
    RELEASE_RUN,
    RUNNING,
    SLOT_WANTED,
    START,
    WAITING,
    ci_waiting,
    drop_number,
    drop_row,
    fix_of,
    kept_approval,
    outside_scope,
    own_names,
    owned_issues,
    person_held,
    release_row,
    release_state,
    slots_used,
    taken_elsewhere,
    urgent_issues,
    verify_filed,
    waiting_issues,
)
from ndf.domains.run.answered import ANSWERED_BY

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# ほかのリポジトリが起票した Issue を後ろに置く秒（#5897）
FOREIGN = "queue.foreign"
# 承認待ちの `ndf run` へ人の回答を渡して続きを起動する種類（`ndf run <番号> --approve`・`--reject <理由>`。#5918）。
# ほかの種類は `shape` の `AGAIN`・`START` と、バージョンの幅の `ndf run --release`
APPROVE, REJECT = "approve", "reject"
# AI の API に接続できない間は始めない起動の種類（#7642）
AI_KINDS = frozenset({START, AGAIN, REJECT, stocktake.KIND, discover.KIND, proposals.KIND, verify_cycle.KIND})
# 人が承認した版上げの PR の続きを起動する種類（`ndf run --release <幅> --approve`。#6010）
APPROVE_RELEASE = "approve_release"
# マージの前に落ちて AI の工程へ戻る `ndf run` に、返したスロットを渡す種類（プロセスは動いたままなので起動しない。#6641）
GIVE_SLOT = "give_slot"


def _settle_slot(state: dict[str, Any], main: str, number: int, failed: Optional[str]) -> None:
    """スロットを渡した結果を計画へ写す。渡せなければ、求めたまま残して次の周で渡し直す（#6641）。"""
    if failed is None:
        for key in (CI_WAITING, SLOT_WANTED):
            drop_number(state["repos"][main], key, number)


# キューの Issue を、空きスロットがあっても始めない理由の種類（`ndf supervisor --status` の `waits`。#6795）: 外している途中のリポジトリ・
# 作業場所と記録の保存先の空きが下限を下回った・流している数とマージを待つ数の合計が上限（`concurrency.merge_limit`）に達した・ほかのリポジトリが起票して間もない・
# 流してよい範囲の外・リポジトリの `ndf run` が作った開いている PR が上限（設定の `queue.open_pulls`）に達した（#6979）・
# 手元の検査の待ちが長く続いている（計画の `checks_busy` をそのまま種類に使う。#8212）
LEAVING, DISK_WAIT, MERGE_FULL, FOREIGN_WAIT, OUTSIDE = "leaving", "disk", "merge_full", "foreign", "outside_scope"
FILTER_WAIT = FILTER_FAULT
GONE_WAIT = GONE_KEYS
PULLS_FULL = open_pulls.KEY


# 計画が起動する子プロセスとスロットの渡しの種類 → 起動の結果を計画へ写す口（棚卸し #6439・確かめ #6386）
_CHILDREN: dict[str, Callable[[dict[str, Any], str, int, Optional[str]], None]] = {
    stocktake.KIND: lambda state, main, _number, failed: stocktake.settle_launch(state, main, failed),
    discover.KIND: lambda state, main, _number, failed: discover.settle_discover_launch(state, main, failed),
    proposals.KIND: lambda state, main, _number, failed: proposals.settle_proposals_launch(state, main, failed),
    verify_cycle.KIND: verify_cycle.settle_verify_launch,
    GIVE_SLOT: _settle_slot,
}


def plan_starts(state: Mapping[str, Any], world: World, resting: bool) -> list[tuple[str, int, str]]:
    """これから起動するもの。止まった `ndf run` の続き・承認の回答を渡す続き・バージョンを出す・キューの先頭の順。
    キューは優先の高いリポジトリから取る（`priority.by_priority`）。中断の間（`resting`）と、すべてのアカウントが上限の間は空。

    続きと承認の回答も 1 件ずつスロットを使う。承認・質問への回答を渡す続きと、見回りで流し直す続き（`patrol`）は、
    人の手か見回りで復活したので、空きが無くても起動する（上限を一時的に超えてよい。#6098）。超えている間は新しい Issue を始めない。
    起動し直し（バージョンの更新・再開を含む）で戻す続きは、空きが無ければ計画に残して次に空いたスロットで起動する（#5976）。
    デフォルトブランチを直す Issue だけは、流している `ndf run` がマージで待つので、スロットが空かなくても起動する。

    バージョンを出す `ndf run --release` は、流している Issue を待たずに起動する。版上げの PR は main から切って
    バージョンの数字だけを変えるので流している PR とぶつからず、流している PR は後からマージされて次のバージョンに入る（#5938）。
    同じ理由で、版上げが CI・承認・デプロイを待つ間も、空きがあればキューの Issue を始める（#6795）。
    版上げが動いている間は 2 本目を起動しない。自動の PATCH は、前のバージョンから最短の間隔が過ぎるまで起動しない（`RELEASE_HELD`。#6076）。

    待たせている棚卸し（`stocktake`）は、続きの後・キューの前に、空きがあるときだけ 1 本として起動する（#6439）。
    課題発見（`discover`）は、キューの新しい Issue を起動して残った空きで、時期が来たときだけ 1 本として起動する（#6576）。
    待ち終わった `ndf verify` の続きは、棚卸しの後・キューの前に起動する（#6386）。流すのを待つ確かめの Issue はキューに入り、
    キューの順に 1 件ずつ `ndf verify` として起動する。確かめのための別枠と下限は持たず、同じ環境は `parallel` を超えない（#6624）。

    マージを待つ `ndf run` はスロットを返しているので数えない。AI の工程へ戻るためにスロットを求めたものには、どの起動より先に渡す。
    待つものが増え続けないよう、キューからは、流している数とマージを待つ数の合計が上限（`concurrency.merge_limit`）に達するまでだけ始める（#6641）。
    人が急ぎと指定した Issue（#6820）と、PR を作らない確かめの Issue（#8033）は、達していても空きスロットがあれば始める。

    作業場所と記録の保存先の空きが下限を下回っているリポジトリ（計画の `disk`）は、キューの新しい Issue と課題発見を始めない。
    検査の待ちが長く続くリポジトリ（計画の `checks_busy`。#8212）も同じ。流している `ndf run` の続きは止めない（#6751）。

    `ndf run` が作った開いている PR が上限に達したリポジトリ（`open_pulls.full`）は、キューから新しい Issue を始めない。
    デフォルトブランチを直す Issue・急ぎの Issue・確かめの Issue（#8030）は始め、空いたスロットは先に AI の工程へ戻る実行へ渡す（#6979）。

    管理先に接続できないか、外したキーが設定に残るリポジトリは、スロットの渡しのほかは始めない（`_startable_repos`）。AI の API に接続できない間は、AI を使うものを始めない（`connections`。#7642）。

    運用の Issue は起動せず、順番が来たらオーガナイザーへ渡す（`_hand_starts`。#7175）。"""
    room = _room(state, world, resting)
    if room is None:
        return []
    limit, ready = room
    free = limit - slots_used(state)
    out = _gives(ready, free)
    given = len(out)
    free -= given
    ready = _startable_repos(state, ready)
    resumed_verify: dict[str, list[int]] = {}  # この周に起動する ndf verify の続き（環境の parallel に数える）
    for main, entry in ready.items():
        starts, resumed_verify[main], free = _continued_starts(main, entry, world, free)
        out += starts
    slots = free  # 急ぎの Issue と確かめの Issue に使える空きスロット
    # 流している数（limit - free）とマージを待つ数の合計は、上限まで（#6641）
    free = min(free, concurrency.merge_limit(limit) - (limit - free) - (ci_waiting(state) - given))
    # 空きが下限を下回ったリポジトリ（#6751）・検査の待ちが長く続くリポジトリ（#8212）・対象のチケットの抽出条件を使えないリポジトリ（#7178）は新しく始めない
    roomy = {main: entry for main, entry in ready.items() if not any(entry.get(key) for key in (DISK, CHECKS_BUSY, FILTER_FAULT))}
    queued = _queued_starts(state, {main: _pulls_capped(entry) for main, entry in roomy.items()}, free, slots, resumed_verify)
    free -= len(queued)
    queued += _urgent_starts(state, roomy, slots - len(queued), resumed_verify, queued)
    out += queued + _discover_starts(roomy, world, free) + _hand_starts(state, ready, queued)
    return [start for start in out if start[2] not in AI_KINDS or not connections.is_lost(state, connections.AI, start[0])]


def _startable_repos(state: Mapping[str, Any], ready: Mapping[str, Any]) -> dict[str, Any]:
    """スロットの渡しのほかを始めてよいリポジトリ。管理先に接続できないもの（#7642）と、公開の設定から外したキーが設定に残るものを除く。
    外したキーが残れば、起動しても `ndf` がすぐに止まり、続きと承認の回答を計画から失う（#7719）。"""
    return {m: entry for m, entry in ready.items() if not connections.is_lost(state, connections.TRACKER, m) and not entry.get(GONE_KEYS)}


def slot_gives(state: Mapping[str, Any], world: World, resting: bool) -> list[tuple[str, int, str]]:
    """AI の工程へ戻るためにスロットを求めた `ndf run` のうち、今の空きスロットで渡すもの（`plan_starts` の先頭と同じ順と上限）。
    判断の終わりを待たずに渡すのに使う（#7000）。"""
    room = _room(state, world, resting)
    return [] if room is None else _gives(room[1], room[0] - slots_used(state))


def _room(state: Mapping[str, Any], world: World, resting: bool) -> Optional[tuple[int, dict[str, Any]]]:
    """同時に流す上限と、始めてよいリポジトリ（優先の高い順）。中断の間（`resting`）と、すべてのアカウントが上限の間は None。"""
    usage = state.get("usage")
    if resting or (usage is not None and usage["state"] == LIMITED):
        return None
    limit = concurrency.effective_limit(state, world) if usage is None else usage["slots"]
    # 認証が切れたリポジトリは始めない
    return limit, {main: entry for main, entry in priority.by_priority(state["repos"]) if not entry.get("auth")}


def _gives(ready: Mapping[str, Any], free: int) -> list[tuple[str, int, str]]:
    """始めてよいリポジトリ `ready` でスロットを求めた `ndf run` に、`free` 本の空きスロットを渡す（#6641）。"""
    return [(main, number, GIVE_SLOT) for main, entry in ready.items() for number in _slot_wanted(entry)][: max(free, 0)]


def _hand_starts(
    state: Mapping[str, Any], ready: Mapping[str, Mapping[str, Any]], begun: list[tuple[str, int, str]]
) -> list[tuple[str, int, str]]:
    """順番の来た運用の Issue を、同時に渡す数の残り（`operations.hand_room`）だけ選ぶ（#7175）。スロットも開いている PR の数も使わない。

    順番が来たのは、キューの前にある Issue がこの周に始まる `begun` か、空きスロットがあっても始められないものだけになったとき。"""
    room = operations.hand_room(state)
    if room <= 0:
        return []
    own = own_names(state["repos"])
    out: list[tuple[str, int, str]] = []
    for main, entry in ready.items():
        marked = operations.marked_issues(entry)
        # 対象かを確かめられない Issue は渡さない（#7178）。運用の Issue がキューに無ければ、渡すものも無い
        if entry.get(FILTER_FAULT) or marked.isdisjoint(entry["queue"]):
            continue
        passed = _unstartable(entry) | operations.postponed_issues(entry) | {n for m, n, _kind in begun if m == main}
        for number in (n for n in entry["queue"] if n not in passed):
            if number in marked:
                out.append((main, number, operations.HAND))
            elif not queue_holds(entry, number, own) and not verify_cycle.verify_blocked(entry, number):
                break  # 空きスロットを待つ Issue が前にある
    return out[:room]


def _discover_starts(roomy: Mapping[str, Any], world: World, free: int) -> list[tuple[str, int, str]]:
    """課題発見と Vision への提案は、新しい Issue で埋まらなかった空き（`free`）だけを、リポジトリごとに合わせて 1 本使う（#6576・#7961）。"""
    out: list[tuple[str, int, str]] = []
    for main, entry in roomy.items():
        if free <= 0:
            break
        if proposals.proposals_startable(main, entry, world):  # 2 週間に 1 回なので、時期が来たら課題発見より先に流す
            out.append((main, 0, proposals.KIND))
            free -= 1
        elif discover.discover_startable(main, entry, world, len(ready_queue(entry))):
            out.append((main, 0, discover.KIND))
            free -= 1
    return out


def _continued_starts(main: str, entry: Mapping[str, Any], world: World, free: int) -> tuple[list[tuple[str, int, str]], list[int], int]:
    """リポジトリ 1 つの、キューより先に起動するもの（続き・版上げ・棚卸し・待ち終わった `ndf verify` の続き）と、そのうちの
    `ndf verify` の続きと、残った空き。版上げは空きを使わない。"""
    resumed = _resumed_starts(entry, free)
    out = [(main, number, kind) for number, kind in resumed]
    free -= len(resumed)
    kind = _release_start(entry)
    if kind is not None and not world.releasing(main):
        out.append((main, 0, kind))
    if free > 0 and not entry["leaving"] and stocktake.startable(main, entry, world):  # 棚卸しも 1 本と数え、空きを待つ（#6439）
        out.append((main, 0, stocktake.KIND))
        free -= 1
    # 待ち終わった ndf verify の続きは、新しい Issue より先に取る（#6386）
    verified = verify_cycle.resumes(entry, free) if free > 0 and not entry["leaving"] else []
    verified = [n for n in verified if n not in person_held(entry) | taken_elsewhere(entry)]
    out += [(main, number, verify_cycle.KIND) for number in verified]
    return out, verified, free - len(verified)


def _adds_no_pull(entry: Mapping[str, Any]) -> set[int]:
    """始めても開いている PR が増えないので、上限で待たせず、残りの件数にも数えないもの: もう開いている計画で流す PR（#7119）と、
    PR を作らない確かめの Issue（#8030）と、計画を作り直す前に PR を出していた途中だった Issue（#8065）。"""
    return {*open_pulls.planned(entry), *verify_filed(entry), *_with_open_pull(entry)}


def _with_open_pull(entry: Mapping[str, Any]) -> set[int]:
    """計画を作り直す前から途中だった Issue のうち、`ndf run` の PR がもう開いているもの。"""
    found = entry.get(open_pulls.KEY)
    return set() if found is None else {p["issue"] for p in found["pulls"]} & set(entry[INTERRUPTED] if INTERRUPTED in entry else [])


def _pulls_capped(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    """リポジトリのキューを、デフォルトブランチを直す Issue と、開いている PR を増やさないもの（`_adds_no_pull`）と、開いている PR の上限までの
    残り（`open_pulls.room`）の件数の着手できる Issue に切り詰める。上限を超えた分の急ぎの Issue は `_urgent_starts` が始める（#6979）。"""
    left = open_pulls.room(entry)
    if left is None:
        return entry
    fix, free = fix_of(entry), _adds_no_pull(entry)
    room = [n for n in ready_queue(entry) if n != fix and n not in free][: max(left, 0)]
    return {
        **entry,
        "queue": [n for n in entry["queue"] if n == fix] + [n for n in entry["queue"] if n != fix and (n in free or n in room)],
    }


def _slot_wanted(entry: Mapping[str, Any]) -> list[int]:
    """スロットを求めている `ndf run` の Issue（#6641）。"""
    return list(entry[SLOT_WANTED]) if SLOT_WANTED in entry else []  # 前の形の計画の途中の周には項目が無い


def _queued_starts(
    state: Mapping[str, Any], ready: Mapping[str, Mapping[str, Any]], free: int, slots: int, taken: Mapping[str, list[int]]
) -> list[tuple[str, int, str]]:
    """始めてよいリポジトリ `ready` のキューから起動する Issue と種類（確かめの Issue は `ndf verify`）。`slots` は空きスロット、`free` は
    マージを待つ数の上限でも絞った空き。確かめの Issue はマージを待つものを増やさないので、`slots` だけで数える（#8033）。
    `taken` はリポジトリごとの、この周に先に起動すると決めたもの。
    ほかのリポジトリの Issue が待つ口を作る側は、待つ Issue がキューで占める位置で起動する（`pairs.wanted_first`。#7229）。"""
    order: list[tuple[str, int]] = []
    later: list[tuple[str, int, str]] = []
    own = own_names(state["repos"])
    for main, entry in ready.items():
        if entry["leaving"]:
            continue
        started, others = _first_in_queue(entry, own, taken[main])
        order += [(main, number) for number in started]
        later += [(main, number, START) for number in others]
    begun = {main: list(numbers) for main, numbers in taken.items()}
    ordered = [(main, number, verify_cycle.kind_of(ready[main], number) or START) for main, number in pairs.wanted_first(state, order)]
    out: list[tuple[str, int, str]] = []
    for main, number, kind in [*ordered, *later]:  # ほかのリポジトリが起票した Issue は、流す Issue が尽きてスロットが空いたときだけ
        room = slots if kind == verify_cycle.KIND else free
        fix_ahead = ready[main]["queue"][:1] == [number] == [fix_of(ready[main])]
        if room <= 0 and not fix_ahead:  # キューの先頭の、デフォルトブランチを直す Issue は空きを待たない
            continue
        if file_holders(ready[main], number, begun[main]):  # この周に始める Issue とも、同じファイルを変えさせない（#7242）
            continue
        out.append((main, number, kind))
        begun[main].append(number)
        free -= 1
        slots -= 1
    return out


def _urgent_starts(
    state: Mapping[str, Any],
    ready: Mapping[str, Mapping[str, Any]],
    free: int,
    taken: Mapping[str, list[int]],
    queued: list[tuple[str, int, str]],
) -> list[tuple[str, int, str]]:
    """人が急ぎと指定した Issue のうち、マージ待ちの上限で `queued` に入らなかったものを、`free` 本の空きスロットで起動する（#6820）。"""
    urgent = {main: urgent_issues(entry).intersection(entry["queue"]) for main, entry in ready.items()}
    if free <= 0 or not any(urgent.values()):
        return []
    begun = {main: [n for m, n, _kind in queued if m == main] for main in ready}
    rest = {
        main: {**entry, "queue": [n for n in ready_queue(entry) if n in urgent[main] and n not in begun[main]]}
        for main, entry in ready.items()
    }
    return _queued_starts(state, rest, free, free, {main: [*taken[main], *begun[main]] for main in ready})


def merge_full(state: Mapping[str, Any], limit: int) -> bool:
    """流している数とマージを待つ数の合計が上限（`concurrency.merge_limit`）に達し、キューから新しく始めないか（`plan_starts`。#6641）。
    `limit` は同時に流す上限。急ぎの Issue（#6820）と確かめの Issue（#8033）は、達していても始める。"""
    return slots_used(state) + ci_waiting(state) >= concurrency.merge_limit(limit)


def queue_holds(entry: Mapping[str, Any], number: int, own: Collection[str]) -> list[str]:
    """キューの Issue `number` を、空きスロットがあっても `plan_starts` が始めない、リポジトリと Issue の理由の種類（#6795）。
    計画の全体にかかる理由（中断・アカウントの上限・`merge_full`）は含まない。`own` はこのマシンの計画のリポジトリの名前。"""
    kinds = [LEAVING] if entry["leaving"] else []
    given = number in operations.marked_issues(entry)  # 運用の Issue は PR も作業場所も作らない（#7175）
    exempt = {*urgent_issues(entry), fix_of(entry), *_adds_no_pull(entry)}  # 開いている PR の上限で待たせないもの
    kinds += [PULLS_FULL] if open_pulls.full(entry) and number not in exempt and not given else []
    kinds += [DISK_WAIT] if entry.get(DISK) and not given else []
    kinds += [CHECKS_BUSY] if entry.get(CHECKS_BUSY) and not given else []
    kinds += [FILTER_WAIT] if entry.get(FILTER_FAULT) else []
    kinds += [GONE_WAIT] if entry.get(GONE_KEYS) else []
    kinds += [OUTSIDE] if number in outside_scope(entry, [number]) else []
    return kinds + ([FOREIGN_WAIT] if number in foreign_split(entry, own)[1] else [])


def _release_start(entry: Mapping[str, Any]) -> Optional[str]:
    """リポジトリ 1 つの、これから起動する版上げの種類。終わった版上げの結果を読むまで（RUNNING）と、版上げの PR の承認を待つ間
    （WAITING）、ほかが進める版上げのロックが外れるまで（BUSY。#6648）、自動の PATCH を待たせている間、デフォルトブランチの CI が落ちている間、一時的な失敗で流し直す版上げの間隔の間は、
    次の版上げを起動しない（None）。MINOR・MAJOR を人へ問うている間も、待っていた自動の PATCH を起動しない（#6874）。"""
    running = release_state(entry)
    if not entry["release"] or entry.get(RELEASE_HELD) or running in (RUNNING, WAITING, BUSY) or entry[BASE_RED]:
        return None
    if entry.get(RELEASE_ASK) is not None and running != APPROVED:
        return None
    if release_run.retry_waiting(entry.get(RELEASE_RETRY), datetime.now(timezone.utc)):  # 一時的な失敗の流し直しは間を置く（#6622）
        return None
    return APPROVE_RELEASE if running == APPROVED else str(entry["release"])


def _first_in_queue(entry: Mapping[str, Any], own: Collection[str], taken: list[int]) -> tuple[list[int], list[int]]:
    """リポジトリ 1 つのキューから、今起動する Issue の順と、空きが余ったときだけ起動する Issue（ほかのリポジトリが起票したもの）。
    先頭のデフォルトブランチを直す Issue を最初に置く。環境の `parallel` に達した確かめの Issue は飛ばして後ろを流す（#6624）。
    `taken` はこの周に起動すると決めた `ndf verify` の続き。"""
    skip, fix = _held_back(entry), fix_of(entry)
    started = [n for n in entry["queue"][:1] if n == fix and n not in skip]
    ordered, others = _by_origin(entry, own, [n for n in entry["queue"][len(started) :] if n not in skip])
    picked: list[int] = []
    for number in ordered:
        if not verify_cycle.verify_blocked(entry, number, [*taken, *picked]):
            picked.append(number)
    return started + picked, others


def _by_origin(entry: Mapping[str, Any], own: Collection[str], queue: list[int]) -> tuple[list[int], list[int]]:
    """始められる Issue `queue` を、このマシンの計画のリポジトリが起票したものを前へ出した順と、ほかのリポジトリが起票したものに分ける。"""
    mine, others = foreign_split(entry, own)
    debts = debt_first.leading(entry)
    # 今始められるリファクタリングの Issue までは、起票元で追い越させない（#7254）
    end = max((i for i, n in enumerate(queue, 1) if n in debts), default=0)
    ordered = [*queue[:end], *sorted(queue[end:], key=lambda n: n not in mine)]
    return [n for n in ordered if n not in others], [n for n in queue if n in others]


def _held_back(entry: Mapping[str, Any]) -> set[int]:
    """キューのうち、今は `ndf run` で流さない Issue（`_unstartable` と、オーガナイザーへ渡す運用の Issue。#7175）。"""
    return _unstartable(entry) | operations.marked_issues(entry)


def _unstartable(entry: Mapping[str, Any]) -> set[int]:
    """キューのうち今は始めない Issue。ほかの計画が受け持つか流している・開いた blocked by が残る・範囲の外・本文の着手の条件が揃っていない（#6154）・
    人の要望で待たせている（#6814）・人が保留した（#6986）・対になる Issue の口を作る側を待つ（#7229）・同じファイルを触る先の Issue を待つリファクタリングの Issue の後に回る（#7254）・
    同じファイルを変えそうな同じテーマの先の Issue を待つ（急ぎの Issue も待つ。#7242）。
    流している・待たせている確かめの Issue と切り出した Issue は流さない（#6386）。流すのを待つ確かめの Issue は `ndf verify` で流す（#6624）。"""
    barred = _barred(entry)
    return barred | {n for n in entry["queue"] if n not in barred and file_holders(entry, n)}


def file_holders(entry: Mapping[str, Any], number: int, starting: Collection[int] = ()) -> list[int]:
    """Issue `number` を今は始めない、同じファイルを変えそうな相手（`theme_files.clash_holders`）か、先に流すリファクタリングの Issue（`debt_first.behind`）。"""
    return theme_files.clash_holders(entry, number, starting) or debt_first.behind(entry, number, starting, lambda: _barred(entry))


def _barred(entry: Mapping[str, Any]) -> set[int]:
    """キューのうち、同じファイルを変えそうなことのほかの理由で、今は始めない Issue。"""
    if entry.get(OWNERS_UNREAD):  # どの計画が受け持つか分からない間は、新しく始めない（#7877）
        return set(entry["queue"])
    return (
        taken_elsewhere(entry)
        | set(entry["blocked"])
        | outside_scope(entry, entry["queue"])
        | waiting_issues(entry)
        | holds.holding(entry)
        | person_held(entry)
        | pairs.held_consumers(entry)
        | verify_cycle.verify_held(entry)
    )


def ready_queue(entry: Mapping[str, Any]) -> list[int]:
    """着手できる待機の Issue（キューのうち、今は流さないものを除いた並び）。課題発見を呼ぶきっかけに数える（#6576）。"""
    skip = _held_back(entry)
    return [n for n in entry["queue"] if n not in skip]


def _resumed_starts(entry: Mapping[str, Any], free: int) -> list[tuple[int, str]]:
    """リポジトリ 1 つの、これから起動する続きと回答を渡す続き。回答と見回りで流し直す続きは空きを待たず（#6098）、
    起動し直しで戻す続きは空いたスロットの数だけ（直す Issue は空きを待たない。#5976）。"""
    # 人が保留した Issue（#6986）と、ほかの計画が受け持つ Issue（#7877）は、回答も続きも渡さない
    patrol, held = set(entry[PATROL]), person_held(entry) | owned_issues(entry)
    out = [(a["issue"], APPROVE if a["approved"] else REJECT) for a in entry[ANSWERS] if a["issue"] not in held]
    out += [(n, AGAIN) for n in entry[AGAIN] if n in patrol - held]
    free -= len(out)
    for number in [n for n in entry[AGAIN] if n not in patrol | held]:
        if free > 0 or number == fix_of(entry):
            out.append((number, AGAIN))
            free -= 1
    return out


def foreign_split(entry: Mapping[str, Any], own: Collection[str]) -> tuple[set[int], set[int]]:
    """起票元のラベルのある Issue を、このマシンの計画のリポジトリが起票したもの（先頭へ出す）と、ほかのリポジトリが起票して
    `queue.foreign` の秒を過ぎていないもの（後ろに置く）に分ける（#5897）。"""
    mine: set[int] = set()
    others: set[int] = set()
    now = datetime.now(timezone.utc)
    for item in entry["foreign"]:
        if item["from"] in own:
            mine.add(item["issue"])
        elif (now - datetime.fromisoformat(str(item["at"]).replace("Z", "+00:00"))).total_seconds() < limits.seconds(FOREIGN):
            others.add(item["issue"])
    return mine, others


def answer_reason(entry: Mapping[str, Any], number: int) -> Optional[str]:
    """却下の回答の理由。理由の無い却下にも、却下したことが分かる理由を渡す。"""
    found = next(a for a in entry[ANSWERS] if a["issue"] == number)
    return found["reason"] or "人が却下した（理由の記載なし）"


def answered_by(entry: Mapping[str, Any], number: int, kind: str) -> Optional[str]:
    """起動 `kind` が渡す承認・却下に、回答した人の名前。回答を渡さない起動と、名前の無い回答は None（#8248）。"""
    if kind in (APPROVE, REJECT):
        return next(a for a in entry[ANSWERS] if a["issue"] == number).get(ANSWERED_BY)
    return entry[RELEASE_RUN].get(ANSWERED_BY) if kind == APPROVE_RELEASE else None


def settle_start(state: dict[str, Any], main: str, number: int, kind: str, failed: Optional[str]) -> dict[str, Any]:
    """起動の結果を計画へ写す（耐久ステップの出力から決まるので、回復でも同じ計画になる）。"""
    if kind in _CHILDREN:  # 計画が起動する子プロセス（棚卸し・確かめ）とスロットの渡し
        _CHILDREN[kind](state, main, number, failed)
        return state
    entry = state["repos"][main]
    if kind == AGAIN:
        drop_number(entry, AGAIN, number)
        drop_number(entry, PATROL, number)
        if failed is not None:
            drop_number(entry, "running", number)
    elif kind == START:
        if failed is None:
            split_places.keep_place(entry, number)
            entry["running"].append(number)
        drop_number(entry, "queue", number)
    elif kind in (APPROVE, REJECT):  # 起動できなければ回答を捨てて止まりにする（承認を残したまま流し直さない）
        drop_row(entry, ANSWERS, number)
        if failed is None:
            entry["running"].append(number)
    else:  # バージョンを出す。起動できなければ版上げの失敗として残す
        approval = kept_approval(entry[RELEASE_RUN]) if kind == APPROVE_RELEASE else {}
        entry[RELEASE_RUN] = release_row(entry["release"], RUNNING if failed is None else FAILED, failed, **approval)
        entry["release"] = None
        return state
    if failed is not None:
        entry["stuck"].append({"issue": number, "state": LAUNCH, "reason": failed})
    return state
