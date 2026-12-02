"""サブコマンド `ndf lanes seats`（#4044 の受け入れ条件 1・3。頼む側が実行中の行を持つレーンの名前を読む）。"""

from __future__ import annotations

import json
import subprocess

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

    def feed(names=(), unreadable=(), legacy=0, stdin="[]"):
        monkeypatch.setattr(
            machine, "machine_seats", lambda listed, until=None: seen.append(listed) or machine.Seated(names, unreadable, legacy)
        )
        monkeypatch.setattr("sys.stdin", stdin if isinstance(stdin, _Stdin) else _Stdin(stdin))
        return seen

    return feed


def test_4044_seats_returns_the_sorted_names_and_the_counts(seated):
    seen = seated(("w-b", "w-a"), ("/x:p",), 1, json.dumps([{"name": "c", "role": "conductor"}, {"x": 1}]))
    out = plan_cli._cmd_seats()
    assert out["status"] == "ok" and out["items"] == [{"name": "w-a"}, {"name": "w-b"}]
    assert out["metrics"] == {"unreadable": ["/x:p"], "legacy": 1} and list(seen[0]) == ["c"]


def test_4044_seats_with_no_names_and_no_index_still_puts_legacy_zero(seated):
    seated()
    out = plan_cli._cmd_seats()
    assert out["status"] == "ok" and out["items"] == [] and out["metrics"] == {"unreadable": [], "legacy": 0}


def test_4044_seats_reads_plans_without_starting_a_child_process(seated, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("子プロセスを起動した")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    seated(("w",))
    assert plan_cli._cmd_seats()["items"] == [{"name": "w"}]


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
    assert code == 0 and out["status"] == "ok" and out["items"] == [{"name": "w"}] and out["metrics"]["legacy"] == 0
