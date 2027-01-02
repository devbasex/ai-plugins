"""`ndf run --detach` の起動し直しと承認の回答（#5876）: 回答は最初の 1 回だけに付け、人が読んでいない次の承認を通さない。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf.contracts import exit_codes
from ndf.domains.run import advance, answered, detach, flow
from ndf.domains.run import cli as run_cli

from .test_run import Fake, Hub, _with_phase

STANDARD = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}


def _fake_ndf(tmp_path: Path, body: str) -> Path:
    """呼ばれるたびに引数を残し、何回目かを `$n` に持って `body` を流す偽の ndf。"""
    exe = tmp_path / "fake-ndf"
    exe.write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path}/args"\nn=$(wc -l < "{tmp_path}/args")\n{body}\n')
    exe.chmod(0o755)
    return exe


def _loop(tmp_path: Path, exe: Path, answer: str) -> list[str]:
    mark = tmp_path / "mark.json"
    mark.write_text("{}")
    script = detach.loop_script()
    subprocess.run(["sh", "-c", script, "t", str(mark), str(exe), answer, "run", "7"], check=True, capture_output=True, timeout=30)
    return (tmp_path / "args").read_text().splitlines()


@pytest.mark.parametrize("answer", ["--approve", "--reject=遅い"])
def test_繰り返しは回答を最初の_1_回だけに付け_落ちた後の起動し直しには付けない(tmp_path: Path, answer: str) -> None:
    exe = _fake_ndf(tmp_path, 'if [ "$n" -lt 3 ]; then kill -9 $$; fi\nexit 0')
    assert _loop(tmp_path, exe, answer) == [f"run 7 {answer}", "run 7", "run 7"]


@pytest.mark.parametrize("answer", ["--approve", "--reject=遅い"])
def test_バージョンの更新での起動し直しにも回答を付けない(tmp_path: Path, answer: str) -> None:
    handed = f'printf %s "$0" > "{tmp_path}/mark.json{detach.NEXT}"; '
    exe = _fake_ndf(tmp_path, f'if [ "$n" -eq 1 ]; then {handed}exit {exit_codes.code_of("relaunch")}; fi\nexit 0')
    assert _loop(tmp_path, exe, answer) == [f"run 7 {answer}", "run 7"]


def test_回答の無い起動は空の回答を足さない(tmp_path: Path) -> None:
    exe = _fake_ndf(tmp_path, "exit 0")
    assert _loop(tmp_path, exe, "") == ["run 7"]


@pytest.mark.parametrize(
    ("argv", "rest", "first"),
    [
        (["7", "--approve"], ["7"], "--approve"),
        (["7", "--appr"], ["7"], "--approve"),
        (["7", "--reject", "遅い"], ["7"], "--reject=遅い"),
        (["7", "--rej=遅い", "--account", "a"], ["7", "--account", "a"], "--reject=遅い"),
        (["--release", "minor", "--approve"], ["--release", "minor"], "--approve"),
        (["7", "--account", "a"], ["7", "--account", "a"], ""),
        (["7", "--restart"], ["7"], "--restart"),  # 最初からのやり直しも起動し直しに付けない（#6481）
        (["7", "--rest"], ["7"], "--restart"),
        (["--resume"], ["--resume"], ""),  # ndf supervisor の --resume は取らない
    ],
)
def test_回答を引数から外し_1_語の回答に分ける(argv: list[str], rest: list[str], first: str) -> None:
    assert detach.split_answer(argv) == (rest, first)


def test_start_detached_は回答を繰り返しの最初の_1_回だけに渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[list[str]] = []

    class FakeTmux:
        def has(self, name: str) -> bool:
            return False

        def start(self, name: str, main: Path, command: list[str], env: object) -> SimpleNamespace:
            started.append(command)
            return SimpleNamespace(ok=True)

    monkeypatch.setattr(detach, "server", lambda environ, name: FakeTmux())
    monkeypatch.setattr(detach.identity, "entrypoint", lambda _root: Path("/bin/ndf"))
    main = tmp_path / "repo"
    main.mkdir()
    got = detach.start_detached(["7", "--reject", "遅い"], [7], main, tmp_path / "rec", {})
    assert got.session is not None
    [command] = started
    mark = str(tmp_path / "rec" / detach.FOLDER / f"{got.session.name}.json")
    assert command[3:] == [got.session.name, mark, "/bin/ndf", "--reject=遅い", "run", "7", "--detached", mark]


@pytest.fixture
def cli_repo(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """運用中のフェーズで、本番へのマージの承認を置く `standard` を通す `ndf run` のサブコマンド。"""
    _with_phase(repo, "early")
    monkeypatch.chdir(repo)

    def outside(main: Path, name: str, tools: object, account: object = None) -> Fake:
        fake = Fake(main)
        fake.issue_text = STANDARD
        return fake

    monkeypatch.setattr(advance, "Outside", outside)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    monkeypatch.setattr(run_cli.login, "account_login_problem", lambda environ, cwd, wanted: None)
    return repo


def _last(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _relaunch_argv(argv: list[str]) -> list[str]:
    """繰り返しが起動し直すときの引数（回答を外したもの）。"""
    return detach.split_answer(argv)[0]


def test_回答を使った後に落ちても_起動し直しは次の承認を通さない(cli_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mark = str(cli_repo / "mark.json")
    assert run_cli.main(["7", "--detached", mark]) != 0
    assert _last(capsys)["items"][0]["step"] == "approve_merge"
    first = ["7", "--reject", "危険が足りない", "--detached", mark]
    assert run_cli.main(first) != 0  # 回答を使い、次の承認で待つ（ここで落ちたとする）
    assert _last(capsys)["items"][0]["step"] == "approve_merge"
    assert run_cli.main(_relaunch_argv(first)) == exit_codes.code_of("incomplete")
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"]) == ("waiting", "approve_merge")  # 人が読んでいない次の承認は待ったまま
    [data] = run_cli.report.issue_records(cli_repo / ".ndf/run", [7])
    assert len(data["approvals"]) == 1


def test_回答を記録した後_使う前に落ちたら_起動し直しが記録の回答を_1_回だけ使う(
    cli_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mark = str(cli_repo / "mark.json")
    run_cli.main(["7", "--detached", mark])
    capsys.readouterr()
    job = flow.Job.open(7, cli_repo / ".ndf/run", cli_repo, Fake(cli_repo))
    flow.answer(job, False, "危険が足りない")  # 回答を記録した所で落ちたとする
    assert run_cli.main(_relaunch_argv(["7", "--reject", "危険が足りない", "--detached", mark])) != 0
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"]) == ("waiting", "approve_merge")  # 却下に 1 回だけ使い、次の承認には使わない
    [data] = run_cli.report.issue_records(cli_repo / ".ndf/run", [7])
    assert [a["step"] for a in data["approvals"]] == ["approve_merge"] and data.get("answer") is None


def test_回答を記録する前に落ちたら_起動し直しは承認待ちに戻る(cli_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mark = str(cli_repo / "mark.json")
    run_cli.main(["7", "--detached", mark])
    capsys.readouterr()
    assert run_cli.main(_relaunch_argv(["7", "--approve", "--detached", mark])) == exit_codes.code_of("incomplete")
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"]) == ("waiting", "approve_merge")
    [data] = run_cli.report.issue_records(cli_repo / ".ndf/run", [7])
    assert data["approvals"] == []


def test_8248_回答を外した起動し直しは残った名前を断らず_人が_by_だけを打てば断る() -> None:
    rest, first = detach.split_answer(["7", "--approve", "--by", "山田"])
    parser = run_cli._parser()
    again = parser.parse_args([*rest, "--detached", "mark.json"])
    assert run_cli._answer_of(parser, again) is None
    told = run_cli._answer_of(parser, parser.parse_args([*rest, "--detached", "mark.json", first]))
    assert told == answered.Reply(True, None, "山田")
    with pytest.raises(SystemExit):
        run_cli._answer_of(parser, parser.parse_args(rest))
