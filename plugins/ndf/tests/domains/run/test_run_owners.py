"""Issue の受け持ち（#7877）: 始めてから閉じるまで 1 つの計画だけが進め、期限の後に引き継げるのも 1 つだけである。

保存先は bare のリポジトリ（GitHub の代わり）で、計画はそれぞれの clone と識別値で表す。時刻は渡し、実時間は待たない。"""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from ndf.adapters import git as git_adapter
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.run import lock, old_asks, owners, plan_identity, ref_notes
from ndf.domains.run.owners import Right
from ndf.domains.run.plan_identity import Plan

from .conftest import git

T0 = datetime(2026, 12, 14, tzinfo=timezone.utc)
SILENT = timedelta(seconds=limits.value(owners.LIMIT, "seconds"))
IDLE = timedelta(seconds=limits.value(owners.LIMIT, "idle_seconds"))
INTERVAL = timedelta(seconds=limits.value(owners.LIMIT, "interval"))
SECOND = timedelta(seconds=1)
A, B, C = Plan("aaaa", "pc-a"), Plan("bbbb", "pc-b"), Plan("cccc", "pc-c")


def _clone(repo: Path, name: str) -> git_adapter.Git:
    other = repo.parent / name
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(other))
    return git_adapter.Git(other)


@pytest.fixture
def a(repo: Path) -> git_adapter.Git:
    return git_adapter.Git(repo)


@pytest.fixture
def b(repo: Path) -> git_adapter.Git:
    return _clone(repo, "b")


def _alive(g: git_adapter.Git, plan: Plan, now: datetime) -> None:
    owners.tell_alive(g, "origin", owners.read_owners(g, "origin"), plan, now)


def _race(clones: dict[Plan, git_adapter.Git], now: datetime) -> dict[Plan, owners.Claim]:
    met, got = threading.Barrier(len(clones), timeout=10), {}

    def take(plan: Plan) -> None:
        met.wait()
        got[plan] = owners.claim_issue(clones[plan], "origin", 7, plan, now)

    threads = [threading.Thread(target=take, args=(p,)) for p in clones]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return got


def test_2_つの計画が同時に始めても_受け持つのは_1_つだけで_負けた側は受け持つマシンを知る(a: git_adapter.Git, b: git_adapter.Git) -> None:
    got = _race({A: a, B: b}, T0)
    (winner,) = [p for p, claim in got.items() if claim.mine]
    lost = got[B if winner == A else A]
    assert lost.holder is not None and lost.holder.machine == winner.machine
    assert owners.read_owners(b, "origin").owners[7].plan == winner.id


def test_ロックが切れても_計画が動いていることを知らせている間は_ほかの計画が始められない(a: git_adapter.Git, b: git_adapter.Git) -> None:
    now = T0 + SILENT * 4  # 承認を待って 2 時間
    assert owners.claim_issue(a, "origin", 7, A, T0).mine
    lock.take_lock(a, "origin", 7, A.machine, T0, mark=lock.Mark(plan=A.id))
    _alive(a, A, now - SECOND)
    assert lock.read_locks(b, "origin")[7].expired(now)
    got = owners.claim_issue(b, "origin", 7, B, now)
    assert not got.mine and got.holder is not None and got.holder.machine == "pc-a"


@pytest.mark.parametrize(("late", "mine"), [(-SECOND, False), (timedelta(0), True)])
def test_計画の知らせが途絶えて_30_分で_ほかの計画が引き継げる(a: git_adapter.Git, b: git_adapter.Git, late: timedelta, mine: bool) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    _alive(a, A, T0 + SILENT)
    got = owners.claim_issue(b, "origin", 7, B, T0 + SILENT * 2 + late)
    assert (got.mine, got.took_over is not None) == (mine, mine)


def test_止まった計画の_Issue_を同時に引き継いでも_1_つの計画だけが続ける(repo: Path, a: git_adapter.Git, b: git_adapter.Git) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    got = _race({B: b, C: _clone(repo, "c")}, T0 + SILENT)
    assert sorted(claim.mine for claim in got.values()) == [False, True]


def test_生存を知らせない_ndf_run_だけの実行も_期限の切れていないロックがある間は引き継がれない(
    a: git_adapter.Git, b: git_adapter.Git
) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    lock.take_lock(a, "origin", 7, A.machine, T0 + SILENT - SECOND, mark=lock.Mark(plan=A.id))
    got = owners.claim_issue(b, "origin", 7, B, T0 + SILENT)
    assert not got.mine and got.running is not None


def test_引き継ぐと前の計画の切れたロックも消え_戻った前の実行は延ばして続けられない(a: git_adapter.Git, b: git_adapter.Git) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    old = lock.take_lock(a, "origin", 7, A.machine, T0, mark=lock.Mark(plan=A.id)).lock
    assert old is not None
    got = owners.claim_issue(b, "origin", 7, B, T0 + SILENT)
    assert got.took_lock == old and lock.read_locks(b, "origin") == {}
    assert lock.renew(a, "origin", old, T0 + SILENT) is None
    back = owners.claim_issue(a, "origin", 7, A, T0 + SILENT + SECOND)
    assert not back.mine and back.holder is not None and back.holder.machine == B.machine


def test_atomic_な_push_は_1_つでも断られると_受け持ちもロックも変えない(a: git_adapter.Git) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    lock.take_lock(a, "origin", 7, A.machine, T0, mark=lock.Mark(plan=A.id))
    before = owners.read_owners(a, "origin")
    stale = "0" * 39 + "1"
    done = ref_notes.push_changes(
        a,
        "origin",
        [
            ref_notes.Change(f"{owners.PREFIX}7", "", before.owners[7].sha),
            ref_notes.Change(lock.lock_ref(7), "", stale),
        ],
        atomic=True,
    )
    assert done.returncode != 0 and owners.read_owners(a, "origin") == before


@pytest.mark.parametrize(("late", "mine"), [(-SECOND, False), (timedelta(0), True)])
def test_理由なく_2_時間進まない_Issue_は_計画が動いていても引き継げる(
    a: git_adapter.Git, b: git_adapter.Git, late: timedelta, mine: bool
) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    assert owners.set_idle(a, "origin", owners.read_owners(a, "origin").owners[7], lock.iso(T0))
    now = T0 + IDLE + late
    _alive(a, A, now)
    assert owners.claim_issue(b, "origin", 7, B, now).mine is mine


def test_続けられずに期限を過ぎた自分の_Issue_は_書き直せば続けられるが_時計は戻らない(a: git_adapter.Git) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    owners.set_idle(a, "origin", owners.read_owners(a, "origin").owners[7], lock.iso(T0))
    now = T0 + IDLE
    assert owners.read_owners(a, "origin").right(7, A, now) is Right.LAPSED
    got = owners.claim_issue(a, "origin", 7, A, now)
    kept = owners.read_owners(a, "origin").owners[7]
    assert got.mine and got.took_over is None
    assert (kept.at, kept.idle_since) == (lock.iso(now), lock.iso(T0))


def test_止まっていた計画が戻ると_引き継がれていない分は書き直し_引き継がれた分は相手のものとして読む(
    a: git_adapter.Git, b: git_adapter.Git
) -> None:
    for number in (7, 8):
        owners.claim_issue(a, "origin", number, A, T0)
    now = T0 + SILENT
    before = owners.read_owners(a, "origin")
    owners.claim_issue(b, "origin", 8, B, now)
    book = owners.reclaim_lapsed(a, "origin", before, A, now)  # 読んだ後に引き継がれた
    assert (book.right(7, A, now), book.right(8, A, now)) == (Right.MINE, Right.HELD)


def test_受け持ちの無い_Issue_をほかの実行が流していれば_始めない(a: git_adapter.Git, b: git_adapter.Git) -> None:
    lock.take_lock(a, "origin", 7, A.machine, T0)  # 前のバージョンの ndf run
    got = owners.claim_issue(b, "origin", 7, B, T0)
    assert not got.mine and got.running is not None and got.running.machine == "pc-a"


def test_同じマシンの_2_つの計画は_互いのロックを自分のものとみなさない(a: git_adapter.Git, b: git_adapter.Git) -> None:
    one, two = Plan("one", "pc"), Plan("two", "pc")
    owners.claim_issue(a, "origin", 7, one, T0)
    lock.take_lock(a, "origin", 7, "pc", T0, mark=lock.Mark(plan=one.id))
    held = lock.read_locks(b, "origin")
    assert set(lock.running_elsewhere(held, "pc", T0, plan=two.id)) == {7}
    assert lock.running_elsewhere(held, "pc", T0, plan=one.id) == {}
    assert lock.take_lock(b, "origin", 7, "pc", T0, mark=lock.Mark(plan=two.id)).lock is None
    assert not owners.claim_issue(b, "origin", 7, two, T0).mine


def test_閉じた後に実行を終えると_受け持ちもロックと一緒に消え_ほかの計画の受け持ちは消えない(a: git_adapter.Git) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    held = lock.take_lock(a, "origin", 7, A.machine, T0, mark=lock.Mark(plan=A.id)).lock
    assert held is not None and owners.release(a, "origin", held)
    left = owners.read_owners(a, "origin")
    assert (left.owners, left.locks) == ({}, {})
    owners.claim_issue(a, "origin", 7, A, T0)
    other = lock.take_lock(a, "origin", 7, A.machine, T0, mark=lock.Mark(plan=A.id)).lock
    owners.claim_issue(a, "origin", 7, B, T0 + SILENT * 2)
    assert other is not None and owners.release(a, "origin", other) is False  # 引き継がれてロックは消えている
    assert owners.read_owners(a, "origin").owners[7].plan == B.id


def test_読み取りが並行する_fetch_と_1_回ぶつかっても_ロックと受け持ちを外す(a: git_adapter.Git, monkeypatch: pytest.MonkeyPatch) -> None:
    owners.claim_issue(a, "origin", 7, A, T0)
    held = lock.take_lock(a, "origin", 7, A.machine, T0, mark=lock.Mark(plan=A.id)).lock
    assert held is not None
    races = ["error: cannot lock ref 'refs/ndf/lock/3': is at 495d377 but expected 03c4508"]

    def raced(args: list[str], cwd: Path) -> git_adapter.Completed:
        return git_adapter.Completed(1, "", races.pop()) if args[0] == "fetch" and races else a.runner(args, cwd)

    monkeypatch.setattr(git_adapter, "FETCH_RETRY_SECONDS", 0)
    assert owners.release(replace(a, runner=raced), "origin", held)
    left = owners.read_owners(a, "origin")
    assert (races, left.owners, left.locks) == ([], {}, {})


def test_計画が動いている知らせは_間隔の秒ごとに_1_回だけ書く(a: git_adapter.Git) -> None:
    _alive(a, A, T0)
    _alive(a, A, T0 + INTERVAL - SECOND)
    assert owners.read_owners(a, "origin").plans[A.id].seen == lock.iso(T0)
    _alive(a, A, T0 + INTERVAL)
    assert owners.read_owners(a, "origin").plans[A.id].seen == lock.iso(T0 + INTERVAL)


def test_使われなくなった計画の記録だけを片付ける(a: git_adapter.Git) -> None:
    for plan in (A, B, C):
        _alive(a, plan, T0)
    owners.claim_issue(a, "origin", 7, B, T0)
    now = T0 + SILENT
    owners.drop_plans(a, "origin", owners.read_owners(a, "origin"), A, [], now)
    assert set(owners.read_owners(a, "origin").plans) == {A.id, B.id}  # 自分のと、受け持ちが残る計画のは残す


@pytest.mark.parametrize(
    ("rows", "mine"),
    [
        ('{"7:ab": ["x", "pc-old", "2026-12-14T00:10:00+00:00"]}', False),
        ('{"8:ab": ["x", "pc-old", "2026-12-14T00:10:00+00:00"]}', True),
        ('{"7:ab": ["x", "pc-old", "2026-12-14T00:00:00+00:00"]}', True),
        ('{"7:ab": ["x", "pc-a", "2026-12-14T00:10:00+00:00"]}', True),
        ("壊れた", True),
        ('{"7:ab": "x"}', True),
    ],
)
def test_前のバージョンの計画が人へ聞いている_Issue_だけは_受け持たない(a: git_adapter.Git, rows: str, mine: bool) -> None:
    sha = ref_notes.commit_note(a, f"ndf asks x\n{rows}", None)
    assert ref_notes.push_note(a, "origin", old_asks.REF, sha, "").returncode == 0
    assert owners.claim_issue(a, "origin", 7, A, T0).mine is mine


@pytest.mark.parametrize("text", ["壊れた", '{"plan": 1}', "[]"])
def test_読めない受け持ちは_期限の切れたものとして取り直せる(a: git_adapter.Git, text: str) -> None:
    sha = ref_notes.commit_note(a, f"壊れた記録\n{text}", None)
    assert ref_notes.push_note(a, "origin", f"{owners.PREFIX}7", sha, "").returncode == 0
    assert owners.claim_issue(a, "origin", 7, A, T0).mine
    assert owners.read_owners(a, "origin").owners[7].plan == A.id


def test_渡している途中の_Issue_だけを受け取れ_理由なく進まない時計は渡すと止まる(
    a: git_adapter.Git, b: git_adapter.Git, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in (7, 8):
        owners.claim_issue(a, "origin", number, A, T0)
        owners.set_idle(a, "origin", owners.read_owners(a, "origin").owners[number], lock.iso(T0))
    _alive(a, A, T0 + IDLE)
    monkeypatch.setattr(owners, "_now", lambda: T0 + IDLE - SECOND)  # 8 は、まだ引き継げない
    assert owners.take_issues(a, "origin", [7], owners.Taking(A, giving=True)) == {}
    assert owners.read_owners(b, "origin").right(7, B, T0 + IDLE) is Right.HELD
    assert list(owners.take_issues(b, "origin", [7, 8], owners.Taking(B, may_take=lambda o: o.giving))) == [8]
    assert owners.read_owners(b, "origin").owners[7].plan == A.id
    assert list(owners.take_issues(b, "origin", [7, 8], owners.Taking(B, may_take=lambda o: o.giving, partly=True))) == [8]
    found = owners.read_owners(a, "origin").owners[7]
    assert (found.plan, found.giving) == (B.id, False)


def test_人が取り戻すと_受け取った計画の切れたロックも消え_流している間は取れない(a: git_adapter.Git, b: git_adapter.Git) -> None:
    now = datetime.now(timezone.utc)
    owners.claim_issue(b, "origin", 7, B, now)
    held = lock.take_lock(b, "origin", 7, B.machine, now, lock.Mark(plan=B.id)).lock
    assert held is not None
    assert "ロックの期限" in owners.take_issues(a, "origin", [7], owners.Taking(A, may_take=lambda _o: True))[7]
    lock.renew(b, "origin", held, now - timedelta(days=1))
    assert owners.take_issues(a, "origin", [7], owners.Taking(A, may_take=lambda _o: True)) == {}
    book = owners.read_owners(a, "origin")
    assert (book.owners[7].plan, book.locks) == (A.id, {})


def test_書けないのがほかの計画に負けたためでなければ_理由を出して止まる(a: git_adapter.Git, monkeypatch: pytest.MonkeyPatch) -> None:
    refused = git_adapter.Completed(1, "", "remote: 権限が無い")
    monkeypatch.setattr(ref_notes, "push_changes", lambda *_a, **_k: refused)
    with pytest.raises(lock.LockError, match="権限が無い"):
        owners.claim_issue(a, "origin", 7, A, T0)


# --- 計画の識別値 --------------------------------------------------------------------------


def test_同じマシンでも_clone_か保存先が違えば別の計画で_同じなら起動し直しても同じ計画(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    first = plan_identity.current(one)
    assert plan_identity.current(one) == first
    assert plan_identity.current(two).id != first.id
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "other"))
    again = plan_identity.current(one)
    assert again.id != first.id and again.machine == first.machine


def test_識別値は手元のパスを含まず_保存先の_UUID_から決まる(tmp_path: Path) -> None:
    me = plan_identity.current(tmp_path / "one")
    kept = json.loads((places.resolve("ndf-queue", tmp_path / "one") / plan_identity.FILE).read_text(encoding="utf-8"))
    assert str(tmp_path) not in me.id and kept[plan_identity.KEY] not in me.id


def test_識別値がまだ無いと読んだ直後に別の流れが作っても_それを消さず_同じ計画になる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, read, others = tmp_path / "one", plan_identity.read_json, []

    def read_then_lose(path: Path) -> object:
        found = read(path)
        if not others:  # 初めの読みの直後に、別の流れが先に作り終える
            monkeypatch.setattr(plan_identity, "read_json", read)
            others.append(plan_identity.current(main))
        return found

    monkeypatch.setattr(plan_identity, "read_json", read_then_lose)
    assert plan_identity.current(main) == others[0]
    assert plan_identity.current(main) == others[0]


def test_壊れた識別値のファイルは作り直し_次からも同じ計画になる(tmp_path: Path) -> None:
    main = tmp_path / "one"
    (places.prepare("ndf-queue", main) / plan_identity.FILE).write_text("{", encoding="utf-8")
    assert plan_identity.current(main) == plan_identity.current(main)
