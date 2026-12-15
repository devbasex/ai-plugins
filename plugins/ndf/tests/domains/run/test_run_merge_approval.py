"""`ndf run` の本番へのマージの承認（#5851）: 運用中のフェーズでだけ止まり、承認した先頭でだけマージする。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from pathlib import Path

import pytest
from strategy_fixture import section

from ndf.domains.run import flow
from ndf.domains.run.outside import Behind

from .conftest import git
from .test_run import Fake, _with_phase, approved_at, run_with_mode
from .test_run_verify import VerifyFake, _with_verify, drive_standard

LIGHT = {"title": "文言を直す", "body": "画面の文言だけを変える"}


def _light(main: Path, phase: str) -> Fake:
    _with_phase(main, phase)
    outside = Fake(main)
    outside.issue_text = LIGHT
    return outside


def _head(data: dict) -> str:
    return git(Path(data["worktree"]), "rev-parse", "HEAD").strip()


def test_運用中は本番へのマージの前に承認で止まり_承認の後にだけ承認した先頭でマージする(repo: Path) -> None:
    outside = _light(repo, "production")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls
    approval = data["approval"]
    assert (approval["what"], approval["pulls"], approval["head"]) == ("本番へのマージ", ["https://github.com/o/r/pull/70"], _head(data))
    assert approval["into"] == "承認すると main へマージし、本番へ反映され得る"
    # 無い材料は「無し」でなく名前で書く
    assert any("検証ブランチ（branches.verify）の設定が無い" in r for r in approval["risks"])
    again = Fake(repo)
    assert run_with_mode(repo, again)["step"] == "approve_merge" and again.calls == []  # 回答が無ければ止まり続ける
    data = approved_at(repo, again, "approve_merge")
    assert (data["status"], again.calls, again.heads) == ("done", ["merge", "close"], [approval["head"]])
    assert data["merge_approved_head"] == approval["head"]


def test_承認の後に作業ブランチへコミットが足されるとマージせずに止まり_もう一度承認を求める(repo: Path) -> None:
    outside = _light(repo, "early")
    data = run_with_mode(repo, outside)
    shown = data["approval"]["head"]
    tree = Path(data["worktree"])
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    (tree / "b.txt").write_text("承認の外\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-m", "承認の外のコミット")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls
    assert data["approval"]["head"] != shown and "承認した" in data["approval"]["reask"]
    data = approved_at(repo, outside, "approve_merge")  # 新しい先頭を承認すれば、その先頭でマージする
    assert (data["status"], outside.heads) == ("done", [data["merge_approved_head"]])


def test_マージ先をマージして先頭が進めば_マージせずに承認へ戻る(repo: Path, tmp_path: Path) -> None:
    outside = _light(repo, "early")
    outside.merge_errors = [Behind("遅れている")]
    run_with_mode(repo, outside)
    other = tmp_path / "other"  # 承認を待つ間に、マージ先が進む
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    (other / "c.txt").write_text("別の変更\n")
    git(other, "add", "-A")
    git(other, "commit", "-m", "別の変更")
    git(other, "push")
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert outside.calls.count("merge") == 1 and "作業ブランチの先頭が" in data["approval"]["reask"]
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], outside.heads[-1]) == ("done", data["merge_approved_head"])


def test_初期開発では止まらず_フェーズの無いリポジトリは運用中として止まる(repo: Path) -> None:
    unknown = Fake(repo)
    unknown.issue_text = LIGHT
    data = run_with_mode(repo, unknown, 8)
    assert (data["step"], data["mode"]["users"]) == ("approve_merge", "production")
    outside = _light(repo, "initial")
    data = run_with_mode(repo, outside)
    assert data["status"] == "done" and "approval" not in data
    assert outside.calls[-2:] == ["merge", "close"]


def _with_control(main: Path, **values: object) -> None:
    """変更管理の設定（`change_control`）を足して、宛て先のブランチへ push する。"""
    path = main / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "change_control": values}))
    git(main, "commit", "-qam", "変更管理の設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main")


def test_承認を受け取るのはサービスの責任者が渡したものだけ(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import cli as run_cli

    outside = _light(repo, "production")
    _with_control(repo, service_owners=["Owner"])
    data = run_with_mode(repo, outside)
    assert (data["step"], data["approval"]["approvers"]) == ("approve_merge", ["Owner"])
    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools, account=None: outside)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    outside.who = "someone"
    with pytest.raises(flow.NotApprover, match="サービスの責任者（Owner）だけ"):
        run_cli._run_all([7], 1, repo, (True, None))
    assert "merge" not in outside.calls
    # ndf queue が代わりに打った承認でも人へ届くよう、受け取らなかった理由を承認の材料に残して待ち続ける
    waiting = flow.Job.open(7, repo / ".ndf/run", repo, outside).data
    assert waiting["status"] == "waiting" and "someone は当たらない" in waiting["approval"]["refused"]
    outside.who = "owner"  # GitHub の login は大文字と小文字を区別しない
    (job,) = run_cli._run_all([7], 1, repo, (True, None))
    assert job.data["status"] == "done" and job.data["approvals"][0]["by"] == "owner"


def test_変更を止める期間は本番へ出さずに止まる(repo: Path) -> None:
    outside = _light(repo, "production")
    _with_control(repo, freezes=[{"from": "2000-01-01", "to": "2999-12-31", "reason": "決算"}])
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["step"]) == ("stopped", "merge") and "決算" in data["reason"]
    assert "merge" not in outside.calls


def test_本番でない開発のブランチへのマージでは止まらない(repo: Path) -> None:
    outside = _light(repo, "production")
    project = json.loads((repo / ".ndf/project.json").read_text())
    project["branch_strategy"] = section("web-develop")  # branches.base が develop、本番は main
    (repo / ".ndf/project.json").write_text(json.dumps(project))
    git(repo, "commit", "-qam", "develop の始め")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/develop")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["base"]) == ("done", "develop")
    assert "approval" not in data


def test_検証ブランチのデプロイの後に止まり_デプロイの_URL_を材料に載せる(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    _with_phase(repo, "early")
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside, land=False)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert outside.calls[-1] == "deploy deploy-qa.yml" and "merge" not in outside.calls
    assert data["approval"]["deploys_checked"] == [
        "qa/epsilon: デプロイが通った https://github.com/o/r/actions/runs/1（PR https://github.com/o/r/pull/80）"
    ]


def test_版上げの_PR_の承認を待つと材料を返し_Issue_を省いた_release_と_approve_で進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli
    from ndf.domains.run import release as run_release

    asked: list[bool] = []

    def release(level: str, main: Path, rows: object, approve: bool) -> dict:
        asked.append(approve)
        if not approve:
            raise run_release.ApprovalWaiting({"what": "本番へのリリース", "pr": "https://github.com/o/r/pull/9"})
        return {"version": "1.2.4"}

    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    monkeypatch.setattr(run_cli.importlib, "import_module", lambda name: SimpleNamespace(release=release))
    assert run_cli.main(["--release", "patch"]) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["metrics"]["release"]["approval"]["pr"] == "https://github.com/o/r/pull/9"
    assert "利用者が承認した後にだけ --release patch --approve" in out["cause"]["detail"]
    assert run_cli.main(["--release", "patch", "--approve"]) == 0
    assert asked == [False, True]
    with pytest.raises(SystemExit):
        run_cli.main(["--reject", "遅い"])  # 却下には Issue の番号が必要
