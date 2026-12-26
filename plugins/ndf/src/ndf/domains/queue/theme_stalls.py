"""`ndf supervisor` が、テーマの残りを待たせている止まりをオーガナイザーへ知らせ、止めた理由の無くなった実行の流し直しを頼む（#7242）。

どちらも計画の事象（`events`）に足すだけで、人の Slack へは送らない。知らせたものは計画のリポジトリの `theme_told` にキーで残し、止まりが続く間は
同じ知らせを繰り返さない。計画が自分の判断で流し直すことはしない。

- 人が止めた実行（`ndf run --stop`）: それを待つ残りの Issue があるとき
- 着手の条件・人の作業: 同じ条件を待つ Issue と、その Issue を待つ残りを合わせて、2 件以上か、テーマの残りのすべてのとき。1 件だけの条件待ちは
  `--status` と人の作業の知らせに出る。残りどうしの順番の `after:` は待たせている原因でないので数えず、`check:` は着手を待たせない

待つ相手は、同じリポジトリの blocked by・本文の `after:`・同じファイルを変えそうなこと（`theme_files`）から、間の Issue を通してたどる。
止めた理由が無くなったかは、`ndf run --stop --reason` の文が挙げる Issue がすべて閉じたかで決める。Issue を挙げない理由からは決めない。
"""

from __future__ import annotations

import sys
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from ndf.domains.queue import start_waits, theme_files
from ndf.domains.queue.events import RERUN_WANTED, THEME_HELD, add_event
from ndf.domains.queue.judge_materials import blocker_pairs
from ndf.domains.queue.shape import FACTS, THEME_TOLD, THEMES, WAITS, issue_name
from ndf.domains.queue.wish_runs import Ref, issues_named
from ndf.domains.run import halt
from ndf.domains.run.start_conditions import AFTER, CHECK, HUMAN

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


class Told(NamedTuple):
    """オーガナイザーへの知らせ 1 件。`key` は止まりが続く間変わらない。"""

    key: str
    kind: str
    number: int
    text: str


def _own_after(entry: Mapping[str, Any], condition: Mapping[str, Any]) -> bool:
    """条件が、このリポジトリの Issue を待つ `after:` か。"""
    repo = condition.get("repo")
    return condition["kind"] == AFTER and (repo is None or repo.lower() == str(entry["name"]).lower())


def _waiters(entry: Mapping[str, Any]) -> defaultdict[int, set[int]]:
    """Issue → それを直に待つ Issue。"""
    out: dict[int, set[int]] = defaultdict(set)
    pairs = list(blocker_pairs(entry[FACTS], entry["name"]))
    pairs += [(w["issue"], c["number"]) for w in entry[WAITS] for c in start_waits.unmet_of(w) if _own_after(entry, c)]
    pairs += [(n, holder) for n in entry["queue"] for holder in theme_files.clash_holders(entry, n)]
    for number, holder in pairs:
        out[holder].add(number)
    return out


def _held_up(waiters: defaultdict[int, set[int]], holders: Collection[int], left: Collection[int]) -> set[int]:
    """残り `left` のうち、`holders` を直にか、間の Issue を通して待つもの。`holders` は入らない。"""
    seen, todo = set(holders), list(holders)
    while todo:
        new = (waiters[todo.pop()] & set(left)) - seen
        seen |= new
        todo += new
    return seen - set(holders)


def _user_stops(entry: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """人が止めた実行の止まりの行。"""
    return [s for s in entry["stuck"] if s.get("state") == halt.USER_STOP]


def _numbered(entry: Mapping[str, Any], numbers: Collection[int]) -> str:
    """人が読む文に書く番号の並び。Redmine のチケットは `#R<番号>`（#7219）。"""
    return "・".join(issue_name(entry, n) for n in sorted(numbers))


def _held_themes(entry: Mapping[str, Any]) -> Iterator[Told]:
    """テーマの残りを待たせている止まり。"""
    waiters = _waiters(entry)
    for theme in entry[THEMES]:
        left = set(theme["left"])
        for stop in _user_stops(entry):
            number = stop["issue"]
            held = _held_up(waiters, [number], left) if number in left else set()
            if held:
                text = f"テーマ「{theme['name']}」の残り {len(held)} 件（{_numbered(entry, held)}）を、人が止めた {issue_name(entry, number)} が待たせている: {stop['reason']}"
                yield Told(f"stop|{number}", THEME_HELD, number, text)
        for condition, numbers in _open_conditions(entry, left).items():
            held = {*numbers, *_held_up(waiters, numbers, left)}
            if len(held) > 1 or held == left:
                what = "人の作業" if condition.startswith(f"{HUMAN}:") else "着手の条件"
                text = f"テーマ「{theme['name']}」の残り {len(held)} 件（{_numbered(entry, held)}）を、{_numbered(entry, numbers)} の{what}が待たせている: {condition}"
                yield Told(f"wait|{theme['issue']}|{condition}", THEME_HELD, min(numbers), text)


def _open_conditions(entry: Mapping[str, Any], left: Collection[int]) -> dict[str, list[int]]:
    """テーマの残り `left` の着手を待たせている条件の文 → その条件を持つ Issue。残りどうしの順番の `after:` は入らない。"""
    out: dict[str, list[int]] = defaultdict(list)
    for row in (w for w in entry[WAITS] if w["issue"] in left):
        for c in start_waits.unmet_of(row):
            if c["kind"] != CHECK and not (_own_after(entry, c) and c["number"] in left):
                out[c["text"]].append(row["issue"])
    return out


def _all_closed(world: World, main: str, refs: Sequence[Ref]) -> bool:
    """挙げた Issue がすべて閉じたか。読めないものがあれば、閉じたと確かめられないので偽。"""
    try:
        closed, _counts = world.condition_states(main, refs, [])
    except Exception as exc:  # noqa: BLE001 外部コマンド: 閉じたかを読めなくても計画は止めず、次の周で読み直す
        print(f"人が止めた実行の理由が挙げる Issue を読めない: {exc}", file=sys.stderr, flush=True)
        return False
    return all(closed.get(ref) for ref in refs)


def _wanted_reruns(world: World, main: str, entry: Mapping[str, Any], told: Collection[str]) -> Iterator[Told]:
    """人が止めた実行のうち、止めた理由の無くなったもの。もう頼んだものは、読み直さずに残す。"""
    for stop in _user_stops(entry):
        number, reason = stop["issue"], str(stop["reason"])
        refs = [ref for ref in issues_named(reason) if ref != (None, number)]
        key = f"rerun|{number}|{reason}"
        if not refs or (key not in told and not _all_closed(world, main, refs)):
            continue
        named = "・".join(issue_name(entry, n) if repo is None else f"{repo}#{n}" for repo, n in refs)
        name = issue_name(entry, number)
        text = f"人が止めた {name} の理由に挙がる {named} がすべて閉じた。流し直してよければ ndf supervisor --ask「{name} を流す」--source organizer を打つ（{reason}）"
        yield Told(key, RERUN_WANTED, number, text)


def note_stalls(world: World, state: dict[str, Any]) -> None:
    """まだ知らせていないものだけを事象に足し、`theme_told` を今のキーに置き換える（消えた止まりがまた起きたら、また知らせる）。"""
    for main, entry in state["repos"].items():
        told = set(entry[THEME_TOLD]) if THEME_TOLD in entry else set()  # 前の形の計画の途中の周には項目が無い
        found = [*_held_themes(entry), *_wanted_reruns(world, main, entry, told)]
        for row in found:
            if row.key not in told:
                add_event(state, row.kind, main, f"#{row.number}", row.text)
        entry[THEME_TOLD] = [row.key for row in found]
