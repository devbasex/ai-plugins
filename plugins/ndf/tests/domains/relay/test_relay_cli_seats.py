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


def _seats_out(names, legacy=0):
    items = [{"name": n} for n in names]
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
    names, unread, warnings = cli._lane_seats(cli.hub_context({}))
    assert names == held and unread is unknown and len(warnings) == warned and len(calls) == 1
    if got.names is None:
        assert warnings == [got.note]


@pytest.mark.parametrize("error", [registry.RegistryError("登録簿を読めない"), PermissionError("状態ファイルを読めない")])
def test_lane_seats_warns_without_reading_names_when_the_registry_cannot_be_read(monkeypatch, error):
    calls = _fake_seats(monkeypatch, seats.Seats(("w-a",), "", 0))

    def broken(*a, **k):
        raise error

    monkeypatch.setattr(hub, "listing", broken)
    names, unknown, warnings = cli._lane_seats(cli.hub_context({}))
    assert names is None and unknown and len(warnings) == 1 and calls == []


def _fake_submit(monkeypatch, outcome=None):
    sent = []
    monkeypatch.setattr(hub, "submit", lambda ctx, req, *seats: sent.append(dict(req)) or (outcome or hub.Outcome(True, "起動した")))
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
