"""引き渡し（#7593）を進める: 元が終わらせる Issue を見分け、止まった Issue のロックとラベルを外し、本文に章を書いて渡し終える。
渡す Issue の受け持ちには渡している途中のフラグ（`Owner.giving`）を付け、元が終わらせる Issue には元の受け持ちを書く（#7903）。

`ndf supervisor --transfer` と計画の周の両方が `settle_groups` を呼ぶ。どちらが何度行っても結果は同じになる。
渡す Issue のすべてが止まり、ロックとラベルが外れるまで、章を書かない。通信の失敗では組を `stopping` のままにし、次の周かもう一度の実行で続ける。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.core import durable_locks, tracker
from ndf.domains.queue import decisions, person_holds, transfer_section, verifications
from ndf.domains.queue.run_progress import merging
from ndf.domains.queue.shape import (
    ANSWERS,
    APPROVALS,
    FACTS,
    FINISHED,
    OPERATION_ANSWERS,
    RUNNING,
    VERIFY,
    WAITING,
    handed_issues,
    shown_issues,
    taken_elsewhere,
)
from ndf.domains.run import flow, halt, lock, owners, plan_identity, report, trackers, transfers

# 管理先・git・ロックの失敗。組を変えずに、後でやり直す
FAILURES = (*trackers.FAILURES, git.GitError, lock.LockError)
APPROVAL, ANSWER, MERGE = "承認待ち", "回答待ち", "マージの工程か、その後にいる"


class Place(NamedTuple):
    """引き渡しを行う所: 計画の保存先・リポジトリ・`ndf run` の記録の保存先・計画のそのリポジトリの項目（無ければ None）・管理先・git。"""

    folder: Path
    main: str
    runs: Path
    entry: Optional[Mapping[str, Any]]
    issues: trackers.Tracker
    g: git.Git

    def records(self, numbers: Collection[int]) -> dict[int, dict[str, Any]]:
        return {d["issue"]: d for d in report.issue_records(self.runs, list(numbers))} if numbers else {}


class Unsettled(Exception):
    """ロックを外せず、まだ渡し終えられない。"""


# --- 渡せる区切り --------------------------------------------------------------------------


def _keep_reason_of(found: Mapping[str, Any]) -> Optional[str]:
    """`ndf run` の記録から、元が終わらせる理由。渡せれば None。"""
    if found.get("status") == flow.WAITING:
        return APPROVAL
    return MERGE if merging(found) else None


def _checking(entry: Mapping[str, Any]) -> list[int]:
    """`ndf verify` を流しているか、待つステップで止めている確かめの Issue。"""
    return [run["issue"] for run in entry[VERIFY]["runs"] if run["state"] in (RUNNING, WAITING)] if entry[VERIFY] else []


def _plan_reasons(main: str, entry: Mapping[str, Any]) -> dict[int, str]:
    """計画と出した質問から、元が終わらせる Issue → 理由。"""
    rows = {
        APPROVAL: [r["issue"] for r in entry[APPROVALS]],
        ANSWER: [
            *(r["issue"] for r in [*entry["asks"], *entry[ANSWERS], *entry[OPERATION_ANSWERS]]),
            *decisions.unsettled_issues(main),
            *verifications.waiting_requests(main),
        ],
        "オーガナイザーへ渡した運用の Issue": handed_issues(entry),
        "確かめの実行中": _checking(entry),
        "ほかの計画が受け持つか流している": taken_elsewhere(entry),
    }
    return {n: why for why, numbers in rows.items() for n in numbers}


def keep_reasons(place: Place, numbers: Sequence[int]) -> dict[int, str]:
    """`numbers` のうち、元のセッションが終わらせるので渡せない Issue → 理由。"""
    found = _plan_reasons(place.main, place.entry) if place.entry is not None else {}
    for number, data in place.records(numbers).items():
        if (why := _keep_reason_of(data)) is not None:
            found[number] = why
    return {n: found[n] for n in numbers if n in found}


def _left_to_giver(place: Place, given: Collection[int], late: Collection[int]) -> list[int]:
    """元が受け持ち続ける Issue: 計画に出ているものと承認を待つ記録のうち、渡しておらず、開いているもの。"""
    entry = place.entry
    shown = [n for n in shown_issues(entry) if n not in taken_elsewhere(entry)] if entry is not None else []
    waiting = [d["issue"] for d in report.issue_records(place.runs) if d.get("status") == flow.WAITING]
    numbers = [n for n in dict.fromkeys([*late, *shown, *waiting]) if n not in given]
    still_open = {int(f["issue"]) for f in place.issues.issue_facts(numbers) if not f["closed"]} if numbers else set()
    return [n for n in numbers if n in still_open]


# --- 渡し終える ----------------------------------------------------------------------------


def _own(place: Place, numbers: Sequence[int], giving: bool = False) -> list[int]:
    """`numbers` をこの計画の受け持ちにし（`giving` なら渡している途中のフラグも付ける）、受け持てたものを返す。ほかの計画が受け持つものは除く。"""
    if not numbers:
        return []
    me = plan_identity.current(Path(place.main))
    refused = owners.take_issues(place.g, place.g.remote(), numbers, owners.Taking(me, giving, partly=True))
    return [n for n in numbers if n not in refused]


def _let_go(place: Place, numbers: Sequence[int]) -> None:
    """止まった Issue の、この計画のロックとラベルを外す。受け持ちは、受け取った計画が書き換えるまで残す。外せなければ例外（やり直す）。"""
    me, remote = plan_identity.current(Path(place.main)), place.g.remote()
    locks = lock.read_locks(place.g, remote)
    for number in numbers:
        held = locks.get(number)
        if held is not None and held.held_by(me.machine, me.id) and not lock.unlock(place.g, remote, held):
            raise Unsettled(f"{tracker.shown_ref(Path(place.main), number)} のロックを外せない")
    label = lock.running_label(me.machine)
    for number, row in place.issues.rows_of(numbers).items():
        if label in [found_label["name"] for found_label in row["labels"]]:
            place.issues.mark_running(number, me.machine, False)


def write_section(place: Place, lead: int, section: transfer_section.Section, note: Optional[str]) -> None:
    """Issue `lead` の本文の章を書くか書き換える。"""
    text = transfer_section.section_body(section, lead, note, tracker.mark_of(tracker.kind_of(Path(place.main))))
    place.issues.put_in_body(lead, transfer_section.HEADING, text)


def _still_running(records: Mapping[int, Mapping[str, Any]]) -> list[int]:
    return [n for n, data in records.items() if report.busy_elsewhere(data)]


def _settle_one(place: Place, group: Mapping[str, Any], given: Collection[int]) -> dict[str, Any]:
    """止まるのを待つ組 1 つを進めた結果の組。止まる間に承認待ちかマージに入った Issue は、組から外して元に残す。
    この計画が止まっていた間にほかの計画が引き継いだ Issue も、組から外す。"""
    records = place.records(group["issues"])
    late = [n for n, data in records.items() if _keep_reason_of(data) is not None]
    numbers = _own(place, [n for n in group["issues"] if n not in late], giving=True)
    if busy := _still_running(records):
        for number in busy:
            halt.request_pause(place.runs, number, halt.TRANSFER_REASON)
        return {**group, "issues": [n for n in group["issues"] if n in late or n in numbers]}
    _own(place, late)
    if not numbers:
        return {**group, "issues": []}
    _let_go(place, numbers)
    held = [n for n in person_holds.held_since(place.folder, place.main) if n in numbers]
    kept = _own(place, _left_to_giver(place, {*given} - {*late}, late))
    lead = group["lead"] if group["lead"] in numbers else numbers[0]
    section = transfer_section.Section(tuple(numbers), tuple(kept), tuple(held), lock.machine(), group["at"])
    write_section(place, lead, section, group["note"])
    return {**group, "issues": numbers, "lead": lead, "state": transfers.GIVEN}


def settle_groups(place: Place) -> list[str]:
    """渡した組を進められるだけ進め、進められなかった理由を返す。閉じた Issue の渡した印は消す。`transfers.changing` の中で呼ぶ。"""
    closed = {f["issue"] for f in place.entry[FACTS] if f.get("closed")} if place.entry is not None else set()
    groups = transfers.drop_issues(transfers.read_groups(place.runs), closed)
    given, failed = set(transfers.group_by_issue(groups)), []
    for at, group in enumerate(groups):
        if group["state"] != transfers.STOPPING or not group["issues"]:
            continue
        try:
            groups[at] = _settle_one(place, group, given)
        except (*FAILURES, Unsettled) as exc:
            failed.append(f"{type(exc).__name__}: {exc}")
    transfers.write_groups(place.runs, groups)
    return failed


def settle_all(place: Place) -> list[str]:
    """計画の周が、渡した組を進める。コマンドが書き換えている最中なら、次の周に任せる。"""
    try:
        with transfers.changing(place.runs):
            return settle_groups(place)
    except durable_locks.StoreInUse as exc:
        return [str(exc)]


def unpushed(place: Place, numbers: Sequence[int]) -> list[int]:
    """`ndf run` の作業場所に、リモートに無い作業（未コミットの変更か push していないコミット）が残る Issue。先は作り直す。"""
    left = {n: data for n, data in place.records(numbers).items() if data.get("status") not in FINISHED and data.get("worktree")}
    trees = {n: Path(data["worktree"]) for n, data in left.items()}
    return [n for n, tree in trees.items() if tree.is_dir() and _left_behind(git.Git(tree), left[n])]  # noqa: NDF201 上限: 一度に渡す Issue の数まで


def _left_behind(g: git.Git, data: Mapping[str, Any]) -> bool:
    """作業場所 `g` にリモートに無い作業が残るか。確かめられなければ残るとみなす（渡した後なので、渡すのは止めない）。"""
    refs = [f"refs/remotes/{data['remote']}/{name}" for name in (data["base"], data["branch"])]
    try:
        known = [f"^{ref}" for ref in refs if g.has_ref(ref)]
        return bool(g.run("status", "--porcelain").strip()) or g.run("rev-list", "--count", "HEAD", *known).strip() != "0"
    except git.GitError:  # noqa: NDF401 外部コマンド: 確かめられないことは、残るとして番号で返す
        return True
