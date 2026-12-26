"""計画が起票したリファクタリングの Issue を、待機の先頭の組で流す（#7254）。計画の値だけから決まり、Issue・AI に触れない。

要望が続く間も後ろへ送られ続けず、負債を早く減らすためである。当たるのは、題が計画の起票の形（`planned_title`）の開いている Issue だけで、
人が起票したリファクタリングの Issue は、ほかの Issue と同じ決まりで並べる。

- 前に置くのは、人が番号で順を決めた Issue（`person_placed`）と、リリースを止めている変更要求の直しの Issue（#7280）と、動作を止めている不具合だけにする。不具合は、判断の AI が理由を添えて
  挙げたもの（`stopping_bugs`）と、デフォルトブランチを直す Issue である（落ちた理由は計画の `base_red` が持つ）
- 流している Issue と同じファイルを触る間は、順番を下げずに待つ（`theme_files.clash_holders`）。その間、同じファイルを触るほかの Issue も
  始めない（`behind`）。前に置ける Issue と、コードを変えない運用の Issue・確かめの Issue は始める
- 起票の時刻と始めた時刻を計画の `debts` に残し、起票から始まるまでの日数を `--status` に出す
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import datetime
from typing import Any, Callable, Optional

from ndf.domains.queue import operations, pairs, theme_files
from ndf.domains.queue.shape import (
    DEBTS,
    PERSON_PLACED,
    STOPPING_BUGS,
    UNBLOCK,
    debt_issues,
    fix_of,
    issue_name,
    outside_scope,
    release_fixes,
    verify_issues,
)
from ndf.domains.run import debt, flag_debt


def planned_title(title: str) -> bool:
    """計画（巡回・全体の測り・版上げ）が起票したリファクタリングの Issue の題か。"""
    return debt.measured_label(title) is not None or flag_debt.removal_title(title)


def put_debts(entry: dict[str, Any], rows: Iterable[Mapping[str, Any]], now: datetime) -> None:
    """Issue の行（`themes.theme_row`）から、開いているリファクタリングの Issue と、起票と始めた時刻を計画へ書く。"""
    found = [row for row in rows if row["open"] and planned_title(row["title"])]
    outside = outside_scope(entry, [row["number"] for row in found])
    # 前の形の計画の途中の周には項目が無い
    before = {row["issue"]: row["begun_at"] for row in entry[DEBTS] if row["begun_at"]} if DEBTS in entry else {}
    begun = theme_files.begun_issues(entry)
    entry[DEBTS] = [
        {
            "issue": n,
            "title": row["title"],
            "filed_at": row["created_at"],
            "begun_at": before[n] if n in before else now.isoformat(timespec="seconds") if n in begun else None,
        }
        for row in found
        if (n := row["number"]) not in outside
    ]


def keep_stopping(entry: dict[str, Any], told: Iterable[Mapping[str, Any]], at: str) -> list[dict[str, Any]]:
    """判断の AI が動作を止めている不具合と回答した Issue `told` を計画に残し、新しく挙がったか理由の変わった行を返す。
    理由の無いものは残さない。前から同じ理由で挙がっているものは、初めの時刻を保つ。"""
    known = {(row["issue"], row["why"]): row for row in entry[STOPPING_BUGS]} if STOPPING_BUGS in entry else {}
    held = {*entry["queue"], *entry[UNBLOCK]}
    rows = [{"issue": t["issue"], "why": t["why"].strip(), "at": at} for t in told if t["why"].strip() and t["issue"] in held]
    fresh = [row for row in rows if (row["issue"], row["why"]) not in known]
    entry[STOPPING_BUGS] = [row if row in fresh else known[row["issue"], row["why"]] for row in rows]
    return fresh


def stopping_whys(entry: Mapping[str, Any]) -> dict[int, str]:
    """動作を止めている不具合として前に置く Issue → 理由。"""
    return {row["issue"]: row["why"] for row in entry[STOPPING_BUGS]} if STOPPING_BUGS in entry else {}


def _person_placed(entry: Mapping[str, Any], first: bool) -> set[int]:
    """人が番号を挙げて、先に流す（`first` が偽なら後に回す）と決めた Issue。"""
    return {row["issue"] for row in entry[PERSON_PLACED] if row["first"] == first} if PERSON_PLACED in entry else set()


def leading(entry: Mapping[str, Any]) -> list[int]:
    """先頭の組に入れる、キューのリファクタリングの Issue（キューの順）。人が後に回すと決めたものは入らない。"""
    found = debt_issues(entry) - _person_placed(entry, False)
    return [n for n in entry["queue"] if n in found]


def split_queue(entry: Mapping[str, Any]) -> tuple[list[int], list[int]]:
    """キューを、リファクタリングの Issue までの先頭の組と、残りに分ける。リファクタリングの Issue が無ければ、先頭の組は空。
    人がリファクタリングの Issue も含めて順を決めていれば、その後ろと決めた Issue は残りへ入れる。"""
    queue, debts = entry["queue"], leading(entry)
    if not debts:
        return [], list(queue)
    placed = [n for n in queue if n in _person_placed(entry, True)]
    ends = [i for i, n in enumerate(placed) if n in debts]
    before = {fix_of(entry), *release_fixes(entry), *stopping_whys(entry), *(placed[: ends[-1] + 1] if ends else placed)}
    before -= set(placed[ends[-1] + 1 :]) if ends else set()
    head = [n for n in queue if n in before]
    head += [n for n in debts if n not in before]
    return head, [n for n in queue if n not in head]


def behind(entry: Mapping[str, Any], number: int, starting: Collection[int], barred: Callable[[], Collection[int]]) -> list[int]:
    """Issue `number` が後に回る、流している Issue の終わりを待つリファクタリングの Issue のうち、同じファイルを触りそうなもの。

    `starting` はこの周に始めると決めた Issue、`barred` は同じファイルのほかの理由で始められない Issue。始められない理由がほかにある
    リファクタリングの Issue のためには待たせない。"""
    debts = leading(entry)
    if not debts or number in {fix_of(entry), *release_fixes(entry), *stopping_whys(entry), *_person_placed(entry, True)}:
        return []
    if number in operations.marked_issues(entry) | verify_issues(entry):
        return []
    debts = debts[: debts.index(number)] if number in debts else debts
    found = [d for d in debts if d not in starting and theme_files.same_files(entry, number, d)]
    active = {*theme_files.moving_issues(entry), *starting}
    found = [d for d in found if active.intersection(theme_files.clash_holders(entry, d, starting))]
    stopped = barred() if found else ()
    return [d for d in found if d not in stopped]


def debt_states(entry: Mapping[str, Any], now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """`--status` に出す、リファクタリングの Issue ごとの、起票から始まるまでの日数（始まっていなければ今までの日数）と文。"""
    out = []
    for row in entry[DEBTS]:
        number = row["issue"]
        begun = datetime.fromisoformat(row["begun_at"]) if row["begun_at"] else None
        days = pairs.days_since(row["filed_at"], begun or now)
        if begun is not None or number in theme_files.begun_issues(entry):
            text = f"起票から {days} 日で始まった"
        else:
            text = f"起票から {days} 日、まだ始まっていない"
            holders = theme_files.clash_holders(entry, number) if number in entry["queue"] else []
            if holders:
                names = "・".join(issue_name(entry, n) for n in holders)
                text += f"（{names} と同じファイルを触るので、終わるのを待っている）"
        out.append({**row, "days": days, "text": text})
    return out
