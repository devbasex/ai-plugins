"""ミッションのセッション（証拠の保存先に `mode` がある所）の `ndf supervisor --approve`: 本人の回答の証拠がある承認だけを周へ送る（#7162）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from approval_evidence import Proofs, mission_sessions
from ndf.core import places
from ndf.domains.ask import kids
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import shape, status
from ndf.domains.run import release_held

HEAD = "0123456789abcdef0123456789abcdef01234567"
PULL = "https://github.com/o/r/pull/9"


@pytest.fixture
def sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """#7 と版上げの PR が承認を待つ計画。周へ送ったメッセージを返す。"""
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/O/R.git"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    waits = {"issue": 7, "step": "approve_merge", "question": "q", "approval": {"head": HEAD, "pulls": [PULL]}}
    bump = {"version": "1.2.4", "head": HEAD, "pr": PULL, "pulls": []}
    entry = {**shape.new_entry(), "approvals": [waits], "release_run": shape.release_row("patch", shape.WAITING, approval=bump)}
    messages: list[dict[str, Any]] = []
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda folder, main: entry)
    monkeypatch.setattr(queue_cli.runner, "send_or_wait", lambda folder, message: messages.append(message) or "周")
    return messages


@mission_sessions
@pytest.mark.parametrize(("target", "issue"), [("7", 7), ("release", None)])
@pytest.mark.parametrize("changed", [None, {"issue": 8}, {"head": "f" * 40}], ids=["証拠が無い", "別のリクエスト", "違う先頭"])
def test_証拠の無い承認は送らず_証拠のある承認と却下だけを送る(
    sent: list[dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: str,
    issue: int | None,
    changed: dict[str, Any] | None,
    mission: str,
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    approve = ["--approve", target, "--head", HEAD]
    proofs = Proofs(tmp_path / "approvals", monkeypatch)
    proofs.demand()
    if changed is not None:
        proofs.put(**{"issue": issue, "head": HEAD} | changed)
    assert queue_cli.main(approve) != 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]["kind"] == "refused"
    assert sent == []
    assert queue_cli.main(["--reject", target, "--head", HEAD, "--reason", "直す"]) == 0
    proofs.put("a" * 64, issue=issue, head=HEAD, pull_request=PULL)
    assert queue_cli.main(approve) == 0
    assert [m["approved"] for m in sent] == [False, True]


def test_mode_が無い所では証拠を見ない(sent: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    Proofs(tmp_path / "approvals", monkeypatch)
    assert queue_cli.main(["--approve", "7", "--head", HEAD]) == 0
    assert len(sent) == 1


def test_子どものセッションでは_リリースの承認を見守る人からだけ受け_マージの承認は子どもから受ける(
    sent: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """見守る人の承認は、承認を待つ版上げの記録に残る（#7510）。"""
    Proofs(tmp_path / "approvals", monkeypatch)
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    record = places.prepare("ndf-run", tmp_path) / release_held.APPROVAL_FILE
    record.write_text(json.dumps({"pr": 9, "head": HEAD, "approved": False}), encoding="utf-8")
    approve = ["--approve", "release", "--head", HEAD]
    assert queue_cli.main(approve) != 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]["kind"] == "refused"
    monkeypatch.setenv("CLAUDECODE", "1")
    assert queue_cli.main([*approve, "--guardian"]) != 0
    monkeypatch.delenv("CLAUDECODE")
    assert sent == [] and "guardian" not in json.loads(record.read_text(encoding="utf-8"))
    assert queue_cli.main([*approve, "--guardian"]) == 0
    assert json.loads(record.read_text(encoding="utf-8"))["guardian"] is True
    assert queue_cli.main(["--approve", "7", "--head", HEAD]) == 0
    assert [m["target"] for m in sent] == ["release", 7]


# NOTE: 現状固定（#7543）。期待値は、`--approve`・`--reject` の断りを分ける前の出力
@pytest.mark.parametrize(
    ("argv", "env", "kind", "detail"),
    [
        (
            ["--approve", "7", "--head", "f" * 40],
            {},
            "precondition",
            f"#7 への回答を記録しない: 回答した先頭 {'f' * 40} は今の先頭 {HEAD[:12]} と違う",
        ),
        (["--reject", "8", "--head", HEAD, "--reason", "直す"], {}, "precondition", "#8 への回答を記録しない: #8 は承認を待っていない"),
        (
            ["--approve", "release", "--head", "f" * 40],
            {"NDF_KIDS_STAGE": "g3"},
            "precondition",
            f"版上げの PR への回答を記録しない: 回答した先頭 {'f' * 40} は今の先頭 {HEAD[:12]} と違う",
        ),
        (
            ["--approve", "release", "--head", HEAD],
            {"NDF_KIDS_STAGE": "g3"},
            "refused",
            f"版上げの PR の承認を記録しない: {kids.GUARDIAN_ONLY}",
        ),
        (
            ["--approve", "release", "--head", HEAD, "--guardian"],
            {"NDF_KIDS_STAGE": "g3"},
            "precondition",
            f"版上げの PR への回答を記録しない: 承認を待つ記録の先頭が {HEAD} と違う",
        ),
    ],
    ids=["違う先頭", "待っていない対象の却下", "宛て先より先に先頭を確かめる", "見守る人のフラグが無い", "記録の先頭が違う"],
)
def test_送らない承認の回答は_今の種類と理由で断る(
    sent: list[dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    env: dict[str, str],
    kind: str,
    detail: str,
) -> None:
    Proofs(tmp_path / "approvals", monkeypatch)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    record = places.prepare("ndf-run", tmp_path) / release_held.APPROVAL_FILE
    record.write_text(json.dumps({"pr": 9, "head": "e" * 40, "approved": False}), encoding="utf-8")
    assert queue_cli.main(argv) != 0
    cause = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]
    assert (cause["kind"], cause["detail"], sent) == (kind, detail, [])


def test_計画に無いリポジトリへの回答は断り_却下は見守る人のフラグを求めずに送る(
    sent: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Proofs(tmp_path / "approvals", monkeypatch)
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    assert queue_cli.main(["--reject", "release", "--head", HEAD, "--reason", "直す"]) == 0
    assert [m["approved"] for m in sent] == [False]
    capsys.readouterr()
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda folder, main: None)
    assert queue_cli.main(["--approve", "7", "--head", HEAD]) != 0
    cause = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]
    assert (cause["kind"], cause["detail"]) == ("precondition", f"#7 への回答を記録しない: 計画に {tmp_path} が無い")
    assert len(sent) == 1


@pytest.mark.parametrize(
    ("item", "audience"),
    [
        ({"kind": "issue", "approval": {}}, "child"),
        ({"kind": "issue", "asks": ["a"]}, "guardian"),
        ({"kind": "release", "approval": {}}, "guardian"),
        ({"kind": "verification"}, "guardian"),
    ],
)
def test_進み具合の問う項目に_子どものセッションでの宛て先が付く(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, item: dict[str, Any], audience: str
) -> None:
    asking = {**item, "repo": str(tmp_path), "result": "asking"}
    assert status._with_audience(asking) == asking
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    assert status._with_audience(asking)["audience"] == audience
