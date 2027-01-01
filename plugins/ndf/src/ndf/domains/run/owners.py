"""Issue の受け持ち: 1 つの Issue を、始めてから閉じるまで 1 つの計画だけが進める（#7877）。

受け持ちは Issue ごとの隠れた git ref `refs/ndf/owner/<番号>`、計画の生存は計画ごとの `refs/ndf/plan/<識別値>` に置く。
ロック（`lock`）は「今、実行中か」だけを示し、止まっている間・人の回答を待つ間も続く受け持ちとは分ける。

- 始める: 受け持ちが無いことを条件に書く。同時に始めても、通るのは 1 つの計画だけである
- 続ける: 計画の生存（`Life.seen`）が途絶えるか、理由なく進まない（`Owner.idle_since`）まで、ほかの計画は動けない
- 引き継ぐ: 期限の後に、受け持ちの書き換えと前の計画の切れたロックの削除を、1 回の atomic な push で行う。ロックが残ると、
  戻った前の `ndf run` がそれを延ばして続けられるためである
- 戻る: 期限を過ぎた自分の受け持ちは、書き直せたときだけ続ける。書き直せなければ、ほかの計画が引き継いでいる
- 渡す: 人の引き渡しは、渡す側が `Owner.giving` を付け、受け取る側がそれを自分の受け持ちに書き換える（`take_issues`。#7903）
- 終わる: Issue が閉じたら消す
- 前のバージョンの計画が流しているか人へ聞いている（`old_asks`）Issue は、だれも受け持っていなくても受け持たない（#7902）

ref は公開されることがあるので、マシンの名前と識別値だけを書く。読めない形の記録は、期限の切れたものとして扱う。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.contracts import limits
from ndf.domains.run import lock, old_asks, ref_notes
from ndf.domains.run.plan_identity import Plan

PREFIX = f"refs/{ref_notes.NAMESPACE}/owner/"
PLANS = f"refs/{ref_notes.NAMESPACE}/plan/"
LIMIT = "run.owner"
_LONG_AGO = "1970-01-01T00:00:00+00:00"


@dataclass(frozen=True)
class Owner:
    """1 つの Issue の受け持ち。`plan` は受け持つ計画の識別値、`machine` は人へ見せるマシンの名前、`at` は受け持った時刻、
    `idle_since` は理由なく進まなくなった時刻（進んでいるか、理由があって待っていれば None）、`giving` は人が渡している途中か。"""

    number: int
    sha: str
    plan: str
    machine: str
    at: str
    idle_since: Optional[str] = None
    giving: bool = False


@dataclass(frozen=True)
class Life:
    """計画の生存。`seen` は、計画が動いているという最後の知らせの時刻。"""

    sha: str
    machine: str
    seen: str


class Right(Enum):
    """計画が Issue を進めてよいか。"""

    FREE = "free"  # だれも受け持っていない
    MINE = "mine"
    LAPSED = "lapsed"  # 自分の受け持ちだが期限を過ぎた。書き直せたら進めてよい
    TAKEABLE = "takeable"  # ほかの計画の受け持ちだが、引き継いでよい
    HELD = "held"


class Holder(NamedTuple):
    """ほかの計画が受け持つ（か、前のバージョンの計画が人へ聞いている）Issue の、その計画のマシンの名前と、人へ見せる 1 文。"""

    machine: str
    text: str


class OldUse(NamedTuple):
    """自分が受け持つ Issue を使っている、前のバージョンの計画のマシンの名前と、人へ聞いているか（偽なら流している）。"""

    machine: str
    asking: bool


class Claim(NamedTuple):
    """受け持ちを取った結果。`mine` が偽なら、`holder` が受け持つ計画か、`running` が今流している実行のロック。
    `took_over` は引き継いだ前の受け持ち、`took_lock` は一緒に消した前の計画の切れたロック。"""

    mine: bool
    holder: Optional[Holder] = None
    running: Optional[lock.Lock] = None
    took_over: Optional[Owner] = None
    took_lock: Optional[lock.Lock] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time_up(since: str, key: str) -> datetime:
    """時刻 `since` から、上限の設定 `key` の秒の後。"""
    return lock.instant(since) + timedelta(seconds=limits.value(LIMIT, key))


def _is_past(since: str, key: str, now: datetime) -> bool:
    return now >= _time_up(since, key)


# 人の引き渡しで、動いているほかの計画の受け持ちを取ってよいか
MayTake = Callable[[Owner], bool]


def _take_none(_owner: Owner) -> bool:
    return False


@dataclass(frozen=True)
class Book:
    """1 回で読んだ、リポジトリのロック・受け持ち（どちらも Issue の番号 → 記録）・計画の生存（識別値 → 記録）・前のバージョンの計画が
    人へ聞いている行の記録（無ければ None）。"""

    locks: Mapping[int, lock.Lock]
    owners: Mapping[int, Owner]
    plans: Mapping[str, Life]
    asks: Optional[old_asks.OldAsks] = None

    def running(self, number: int, now: datetime) -> Optional[lock.Lock]:
        """Issue `number` を今流している、期限の切れていないロック。"""
        held = self.locks.get(number)
        return None if held is None or held.expired(now) else held

    def asked_by_old(self, number: int, plan: Plan, now: datetime) -> Optional[str]:
        """Issue `number` の行を人へ聞いている、前のバージョンの計画のマシンの名前。"""
        return None if self.asks is None else self.asks.machine_asking(number, plan.machine, now)

    def old_use(self, number: int, plan: Plan, now: datetime) -> Optional[OldUse]:
        """`plan` が受け持つ Issue `number` を、マシンの名前が違う前のバージョンの計画が流しているか、人へ聞いているか。"""
        running, asking = self.running(number, now), self.asked_by_old(number, plan, now)
        if running is not None and running.plan is None and running.machine != plan.machine:
            return OldUse(running.machine, asking=False)
        return None if asking is None else OldUse(asking, asking=True)

    def holder(self, number: int, plan: Plan, now: datetime) -> Optional[Holder]:
        """`plan` が進められない Issue `number` を持つ計画。今流しているロックだけが理由なら None。"""
        owner = self.owners.get(number)
        if owner is not None:
            return Holder(owner.machine, _holding_text(owner, plan, is_running=self.running(number, now) is not None))
        asking = self.asked_by_old(number, plan, now)
        return None if asking is None else Holder(asking, f"{asking} の前のバージョンの計画が人へ聞いている")

    def is_gone(self, owner: Owner, now: datetime) -> bool:
        """受け持つ計画が止まったとみなしてよいか。生存を知らせない `ndf run` だけの実行は、受け持った時刻から数える。"""
        life = self.plans.get(owner.plan)
        return _is_past(owner.at, "seconds", now) and (life is None or _is_past(life.seen, "seconds", now))

    def right(self, number: int, plan: Plan, now: datetime) -> Right:
        """計画 `plan` が Issue `number` を進めてよいか。期限の切れていないロックのある Issue と、前のバージョンの計画が人へ聞いている
        Issue は、新しく受け持たない。"""
        owner, running, asked = self.owners.get(number), self.running(number, now), self.asked_by_old(number, plan, now) is not None
        if owner is None:
            is_free = running is None or running.held_by(plan.machine, plan.id)
            return Right.FREE if is_free and not asked else Right.HELD
        lapsed = self.is_gone(owner, now) or (owner.idle_since is not None and _is_past(owner.idle_since, "idle_seconds", now))
        if owner.plan == plan.id:
            return Right.LAPSED if lapsed else Right.MINE
        return Right.TAKEABLE if lapsed and running is None and not asked else Right.HELD

    def refusal(self, number: int, plan: Plan, now: datetime, may_take: MayTake = _take_none) -> Optional[str]:
        """`plan` が Issue `number` を人の引き渡しで受け持てない理由。受け持てれば None。ほかの計画が流している Issue は、いつも受け持てない。"""
        running, owner = self.running(number, now), self.owners.get(number)
        if running is not None and not running.held_by(plan.machine, plan.id):
            return f"{running.machine} が流している（ロックの期限 {running.expires}）"
        if self.right(number, plan, now) is not Right.HELD or (owner is not None and may_take(owner)):
            return None
        holder = self.holder(number, plan, now)
        return None if holder is None else holder.text


# --- 読む -----------------------------------------------------------------------------------


def _parse(text: str) -> dict[str, Any]:
    found = json.loads(text.partition("\n")[2])
    if not isinstance(found, dict):
        raise ValueError("記録がオブジェクトでない")
    return found


def _parse_owner(number: int, note: ref_notes.Note) -> Owner:
    try:
        got = _parse(note.text)
        for at in (got["at"], got["idle_since"]):
            if at is not None:
                lock.instant(at)
        return Owner(number, note.sha, str(got["plan"]), str(got["machine"]), str(got["at"]), got["idle_since"], got["giving"] is True)
    except (ValueError, KeyError, TypeError):
        return Owner(number, note.sha, "", "?", _LONG_AGO)


def _parse_life(note: ref_notes.Note) -> Life:
    try:
        got = _parse(note.text)
        lock.instant(got["seen"])
        return Life(note.sha, str(got["machine"]), got["seen"])
    except (ValueError, KeyError, TypeError):
        return Life(note.sha, "?", _LONG_AGO)


def read_owners(g: git.Git, remote: str) -> Book:
    """ロック・受け持ち・計画の生存・前のバージョンの質問の記録を、リモートへの 1 回の要求で読む。読めなければ `LockError`。"""
    try:
        notes = ref_notes.fetch_all(g, remote, [lock.PREFIX, PREFIX, PLANS, old_asks.REF])
    except ref_notes.NoteError as exc:
        raise lock.LockError(f"受け持ちを読めない: {exc}") from exc
    return Book(
        lock.issue_locks(notes[lock.PREFIX]),
        {int(name): _parse_owner(int(name), note) for name, note in notes[PREFIX].items() if name.isdigit()},
        {name: _parse_life(note) for name, note in notes[PLANS].items()},
        old_asks.parse_asks(notes[old_asks.REF].get("")),
    )


# --- 書く -----------------------------------------------------------------------------------


def _commit(g: git.Git, title: str, body: Mapping[str, Any]) -> str:
    return ref_notes.commit_note(g, f"{ref_notes.NAMESPACE} {title}\n{json.dumps(body)}", None)


def _with_commit(g: git.Git, owner: Owner) -> Owner:
    """`owner` の中身を書いたコミットを作り、それを指す受け持ちを返す。"""
    body = {k: getattr(owner, k) for k in ("plan", "machine", "at", "idle_since", "giving")}
    return replace(owner, sha=_commit(g, f"owner #{owner.number}", body))


def _owner_change(new: Owner, expect: str) -> ref_notes.Change:
    return ref_notes.Change(f"{PREFIX}{new.number}", new.sha, expect)


def _deletion(number: int, sha: str) -> ref_notes.Change:
    return ref_notes.Change(f"{PREFIX}{number}", "", sha)


def _lock_deletion(held: lock.Lock) -> ref_notes.Change:
    return ref_notes.Change(lock.lock_ref(held.number), "", held.sha)


def _push_output(done: git.Completed) -> str:
    return (done.stderr or done.stdout).strip() or f"終了コード {done.returncode}"


def claim_issue(g: git.Git, remote: str, number: int, plan: Plan, now: Optional[datetime] = None) -> Claim:
    """Issue `number` を計画 `plan` が受け持つ。だれも受け持っていなければ取り、期限を過ぎていれば引き継ぐ。
    書き込みが断られた後の読み直しは上限の設定の回数まで行い、それでも書けなければ `LockError`。"""
    return lock.retrying_store()(_try_claim, g, remote, number, plan, now or _now())


def _try_claim(g: git.Git, remote: str, number: int, plan: Plan, now: datetime) -> Claim:
    book = read_owners(g, remote)
    right, owner, held = book.right(number, plan, now), book.owners.get(number), book.locks.get(number)
    if right in (Right.MINE, Right.HELD):
        return _claim_left(book, number, right, plan, now)
    taking = right is Right.TAKEABLE
    # 期限を過ぎた自分の分は、止まった工程を終えるまで時計（`idle_since`）を戻さない
    fresh = replace(owner, at=lock.iso(now)) if owner is not None and not taking else Owner(number, "", *plan, lock.iso(now))
    new = _with_commit(g, fresh)
    changes = [_owner_change(new, "" if owner is None else owner.sha)]
    if taking and held is not None:
        changes.append(_lock_deletion(held))
    done = ref_notes.push_changes(g, remote, changes, atomic=len(changes) > 1)
    if done.returncode == 0:
        return Claim(True, took_over=owner if taking else None, took_lock=held if taking else None)
    after = read_owners(g, remote)
    right = after.right(number, plan, now)
    if right not in (Right.MINE, Right.HELD):  # ほかの計画に負けたのでなく、書けなかった
        raise lock.LockError(f"{PREFIX}{number} を書けない（{_push_output(done)}）")
    return _claim_left(after, number, right, plan, now)


def _claim_left(book: Book, number: int, right: Right, plan: Plan, now: datetime) -> Claim:
    return Claim(True) if right is Right.MINE else Claim(False, book.holder(number, plan, now), book.running(number, now))


def reclaim_lapsed(g: git.Git, remote: str, book: Book, plan: Plan, now: datetime) -> Book:
    """計画の生存が途絶えていた間の自分の受け持ちを書き直した記録。書き直せなかったものは、読み直して引き継いだ計画のものとする。
    読み直しても書けていなければ `LockError`。"""
    lapsed = [o for o in book.owners.values() if o.plan == plan.id and book.is_gone(o, now)]
    if not lapsed:
        return book
    fresh = {o.number: _with_commit(g, replace(o, at=lock.iso(now))) for o in lapsed}
    done = ref_notes.push_changes(g, remote, [_owner_change(fresh[o.number], o.sha) for o in lapsed], atomic=False)
    if done.returncode == 0:
        return replace(book, owners={**book.owners, **fresh})
    after = read_owners(g, remote)
    if any(o.plan == plan.id and after.is_gone(o, now) for o in after.owners.values()):
        raise lock.LockError(f"途絶えていた間の受け持ちを書き直せない（{_push_output(done)}）")
    return after


def set_idle(g: git.Git, remote: str, owner: Owner, since: Optional[str]) -> bool:
    """理由なく進まなくなった時刻を書く（None なら消す）。読んだ後にほかの計画が引き継いでいれば偽。"""
    change = _owner_change(_with_commit(g, replace(owner, idle_since=since)), owner.sha)
    return ref_notes.push_changes(g, remote, [change], atomic=False).returncode == 0


class Taking(NamedTuple):
    """人の引き渡しでの受け持ち方: 受け持つ計画・渡している途中にするか・動いているほかの計画から取ってよいか・受け持てない Issue が
    混ざっても残りを書くか。"""

    plan: Plan
    giving: bool = False
    may_take: MayTake = _take_none
    partly: bool = False


def take_issues(g: git.Git, remote: str, numbers: Collection[int], taking: Taking) -> dict[int, str]:
    """`numbers` をまとめて `taking` のとおりに受け持ち、受け持てない Issue → 理由を返す。1 件でもあれば、`partly` でない限り何も書かない。
    書き込みは全部が通るか、1 つも通らない。断られた後の読み直しは上限の設定の回数まで行い、それでも書けなければ `LockError`。"""
    return lock.retrying_store()(_try_take_issues, g, remote, numbers, taking)


def _try_take_issues(g: git.Git, remote: str, numbers: Collection[int], taking: Taking) -> dict[int, str]:
    book, now = read_owners(g, remote), _now()
    refused = {n: why for n in numbers if (why := book.refusal(n, taking.plan, now, taking.may_take)) is not None}
    if refused and not taking.partly:
        return refused
    changes = [change for n in numbers if n not in refused for change in _taking_changes(g, book, n, taking, now)]
    done = ref_notes.push_changes(g, remote, changes, atomic=True) if changes else None
    if done is not None and done.returncode != 0:
        raise lock.LockError(f"受け持ちを書き換えられない（{_push_output(done)}）")
    return refused


def _taking_changes(g: git.Git, book: Book, number: int, taking: Taking, now: datetime) -> list[ref_notes.Change]:
    """Issue `number` を `taking` のとおりに受け持つ書き込み。もうそのとおりなら空。ほかの計画から取るときは、その切れたロックも消す（I4）。"""
    owner, held, plan, giving = book.owners.get(number), book.locks.get(number), taking.plan, taking.giving
    if owner is None or owner.plan != plan.id:
        new = Owner(number, "", *plan, lock.iso(now), giving=giving)
    elif owner.giving != giving or book.is_gone(owner, now):
        new = replace(owner, at=lock.iso(now), idle_since=None if giving else owner.idle_since, giving=giving)
    else:
        return []
    change = _owner_change(_with_commit(g, new), "" if owner is None else owner.sha)
    is_left = owner is not None and owner.plan != plan.id and held is not None and not held.held_by(plan.machine, plan.id)
    return [change, _lock_deletion(held)] if is_left and held is not None else [change]


def release(g: git.Git, remote: str, held: lock.Lock) -> bool:
    """自分の実行のロック `held` を外し、同じ計画がその Issue を受け持っていれば、受け持ちも一緒に消す。ロックを外せなければ偽。
    読むときの失敗（同じ clone で並行する `git fetch` との参照のぶつかりなど）は、上限の設定の回数までやり直す。"""
    owner = lock.retrying_store()(read_owners, g, remote).owners.get(held.number)
    owned = [_deletion(owner.number, owner.sha)] if owner is not None and owner.plan == held.plan else []
    return ref_notes.push_changes(g, remote, [_lock_deletion(held), *owned], atomic=False).returncode == 0


def drop_owners(g: git.Git, remote: str, owners: Sequence[Owner]) -> bool:
    """受け持ち `owners` を消す。読んだ後に書き換わったものは残し、偽を返す。"""
    changes = [_deletion(o.number, o.sha) for o in owners]
    return not changes or ref_notes.push_changes(g, remote, changes, atomic=False).returncode == 0


def tell_alive(g: git.Git, remote: str, book: Book, plan: Plan, now: datetime) -> None:
    """計画が動いていることを知らせる。前の知らせから間隔の秒がたっていなければ何もしない。書けなければ `LockError`。"""
    before = book.plans.get(plan.id)
    if before is not None and not _is_past(before.seen, "interval", now):
        return
    sha = _commit(g, f"plan {plan.id}", {"machine": plan.machine, "seen": lock.iso(now)})
    done = ref_notes.push_note(g, remote, f"{PLANS}{plan.id}", sha, "" if before is None else before.sha)
    if done.returncode != 0:
        raise lock.LockError(f"計画が動いていることを知らせられない（{_push_output(done)}）")


def drop_plans(g: git.Git, remote: str, book: Book, plan: Plan, dropped: Collection[int], now: datetime) -> None:
    """受け持ちが 1 つも無く、止まってから期限を過ぎた、ほかの計画の生存を消す。`dropped` は消し終えた受け持ち。消せなければ次の周でやり直す。"""
    used = {plan.id, *(o.plan for o in book.owners.values() if o.number not in dropped)}
    changes = [
        ref_notes.Change(f"{PLANS}{name}", "", life.sha)
        for name, life in book.plans.items()
        if name not in used and _is_past(life.seen, "seconds", now)
    ]
    if changes:
        ref_notes.push_changes(g, remote, changes, atomic=False)


def drop_old_asks(g: git.Git, remote: str, book: Book, now: datetime) -> None:
    """前のバージョンの計画が人へ聞いている行の記録を、期限内の行が無くなれば消す。消せなければ次の周でやり直す。"""
    if book.asks is not None and book.asks.is_over(now):
        ref_notes.push_note(g, remote, old_asks.REF, "", book.asks.sha)


# --- 人が読む文 -----------------------------------------------------------------------------


def held_text(machine: str) -> str:
    """ほかの計画が受け持っているので進めないことの 1 文。"""
    return f"{machine} の計画が受け持っている"


def _clock(at: datetime) -> str:
    return f"{at.astimezone(timezone.utc):%H:%M} UTC"


def _holding_text(owner: Owner, me: Plan, is_running: bool) -> str:
    """`held_text` に、マシンの名前が自分と同じなら識別値の先頭 4 桁を、理由なく止まっていれば引き継げる時刻を添えた文。"""
    text = held_text(f"{owner.machine}（識別値 {owner.plan[:4]}）" if owner.machine == me.machine else owner.machine)
    if owner.idle_since is None or is_running:
        return text
    since, until = lock.instant(owner.idle_since), _time_up(owner.idle_since, "idle_seconds")
    return f"{text}（{_clock(since)} から進んでいない。{_clock(until)} の後に引き継げる）"


def old_use_text(use: OldUse, name: str) -> str:
    """自分が受け持つ Issue `name` を前のバージョンの計画が使っていることを知らせ、更新を促す文。"""
    doing = "聞いている" if use.asking else "流している"
    return f"{use.machine} の前のバージョンの計画が {name} を{doing}。{use.machine} の NDF を更新する"


def taken_text(old: Owner, plan: Plan) -> str:
    """引き継いだことを Issue の本文に書くセクション（ロックの取り直しと同じ見出し）。"""
    why = "止まった" if old.idle_since is None else f"止まったか、{old.idle_since} から進んでいない"
    return (
        f"{lock.TOOK_OVER}\n\n"
        f"- 前に受け持っていた計画のマシン: {old.machine}（受け持った時刻 {old.at}）\n"
        f"- 引き継いだマシン: {plan.machine}\n"
        f"- 前の計画が{why}ので引き継いだ。push 済みのブランチがあればそこから続ける\n"
    )
