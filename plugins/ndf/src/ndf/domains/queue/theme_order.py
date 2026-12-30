"""`ndf supervisor` の待機中の Issue を、Issue のテーマごとに続けて並べる（#7241）。計画の値だけから決まり、Issue・AI に触れない。

並べるのは、判断の AI がキューを返した後と、確かめのサイクルごとである。計画が起票したリファクタリングの Issue までの先頭の組（`debt_first`。#7254）を
初めに分け、その後ろを並べる。先頭の組が無ければキューの全体を並べる。「先頭」と「前の方」は、先頭の組の後ろから数える。先に効くものから順に、次のとおり決める。

1. デフォルトブランチを直す Issue・急ぎの Issue を先頭に置く。人が決めた並び順（`order`）の Issue・「後で」と回答された運用の Issue・確かめの Issue は、
   今の位置から動かさない（確かめの Issue は、かたよったときだけ `queue_order.balance` が動かす）。先頭に並んだ `order` の Issue は計画の `order_head` に残し、
   待ちが外れて先頭へ戻った Issue などが前に入っていれば、その後ろへ下げる（#7323）
2. 残りの Issue を組（同じテーマの Issue。テーマの無い Issue は 1 件で 1 組）にし、組の順を次の値で比べる
   - 対になる Issue の組（`pairs`）が前へ寄せる Issue のある組（人が名指しした Issue のある組は追い越さない）
   - 判断の AI がプロジェクトの指針から読んだ優先順位（`policy_order`）
   - 人の指示が最後に入った時刻（新しいほど先。無ければ後ろ）
   - 今のキューでの、組の最も古い Issue の位置（AI が起票した・分けた Issue が前に入っても、テーマは上がらない）
3. 組の中は今のキューの順を保つ。口を作る側・先に必要な Issue の順は、判断の AI と組の決まりが決めている
4. 残りが少ないテーマと長く進んでいないテーマの次の 1 件を、キューの前の方に混ぜる。割合と件数は設定で決める（`MIX_KEYS`）

`ndf run` が分けた先の Issue は、上の決まりで並べず、元の Issue が流れ始めたときの位置へ最後に入れる（`split_places`。#7623）。

費用を減らす Issue（`watch_health.behind_issues`。#7275）は、この並べ方に入れず、キューのいちばん後ろに置く。急ぎか、人が並べたか名指ししたものは、
ほかの Issue と同じに並べる。

混ぜた Issue は始まるまで計画の `mixed` に位置を残し、位置を後ろへ戻さない。サイクルごとに並べ直すので、残さないと先頭の手前で足踏みし続けるためである。
混ぜるテーマは、最後に進んだ日の古いものから選ぶ。進むと新しくなるので、次はほかのテーマに番が回る。
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ndf.domains.queue import debt_first, priority, queue_order, split_places
from ndf.domains.queue.instructions import utc
from ndf.domains.queue.shape import (
    ASKED_FIRST,
    INSTRUCTED,
    MIXED,
    ORDER,
    ORDER_HEAD,
    PERSON_PLACED,
    POLICY_ORDER,
    POSTPONED,
    THEME_MIX,
    THEMES,
    fix_of,
    locked_issues,
    named_in_plan,
    put_fix_first,
    urgent_issues,
    verify_filed,
)

# 混ぜ方の設定のキー: 残りがこの件数以下のテーマ・この日数進んでいないテーマから、先頭の何件のうち何件を混ぜるか
MIX_KEYS = {
    "left": "queue.theme_mix_left",
    "days": "queue.theme_mix_days",
    "head": "queue.theme_mix_head",
    "count": "queue.theme_mix_count",
}

# 続けて並べる組: 種類（テーマ・Issue 1 件・人の指示のフラグの無い要望が頼んだ Issue）と番号
Group = tuple[str, int]
# キューの前へ寄せる Issue → 並べる順の値（`pairs.front_ranks`）
Ranks = Mapping[int, tuple[int, int]]


def mix_settings(main: str, env: Mapping[str, str]) -> dict[str, int]:
    """リポジトリの混ぜ方の設定。設定のファイルが読めなければ `settings.SettingsError`。"""
    got = priority.repo_settings(main, env)
    return {name: int(got.resolve(key).value) for name, key in MIX_KEYS.items()}


def _group_of(entry: Mapping[str, Any]) -> tuple[dict[int, Group], dict[Group, str]]:
    """キューの Issue → 組と、組 → 人の指示の時刻（指示の無い組は入らない）。人の指示のフラグの無い要望が先に流すと頼んだ Issue は、
    頼んだ後にテーマへ指示が入っていなければ、1 件で 1 組にして要望の時刻を使う。"""
    of: dict[int, Group] = {n: ("issue", n) for n in entry["queue"]}
    of.update({n: (THEMES, theme["issue"]) for theme in entry[THEMES] for n in theme["left"]})
    at: dict[Group, str] = {("issue", row["issue"]): row["at"] for row in entry[INSTRUCTED]}
    at.update({(THEMES, t["issue"]): t["instructed_at"] for t in entry[THEMES] if t["instructed_at"] is not None})
    for row in entry[ASKED_FIRST]:
        number = row["issue"]
        if number in of and (of[number] not in at or at[of[number]] < row["at"]):
            of[number] = (ASKED_FIRST, number)
            at[of[number]] = row["at"]
    return of, at


def _by_theme(entry: Mapping[str, Any], loose: Sequence[int], ranks: Ranks) -> list[int]:
    """動かしてよい Issue `loose`（今のキューの順）を、組ごとに続けた並び。"""
    of, instructed = _group_of(entry)
    groups: dict[Group, list[int]] = {}
    for n in loose:
        groups.setdefault(of[n], []).append(n)
    policy = {row["issue"]: row["rank"] for row in entry[POLICY_ORDER]}
    named = named_in_plan(entry)

    def place(item: tuple[Group, list[int]]) -> tuple[Any, ...]:
        key, members = item
        paired = min((ranks[n] for n in members if n in ranks), default=None)
        pair = (0,) if not ranks or named & set(members) else (2,) if paired is None else (1, *paired)
        wanted = min((policy[n] for n in members if n in policy), default=math.inf)
        at = -datetime.fromisoformat(instructed[key]).timestamp() if key in instructed else math.inf
        return pair, wanted, at, loose.index(min(members))

    return [n for _key, members in sorted(groups.items(), key=place) for n in members]


def _placed_queue(queue: Sequence[int], spots: Sequence[int], order: Sequence[int], mixed: Sequence[Mapping[str, Any]]) -> list[int]:
    """`queue` の位置 `spots` に、混ぜる Issue を残した位置（埋まっていれば空いた前の位置）へ、残りを `order` の順で入れたキュー。"""
    taken: dict[int, int] = {}
    for row in sorted(mixed, key=lambda r: int(r["spot"])):
        free = [i for i in spots if i not in taken]
        taken[max((i for i in free if i <= row["spot"]), default=free[0])] = row["issue"]
    rest, out = iter(order), list(queue)
    for i in spots:
        out[i] = taken[i] if i in taken else next(rest)
    return out


def _slow_themes(entry: Mapping[str, Any], mix: Mapping[str, int], now: datetime) -> list[Mapping[str, Any]]:
    """残りが設定の件数以下か、設定の日数進んでいないテーマ（最後に進んだ日の古い順）。"""

    def advanced(theme: Mapping[str, Any]) -> datetime:
        return datetime.fromisoformat(theme["advanced_at"] or theme["started_at"])

    found = [t for t in entry[THEMES] if len(t["left"]) <= mix["left"] or (now - advanced(t)).days >= mix["days"]]
    return sorted(found, key=advanced)


def _movable_behind(entry: Mapping[str, Any], queue: Sequence[int], spots: Collection[int], start: int) -> list[int]:
    """位置 `start` から後ろの、動かしてよく、止まりもロックも無い Issue（キューの順）。"""
    stopped = {*entry["blocked"], *locked_issues(entry)}
    return [queue[i] for i in sorted(spots) if i >= start and queue[i] not in stopped]


def _nexts_of(slow: Sequence[Mapping[str, Any]], head: Collection[int], movable: Sequence[int]) -> list[int]:
    """先頭 `head` に 1 件も無いテーマごとの、動かしてよい Issue `movable` の最初の 1 件（無いテーマは飛ばす）。"""
    absent = [set(t["left"]) for t in slow if set(t["left"]).isdisjoint(head)]
    firsts = (next((n for n in movable if n in left), None) for left in absent)
    return [n for n in firsts if n is not None]


def _newly_mixed(entry: Mapping[str, Any], queue: Sequence[int], spots: Collection[int], now: datetime) -> list[dict[str, Any]]:
    """先頭の設定の件数の中に、残りが少ないか進んでいないテーマの Issue が足りなければ、混ぜる Issue と位置。先頭にもうあるものも、
    押し出さないよう位置を残す。足りていれば空。"""
    mix: Optional[Mapping[str, int]] = entry[THEME_MIX]
    if mix is None:  # 設定をまだ読んでいない
        return []
    head, slow = list(queue[: mix["head"]]), _slow_themes(entry, mix, now)
    known = {n for t in slow for n in t["left"]} | {row["issue"] for row in entry[MIXED]}
    there = [i for i, n in enumerate(head) if n in known]
    nexts = _nexts_of(slow, head, _movable_behind(entry, queue, spots, len(head)))
    free = [i for i in sorted(spots, reverse=True) if i < len(head) and i not in there]
    added = list(zip(nexts[: max(0, mix["count"] - len(there))], free))
    kept = [(head[i], i) for i in there if i in spots] if added else []
    return [{"issue": n, "spot": i, "at": utc(now.isoformat())} for n, i in (*kept, *added)]


def _still_mixed(entry: Mapping[str, Any], loose: Collection[int]) -> list[dict[str, Any]]:
    """前に混ぜて、まだ始まっていない Issue。混ぜた後に人の指示が入ったテーマのものは、テーマと一緒に並べるので外す。"""
    of, instructed = _group_of(entry)
    queue = entry["queue"]
    rows = [r for r in entry[MIXED] if r["issue"] in loose]
    rows = [r for r in rows if of[r["issue"]] not in instructed or instructed[of[r["issue"]]] <= r["at"]]
    return [{**r, "spot": min(r["spot"], queue.index(r["issue"]))} for r in rows]


def _spots(queue: Sequence[int], stay: Collection[int]) -> list[int]:
    """今の位置から動かさない Issue `stay` を除いた、キューの位置。"""
    return [i for i, n in enumerate(queue) if n not in stay]


def _fill_missing(entry: dict[str, Any]) -> None:
    """前の形の計画の途中の周に無い項目を、空で足す。"""
    for key in (THEMES, INSTRUCTED, ASKED_FIRST, MIXED, POLICY_ORDER, POSTPONED, ORDER, ORDER_HEAD, PERSON_PLACED):
        entry.setdefault(key, [])
    entry.setdefault(THEME_MIX, None)


def _take_behind(entry: dict[str, Any], ordered: Collection[int], behind: Collection[int]) -> list[int]:
    """後ろに置く Issue `behind` をキューから抜いて返す。急ぎか、人が並べた（`ordered`）か名指ししたものは抜かない。"""
    asked = {row["issue"] for row in (*entry[INSTRUCTED], *entry[ASKED_FIRST])}
    told = {*ordered, *urgent_issues(entry), *named_in_plan(entry), *asked}
    last = [n for n in entry["queue"] if n in behind and n not in told]
    entry["queue"] = [n for n in entry["queue"] if n not in last]
    return last


def _put_urgent_first(entry: dict[str, Any], ordered: Collection[int]) -> list[int]:
    """人が並び順を決めた `ordered` を除く急ぎの Issue をキューの先頭へ、デフォルトブランチを直す Issue をさらに前へ置き、急ぎの Issue を返す。"""
    urgent = [n for n in entry["queue"] if n in urgent_issues(entry) and n not in ordered]
    entry["queue"] = [*urgent, *(n for n in entry["queue"] if n not in urgent)]
    if fix_of(entry) in entry["queue"]:
        put_fix_first(entry)
    return urgent


def _placed_later(entry: Mapping[str, Any], head: Collection[int]) -> set[int]:
    """人が、並び順の先頭 `head` を決めた後に、番号を挙げて先に流すと決めた Issue。"""
    at = {row["issue"]: row["at"] for row in entry[INSTRUCTED]}
    since = max((at[n] for n in head if n in at), default="")
    return {row["issue"] for row in entry[PERSON_PLACED] if row["first"] and row["issue"] in at and at[row["issue"]] > since}


def _keep_order_head(entry: dict[str, Any], first: Collection[Optional[int]]) -> None:
    """並び順の先頭（`ORDER_HEAD`）より前に入った Issue を、その後ろへ下げる。先に来ると決まっている `first` と人が並べた Issue は下げない。"""
    queue = entry["queue"]
    head = [n for n in queue if n in entry[ORDER_HEAD]]
    if head:
        end = queue.index(head[-1]) + 1
        ahead = {*entry[ORDER], *first, *_placed_later(entry, head)}
        entry["queue"] = [*(n for n in queue[:end] if n in ahead), *(n for n in queue[:end] if n not in ahead), *queue[end:]]


def _mix_in(entry: dict[str, Any], queue: list[int], stay: Collection[int], order: Sequence[int], now: datetime) -> list[int]:
    """足りなければ混ぜる Issue（`_newly_mixed`）を `MIXED` に残し、その位置へ入れたキュー。足りていれば `queue` のまま。"""
    added = _newly_mixed(entry, queue, _spots(queue, stay), now)
    if not added:
        return queue
    numbers = {r["issue"] for r in added}
    entry[MIXED] = [*(r for r in entry[MIXED] if r["issue"] not in numbers), *added]
    return _placed_queue(queue, _spots(queue, stay), [n for n in order if n not in numbers], entry[MIXED])


def arrange_themes(entry: dict[str, Any], now: datetime, ranks: Ranks, behind: Collection[int] = ()) -> None:
    """リポジトリのキューを並べ直す。Issue は足しも外しもしない。`behind` は、本筋の開発の Issue より後に置く Issue。"""
    _fill_missing(entry)
    ordered = set(entry[ORDER])
    last = _take_behind(entry, ordered, behind)
    urgent = _put_urgent_first(entry, ordered)
    first = {*urgent, fix_of(entry), *debt_first.stopping_whys(entry)}
    debts = debt_first.leading(entry)
    parts = split_places.take_parts(entry, {*first, *debts, *(r["issue"] for r in entry[POSTPONED])})
    entry[ORDER_HEAD] = [n for n in entry["queue"] if n in entry[ORDER_HEAD] and n in ordered]
    lead, entry["queue"] = debt_first.split_queue(entry)
    _keep_order_head(entry, {*urgent, fix_of(entry)})
    checks = verify_filed(entry)
    fixed = {*ordered, *urgent, fix_of(entry), *(r["issue"] for r in entry[POSTPONED])}
    stay = fixed | checks
    loose = [n for n in entry["queue"] if n not in stay]
    entry[MIXED] = _still_mixed(entry, loose)
    order = _by_theme(entry, [n for n in loose if n not in {r["issue"] for r in entry[MIXED]}], ranks)
    queue = _placed_queue(entry["queue"], _spots(entry["queue"], stay), order, entry[MIXED])
    queue = queue_order.balance(queue, checks, fixed)
    queue = _placed_queue(queue, _spots(queue, stay), order, entry[MIXED])
    queue = _mix_in(entry, queue, stay, order, now)
    heads = queue_order.order_head(entry, [*(n for n in lead if n in ordered), *queue])
    entry[ORDER_HEAD] = list(dict.fromkeys([*entry[ORDER_HEAD], *heads]))
    entry["queue"] = split_places.place_parts(entry, [*lead, *queue, *last], parts, first, debts)
