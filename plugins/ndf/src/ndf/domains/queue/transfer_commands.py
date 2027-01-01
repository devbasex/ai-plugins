"""`ndf supervisor` の引き渡し（#7593）: 渡す（`--transfer`）・受け取る（`--receive`）・取り戻す（`--take-back`）。判断の AI を通さない。

渡した印（`run/transfers`）が元のマシンの計画と `ndf run` を止め、本文の章（`transfer_section`）が渡した内容と受け取りを持つ。
受け持ち（`run/owners`）は、渡す側が渡している途中のフラグを付け、受け取る側が自分へ書き換え、取り戻す側がフラグを外す（#7903）。
元が終わらせる Issue は元の受け持ちなので、受け取る側は保留しない。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.core import durable_locks, places, tracker
from ndf.domains.queue import person_holds, transfer_section, transfer_settle, wish_runs
from ndf.domains.queue.person_hold_commands import Desk, hold_now
from ndf.domains.queue.transfer_section import Section, Unreadable
from ndf.domains.run import halt, lock, owners, plan_identity, record, trackers, transfers

FAILURES = (*transfer_settle.FAILURES, Unreadable, durable_locks.StoreInUse)


def add_transfer_options(p: argparse.ArgumentParser, one: Any) -> None:
    """引き渡しの引数。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--transfer",
        nargs="+",
        type=tracker.issue_number,
        metavar="番号",
        help="打った所のリポジトリの Issue を、別のセッションの計画へ渡す。計画は止めない。流している ndf run は工程の境目で止まり、"
        "すべて止まったらロックとラベルを外して、先頭の番号の本文に渡した内容を書く。--take-back まで、このマシンでは流さない",
    )
    one.add_argument(
        "--receive",
        type=tracker.issue_number,
        metavar="番号",
        help="渡された Issue を受け取る。番号は渡した先頭の Issue。受け持ちをこの計画へ移してから、本文に受け取りを書く",
    )
    one.add_argument(
        "--take-back", nargs="+", type=tracker.issue_number, metavar="番号", help="渡した Issue を取り戻し、止まった工程の続きから流す"
    )
    p.add_argument(
        "--note",
        metavar="文",
        help="--transfer で、受け取る側へ伝えること（順序の約束など）。Issue の本文に残るので、承認の許可・秘密の値・業務の内容は書かない",
    )
    p.add_argument(
        "--receiver-gone",
        action="store_true",
        help="--take-back で、受け取ったセッションがもう無いときに、受け取り済みの Issue も取り戻す",
    )


def transfer_arg_problem(args: argparse.Namespace) -> Optional[str]:
    """引数の組の誤り。無ければ None。"""
    if args.note is not None and args.transfer is None:
        return "--note は --transfer と一緒に渡す"
    if args.receiver_gone and args.take_back is None:
        return "--receiver-gone は --take-back と一緒に渡す"
    return None


def transfer_asked(args: argparse.Namespace) -> bool:
    """この操作を頼んでいるか。"""
    return args.transfer is not None or args.receive is not None or args.take_back is not None


def operate_transfer(args: argparse.Namespace, desk: Desk) -> dict[str, Any]:
    """操作を行い、結果の JSON を返す。"""
    try:
        place = transfer_settle.Place(desk.folder, str(desk.main), desk.runs, desk.entry, desk.issues(), git.Git(desk.main))
        with transfers.changing(desk.runs):
            if args.transfer is not None:
                return _transfer(desk, place, list(dict.fromkeys(args.transfer)), args.note)
            if args.receive is not None:
                return _receive(desk, place, args.receive)
            return _take_back(desk, place, list(dict.fromkeys(args.take_back)), args.receiver_gone)
    except FAILURES as exc:
        return desk.refuse(f"引き渡しを進められない。直してから同じコマンドをもう一度打つ: {type(exc).__name__}: {exc}")


def _take_owners(desk: Desk, place: transfer_settle.Place, numbers: Sequence[int], may_take: owners.MayTake) -> Optional[str]:
    """`numbers` をすべてこの計画の受け持ちにする。1 件でも受け持てなければ、何も変えずに理由を返す。"""
    me = plan_identity.current(Path(place.main))
    return _untaken_text(desk, owners.take_issues(place.g, place.g.remote(), numbers, owners.Taking(me, may_take=may_take)))


def _untaken_text(desk: Desk, reasons: Mapping[int, str]) -> Optional[str]:
    return "・".join(f"{desk.names([n])}（{text}）" for n, text in reasons.items()) if reasons else None


# --- 渡す ---------------------------------------------------------------------------------


def _transfer_refusal(desk: Desk, place: transfer_settle.Place, numbers: Sequence[int]) -> Optional[str]:
    """1 件も渡さない理由。渡せれば None。"""
    issues = place.issues
    why = wish_runs.send_refusal(issues.repo, numbers, issues.issue_facts(numbers), tracker.kind_of(desk.main))
    if why is not None:
        return why
    book, me, now = owners.read_owners(place.g, place.g.remote()), plan_identity.current(Path(place.main)), datetime.now(timezone.utc)
    reasons = {n: text for n in numbers if (text := book.refusal(n, me, now)) is not None}
    said = _untaken_text(desk, {**reasons, **transfer_settle.keep_reasons(place, numbers)})
    return None if said is None else f"渡せない Issue が混ざっている: {said}"


def _transfer(desk: Desk, place: transfer_settle.Place, numbers: list[int], note: Optional[str]) -> dict[str, Any]:
    before = transfers.read_groups(place.runs)
    new = [n for n in numbers if n not in transfers.group_by_issue(before)]
    if new:
        why = _transfer_refusal(desk, place, new)
        if why is not None:
            return desk.refuse(f"1 件も渡していない。{why}")
        group = {"lead": new[0], "issues": new, "at": record.now(), "state": transfers.STOPPING, "note": note}
        with person_holds.starts_waiting(place.folder):  # 起動の最中の Issue は、起動が終わってから渡した印を付ける
            transfers.write_groups(place.runs, [*before, group])
    warnings = transfer_settle.settle_groups(place)
    if note is not None and not new:
        warnings.append("もう渡しているので、伝えることは変えていない。変えるなら --take-back で戻してから渡し直す")
    desk.wake()
    return _transfer_result(desk, place, numbers, warnings)


def _transfer_result(desk: Desk, place: transfer_settle.Place, numbers: Sequence[int], warnings: list[str]) -> dict[str, Any]:
    marks = transfers.group_by_issue(transfers.read_groups(place.runs))
    by_state = {s: [n for n in numbers if n in marks and marks[n]["state"] == s] for s in (transfers.GIVEN, transfers.STOPPING)}
    given, stopping = by_state[transfers.GIVEN], by_state[transfers.STOPPING]
    kept = [n for n in numbers if n not in marks]
    said = []
    if given:
        leads = dict.fromkeys(marks[n]["lead"] for n in given)
        takes = "・".join(f"ndf supervisor --receive {lead}" for lead in leads)
        said.append(f"{desk.names(given)} を渡し終えた。受け取る側で {takes} を打つ")
    if stopping:
        said.append(f"{desk.names(stopping)} はまだ渡し終えていない。計画の周が続けるので --status で待つか、同じコマンドをもう一度打つ")
    if kept:
        said.append(f"{desk.names(kept)} は止まる間に承認待ちかマージに入ったので、このセッションが終わらせる")
    metrics = {"given": given, "stopping": stopping, "kept": kept, "unpushed": transfer_settle.unpushed(place, [*given, *stopping])}
    return desk.done("。".join(said), metrics, warnings)


# --- 受け取る -------------------------------------------------------------------------------


def _receive_refusal(section: Optional[Section], who: str) -> Optional[str]:
    if section is None:
        return "本文に引き渡しの章が無い。まだ渡し終えていないか、番号が渡した先頭の Issue でない"
    if not section.issues:
        return "引き渡しは取り消されている"
    if section.giver == who:
        return f"渡したマシンと名前（{who}）が同じなので、ロックが 2 つを見分けられない。環境変数 {lock.MACHINE_ENV} で名前を分ける"
    if section.received is not None and section.received["machine"] != who:
        return f"{section.received['machine']} が受け取り済み（{section.received['at']}）"
    return None


def _receive(desk: Desk, place: transfer_settle.Place, lead: int) -> dict[str, Any]:
    body, who = place.issues.body(lead), lock.machine()
    section = transfer_section.read_section(body)
    why = _receive_refusal(section, who)
    if why is not None or section is None:
        return desk.refuse(f"受け取らない: {why}")
    if section.received is None:  # 受け取りを書いた後の再実行では、受け持ちと保留が済んでいる
        still_open = {int(f["issue"]) for f in place.issues.issue_facts(section.issues) if not f["closed"]}
        left = _take_owners(desk, place, [n for n in section.issues if n in still_open], lambda owner: owner.giving)
        if left is not None:
            return desk.refuse(f"受け取らない: 渡している途中でない Issue がある: {left}")
        holding = [n for n in section.held if n in still_open]
        hold_now(desk, holding, section.at, place.records(holding))
        transfer_settle.write_section(place, lead, section.receive(who, record.now()), transfer_section.kept_note(body))
    _own_again(place, section)
    desk.wake()
    held = [n for n in person_holds.held_since(place.folder, place.main) if n in section.held]
    summary = f"{desk.names(section.issues)} を受け取った。ndf supervisor --detach で計画を始め、--ask で流すと送る"
    if held:
        summary += f"。{desk.names(held)} は保留した"
    return desk.done(summary, {transfer_section.RECEIVED: list(section.issues), "held": held})


def _own_again(place: transfer_settle.Place, section: Section) -> None:
    """渡される前からこのマシンにあった、受け取った Issue の渡した印（渡し返された）と保留を消す。"""

    def older(at: str) -> bool:
        return datetime.fromisoformat(at) < datetime.fromisoformat(section.at)

    groups = transfers.read_groups(place.runs)
    back = [n for n, group in transfers.group_by_issue(groups).items() if n in section.issues and older(group["at"])]
    transfers.write_groups(place.runs, transfers.drop_issues(groups, back))
    since = person_holds.held_since(place.folder, place.main)
    free = [n for n, at in since.items() if n in section.issues and n not in section.held and older(at)]
    person_holds.remove_holds(place.folder, place.main, free)


# --- 取り戻す -------------------------------------------------------------------------------


class _Chapter(NamedTuple):
    lead: int
    section: Section
    note: Optional[str]


def _chapter_of(place: transfer_settle.Place, group: Mapping[str, Any]) -> tuple[Optional[_Chapter], Optional[str]]:
    """組の章と、取り戻せない理由。渡し終えていない・章が消えていれば、章は None。"""
    lead, body = group["lead"], place.issues.body(group["lead"])
    section = transfer_section.read_section(body)
    if section is None:
        return None, None
    if (section.giver, section.at) == (lock.machine(), group["at"]):
        return _Chapter(lead, section, transfer_section.kept_note(body)), None
    if group["state"] == transfers.STOPPING:  # 前の引き渡しの章が残っている
        return None, None
    return None, f"{section.giver} が渡し返している。ndf supervisor --receive {lead} で受け取る"


def _received_refusal(chapters: Sequence[_Chapter]) -> Optional[str]:
    for chapter in chapters:
        if (taken := chapter.section.received) is not None:
            return (
                f"{taken['machine']} が {taken['at']} に受け取っている。そのセッションの --transfer で渡し返してもらい、--receive で"
                "受け取る。もう無ければ --receiver-gone を付ける"
            )
    return None


def _chapters_to_fix(
    place: transfer_settle.Place, groups: Sequence[Mapping[str, Any]], back: Sequence[int], gone: bool
) -> tuple[list[_Chapter], Optional[str]]:
    """渡した組 `groups` のうち、取り戻す Issue `back` を含む組の章と、取り戻せない理由。"""
    found = [_chapter_of(place, group) for group in groups if set(group["issues"]) & set(back)]
    chapters = [chapter for chapter, _why in found if chapter is not None]
    why = next((why for _chapter, why in found if why is not None), None)
    return chapters, why or (None if gone else _received_refusal(chapters))


def _take_back(desk: Desk, place: transfer_settle.Place, numbers: list[int], gone: bool) -> dict[str, Any]:
    groups = transfers.read_groups(place.runs)
    marks = transfers.group_by_issue(groups)
    back, ignored = [n for n in numbers if n in marks], [n for n in numbers if n not in marks]
    chapters, why = _chapters_to_fix(place, groups, back, gone)
    if why is not None:
        return desk.refuse(f"1 件も戻していない: {why}")
    receivers = {chapter.section.received["machine"] for chapter in chapters if gone and chapter.section.received is not None}
    # 先の受け取りと重なれば、先に受け持ちを書いた方だけが通る。受け取った計画からさらに引き継いだ計画の受け持ちは取らない
    left = _take_owners(desk, place, back, lambda owner: owner.machine in receivers)
    if left is not None:
        return desk.refuse(f"1 件も戻していない: {left}")
    for chapter in chapters:  # 先が受け取れないように、渡した印より先に章を直す
        transfer_settle.write_section(place, chapter.lead, chapter.section.without(back), chapter.note)
    transfers.write_groups(place.runs, transfers.drop_issues(groups, back))
    person_holds.withdraw_stop(place.runs, back, halt.TRANSFER_REASON)
    desk.wake()
    summary = f"{desk.names(back)} を取り戻した。止まった工程の続きから進む" if back else "取り戻す Issue は無い"
    if ignored:
        summary += f"。渡していないので無視した: {desk.names(ignored)}"
    return desk.done(summary, {"taken_back": back, "ignored": ignored})


# --- 状態 ---------------------------------------------------------------------------------


def add_receipts(found: dict[str, Any], open_at: Callable[[Path], trackers.Tracker]) -> dict[str, Any]:
    """`--status` の結果 `found` の渡した Issue の項目に、受け取り（本文の章）と、今ロックを持つマシンを添える。読めなければ警告にする。"""
    rows = [item for item in found["items"] if item["result"] == transfers.TRANSFERRED]
    failed = []
    for main in dict.fromkeys(row["repo"] for row in rows):
        mine = [row for row in rows if row["repo"] == main]
        try:
            _add_receipts_of(main, mine, open_at(Path(main)))
        except (*FAILURES, places.PlaceError) as exc:
            failed.append(f"{main} の引き渡しの受け取りを読めない: {type(exc).__name__}: {exc}")
    return {**found, "warnings": [*(found["warnings"] if "warnings" in found else ()), *failed]} if failed else found


def _add_receipts_of(main: str, rows: Sequence[dict[str, Any]], issues: trackers.Tracker) -> None:
    g = git.Git(Path(main))
    locks = lock.running_elsewhere(lock.read_locks(g, g.remote()), "")
    sections = {lead: transfer_section.read_section(issues.body(lead)) for lead in {row["transfer"]["lead"] for row in rows}}
    for row in rows:
        section, held = sections[row["transfer"]["lead"]], locks.get(int(row["name"][1:]))
        ours = section is not None and section.at == row["transfer"]["at"]
        received = section.received if section is not None and ours else None
        row["transfer"] |= {transfer_section.RECEIVED: received, "lock": None if held is None else held.machine}
        if received is not None:
            row["reason"] += f"。{received['machine']} が {received['at']} に受け取った"
        if held is not None:
            row["reason"] += f"。{held.machine} が流している"
