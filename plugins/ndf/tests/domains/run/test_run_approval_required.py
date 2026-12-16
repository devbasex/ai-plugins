"""Issue ごとの承認の前にマージしない指定（ラベル `ndf: approve-before-merge`。#6300）: 指定のある Issue は初期開発のフェーズでも
PR を下書きで出し、マージの前に承認を待って止まる。`--approve` で下書きを外してマージし、`--reject` で実装の工程へ戻る。
指定の無い Issue は下書きにせず、止まらずにマージする。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ndf.domains.run import advance, flow
from ndf.domains.run import cli as run_cli

from .conftest import git
from .test_run import Fake, Hub, _with_phase, run_with_mode


@pytest.fixture
def held(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    """初期開発のフェーズのリポジトリで、承認の前にマージしない指定のある Issue。CLI はこの偽物を使う。"""
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.required = True
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    return outside


def _last(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_指定のある_Issue_は初期開発でも_PR_を下書きで出し_マージせずに承認待ちで止まる(
    held: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli.main(["7"]) != 0
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"], item["mode"]) == ("waiting", "approve_merge", "prototype")
    assert "merge" not in held.calls
    assert held.drafts[0] == (70, True)  # 出した直後に下書きにする
    assert (70, False) not in held.drafts


def test_approve_で下書きを外してマージする(held: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    run_cli.main(["7"])
    assert run_cli.main(["7", "--approve"]) == 0
    out = _last(capsys)
    assert (out["status"], out["items"][0]["pr"]) == ("ok", 70)
    assert held.drafts[-1] == (70, False) and held.calls[-2:] == ["merge", "close"]  # 下書きを外した後にマージする


def test_reject_で理由を持って実装の工程へ戻り_もう一度承認を待つ(held: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    run_cli.main(["7"])
    held.prompts.clear()
    assert run_cli.main(["7", "--reject", "設計を見直す"]) != 0
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"]) == ("waiting", "approve_merge")
    assert "設計を見直す" in held.prompts[0]  # 実装の AI へ却下の理由を渡す
    assert "merge" not in held.calls and (70, False) not in held.drafts


def test_指定の無い_Issue_は下書きにせず_承認を待たずにマージする(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"]) == ("done", "prototype")
    assert outside.drafts == [] and "merge" in outside.calls


def test_指定のある_Issue_は承認した先頭から進めば_もう一度下書きにして承認を待つ(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.required = True
    assert run_with_mode(repo, outside)["step"] == "approve_merge"
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.answer(job, True)
    (Path(job.data["worktree"]) / "b.txt").write_text("後から\n")
    git(Path(job.data["worktree"]), "add", "-A")
    git(Path(job.data["worktree"]), "commit", "-qm", "後から")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls and outside.drafts[-1] == (70, True)


def test_reject_の無い_light_の工程でも_指定のある_Issue_の却下は実装の工程へ戻る(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.required = True
    outside.issue_text = {"title": "文言を直す", "body": "画面の文言だけを変える"}
    assert run_with_mode(repo, outside)["mode"] == "light"
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "文言を見直す")
    outside.prompts.clear()
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")  # 指定の無い Issue は止まる（test_run_characterization）
    assert "文言を見直す" in outside.prompts[0] and "merge" not in outside.calls
