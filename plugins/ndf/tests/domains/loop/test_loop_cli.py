"""サブコマンド `ndf loop`: 記録の読み書き・断りの結果 JSON・ゲートの回答の HEAD。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from ndf import contracts
from ndf.contracts import result
from ndf.domains.loop import cli as loop_cli
from ndf.domains.loop import control_decide as ctl
from ndf.domains.loop import record_decide as rec
from ndf.domains.loop import store


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    where = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(where)], check=True)
    return where


@pytest.fixture
def loop(repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]) -> Callable[..., dict]:
    def run(*argv: str) -> dict[str, Any]:
        loop_cli.main(["--cwd", str(repo), *argv])
        return last_result(capsys.readouterr().out)

    return run


def _candidates(tmp_path: Path, rows: list[dict]) -> str:
    path = tmp_path / "candidates.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return str(path)


def _loop_argv(repo: Path, *args: str) -> list[str]:
    """次の 1 手の argv: 対象のリポジトリ（解決済みの `--cwd`）を引き継ぐ。"""
    return [result.ENTRY, "loop", "--cwd", os.path.realpath(repo), *args]


def test_lap_lifecycle_writes_events_and_next(loop: Callable[..., dict], tmp_path: Path, repo: Path) -> None:
    assert loop("start", "demo", "--session", "s1")["next"]["argv"] == _loop_argv(repo, "select", "demo", "--session", "s1")
    got = loop("select", "demo", "--session", "s1", "--candidates", _candidates(tmp_path, [{"issue": 4}, {"issue": 5}]), "--size", "1")
    assert got["status"] == "ok" and [i["issue"] for i in got["items"] if i["chosen"]] == [4]
    assert got["next"] == {"argv": _loop_argv(repo, "sprint", "demo", "--session", "s1"), "ask": ["mode", "basis"]}
    assert loop("sprint", "demo", "--session", "s1", "--mode", "standard", "--basis", "API を変える")["status"] == "ok"
    assert loop("created", "demo", "40")["status"] == "ok"
    closed = loop("lap", "demo", "--session", "s1", "--failed", "--version", "1.0.0")
    assert closed["metrics"]["outcome"] == rec.DONE
    view = loop("get", "demo", "--field", "laps")["items"][0]["laps"][0]
    assert (view["mode"], view["basis"], view["created"], view["released"]) == ("standard", "API を変える", [40], ["1.0.0"])
    events = store.open_store("demo", repo).read()
    assert [e["kind"] for e in events][-3:] == [rec.VERSION_SHIPPED, rec.LAP_CLOSED, rec.LEASE_TAKEN]


def test_refusal_is_stopped_with_kind_and_next(loop: Callable[..., dict], repo: Path) -> None:
    """断りは stopped の結果 JSON で、種類と次の 1 手を持つ（SF11）。"""
    loop("start", "demo", "--session", "s1")
    got = loop("start", "demo", "--session", "s2")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "refused"
    assert got["next"]["argv"] == _loop_argv(repo, "get", "demo")
    nolap = loop("sprint", "demo", "--session", "s1", "--mode", "standard", "--basis", "x")
    assert nolap["cause"]["kind"] == "precondition" and nolap["next"]["argv"][4] == "select"


def test_next_of_get_targets_the_repo_and_asks_for_the_session(
    loop: Callable[..., dict], tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """get は打ったセッションを知らないので、セッションの要る次の 1 手は session を打つ側に埋めさせる。

    次の 1 手は対象のリポジトリを --cwd で持ち、別のリポジトリで打っても対象の記録だけを書く。
    """
    loop("start", "demo", "--session", "s1")
    got = loop("get", "demo")
    assert got["next"] == {"argv": _loop_argv(repo, "select", "demo"), "ask": ["candidates", "session"]}
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    monkeypatch.chdir(other)
    filled = [*got["next"]["argv"][2:], "--candidates", _candidates(tmp_path, [{"issue": 7}]), "--session", "s1"]
    assert loop_cli.main(filled) == 0
    assert store.open_store("demo", repo).read()[-1]["kind"] == rec.LAP_OPENED
    assert store.open_store("demo", other).read() == []


def test_issue_2714_answer_reads_the_head_once(loop: Callable[..., dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    heads = iter(["a" * 40, "c" * 40, "a" * 40])
    calls: list[int] = []

    def head_of(cwd: Path, pr: int) -> str:
        calls.append(pr)
        return next(heads)

    monkeypatch.setattr(loop_cli, "head_of", head_of)
    loop("start", "demo", "--session", "s1")
    loop("select", "demo", "--session", "s1", "--candidates", _candidates(tmp_path, [{"issue": 1}]))
    loop("gate", "demo", "--pr", "9")
    moved = loop("answer", "demo", "--pr", "9", "--answer", "approved")
    assert moved["cause"]["kind"] == "precondition" and len(calls) == 2
    ok = loop("answer", "demo", "--pr", "9", "--answer", "request_changes", "--note", "直す")
    assert ok["metrics"]["head"] == "a" * 40 and len(calls) == 3
    assert loop("get", "demo", "--field", "rejections")["items"][0]["rejections"][0]["note"] == "直す"


def test_issue_3558_a_halted_loop_bound_to_a_row_points_at_the_row_machine(loop: Callable[..., dict], tmp_path: Path) -> None:
    loop("start", "demo", "--session", "s1", "--row", "t1")
    out = loop("stop", "demo", "--by", "organizer", "--now")
    assert out["next"] == {"argv": [result.ENTRY, "progress", "next", "t1"]}
    assert loop("get", "demo", "--field", "row")["items"][0]["row"] == "t1"


def test_issue_2435_stop_now_is_read_as_stopped(loop: Callable[..., dict], tmp_path: Path) -> None:
    loop("start", "demo", "--session", "s1")
    loop("select", "demo", "--session", "s1", "--candidates", _candidates(tmp_path, [{"issue": 1}]))
    assert loop("stop", "demo", "--by", "human", "--now")["status"] == "ok"
    got = loop("get", "demo")
    assert got["metrics"]["status"] == rec.HALTED and got["items"][0]["stop"]["reason"] == rec.USER_STOP
    assert "next" not in got


def test_broken_record_is_invalid(loop: Callable[..., dict], repo: Path) -> None:
    where = store.open_store("demo", repo)
    where.directory.mkdir(parents=True)
    where.events_path.write_text("{not json\n", encoding="utf-8")
    got = loop("get", "demo")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"
    assert loop("get", "../x")["cause"]["kind"] == "invalid"


def test_close_plan_and_review_args(loop: Callable[..., dict]) -> None:
    plan = loop("close-plan", "--pace", "normal", "--route", "merged-by-check", "--mvv", "--record-pr", "0")
    assert plan["metrics"] == {"record_pr": "0", "verify": False, "pace": "normal"}
    review = loop("review-args", "--purpose", "code", "--pr", "12", "--state-dir", "/s", "--base", "develop")
    assert review["items"][0]["review"] == [
        result.ENTRY,
        "cross-review",
        "run",
        "--pr",
        "12",
        "--state-dir",
        "/s",
        "--base",
        "develop",
        "--purpose",
        "code",
    ]
    assert loop("close-plan", "--pace", "slow", "--route", "none")["cause"]["kind"] == "invalid"


@pytest.mark.parametrize("pace", ["normal", "fast", "auto"])
def test_close_plan_accepts_every_pace_of_the_context_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict], pace: str
) -> None:
    loop_cli.main(["--cwd", str(tmp_path), "close-plan", "--pace", pace, "--route", "none"])  # git のリポジトリは要らない
    assert last_result(capsys.readouterr().out)["status"] == "ok"


@pytest.mark.parametrize(
    ("context", "bundle"),
    [
        ({"pr": 30, "release_bundle": "900"}, 900),  # まとめの PR で入った
        ({"pr": 30, "release_bundle": "900", "release_pr": "41"}, None),  # リリース記録の PR があればまとめとして扱わない
        ({"pr": 30}, None),  # まとめでない
    ],
)
def test_5119_close_plan_reads_the_bundle_from_the_context(
    loop: Callable[..., dict], monkeypatch: pytest.MonkeyPatch, context: dict, bundle: Any
) -> None:
    """--machine の文脈から、まとめの PR の番号を読んで metrics の bundle に渡す（閉じる順と記録番号の判定は test_loop_sprint_decide）。"""
    seen: list[str] = []
    monkeypatch.setattr(loop_cli.command, "read_own_current", lambda cwd, machine_id: seen.append(machine_id) or machine_id)
    monkeypatch.setattr(loop_cli.command, "machine_context", lambda current: context)
    got = loop("close-plan", "--pace", "auto", "--route", "promote", "--machine", "m1")
    assert seen == ["m1"] and got["metrics"].get("bundle") == bundle


@pytest.mark.parametrize("raw", ["0", "abc", "-3", "1.5"])
def test_5119_close_plan_stops_on_a_bundle_that_is_not_a_positive_pr_number(
    loop: Callable[..., dict], monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    """文脈の release_bundle が正の PR 番号でなければ、番号に変えずに停止の結果を返す（r1-13）。"""
    monkeypatch.setattr(loop_cli.command, "read_own_current", lambda cwd, machine_id: machine_id)
    monkeypatch.setattr(loop_cli.command, "machine_context", lambda current: {"pr": 30, "release_bundle": raw})
    got = loop("close-plan", "--pace", "auto", "--route", "promote", "--machine", "m1")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition"


@pytest.mark.parametrize(("raw", "ok"), [("5212", True), ("5212\n", False), ("0", False)])
def test_5119_the_context_schema_takes_the_same_bundle_numbers_as_close_plan(raw: str, ok: bool) -> None:
    """文脈のスキーマが受け取る release_bundle は、close-plan が PR 番号として読める値と同じ（末尾の改行も断る。r3-14）。"""
    from ndf.contracts import internal

    assert (not contracts.schema_errors({"release_bundle": raw}, internal.CONTEXT)) is ok


def _bundle_of(monkeypatch: pytest.MonkeyPatch, context: dict) -> Any:
    monkeypatch.setattr(loop_cli.command, "read_own_current", lambda cwd, machine_id: machine_id)
    monkeypatch.setattr(loop_cli.command, "machine_context", lambda current: context)
    return loop_cli.machine_bundle(Path("."), "m1")


@pytest.mark.parametrize(("raw", "number"), [("1", 1), ("900", 900), ("5212", 5212), ("123456789012", 123456789012), (900, 900)])
def test_i012_machine_bundle_reads_positive_decimal_numbers(monkeypatch: pytest.MonkeyPatch, raw: Any, number: int) -> None:
    """正の整数の 10 進の文字列は int で返す。整数の値も 10 進の文字列として読む（今の振る舞い）。"""
    assert _bundle_of(monkeypatch, {"pr": 30, "release_bundle": raw}) == number


@pytest.mark.parametrize("raw", ["900\n", "900\r", "\n900", " 900", "900 ", "0900", "+900", "１２", "9e2", "0x10", -3])
def test_i012_machine_bundle_refuses_what_the_context_schema_refuses(monkeypatch: pytest.MonkeyPatch, raw: Any) -> None:
    """改行・空白・先頭の 0・符号・全角数字・指数・16 進などは番号に変えず model.Refused で断る（文脈のスキーマと同じ形だけ読む）。"""
    with pytest.raises(loop_cli.model.Refused, match="release_bundle"):
        _bundle_of(monkeypatch, {"pr": 30, "release_bundle": raw})


@pytest.mark.parametrize("raw", ["900\n", " 900", "0900", "１２"])
def test_i012_the_context_schema_refuses_the_same_bundle_strings(raw: str) -> None:
    """machine_bundle が断る文字列は、文脈のスキーマも断る（置き換えの前後で受ける値の集合が同じ）。"""
    from ndf.contracts import internal

    assert contracts.schema_errors({"release_bundle": raw}, internal.CONTEXT)


def test_i012_machine_bundle_without_an_id_does_not_read_the_context(monkeypatch: pytest.MonkeyPatch) -> None:
    """ID が無ければ文脈を読まずに None。"""

    def boom(*_: Any) -> Any:
        raise AssertionError("文脈を読んだ")

    monkeypatch.setattr(loop_cli.command, "read_own_current", boom)
    monkeypatch.setattr(loop_cli.command, "machine_context", boom)
    assert loop_cli.machine_bundle(Path("."), None) is None


@pytest.mark.parametrize(
    "context",
    [
        {"pr": 30},
        {"pr": 30, "release_bundle": "abc", "release_pr": "41"},
        {"pr": 30, "release_bundle": ""},
        {"pr": 30, "release_bundle": 0},
        {"pr": 30, "release_bundle": None},
    ],
)
def test_i012_machine_bundle_does_not_check_the_bundle_unless_unrecorded(monkeypatch: pytest.MonkeyPatch, context: dict) -> None:
    """まとめで入ったリリースでなければ（release_pr がある・release_bundle が無いか偽の値）、番号の形を確かめずに None。"""
    assert _bundle_of(monkeypatch, context) is None


def test_5119_close_plan_stops_when_the_machine_is_unreadable(loop: Callable[..., dict]) -> None:
    """読めないステートマシンの ID は、まとめかを決めずに止まる（記録を探す並びで黙って進めない）。"""
    got = loop("close-plan", "--pace", "auto", "--route", "promote", "--machine", "missing")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition"


def test_step_loop_tool_is_the_cli_name() -> None:
    """次の 1 手の既定のサブコマンド（`Step.tool`）は、この CLI のサブコマンドの名前と同じ。"""
    assert ctl.LOOP_TOOL == loop_cli.TOOL


def test_4575_start_takeover_takes_the_lease_of_the_same_row(loop: Callable[..., dict], repo: Path) -> None:
    """`ndf loop start --takeover` は同じ作業のキーを引き継ぎ、`--row` が無ければ引数の誤りで止まる（#4575 の決定 8）。"""
    loop("start", "demo", "--session", "s1", "--row", "t1")
    assert loop("start", "demo", "--session", "s2", "--row", "t1")["cause"]["kind"] == "refused"
    got = loop("start", "demo", "--session", "s2", "--row", "t1", "--takeover")
    assert got["status"] == "ok"
    assert rec.fold(store.open_store("demo", repo).read()).holder == "s2"
    assert loop("start", "demo", "--session", "s3", "--takeover")["cause"]["kind"] == "invalid"
