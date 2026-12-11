"""サブコマンド `ndf lanes seats`（#4044 の受け入れ条件 1・3。頼む側が実行中の行を持つレーンの名前を読む）。"""

from __future__ import annotations

import json

import pytest

from ndf.progress.lane import machine
from ndf.progress.plan import cli as plan_cli
from plan_cli_calls import run_cli as _cli


class _Stdin:
    """標準入力の代わり（端末かどうかと中身だけを持つ）。"""

    def __init__(self, text="[]", tty=False):
        self.text, self.tty = text, tty

    def isatty(self):
        return self.tty

    def read(self, *_):
        return self.text


@pytest.fixture
def seated(monkeypatch):
    """`machine_seats` を差し替え、渡された登録簿の一覧を `seen` に残す。標準入力は `feed` で決める。"""
    seen = []

    def feed(names=(), unreadable=(), legacy=0, stdin="[]", standby=()):
        got = machine.Seated(names, unreadable, legacy, standby)
        monkeypatch.setattr(machine, "machine_seats", lambda listed, until=None: seen.append(listed) or got)
        monkeypatch.setattr("sys.stdin", stdin if isinstance(stdin, _Stdin) else _Stdin(stdin))
        return seen

    return feed


def test_4044_seats_returns_the_sorted_names_and_the_counts(seated):
    seen = seated(("w-b", "w-a"), ("/x:p",), 1, json.dumps([{"name": "c", "role": "conductor"}, {"x": 1}]))
    out = plan_cli._cmd_seats()
    assert out["status"] == "ok" and out["items"] == [{"name": "w-a", "standby": None}, {"name": "w-b", "standby": None}]
    assert out["metrics"] == {"unreadable": ["/x:p"], "legacy": 1} and list(seen[0]) == ["c"]


def test_4044_seats_with_no_names_and_no_index_still_puts_legacy_zero(seated):
    seated()
    out = plan_cli._cmd_seats()
    assert out["status"] == "ok" and out["items"] == [] and out["metrics"] == {"unreadable": [], "legacy": 0}


@pytest.mark.parametrize("text", ["壊れた", '{"name": "w"}', '"s"'])
def test_4044_seats_stops_as_invalid_for_a_non_array(seated, text):
    seated(("w",), stdin=text)
    out = plan_cli._cmd_seats()
    assert out["status"] == "stopped" and out["cause"]["kind"] == "invalid"


def test_4044_seats_does_not_wait_on_a_terminal(seated):
    stdin = _Stdin(tty=True)
    stdin.read = lambda *_: (_ for _ in ()).throw(AssertionError("端末を読んだ"))
    seated(stdin=stdin)
    assert plan_cli._cmd_seats()["cause"]["kind"] == "invalid"


def test_4044_seats_runs_outside_git_and_the_result_matches_the_schema(seated, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    seated(("w",))
    code, out = _cli(capsys, "seats")
    assert code == 0 and out["status"] == "ok" and out["items"] == [{"name": "w", "standby": None}] and out["metrics"]["legacy"] == 0


def test_5151_seats_puts_the_standby_reason_on_each_item(seated):
    """待機レーンの項目には待機の理由（phase・approval）を、待機でないレーンには null を載せる（#5151 の Task 7）。"""
    seated(("w-c", "w-b", "w-a"), standby=(("w-b", "approval"), ("w-c", "phase")))
    out = plan_cli._cmd_seats()
    assert out["items"] == [{"name": "w-a", "standby": None}, {"name": "w-b", "standby": "approval"}, {"name": "w-c", "standby": "phase"}]


def test_5151_machine_seats_names_the_standby_lanes_of_readable_plans_with_their_reasons(monkeypatch):
    """`machine_seats` は読めた計画の待機レーンを（名前, 理由）で返す。読めない計画のレーンは待機と読まない。"""
    places = [machine.PlanPlace(f"plan:{n}", f"/c{n}", "q1", "/r", {"url": "sqlite:////r/state.db", "exact": True}) for n in "ab"]
    monkeypatch.setattr(machine, "indexed", lambda: places)
    planned = {
        "plan:a": machine.PlanLanes("plan:a", (("w-a", True), ("w-b", True)), waits=(("w-b", (("approval", "w-b"),)),)),
        "plan:b": machine.PlanLanes("plan:b", (("w-x", True),), readable=False, waits=(("w-x", (("phase", "w-x"),)),)),
    }
    monkeypatch.setattr(machine, "read_indexed", lambda place, environ, until: planned[place.plan_id])
    got = machine.machine_seats({})
    assert got.names == ("w-a", "w-b") and got.standby == (("w-b", "approval"),) and got.unreadable == ("plan:b",)
