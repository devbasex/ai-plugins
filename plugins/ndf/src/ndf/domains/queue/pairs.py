"""`ndf supervisor` の計画に主リポジトリとサブリポジトリの両方があるとき、対になる Issue の組の順番と着手を決める（#7229）。

組は、利用者から見える口を作る Issue（口を作る側）と、その口を使う Issue（使う側）の 1 つずつで、計画の `pairs` に持つ。組の集め方は
`pair_scan`、判断の AI の回答の当てはめと本文への書き込みは `pair_settle` にある。ここは計画の値だけから決まる関数を置き、外の口に触れない。

- 使う側は、口を作る側が済み、その変更を含むバージョンが出るまで始めない（`PAIR_WAITS`）。口が無くても今のとおり動く形で作れる
  （`early`）ものと、人が急ぎと指定したものと、待ちが輪になる組は待たせない
- 片方が始まるか済むと、残りをそのリポジトリのキューの前へ寄せる（`arrange`）。デフォルトブランチを直す Issue・急ぎの Issue・人が並べた Issue・
  人が名指しした Issue は追い越さず、人が並べた Issue は動かさない
- 空いたスロットは、ほかのリポジトリの使う側が待つ口を作る側へ、使う側がキューで占める位置の順で渡す（`wanted_first`）

順番は見込みのままで、空いたスロットを組のために待たせない。リポジトリの種類が 1 つだけの計画では、組を作らず何も変えない。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.domains.queue.shape import (
    AGAIN,
    ANSWERS,
    APPROVALS,
    BLOCKED_BY,
    FACTS,
    ORDER,
    PAIR_RELEASES,
    PAIR_WAITS,
    PAIRS,
    UNBLOCK,
    WAITS,
    debt_issues,
    fix_of,
    named_in_plan,
    taken_elsewhere,
    urgent_issues,
    verifying_issues,
    waiting_issues,
)
from ndf.domains.queue.start_waits import decisions_of, unmet_of, verified
from ndf.domains.run.start_conditions import AFTER

# 片方だけ済んだ組の、残りを先頭へ出すまでの日数の方針
DAYS = "queue.pair-days"
# 組の行の項目: 口を作る側・その変更を含むバージョンが出たか
PROVIDER, DELIVERED = "provider", "delivered"
# リポジトリの種類（`PAIR_SIDE` の値）
MAIN_SIDE, SUB_SIDE = "main_repository", "sub_repository"
# 使う側を待たせている理由の種類（`--status` の `waits`）: 口を作る側が済む・その変更を含むバージョンが出る
FOR_PROVIDER, FOR_VERSION = "counterpart", "counterpart_version"
# キューの前へ寄せる順: 決めた日数を超えた・相手が済んだ・相手が始まった・相手が待っている
_OVERDUE, _DONE, _STARTED, _WANTED = range(4)


class Place(NamedTuple):
    """組の Issue 1 つの居場所: リポジトリのメインディレクトリ・その計画・番号。"""

    main: str
    entry: dict[str, Any]
    number: int


def ref_of(repo: str, number: int) -> str:
    """Issue の参照（`owner/repo#番号`）。"""
    return f"{repo}#{number}"


def rows_of(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画の組。前の形の計画には項目が無いので空。"""
    return list(state[PAIRS]) if PAIRS in state else []


def place_of(state: Mapping[str, Any], ref: str) -> Optional[Place]:
    """参照 `ref` の Issue の居場所。計画に無い（外した）リポジトリなら None。"""
    repo, number = ref.rsplit("#", 1)
    return next((Place(m, e, int(number)) for m, e in state["repos"].items() if e["name"] == repo and not e["leaving"]), None)


def other_of(row: Mapping[str, Any], ref: str) -> str:
    """組の、`ref` でない方の参照。"""
    return str(row["sub_issue"] if ref == row["main_issue"] else row["main_issue"])


def provider_of(row: Mapping[str, Any]) -> Optional[str]:
    """組の口を作る側の参照。判断の AI が決めた値を使い、まだなら、片方だけが相手を待つ（blocked by・`after:`）ときの待たれる方。
    対でない・まだ分からなければ None。"""
    if row["judged"]:
        return row[PROVIDER] if row["paired"] else None
    return other_of(row, row["waits"][0]) if len(row["waits"]) == 1 else None


class Role(NamedTuple):
    """役割の分かっている組と、その口を作る側・使う側の参照と居場所。"""

    row: dict[str, Any]
    provider: str
    consumer: str
    made: Place
    used: Place


def roles(state: Mapping[str, Any]) -> Iterator[Role]:
    """役割の分かっている組。計画に無いリポジトリを含む組は除く。"""
    for row in rows_of(state):
        if (provider := provider_of(row)) is None:
            continue
        consumer = other_of(row, provider)
        made, used = place_of(state, provider), place_of(state, consumer)
        if made is not None and used is not None:
            yield Role(row, provider, consumer, made, used)


def done_at(row: Mapping[str, Any], ref: str) -> Optional[str]:
    """組の Issue が済んだ時刻（閉じたか、マージして確かめだけが残った）。済んでいなければ None。"""
    return row["closed"].get(ref) or row["merged"].get(ref)


def merged_only(entry: Mapping[str, Any], number: int) -> bool:
    """Issue がマージ済みで、確かめだけが残るか。確かめに使う側が必要なことがあり、閉じるまで待つと待ち合うので、済んだとみなす。"""
    waits = [w for w in entry[WAITS] if w["issue"] == number]
    if any(decisions_of(w) for w in waits):
        return False
    return number in verifying_issues(entry) or any(verified(w) for w in waits)


def _has_begun(place: Place) -> bool:
    """Issue が始まっているか（どのマシンでも。承認待ち・確かめ待ちを含む）。"""
    entry = place.entry
    held = (row["issue"] for key in (APPROVALS, ANSWERS) for row in entry[key])
    return place.number in {*entry["running"], *entry[AGAIN], *held, *taken_elsewhere(entry), *verifying_issues(entry)}


def _planned_at(place: Place) -> Optional[int]:
    """Issue がキューで占める位置。待ちが外れたらキューの先頭へ戻るもの（blocked by・着手の条件）は 0。流す予定が無ければ None。"""
    entry = place.entry
    if place.number in {*entry[UNBLOCK], *waiting_issues(entry)}:
        return 0
    return entry["queue"].index(place.number) if place.number in entry["queue"] else None


def _row_time(at: str) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00"))


def covers(version_at: Optional[str], done: str) -> bool:
    """時刻 `version_at` に出たバージョンが、`done` に済んだ変更を含むか。バージョンを持たないリポジトリ（None）は、済めば届いている。"""
    return version_at is None or _row_time(version_at) >= _row_time(done)


def held_consumers(entry: Mapping[str, Any]) -> set[int]:
    """口を作る側を待つので、今は始めない Issue。"""
    return {w["issue"] for w in entry[PAIR_WAITS]} if PAIR_WAITS in entry else set()  # 前の形の計画の途中の周には項目が無い


def _written_waits(entry: Mapping[str, Any]) -> Iterator[tuple[int, str, int]]:
    """1 つのリポジトリの Issue の待ち（blocked by・`after:`）: 待つ Issue の番号・待たれる方のリポジトリと番号。"""
    for fact in entry[FACTS]:
        yield from ((fact["issue"], by["repo"], by["number"]) for by in fact[BLOCKED_BY])
    for wait in entry[WAITS]:
        yield from ((wait["issue"], c["repo"] or entry["name"], c["number"]) for c in unmet_of(wait) if c["kind"] == AFTER)


def _edges(state: Mapping[str, Any]) -> Mapping[str, set[str]]:
    """Issue の待ちの向き（待つ方の参照 → 待たれる方の参照）: blocked by・`after:`・組。"""
    out: defaultdict[str, set[str]] = defaultdict(set)
    named = [e for e in state["repos"].values() if e["name"]]
    names = {e["name"].lower(): e["name"] for e in named}
    for entry in named:
        for waiting, repo, number in _written_waits(entry):
            known = names[repo.lower()] if repo.lower() in names else repo
            out[ref_of(entry["name"], waiting)].add(ref_of(known, number))
    for row in rows_of(state):
        for ref in row["waits"]:
            out[ref].add(other_of(row, ref))
    for r in roles(state):
        if r.row["early"]:  # 先に作ってよい使う側は、もう待たない
            out[r.consumer].discard(r.provider)
        elif done_at(r.row, r.provider) is None:
            out[r.consumer].add(r.provider)
    return out


def _reaches(edges: Mapping[str, set[str]], start: str, goal: str) -> bool:
    """`start` から待ちの向きをたどって `goal` に着くか。"""
    seen: set[str] = set()
    left = [start]
    while left:
        at = left.pop()
        if at == goal:
            return True
        if at not in seen:
            seen.add(at)
            left += edges[at] if at in edges else ()
    return False


def mark_loops(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """待ちが輪になる組に `loop` を付けて返す。輪でなくなった組からは外す。"""
    edges = _edges(state)
    for row in rows_of(state):
        ends = ((row["main_issue"], row["sub_issue"]), (row["sub_issue"], row["main_issue"]))
        open_ = all(done_at(row, ref) is None for ref in ends[0])
        row["loop"] = open_ and any(a in edges and b in edges[a] and _reaches(edges, b, a) for a, b in ends)
    return [row for row in rows_of(state) if row["loop"]]


def _wait_kind(row: Mapping[str, Any], provider: str) -> Optional[str]:
    """使う側を待たせる理由の種類。待たせなければ None。"""
    if row["early"] or row["loop"]:
        return None
    if done_at(row, provider) is None:
        return FOR_PROVIDER
    return None if row[DELIVERED] else FOR_VERSION


def derive(state: dict[str, Any]) -> None:
    """組から、使う側を待たせる行（`PAIR_WAITS`）と、バージョンを出す理由になる口を作る側の行（`PAIR_RELEASES`）を、それぞれの計画に作り直す。"""
    for entry in state["repos"].values():
        entry[PAIR_WAITS], entry[PAIR_RELEASES] = [], []
    for row, provider, consumer, made, used in roles(state):
        if row["closed"].get(consumer):
            continue
        kind = _wait_kind(row, provider)
        if kind is not None and used.number not in urgent_issues(used.entry):
            used.entry[PAIR_WAITS].append({"issue": used.number, "kind": kind, "repo": made.entry["name"], "number": made.number})
        if done_at(row, provider) is not None and not row[DELIVERED]:
            waiting = {"repo": used.entry["name"], "number": used.number, "title": row["titles"][consumer]}
            release = {"issue": made.number, "title": row["titles"][provider], "since": None, "waiting": [waiting]}
            made.entry[PAIR_RELEASES].append(release)


def with_releases(found: Any, entry: Mapping[str, Any]) -> Any:
    """判断の材料の `downstream`（利用先が待つ直し）に、組の使う側が待つものを足す。読めなかった理由（`error`）はそのまま返す。"""
    rows = entry.get(PAIR_RELEASES)
    if not rows or not isinstance(found, list):
        return found
    known = {f["issue"] for f in found}
    return [*found, *(r for r in rows if r["issue"] not in known)]


def front_ranks(state: Mapping[str, Any]) -> dict[str, dict[int, tuple[int, int]]]:
    """リポジトリごとの、キューの前へ寄せる Issue → 並べる順の値（小さいほど先）。"""
    out: dict[str, dict[int, tuple[int, int]]] = {main: {} for main in state["repos"]}
    for row, provider, consumer, made, used in roles(state):
        for place, peer, peer_ref in ((made, used, consumer), (used, made, provider)):
            waited = _planned_at(peer) if place is made and not row["early"] else None
            if done_at(row, peer_ref) is not None:
                rank = (_OVERDUE if row["overdue"] else _DONE, 0)
            elif _has_begun(peer):
                rank = (_STARTED, 0)
            elif waited is not None:
                rank = (_WANTED, waited)
            else:
                continue
            ranks = out[place.main]
            ranks[place.number] = min(rank, ranks[place.number]) if place.number in ranks else rank
    return out


def _ordered(entry: Mapping[str, Any]) -> set[int]:
    """人が並べた Issue。"""
    return set(entry[ORDER]) if ORDER in entry else set()  # 前の形の計画の途中の周には項目が無い


def _not_overtaken(entry: Mapping[str, Any]) -> set[int]:
    """組の Issue が追い越さない Issue: デフォルトブランチを直す・急ぎ・人が並べた・人が名指しした。"""
    return {*urgent_issues(entry), *_ordered(entry), *named_in_plan(entry)} | ({fix} if (fix := fix_of(entry)) is not None else set())


def _pulled_ahead(entry: Mapping[str, Any], ranks: Mapping[int, tuple[int, int]]) -> list[int]:
    """組の Issue を前へ寄せたキュー。人が並べた Issue は動かさず、`_not_overtaken` の Issue は追い越さない。"""
    queue = list(entry["queue"])
    moving = [n for n in queue if n in ranks and n not in _ordered(entry)]
    kept = _not_overtaken(entry) - set(moving)
    for number in reversed(sorted(moving, key=lambda n: ranks[n])):  # 後に入れたものほど先に並ぶ。同じ値なら今の並びを保つ
        ahead = queue[: queue.index(number)]
        queue.remove(number)
        queue.insert(max((i + 1 for i, n in enumerate(ahead) if n in kept), default=0), number)
    return queue


def arrange(state: dict[str, Any]) -> None:
    """片方が始まったか済んだ組の残りと、使う側が待つ口を作る側を、それぞれのキューの前へ寄せる。"""
    for main, ranks in front_ranks(state).items():
        entry = state["repos"][main]
        entry["queue"] = _pulled_ahead(entry, ranks)


def _wanted_providers(state: Mapping[str, Any]) -> list[tuple[int, Place, Place]]:
    """使う側が待つ、まだ始まっていない口を作る側: 使う側がキューで占める位置・口を作る側・使う側（位置の順）。"""
    out = []
    for row, provider, _consumer, made, used in roles(state):
        at = _planned_at(used)
        if at is not None and _wait_kind(row, provider) == FOR_PROVIDER:
            out.append((at, made, used))
    return sorted(out, key=lambda w: w[0])


def _spot(order: Sequence[tuple[str, int]], at: int, used: Place) -> Optional[int]:
    """起動の並び `order` の中の、使う側 `used` がキューで占める位置 `at` に当たる所。急ぎの Issue・デフォルトブランチを直す Issue・
    人が並べた Issue（使う側も人が並べたなら、それより前のもの）は追い越さない。"""
    entry, queue = used.entry, used.entry["queue"]
    fixed = {*urgent_issues(entry), fix_of(entry)} | (_ordered(entry) if used.number not in _ordered(entry) else set())
    return next((i for i, (m, n) in enumerate(order) if m == used.main and n not in fixed and n in queue and queue.index(n) >= at), None)


def wanted_first(state: Mapping[str, Any], order: Iterable[tuple[str, int]]) -> list[tuple[str, int]]:
    """これから起動する Issue の並び（リポジトリの優先の順）で、ほかのリポジトリの使う側が待つ口を作る側を、使う側の位置まで前へ出した並び。
    口を作る側のリポジトリで急ぎの Issue・リファクタリングの Issue などが前にあれば、追い越さないので動かさない。"""
    out = list(order)
    for at, made, used in _wanted_providers(state):
        item = (made.main, made.number)
        if item not in out:
            continue
        now, entry = out.index(item), made.entry
        first = {*urgent_issues(entry), *debt_issues(entry), fix_of(entry)} | (_ordered(entry) if made.number in _ordered(entry) else set())
        spot = _spot(out[:now], at, used)
        if spot is not None and not any(m == made.main and n in first for m, n in out[:now]):
            out.insert(spot, out.pop(now))
    return out


def days_since(at: str, now: Optional[datetime] = None) -> int:
    """時刻 `at` からの日数（切り捨て）。"""
    return ((now or datetime.now(timezone.utc)) - _row_time(at)).days


class Half(NamedTuple):
    """片方だけ済んだ組: 済んだ方の参照・残りの参照と居場所・済んだのが口を作る側か・済んでからの日数。"""

    role: Role
    done: str
    left: str
    place: Place
    made: bool
    days: int


def half_done(state: Mapping[str, Any]) -> list[Half]:
    """片方だけ済んだ組。"""
    out = []
    for r in roles(state):
        for done, left, place in ((r.provider, r.consumer, r.used), (r.consumer, r.provider, r.made)):
            if (at := done_at(r.row, done)) is not None and done_at(r.row, left) is None:
                out.append(Half(r, done, left, place, done == r.provider, days_since(at)))
    return out


def half_text(half: Half) -> str:
    """片方だけ済んだ組の 1 文（`--status` と計画の履歴）。"""
    ends = ("口を作る側", "使う側") if half.made else ("使う側", "口を作る側")
    text = f"{ends[0]} {half.done} が済んで {half.days} 日たったが、{ends[1]} {half.left} がまだ済んでいない"
    late = f"。{limits.value(DAYS, 'count'):.0f} 日を超えたので、キューの先頭へ出した" if half.role.row["overdue"] else ""
    return text + late


def half_items(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`--status` に出す、片方だけ済んだ組の項目。`repo` は残りの Issue のリポジトリ。"""
    items = []
    for half in half_done(state):
        item = {"kind": "pair", "name": f"{half.done} と {half.left}", "repo": half.place.main, "result": "half_done"}
        items.append({**item, "reason": half_text(half), "days": half.days, "title": half.role.row["titles"][half.left]})
    return items
