"""ミッションのセッション（証拠の保存先に `mode` がある所）の `ndf run --approve`: 本人の回答の証拠がある承認だけを受ける（#7162）。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from approval_evidence import Proofs, mission_sessions
from ndf.domains.run import cli as run_cli
from ndf.domains.run import release as run_release

from . import test_run_approval_required, test_run_release, test_run_release_commit
from .test_run import Fake
from .test_run_release import _develop_to_main

held = test_run_approval_required.held
made = test_run_release.made
tagged = test_run_release_commit.tagged

OTHER = "f" * 40


@pytest.fixture
def proofs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Proofs:
    found = Proofs(tmp_path / "approvals", monkeypatch)
    found.demand()
    return found


def _waiting(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    run_cli.main(["7"])
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"][0]["approval"]


@mission_sessions
@pytest.mark.parametrize(
    "changed",
    [
        None,
        {"issue": 8},
        {"repository": "o/other"},
        {"kind": "design"},
        {"head": OTHER},
        {"head": None},
        {"answer": "request_changes"},
        {"version": 2},
    ],
    ids=["証拠が無い", "別の Issue", "別のリポジトリ", "別の種類", "違う先頭", "先頭が無い", "却下", "知らないバージョン"],
)
def test_証拠の無い_Issue_の承認は受けず_待ったままにする(
    held: Fake,
    proofs: Proofs,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    changed: dict[str, Any] | None,
    mission: str,
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    head = _waiting(capsys)["head"]
    if changed is not None:
        proofs.put(**{"head": head} | changed)
    assert run_cli.main(["7", "--approve"]) != 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]["kind"] == "refused"
    assert "merge" not in held.calls
    proofs.put("a" * 64, head=head, pull_request="https://github.com/o/r/pull/70", answered_at="2026-12-25T02:00:00.5Z")
    assert run_cli.main(["7", "--approve"]) == 0  # 本人が回答した後は、同じ待ちから進む
    assert "merge" in held.calls


def test_同じ先頭を承認した後に却下していれば_前の承認の証拠では受けない(
    held: Fake, proofs: Proofs, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _waiting(capsys)["head"]
    proofs.put("a" * 64, head=head, answered_at="2026-12-25T01:00:00Z")
    proofs.put("b" * 64, head=head, answer="request_changes", answered_at="2026-12-25T01:00:00.500Z")
    assert run_cli.main(["7", "--approve"]) != 0
    assert "merge" not in held.calls


def test_mode_が無い所では証拠を見ない(held: Fake, proofs: Proofs, capsys: pytest.CaptureFixture[str]) -> None:
    (proofs.place / "mode").unlink()
    _waiting(capsys)
    assert run_cli.main(["7", "--approve"]) == 0


def _asked(where: SimpleNamespace, approve: bool = False) -> run_release.ApprovalWaiting:
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", where.work, approve=approve)
    return waiting.value


@mission_sessions
@pytest.mark.parametrize("changed", [None, {"issue": 7}, {"head": OTHER}], ids=["証拠が無い", "別のリクエスト", "違う先頭"])
def test_証拠の無い版上げの承認は受けず_承認を待ち続ける(
    made: SimpleNamespace, proofs: Proofs, monkeypatch: pytest.MonkeyPatch, changed: dict[str, Any] | None, mission: str
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    _develop_to_main(made, "production")
    approval = _asked(made).approval
    if changed is not None:
        proofs.put(**{"issue": None, "head": approval["head"]} | changed)
    refused = _asked(made, approve=True)
    assert "証拠が無い" in str(refused)
    reask = refused.approval["reask"]  # 中身が同じでも、取り直す理由だけは足す（#7774）
    assert "変わっていない" in reask and "証拠が無い" in reask
    assert "reask" not in approval and refused.approval == {**approval, "reask": reask}
    assert made.hub.merges == []
    proofs.put("a" * 64, issue=None, head=approval["head"], pull_request=approval["pr"])
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"


@mission_sessions
def test_版上げの_PR_を作らないリリースも_証拠のある承認だけを受ける(
    tagged: SimpleNamespace, proofs: Proofs, monkeypatch: pytest.MonkeyPatch, mission: str
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    approval = _asked(tagged).approval
    assert "証拠が無い" in str(_asked(tagged, approve=True))
    proofs.put(issue=None, head=approval["head"], pull_request=approval["pulls"][0])  # nd-factory は含む PR が 1 つならそれを書く
    assert run_release.release("patch", tagged.work, approve=True)["commit"] == approval["head"]
