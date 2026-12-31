"""計画に入れる前に、ほかの人が書いた内容のある Issue を確かめと本人の承認へ回し、流してよいものだけをキューに入れる（#7597）。

担当者・マイルストーン・ラベルの絞りの後ろで、流してよい範囲の Issue と、人が番号を挙げた Issue を検証する（`world.World.issue_contents`）。
待たせるものは計画の `ADMISSION` に置き、流してよい範囲の外の理由（`authors.WHYS`）にも入れるので、キューに入れても始まらない。
確かめの AI を起動する（`admit_issue`）のは、計画に入ろうとするものだけである。

| 計画に入ろうとするもの | 検証する所 |
| --- | --- |
| 本人が担当者・確かめを待つ間に選ばれた・危険として閉じた後に開き直された | `admit_waiting`（周ごと） |
| 判断の AI がキューへ選んだ・人が要望で番号を挙げた | `admit_chosen`（判断と要望の反映） |

選ばれた後に待っているものと、本人が承認したものは、流してよくなったらキューの先頭へ入れる。1 周で確かめの AI を起動するのは、人が番号を挙げた
ものを除いて 1 件にし、流している `ndf run` の見張りを長く止めない。
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from ndf.domains.queue import authors, holds, open_pulls
from ndf.domains.queue.scope import INSIDE, OUTSIDE_WHY, narrowed
from ndf.domains.queue.shape import (
    ADMISSION,
    CHOSEN,
    FACTS,
    PARENTS,
    UNBLOCK,
    held_here,
    issue_name,
    named_in_plan,
    person_held,
    taken_elsewhere,
    unapproved_issues,
    waiting_checks,
    waiting_issues,
)

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def look_waiting(world: World, main: str, entry: dict[str, Any], before: Iterable[Mapping[str, Any]]) -> None:
    """流してよい範囲（`entry` に写した後）の Issue・名指しされた Issue・キューの Issue を検証し、待たせるものを計画に置く。
    `before` は前の周の行。選ばれた後に待っていたものが流してよくなっていれば、キューの先頭へ入れる。"""
    chosen = {row["issue"] for row in before if row[CHOSEN]} | set(entry["queue"])
    others = chosen | named_in_plan(entry) | set(entry[UNBLOCK] if UNBLOCK in entry else [])
    skipped = {*entry["running"], *unapproved_issues(entry), *open_pulls.planned(entry)}
    if narrowed(entry):
        looked = world.issue_contents(main, {*entry[INSIDE], *others} - skipped)
    else:
        looked = world.issue_contents(main)
        looked.update(world.issue_contents(main, others - looked.keys() - skipped))
    entry[ADMISSION] = [{**row, CHOSEN: n in chosen} for n, row in looked.items() if row is not None and n not in skipped]
    _put_whys(entry)
    _enqueue(entry, [n for n in sorted(chosen) if n in looked and looked[n] is None])


def admit_waiting(world: World, main: str, entry: dict[str, Any]) -> None:
    """待たせている Issue のうち、計画に入ろうとするものを確かめと承認へ回し、まだ流せないものをキューから外す。"""
    held = {*taken_elsewhere(entry), *entry[PARENTS], *person_held(entry), *waiting_issues(entry)}
    named = named_in_plan(entry)
    for row in list(entry[ADMISSION]):
        entering = row[CHOSEN] or row["entering"] or row["issue"] in named
        if entering and row["issue"] not in held and _try_admit(world, main, entry, row["issue"], False):
            break
    entry["queue"] = [n for n in entry["queue"] if n not in waiting_checks(entry)]


def admit_chosen(
    world: World, main: str, entry: dict[str, Any], queue: list[int], named: Collection[int], by_person: Collection[int]
) -> list[int]:
    """判断の回答のキュー `queue` のうち、検証して流してよいもの。待たせるものは、選ばれたことを計画に残す。
    `named` は要望が番号を挙げた Issue で、断る理由を要望の結果に出すために、待たせるものも残す（`shape.outside_scope` が流さない）。
    `by_person` はそのうち本人が挙げたもの。"""
    # 開発中に止まって承認を待つものは、人が挙げたときだけもう一度検証する（`settle._awaiting_approval`。#7680）
    skipped = {*entry["running"], *open_pulls.planned(entry), *(unapproved_issues(entry) - set(named))}
    try:
        looked = world.issue_contents(main, set(queue) - skipped)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 照らせなくても判断の結果は写し、起動の前の読み直しと `ndf run` の守りに任せる
        print(f"判断が選んだ Issue を照らせない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        looked = {}
    waiting = {n: row for n, row in looked.items() if row is not None}
    _mark_chosen(entry, waiting)
    _put_whys(entry)
    is_launched = False
    for number in waiting:
        if number in named or not is_launched:
            is_launched = _try_admit(world, main, entry, number, number in by_person) or is_launched
    # この判断のキューに残るので、流してよくなったものを `_enqueue` が入れた分は外す
    entry["queue"] = [n for n in entry["queue"] if n not in waiting]
    return [n for n in queue if n not in waiting_checks(entry) or n in named]


def _mark_chosen(entry: dict[str, Any], waiting: Mapping[int, Mapping[str, Any]]) -> None:
    """待たせる Issue の行 `waiting` を、選ばれたものとして計画に残す。前からある行は、前の中身のままにする。"""
    rows = entry[ADMISSION] if ADMISSION in entry else []
    known = {row["issue"] for row in rows}
    entry[ADMISSION] = [
        *({**row, CHOSEN: row[CHOSEN] or row["issue"] in waiting} for row in rows),
        *({**row, CHOSEN: True} for n, row in waiting.items() if n not in known),
    ]


def _try_admit(world: World, main: str, entry: dict[str, Any], number: int, is_named: bool) -> bool:
    """Issue 1 件を確かめと承認へ回し、結果を計画へ写す。確かめの AI を起動したか。"""
    try:
        tried = world.admit_issue(main, number, is_named)
    except Exception as exc:  # noqa: BLE001 ファイル: 記録か質問を読み書きできなくても計画は止めず、待たせたまま次の周で試し直す
        print(f"{issue_name(entry, number)} を確かめへ回せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return False
    before = next(row for row in entry[ADMISSION] if row["issue"] == number)
    entry[ADMISSION] = [row for row in entry[ADMISSION] if row["issue"] != number]
    if tried.row is None:
        _put_whys(entry)
        if narrowed(entry) and number not in named_in_plan(entry):
            entry[INSIDE] = sorted({*entry[INSIDE], number})
        _enqueue(entry, [number] if before[CHOSEN] else [])
    else:  # 本人が承認したら、選ばれていなかったものもキューへ入れる
        entry[ADMISSION].append({**tried.row, CHOSEN: before[CHOSEN] or tried.row["why"] == authors.WAITS_APPROVAL})
        _put_whys(entry)
    return bool(tried.is_launched)


def _put_whys(entry: dict[str, Any]) -> None:
    """待たせる Issue を、範囲の中から外し、範囲の外の理由へ入れる。"""
    kept = {
        why: numbers
        for why, numbers in entry[OUTSIDE_WHY].items()
        if why not in (authors.WAITS_CHECK, authors.WAITS_APPROVAL, authors.REJECTED)
    }
    waiting = waiting_checks(entry)
    entry[INSIDE] = [n for n in entry[INSIDE] if n not in waiting]
    entry[OUTSIDE_WHY] = {why: left for why, numbers in kept.items() if (left := [n for n in numbers if n not in waiting])}
    for row in sorted(entry[ADMISSION], key=lambda r: r["issue"]):
        entry[OUTSIDE_WHY].setdefault(row["why"], []).append(row["issue"])


def _enqueue(entry: dict[str, Any], numbers: Iterable[int]) -> None:
    """流してよくなった Issue をキューの先頭へ入れる。計画のほかの所が持つものと、ほかの理由で待たせるものは入れない。"""
    held = {*held_here(entry), *waiting_issues(entry), *holds.holding(entry), *person_held(entry), *entry[PARENTS], *entry["blocked"]}
    held |= {f["issue"] for f in entry[FACTS] if f.get("closed")}
    entry["queue"] = [*(n for n in numbers if n not in held), *entry["queue"]]


def forget_chosen(entry: dict[str, Any], numbers: Collection[int]) -> None:
    """判断か人が外すと決めた Issue `numbers` は、流してよくなってもキューへ入れない。"""
    if ADMISSION in entry:  # 前の形の計画の途中の周には項目が無い
        entry[ADMISSION] = [{**row, CHOSEN: row[CHOSEN] and row["issue"] not in numbers} for row in entry[ADMISSION]]
