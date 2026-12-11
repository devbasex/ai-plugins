"""`ndf relay spawn`・`restart` の頼む側: 実行中の行を持つレーンの名前を `ndf lanes seats` で読み、要求の held に載せる（#4044）。"""

from __future__ import annotations

import io
import json
import subprocess

import pytest

from ndf.contracts import causes
from ndf.domains.relay import cli, hub, registry, seats, subcommand


class _Done:
    def __init__(self, stdout: str, code: int = 0, stderr: str = "") -> None:
        self.stdout, self.returncode, self.stderr = stdout, code, stderr


def _seats_out(names, legacy=0, standby=None):
    items = [{"name": n, "standby": (standby or {}).get(n)} for n in names]
    return json.dumps({"tool": "lanes", "status": "ok", "summary": "s", "items": items, "metrics": {"unreadable": [], "legacy": legacy}})


def test_seats_read_passes_the_listing_on_stdin_and_reads_the_names(tmp_path):
    calls = []

    def runner(*a, **k):
        calls.append(k)
        return _Done("log\n" + _seats_out(["w-a", "w-b"], legacy=0) + "\n")

    got = seats.read(5, [{"name": "w-a"}], runner=runner)
    assert got == seats.Seats(("w-a", "w-b"), "", 0)
    assert len(calls) == 1 and json.loads(calls[0]["input"]) == [{"name": "w-a"}]


def test_seats_read_keeps_only_objects_with_a_name_and_zero_names_is_an_empty_tuple(tmp_path):
    out = json.dumps({"status": "ok", "items": [{"name": "w-a"}, {"name": ""}, "w-x", {"x": 1}], "metrics": {"legacy": 0}})
    assert seats.read(5, [], runner=lambda *a, **k: _Done(out)).names == ("w-a",)
    assert seats.read(5, [], runner=lambda *a, **k: _Done(_seats_out([]))) == seats.Seats((), "", 0)


@pytest.mark.parametrize(
    "runner",
    [
        lambda *a, **k: _Done("", 2, "知らないサブコマンド: seats"),
        lambda *a, **k: _Done(json.dumps({"status": "stopped", "summary": "壊れた"})),
        lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("ndf", 5)),
        lambda *a, **k: _Done(json.dumps({"status": "ok", "items": {"name": "w-a"}, "metrics": {"legacy": 0}})),
        lambda *a, **k: _Done(_seats_out(["w-a"]), 1),
        lambda *a, **k: (_ for _ in ()).throw(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")),
    ],
)
def test_seats_read_gives_no_names_and_a_note_when_it_cannot_read(tmp_path, runner):
    got = seats.read(5, [], runner=runner)
    assert got.names is None and got.legacy is None and got.note


@pytest.mark.parametrize("legacy", [{}, {"legacy": -1}, {"legacy": "1"}, {"legacy": True}, {"legacy": 1.5}])
def test_seats_read_gives_no_legacy_count_when_it_is_not_a_count(tmp_path, legacy):
    out = json.dumps({"status": "ok", "items": [{"name": "w-a"}], "metrics": {"unreadable": [], **legacy}})
    assert seats.read(5, [], runner=lambda *a, **k: _Done(out)) == seats.Seats(("w-a",), "", None)


@pytest.mark.parametrize(("metrics", "unreadable"), [({"unreadable": ["/w:p1"]}, ("/w:p1",)), ({}, None), ({"unreadable": "x"}, None)])
def test_seats_read_keeps_the_names_and_reads_the_unreadable_plans(tmp_path, metrics, unreadable):
    """読めない計画が残っても読めた名前は使い、読めない計画（形が違えば None）を返す（PR 5137 の r5-1）。"""
    out = json.dumps({"status": "ok", "items": [{"name": "w-a"}], "metrics": {"legacy": 0, **metrics}})
    got = seats.read(5, [], runner=lambda *a, **k: _Done(out))
    assert got.names == ("w-a",) and got.unreadable == unreadable


def test_seats_read_runs_the_child_from_this_python_and_reads_its_encoding(tmp_path):
    from ndf import child_command as top

    seen = []
    runner = lambda *a, **k: seen.append((a[0], k)) or _Done(_seats_out([]))  # noqa: E731
    seats.read(5, [], runner=runner)
    argv, kwargs = seen[0]
    assert argv == top.ndf_command("lanes", "seats") and kwargs["encoding"] == top.CHILD_ENCODING and "text" not in kwargs


def test_subcommand_call_gives_stdin_as_input_only_when_asked(tmp_path):
    seen = []
    runner = lambda *a, **k: seen.append(k) or _Done(_seats_out([]))  # noqa: E731
    subcommand.call(subcommand.bin_head(tmp_path), ["lanes", "seats"], 5, runner, stdin="[]")
    subcommand.call(subcommand.bin_head(tmp_path), ["plan", "pending"], 5, runner)
    assert seen[0]["input"] == "[]" and "input" not in seen[1]


def test_seats_read_reads_what_lanes_seats_emits(tmp_path, capsys):
    from ndf.contracts import result as contract_result
    from ndf.progress.plan import cli as plan_cli

    contract_result.emit(plan_cli._cmd_seats(io.StringIO("[]")))
    out = capsys.readouterr().out
    assert seats.read(5, [], runner=lambda *a, **k: _Done(out)) == seats.Seats((), "", 0)


def _fake_seats(monkeypatch, got):
    calls = []
    monkeypatch.setattr(seats, "read", lambda timeout, listed, *a, **k: calls.append(listed) or got)
    return calls


@pytest.mark.parametrize(
    ("got", "held", "unknown", "warned"),
    [
        (seats.Seats(("w-a",), "", 0), ["w-a"], False, 0),
        (seats.Seats((), "", 0), [], False, 0),
        (seats.Seats(("w-a",), "", 2, ("/w:p1", "/w:p2")), ["w-a"], True, 2),
        (seats.Seats(("w-a",), "", None), ["w-a"], False, 1),
        (seats.Seats(("w-a",), "", 0, ("/w:p1",)), ["w-a"], True, 1),
        (seats.Seats(("w-a",), "", 0, None), ["w-a"], True, 1),
        (seats.Seats(None, "サブコマンド lanes seats を打てない: x", None), None, True, 1),
    ],
)
def test_lane_seats_gives_the_held_names_and_the_warnings(monkeypatch, got, held, unknown, warned):
    calls = _fake_seats(monkeypatch, got)
    names, unread, warnings, standby = cli._lane_seats(cli.hub_context({}))
    assert standby == []
    assert names == held and unread is unknown and len(warnings) == warned and len(calls) == 1
    if got.names is None:
        assert warnings == [got.note]


@pytest.mark.parametrize("error", [registry.RegistryError("登録簿を読めない"), PermissionError("状態ファイルを読めない")])
def test_lane_seats_warns_without_reading_names_when_the_registry_cannot_be_read(monkeypatch, error):
    calls = _fake_seats(monkeypatch, seats.Seats(("w-a",), "", 0))

    def broken(*a, **k):
        raise error

    monkeypatch.setattr(hub, "listing", broken)
    names, unknown, warnings, standby = cli._lane_seats(cli.hub_context({}))
    assert names is None and unknown and len(warnings) == 1 and calls == [] and standby == []


def _fake_submit(monkeypatch, outcome=None):
    sent = []
    monkeypatch.setattr(hub, "submit", lambda ctx, req: sent.append(dict(req)) or (outcome or hub.Outcome(True, "起動した")))
    return sent


@pytest.mark.parametrize("argv", [["spawn", "--name", "other"], ["restart", "other"]])
def test_spawn_and_restart_carry_the_held_names_and_read_them_once(monkeypatch, capsys, last_result, argv):
    calls = _fake_seats(monkeypatch, seats.Seats(("w-a", "w-b"), "", 0))
    sent = _fake_submit(monkeypatch)
    assert cli.main(argv) == 0
    assert sent[0]["held"] == ["w-a", "w-b"] and len(calls) == 1 and "held_unknown" not in sent[0]
    assert "warnings" not in last_result(capsys.readouterr().out)
    # 通常の起動は、held を読まない旧版のハブが知らない種別で頼む（PR 5137 の r5-2）
    assert sent[0]["kind"] == (hub.HELD_SPAWN if argv[0] == "spawn" else "restart")


def test_a_partly_unreadable_machine_sends_the_read_names_and_held_unknown(monkeypatch, capsys, last_result):
    """一部の計画を読めなければ、読めた名前を held に載せ、held_unknown も載せる（PR 5137 の r5-1）。"""
    _fake_seats(monkeypatch, seats.Seats(("w-a",), "", 0, ("/w:p1",)))
    sent = _fake_submit(monkeypatch)
    assert cli.main(["spawn", "--name", "other"]) == 0
    assert sent[0]["held"] == ["w-a"] and sent[0]["held_unknown"] is True
    assert "/w:p1" in last_result(capsys.readouterr().out)["warnings"][0]


@pytest.mark.parametrize(
    "argv",
    [
        ["spawn", "--replace", "--seat", "s", "--name", "w-a", "--held", "w-b"],
        ["spawn", "--replace", "--seat", "s", "--seated", "--name", "w-a"],
        ["stop", "w-a"],
        ["ls"],
    ],
)
def test_replace_seated_stop_and_ls_do_not_read_the_names(monkeypatch, capsys, argv):
    calls = _fake_seats(monkeypatch, seats.Seats(("w-x",), "", 0))
    sent = _fake_submit(monkeypatch)
    assert cli.main(argv) == 0
    assert calls == []
    if "--seated" in argv:
        assert sent[0]["held"] == []
    elif "--replace" in argv:
        assert sent[0]["held"] == ["w-b"]
    elif sent:
        assert "held" not in sent[0]


def test_unreadable_names_still_send_the_request_and_warn_on_ok_and_stopped(monkeypatch, capsys, last_result):
    note = "サブコマンド lanes seats を打てない: x"
    _fake_seats(monkeypatch, seats.Seats(None, note, None))
    sent = _fake_submit(monkeypatch)
    assert cli.main(["spawn", "--name", "other"]) == 0
    assert "held" not in sent[0] and last_result(capsys.readouterr().out)["warnings"] == [note]
    # 名前を読めなかったことをハブへ伝え、登録簿にある名前への通常の起動を断らせる（PR 5137 の r1-1）
    assert sent[0]["held_unknown"] is True
    refused = hub.Outcome(False, "上限を超える", "refused", [{"refusal": "max-named", "running": 2, "cap": 2}])
    _fake_submit(monkeypatch, refused)
    assert cli.main(["restart", "other"]) == causes.exit_code("refused")
    got = last_result(capsys.readouterr().out)
    assert got["warnings"] == [note] and got["items"] == [{"refusal": "max-named", "running": 2, "cap": 2}]


@pytest.mark.parametrize("argv", [["spawn", "--name", "other"], ["restart", "other"]])
def test_4044_spawn_and_restart_through_the_hub_count_the_stopped_lane(tmp_path, hold_lock, monkeypatch, capsys, last_result, argv):
    """受け入れ条件 1・2: 頼む側が読んだレーンの名前をハブが数え、ラッパーの止まったレーンの分を空きとして使わせない。"""
    from ndf.contracts import named_cap
    from relay_hub_fakes import hub_context

    ctx = hub_context(tmp_path, hold_lock)
    try:
        named_cap.write(ctx.state_dir, 3)
        for kind, name, seat in (("spawn", "other", None), (hub.REPLACE, "lane-a", "lane:x:a"), (hub.REPLACE, "lane-b", "lane:x:b")):
            assert hub.submit(ctx, {"kind": kind, "name": name, "seat": seat, "seated": False}).ok
        assert hub.submit(ctx, {"kind": "stop", "name": "other"}).ok and hub.submit(ctx, {"kind": "stop", "name": "lane-a"}).ok
        named_cap.write(ctx.state_dir, 2)
        monkeypatch.setattr(cli, "hub_context", lambda environ: ctx)
        calls = _fake_seats(monkeypatch, seats.Seats(("lane-a", "lane-b"), "", 0))
        assert cli.main(argv) == causes.exit_code("refused")
        got = last_result(capsys.readouterr().out)
        assert got["items"] == [{"refusal": "max-named", "running": 2, "cap": 2}] and not ctx.tmux.has("other")
        assert {r["name"] for r in calls[0]} == {"other", "lane-a", "lane-b"}
    finally:
        ctx.tmux.close()


# --- 待機レーンの名前と起動の排他（#5151 の Task 7） ---------------------------------------------------------


def test_5151_seats_read_collects_the_standby_names_and_skips_other_shapes(tmp_path):
    """項目の standby がコントラクトの理由（phase・approval）の名前だけを待機レーンに集める。形が違う項目と未知の理由は待機と読まない（多い側に倒れる）。"""
    out = _seats_out(["w-a", "w-b", "w-c"], standby={"w-b": "approval", "w-c": "phase"})
    assert seats.read(5, [], runner=lambda *a, **k: _Done(out)) == seats.Seats(("w-a", "w-b", "w-c"), "", 0, (), ("w-b", "w-c"))
    odd = json.dumps(
        {
            "status": "ok",
            "items": [
                {"name": "w-a", "standby": 1},
                {"name": "w-b", "standby": ""},
                {"name": "w-c"},
                {"name": "w-d", "standby": "unknown"},
            ],
        }
    )
    assert seats.read(5, [], runner=lambda *a, **k: _Done(odd)).standby == ()


def test_5151_lane_seats_gives_the_standby_names(monkeypatch):
    _fake_seats(monkeypatch, seats.Seats(("w-a", "w-b"), "", 0, (), ("w-b",)))
    assert cli._lane_seats(cli.hub_context({})) == (["w-a", "w-b"], False, [], ["w-b"])


@pytest.mark.parametrize("argv", [["spawn", "--name", "other"], ["restart", "other"]])
def test_5151_spawn_and_restart_carry_the_standby_names(monkeypatch, capsys, argv):
    _fake_seats(monkeypatch, seats.Seats(("w-a", "w-b"), "", 0, (), ("w-b",)))
    sent = _fake_submit(monkeypatch)
    assert cli.main(argv) == 0
    assert sent[0]["held"] == ["w-a", "w-b"] and sent[0]["standby"] == ["w-b"]


def _admit_path():
    from ndf.core import durable_locks as locks

    return locks.admit_lock_path(cli.hub_context({}).state_dir)


def _taken(path):
    """別の開いたファイルから起動の排他を待たずに試し、ほかが持っているか（取れなければ真）。"""
    import fcntl

    from ndf.core import durable_locks as locks

    handle = locks.open_lock_file(path)
    try:
        return not locks.try_flock(handle, fcntl.LOCK_EX)
    finally:
        handle.close()


@pytest.mark.parametrize("argv", [["spawn", "--name", "other"], ["restart", "other"]])
def test_5151_i4_a_plain_launch_waits_for_the_plan_lock_and_reads_the_seats_after_it_is_released(monkeypatch, capsys, argv):
    """I4（通常の起動との競合）: 計画の許可が排他を持って B の standby_left を書く間に通常の起動を頼むと、頼む側は排他を待ち、
    放された後に seats を読む。B は待機でなくなっているので standby に載らない。待つ間に断られず、放された後に処理される。"""
    from ndf.core import durable_locks as locks

    state = {"standby": ("lane-b",)}
    reads = []

    def read(timeout, listed, *a, **k):
        reads.append(state["standby"])
        return seats.Seats(("lane-a", "lane-b"), "", 0, (), state["standby"])

    monkeypatch.setattr(seats, "read", read)
    sent = _fake_submit(monkeypatch)
    path = _admit_path()
    plan = locks.open_lock_file(path)
    import fcntl

    assert locks.try_flock(plan, fcntl.LOCK_EX)
    waits = []

    def plan_writes_and_releases(seconds):
        # 計画の許可が standby_left を書いて排他を放す（実時間を待たない）
        waits.append(seconds)
        state["standby"] = ()
        plan.close()

    monkeypatch.setattr(locks.time, "sleep", plan_writes_and_releases)
    assert cli.main(argv) == 0
    assert len(waits) == 1 and reads == [()] and sent[0]["standby"] == [] and sent[0]["held"] == ["lane-a", "lane-b"]


def test_5151_i4_the_plan_admission_waits_while_a_plain_launch_holds_the_lock(monkeypatch, capsys):
    """I4: 通常の起動が先に排他を持つ間（seats を読む前から結果を受けるまで）は、計画の許可は排他を取れない。結果の後は放す。"""
    path = _admit_path()
    seen = []
    monkeypatch.setattr(seats, "read", lambda *a, **k: seen.append(("seats", _taken(path))) or seats.Seats((), "", 0))
    monkeypatch.setattr(hub, "submit", lambda ctx, req: seen.append(("submit", _taken(path))) or hub.Outcome(True, "起動した"))
    assert cli.main(["spawn", "--name", "other"]) == 0
    assert seen == [("seats", True), ("submit", True)] and not _taken(path)


@pytest.mark.parametrize("argv", [["spawn", "--name", "other"], ["restart", "other"]])
def test_5151_i4_a_plain_launch_that_cannot_take_the_lock_within_hub_wait_sends_nothing(monkeypatch, capsys, last_result, argv):
    """I4: relay.hub-wait の間に排他を取れなければ、seats を読まず要求も送らず、送っていないと分かる失敗（admit_busy）を返す。"""
    import fcntl

    from ndf.core import durable_locks as locks

    monkeypatch.setenv("NDF_RELAY_HUB_WAIT", "0.001")
    calls = _fake_seats(monkeypatch, seats.Seats(("w-a",), "", 0))
    sent = _fake_submit(monkeypatch)
    # 偽の時計: 期限を決める 1 回目は 0、2 回目からは期限を越えた値を返す。最初の取得の失敗だけで AdmitBusy になり、実時間を待たない
    ticks = iter([0.0])
    real_admit = locks.admit_lock
    monkeypatch.setattr(locks, "admit_lock", lambda path, seconds: real_admit(path, seconds, clock=lambda: next(ticks, 1.0)))
    plan = locks.open_lock_file(_admit_path())
    try:
        assert locks.try_flock(plan, fcntl.LOCK_EX)
        code = cli.main(argv)
    finally:
        plan.close()
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("admit_busy") and got["cause"]["kind"] == "admit_busy"
    assert "送っていない" in got["summary"] and calls == [] and sent == []


def test_5151_i7_a_plain_spawn_of_a_standby_lane_through_the_hub_is_refused_and_keeps_the_seat(
    tmp_path, hold_lock, monkeypatch, capsys, last_result
):
    """I7: seats が待機と読んだ名前の通常の spawn は、held に残るのでハブが断り、登録の席と起動引数を変えない。"""
    from ndf.contracts import named_cap
    from relay_hub_fakes import hub_context

    ctx = hub_context(tmp_path, hold_lock)
    try:
        named_cap.write(ctx.state_dir, 5)
        assert hub.submit(ctx, {"kind": hub.REPLACE, "name": "lane-b", "seat": "lane:x:b", "seated": False, "args": ["--first"]}).ok
        assert hub.submit(ctx, {"kind": "stop", "name": "lane-b"}).ok
        before = registry.read_registry(hub.hub_dir(ctx.state_dir))["lane-b"]
        monkeypatch.setattr(cli, "hub_context", lambda environ: ctx)
        _fake_seats(monkeypatch, seats.Seats(("lane-b",), "", 0, (), ("lane-b",)))
        assert cli.main(["spawn", "--name", "lane-b", "--", "--other"]) == causes.exit_code("refused")
        assert registry.read_registry(hub.hub_dir(ctx.state_dir))["lane-b"] == before and not ctx.tmux.has("lane-b")
    finally:
        ctx.tmux.close()
