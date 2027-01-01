"""受け持ちと計画の生存を読み書きする外の口（`world.World` が継ぐ `OwnerOps`。#7877）。計画の項目への写し方は `owned` が決める。"""

from __future__ import annotations

import sys
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.domains.queue.own_locks import is_issue_closed
from ndf.domains.run import lock, owners, plan_identity, report, transfers


class Shared(NamedTuple):
    """読んだ受け持ち。`elsewhere` はこの計画が進められない Issue → それを持つ計画、`mine` はこの計画が受け持つ Issue、`lapsed` はそのうち
    期限を過ぎて書き直すまで進められない Issue、`old` はそのうち前のバージョンの計画が使っている Issue → その計画。"""

    elsewhere: Mapping[int, owners.Holder]
    mine: Collection[int] = frozenset()
    lapsed: Collection[int] = frozenset()
    old: Mapping[int, owners.OldUse] = {}


class Taken(NamedTuple):
    """人へ出す前に受け持ちを取った結果。取れず、だれが持つかも分からなければ `holder` は None。"""

    mine: bool
    holder: Optional[owners.Holder] = None


def not_owned_reason(main_dir: Path, number: int) -> Optional[str]:
    """Issue `number` をこの計画が受け持てず、確かめを流さない・人へ問わない理由。受け持てたら None（#7877）。
    渡した Issue は、受け取った計画が止まっていても引き継がない（#7903）。"""
    if number in transfers.group_by_issue(transfers.groups_at(str(main_dir))):
        return transfers.WHY
    g = git.Git(main_dir)
    try:
        claimed = owners.claim_issue(g, g.remote(), number, plan_identity.current(main_dir))
    except (git.GitError, lock.LockError) as exc:
        return f"どの計画が受け持つかを確かめられない: {exc}"
    if claimed.mine:
        return None
    if claimed.holder is not None:
        return claimed.holder.text
    return owners.held_text("ほかのマシン" if claimed.running is None else claimed.running.machine)


def got_past(times: Sequence[Mapping[str, Any]], since: str) -> bool:
    """`ndf run` の工程の記録 `times` が、時刻 `since` に止まっていた工程を終えたか。流し直しただけでは進んだとみなさない。
    止まった工程が記録に無ければ、その後にどれかの工程を終えたかで決める。"""
    stopped = lock.instant(since)
    before = [t for t in times if lock.instant(t["start"]) <= stopped]
    step = before[-1]["step"] if before and not before[-1]["ok"] else None
    after = [t for t in times if t["ok"] and t["end"] is not None and lock.instant(t["end"]) > stopped]
    return any(step in (None, t["step"]) for t in after)


class OwnerOps:
    """外の口（`world.World`）のうち、受け持ちと計画の生存を読み書きする口。`World` が継ぐ。"""

    # リポジトリごとの、この周に読んだ記録（`own_locks` も使い、周の読み取りを 1 回にする）
    _books: dict[str, owners.Book]

    def owners(self: Any, main: str) -> Shared:
        """受け持ちを読み、計画が止まっていた間に期限を過ぎた自分の分を書き直す。"""
        self._books.pop(main, None)
        g, me, now = self._git(main), plan_identity.current(Path(main)), datetime.now(timezone.utc)
        remote = g.remote()
        book = self._books[main] = owners.reclaim_lapsed(g, remote, owners.read_owners(g, remote), me, now)
        known = {*book.owners, *(row.number for row in (book.asks.rows if book.asks is not None else ()))}
        rights = {number: book.right(number, me, now) for number in known}
        held = {n: book.holder(n, me, now) for n, right in rights.items() if right is owners.Right.HELD}
        mine = {n for n, right in rights.items() if right in (owners.Right.MINE, owners.Right.LAPSED)}
        used = {n: book.old_use(n, me, now) for n in mine}
        return Shared(
            {n: holder for n, holder in held.items() if holder is not None},
            mine,
            {n for n in mine if rights[n] is owners.Right.LAPSED},
            {n: use for n, use in used.items() if use is not None},
        )

    def tend_owners(self: Any, main: str, idle: Collection[int], running: Collection[int]) -> None:
        """計画が動いていることを知らせ、理由なく進まない Issue `idle` の時計を始め、進んだ（`running` は止まった工程を終えた）ものの時計を消し、
        閉じた Issue の受け持ちと、期限内の行が無い前のバージョンの質問の記録を消す。この周に記録を読めていなければ何もしない。"""
        book = self._books.pop(main, None)
        if book is None:
            return
        g, me, now = self._git(main), plan_identity.current(Path(main)), datetime.now(timezone.utc)
        remote = g.remote()
        owners.tell_alive(g, remote, book, me, now)
        owners.drop_old_asks(g, remote, book, now)
        closed = self._closed_owners(main, book, me, now)
        mine = [o for o in book.owners.values() if o.plan == me.id and o not in closed]
        started = [o for o in mine if o.number in idle and o.idle_since is None]
        moved = self._moved_owners(main, [o for o in mine if o.number not in idle and o.idle_since is not None], running)
        for owner in started:
            owners.set_idle(g, remote, owner, lock.iso(now))
        for owner in moved:
            owners.set_idle(g, remote, owner, None)
        if owners.drop_owners(g, remote, closed):
            owners.drop_plans(g, remote, book, me, {o.number for o in closed}, now)

    def _moved_owners(self: Any, main: str, clocked: Sequence[owners.Owner], running: Collection[int]) -> list[owners.Owner]:
        """時計の動いている受け持ち `clocked` のうち、時計を消すもの: `running` に無いか、止まった工程を終えたもの。"""
        looked = [o.number for o in clocked if o.number in running]
        times = {r["issue"]: r["times"] for r in report.issue_records(self._run_folder(main), looked)} if looked else {}
        return [o for o in clocked if o.number not in running or (o.number in times and got_past(times[o.number], str(o.idle_since)))]

    def _closed_owners(self: Any, main: str, book: owners.Book, me: plan_identity.Plan, now: datetime) -> list[owners.Owner]:
        """閉じていて動いている実行の無い Issue の受け持ちのうち、この計画のものと、止まった計画のもの。
        開いている Issue の一覧に無いものだけ、消す前に開閉を読む。"""
        found = [o for o in book.owners.values() if book.running(o.number, now) is None and (o.plan == me.id or book.is_gone(o, now))]
        if not found:
            return []
        issues = self._issues(main)
        opened = {row["number"] for row in self._open_rows(main, issues)}
        return [o for o in found if o.number not in opened and is_issue_closed(issues, o.number)]

    def take_owner(self: Any, main: str, number: int) -> Taken:
        """Issue `number` を、人へ聞くか頼む前にこの計画が受け持つ。保存先に届かなければ、知らせて取れなかったとする。"""
        g, me = self._git(main), plan_identity.current(Path(main))
        try:
            claimed = owners.claim_issue(g, g.remote(), number, me)
        except (git.GitError, lock.LockError) as exc:
            print(f"#{number} を受け持てないので、人へ何も出さない: {exc}", file=sys.stderr, flush=True)
            return Taken(False)
        if claimed.took_over is not None:
            self._note_taken(main, claimed.took_over, me)
        return Taken(claimed.mine, claimed.holder)

    def _note_taken(self: Any, main: str, old: owners.Owner, me: plan_identity.Plan) -> None:
        try:
            self._issues(main).append(old.number, owners.taken_text(old, me))
        except Exception as exc:  # noqa: BLE001 外部コマンド: 本文への記録は補助なので、書けなくても続ける
            print(f"#{old.number} を引き継いだことを本文に書けない: {exc}", file=sys.stderr, flush=True)
