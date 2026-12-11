"""置き換えの起動の席の値（`<レーンのステートマシンの ID>:<行のキー>`）。

`launch_lane`（行を始める起動・続きの起動）と `_relaunch`（返送の起動し直し）が、同じレーン・同じ行に同じ席の値を渡すことを
確かめる。`launch.replace` は差し替え、本物の子プロセスを持ち込まない。
"""

from __future__ import annotations

import pytest

from ndf.progress import lane, plan, store
from ndf.progress.lane import launch
from ndf.progress.plan import run
from plan_decls import NO_SEAT, REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

OK = {"ok": True, "detail": "起動した"}


@pytest.fixture
def seats(fake_launch_lane):
    """偽の読み取りでレーン a の作業 r1 を起動し、`replace` へ渡した席（`launch.Seat`）を順に返す関数。"""
    fake = fake_launch_lane()

    def launch_with(how, *results, cap=3):
        got = fake.launch_with(how, *results, cap=cap)
        return got, list(fake.seen["replace"])

    return launch_with


def test_a_starting_launch_takes_the_seat_of_the_lane_machine_and_the_row(seats):
    """行を始める起動は、起動の許可を通して `<レーンのステートマシンの ID>:<行のキー>` の席を席の指定なしで打つ。"""
    got, (seat,) = seats({}, OK)
    assert got == OK
    assert (seat.seat, seat.seated) == ("lane:a:r1", False)


@pytest.mark.parametrize("how", [{"resume": "s1", "seq": 3}, {"cancel": "s1"}, {"goal": "s1"}])
def test_a_continuing_launch_takes_the_same_seat_seated(seats, how):
    """続きの起動（回答の後・中止・/goal の入れ直し）は、行を始めた起動と同じ席を、席の指定付きで打つ。"""
    got, (seat,) = seats(how, OK)
    assert got == OK
    assert (seat.seat, seat.seated, seat.held) == ("lane:a:r1", True, ())


@pytest.fixture
def progress_url(root):
    """席の値と再試行の指定は DB の種類によらないので、本物の DB で確かめるのは SQLite だけにする（PostgreSQL を起動しない）。"""
    return store.default_url(root)


@pytest.fixture
def real(opened, progress_url, root, tmp_path, monkeypatch):
    """本物の DB に計画を作り、レーン a の作業 r1 を始める。`replace` は席を記録して `answers` を順に返す。"""
    seen: list[launch.Seat] = []
    answers: list[dict] = []

    def replace(repo, plan_name, lane_name, cwd, first, seat):
        seen.append(seat)
        return answers.pop(0)

    monkeypatch.setattr(launch, "replace", replace)
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: {})
    monkeypatch.setattr(launch, "installed_entry", lambda cwd: tmp_path / "bin" / "ndf")
    monkeypatch.setattr(run, "first_input", lambda conn, pid, act: "入力")
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
        view, _ = lane.read_plan(conn, pid)
        machine_id = view.lanes["a"].machine_id
        sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
    spec = {"url": progress_url, "root": str(root), "plan_id": pid, "plan": view.name, "repo": REPO, "cwd": str(tmp_path)}
    return spec, machine_id, seen, answers


def test_a_relaunch_takes_the_seat_of_the_lane_machine_and_the_row(real):
    """返送の起動し直しは、DB のレーンのステートマシンの ID と行のキーの席を、席の指定付きで打つ。"""
    spec, machine_id, seen, answers = real
    answers[:] = [OK]
    assert run._relaunch(spec, "a", "r1", "続き") == OK
    (seat,) = seen
    assert (seat.seat, seat.seated) == (f"{machine_id}:r1", True)


def test_a_relaunch_without_a_seat_retries_with_the_same_seat_unseated(real):
    """席が無いと断られた起動し直しは、同じ席の値で席の指定を外して打ち直す。"""
    spec, machine_id, seen, answers = real
    answers[:] = [NO_SEAT, OK]
    assert run._relaunch(spec, "a", "r1", "続き") == {**OK, "no_seat": True}
    first, again = seen
    assert (first.seat, first.seated) == (f"{machine_id}:r1", True)
    assert (again.seat, again.seated) == (f"{machine_id}:r1", False)


def test_a_continuing_launch_and_a_relaunch_take_the_same_seat(real):
    """同じレーン・同じ行なら、続きの起動（`launch_lane`）と起動し直し（`_relaunch`）の席の値は同じ。"""
    spec, machine_id, seen, answers = real
    answers[:] = [OK, OK]
    assert run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": "s1", "seq": 3}) == OK
    assert run._relaunch(spec, "a", "r1", "続き") == OK
    by_launch, by_relaunch = seen
    assert by_launch.seat == by_relaunch.seat == f"{machine_id}:r1"
    assert by_launch.seated is by_relaunch.seated is True


# --- 起動の許可が待機レーンを引き、`--standby` の名前を席に載せる（#5151 の Task 6。受け入れ条件 4） ---------------------------


@pytest.fixture
def standing(fake_launch_lane, monkeypatch):
    """自分の計画のレーン `names`（実行中の行を持つ）がすべて待機レーンの状態で、レーン a の作業 r1 を起動する関数。"""
    fake = fake_launch_lane()

    def launch_with(how, *results, cap, names=("w-b",)):
        lanes = tuple((name, True) for name in names)
        monkeypatch.setattr(
            run.machine,
            "lanes_of",
            lambda view, rows: run.machine.PlanLanes("plan:own", lanes, waits=tuple((n, (("approval", n),)) for n in names)),
        )
        got = fake.launch_with(how, *results, cap=cap)
        return got, list(fake.seen["replace"])

    return launch_with


def test_5151_a_starting_launch_passes_the_standby_lanes_in_the_seat(standing):
    """待機レーンは稼働中に数えない（上限 1・待機 1 でも行を始められる）。許可が数えた待機レーンの名前を席の `standby` で渡す。"""
    got, (seat,) = standing({}, OK, cap=1)
    assert got == OK
    assert (seat.seated, seat.held, seat.standby) == (False, ("w-b",), ("w-b",))


def test_5151_a_starting_launch_waits_when_the_standby_lanes_fill_the_total(standing):
    """待機 2 本と起動 1 本が残りうる数の上限（上限 1 × 2）を超える行を始める起動は `machine-total` で待ち、ハブへ打たない。"""
    got, seats = standing({}, OK, cap=1, names=("w-b", "w-c"))
    assert got["ok"] is False and got["waiting"]["reason"] == run.machine.TOTAL and seats == []


def test_5151_a_continuing_launch_passes_no_standby_and_skips_the_total(standing):
    """続きの起動は席を使い、`machine-total` の判定を通らない（待機 2 本が残りうる数の上限を超えていても打つ）。"""
    got, (seat,) = standing({"resume": "s1", "seq": 3}, OK, cap=1, names=("w-b", "w-c"))
    assert got == OK and (seat.seated, seat.standby) == (True, ())


def test_5151_a_continuing_launch_without_a_seat_passes_the_standby_lanes_without_the_total(standing):
    got, (_, retried) = standing({"resume": "s1", "seq": 3}, NO_SEAT, OK, cap=1, names=("w-b", "w-c"))
    assert got == {**OK, "no_seat": True} and (retried.seated, retried.standby) == (False, ("w-b", "w-c"))
