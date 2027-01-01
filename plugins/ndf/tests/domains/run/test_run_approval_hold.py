"""この PR の中身から決まるマージの前の承認（#7958）: 差分が設定の承認の要る所に触れるか、残りの `decide:` の行がマージの前の
判断を求めていれば、承認を版上げの PR で取る設定でも、承認があるまでマージしない。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import pytest
from strategy_fixture import section
from ndf.core import branch_strategy
from ndf.domains.run import approval_text, flow, gate
from ndf.domains.run.outside import Failed, Outside

from .conftest import git
from .test_run import Fake, _with_phase, approved_at, run_with_mode
from .test_run_on_github import BOT, BotHub, OnGitHub, _declare

BEFORE = "decide: マージの前に、a.txt の差分を承認するか"
LATER = "decide: 次に対応する言語を A と B のどちらにするか"


def _repo_with(repo: Path, paths: Sequence[str], kind: str = "web-develop", phase: str = "production") -> Fake:
    """承認の要る所が `paths`（空なら書かない）のリポジトリ。偽物の AI はいつも `a.txt` を変える。"""
    strategy = section(kind)
    if paths:
        strategy["approval"]["required_paths"] = list(paths)
    _with_phase(repo, phase)
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": strategy}))
    git(repo, "commit", "-qam", "ブランチ戦略")
    for branch in {strategy["branches"]["base"], "main"}:
        git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    return Fake(repo)


def _commit(tree: Path, name: str, text: str) -> None:
    (tree / name).write_text(text)
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", f"{name} を変える")


def test_承認を版上げの_PR_で取る設定でも_承認の要る所に触れる_PR_は承認があるまでマージしない(repo: Path) -> None:
    outside = _repo_with(repo, ["docs/**", "a.txt"])
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["base"]) == ("waiting", "approve_merge", "develop"), data.get("reason")
    assert "merge" not in outside.calls and outside.draft
    data = approved_at(repo, outside, "approve_merge")
    assert data["status"] == "done" and "merge" in outside.calls and not outside.draft


def test_承認の資料に_承認が要る理由と当たったファイルが出る(repo: Path) -> None:
    approval = run_with_mode(repo, _repo_with(repo, ["*.txt"]))["approval"]
    assert "承認の要る所" in approval["asked_by"] and "a.txt" in approval["asked_by"]
    assert any(approval["asked_by"] in row["text"] for row in approval["brief"])  # 人が読む見出しの中にも出す
    cause = approval["route"]["cause"]
    assert (cause["key"], cause["value"]) == ("project.branch_strategy.approval.required_paths", ["*.txt"])


@pytest.mark.parametrize("paths", [[], ["docs/**", "b.txt"]])
def test_承認の要る所に触れないか_設定に無ければ_承認を問わずにマージする(repo: Path, paths: list[str]) -> None:
    outside = _repo_with(repo, paths)
    data = run_with_mode(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert "approval" not in data and outside.drafts == [] and "merge" in outside.calls


def test_承認を本番の_PR_で取る設定で_ほかに承認を待たない_PR_も_承認の要る所に触れれば待つ(repo: Path) -> None:
    free = _repo_with(repo, [], "web-trunk", "initial")
    strategy = json.loads((repo / ".ndf/project.json").read_text())["branch_strategy"]
    for env in strategy.get("deploy_environments", []):
        env.pop("approval", None)
    assert strategy["approval"]["target"] == "production_pr"

    def write(paths: Optional[list[str]]) -> None:
        if paths is not None:
            strategy["approval"]["required_paths"] = paths
        path = repo / ".ndf/project.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": strategy}))
        git(repo, "commit", "-q", "--allow-empty", "-am", "設定を変える")
        git(repo, "pull", "-q", "--no-edit", "--no-rebase", "origin", "main")
        git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")

    write(None)
    assert run_with_mode(repo, free, 7)["status"] == "done"  # 承認の要る所のほかは、同じ設定で承認を待たない
    write(["a.txt"])
    outside = Fake(repo)
    data = run_with_mode(repo, outside, 8)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    assert "merge" not in outside.calls


def test_承認の後に当たる所の差分が変わったら_もう一度承認を求める(repo: Path) -> None:
    outside = _repo_with(repo, ["a.txt"])
    data = run_with_mode(repo, outside)
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    _commit(Path(data["worktree"]), "a.txt", "承認の外\n")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "+承認の外" in data["approval"]["reask"] and "merge" not in outside.calls


@pytest.mark.parametrize(("path", "asks"), [("a.txt", True), ("b.txt", False)])
def test_CI_の失敗の直しが当たる所の差分を変えたときだけ_承認を引き継がずに聞き直す(repo: Path, path: str, asks: bool) -> None:
    """ほかの直しは承認を引き継ぐ（#7024）。偽物の AI の実装は `a.txt` と `b.txt` を、直しは `a.txt` だけを変える。"""
    outside = _repo_with(repo, [path])
    ask = outside.ask

    def ask_with_b(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Any:
        (worktree / "b.txt").write_text("b\n")
        return ask(prompt, worktree, step, env)

    outside.ask = ask_with_b  # type: ignore[method-assign]
    assert run_with_mode(repo, outside)["status"] == "waiting"
    outside.merge_errors = [Failed("#70 の CI が 1 件落ちた", "E assert")]
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"] == "waiting") is asks, data.get("reason")
    assert bool(data.get("reask")) is asks


def test_承認の工程を通った後に当たる所へ触れた先頭は_マージせずに承認へ戻す(repo: Path) -> None:
    outside = _repo_with(repo, ["b.txt"])
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.data.update(worktree=str(repo), remote="origin", base="develop")
    gate.hold_to_approved(job, git(repo, "rev-parse", "HEAD").strip())
    git(repo, "switch", "-qc", "work")
    _commit(repo, "b.txt", "後から\n")
    with pytest.raises(flow.Unapproved, match="b.txt"):
        gate.hold_to_approved(job, git(repo, "rev-parse", "HEAD").strip())


def test_文字でないファイルの中身が変わっても_承認を引き継がない(repo: Path) -> None:
    outside = _repo_with(repo, ["a.bin"])
    git(repo, "switch", "-qc", "work")
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    heads = []
    for data in (b"\0one", b"\0two"):
        (repo / "a.bin").write_bytes(data)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "バイナリ")
        heads.append(git(repo, "rev-parse", "HEAD").strip())
    job.data.update(worktree=str(repo), remote="origin", base="develop", merge_approved_head=heads[0])
    with pytest.raises(flow.Unapproved):
        gate.hold_to_approved(job, heads[1])


def test_マージの前の判断を求める_decide_の行があれば_マージせずに質問し_承認の後は残りに出さない(repo: Path) -> None:
    outside = _repo_with(repo, [])
    outside.unmet = (BEFORE, LATER)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    assert BEFORE in data["approval"]["asked_by"] and LATER not in data["approval"]["asked_by"]
    assert "merge" not in outside.calls
    data = approved_at(repo, outside, "approve_merge")
    assert "merge" in outside.calls and data["unmet"] == [LATER]
    assert outside.waited == [(7, [LATER])]  # 済んだ質問を、マージの後に着手の条件へ出さない
    assert BEFORE not in outside.updated[-1][2] and LATER in outside.updated[-1][2]


def test_マージの前の判断を求めない_decide_の行では止まらず_行は着手の条件へ入る(repo: Path) -> None:
    outside = _repo_with(repo, [])
    outside.unmet = (LATER,)
    data = run_with_mode(repo, outside)
    assert "approval" not in data and "merge" in outside.calls
    assert outside.waited == [(7, [LATER])]


@pytest.mark.parametrize(("paths", "unmet", "reason"), [(["a.txt"], (), "a.txt"), (["b.txt"], (BEFORE,), BEFORE)])
def test_承認をレビューで取る設定では_この_PR_の中身の理由があっても_回答でなくレビューの承認を待つ(
    repo: Path, paths: list[str], unmet: tuple[str, ...], reason: str
) -> None:
    _declare(repo, "web-trunk", approval={"via": "review", "required_paths": paths})
    outside = OnGitHub(repo)
    outside.unmet = unmet
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    approval = data["approval"]
    assert (approval["on_github"]["wait"], approval["route"]["waits_for"]) == ("review", "review")
    assert reason in approval["asked_by"] and not outside.draft  # 理由を添え、レビューを受けられるよう下書きを外す
    with pytest.raises(flow.NotWaiting):
        flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    assert run_with_mode(repo, outside)["status"] == "waiting" and "merge" not in outside.calls
    outside.approved = True
    data = run_with_mode(repo, outside)
    assert (data["status"], outside.heads) == ("done", [data["merge_approved_head"]])


def test_承認の要る所に触れた_PR_は_設定した_bot_のレビューだけではマージしない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _declare(repo, "web-trunk", approval={"via": "review", "bots": [BOT], "required_paths": ["a.txt"]})
    outside = OnGitHub(repo)
    monkeypatch.setattr(outside, "reviewed", lambda *args: Outside.reviewed(outside, *args))
    hub = BotHub("REVIEW_REQUIRED")
    monkeypatch.setattr(outside, "_hub", lambda: hub)
    assert "bots" not in run_with_mode(repo, outside)["approval"]["on_github"]
    head = git(repo / ".worktrees/run/7", "rev-parse", "HEAD").strip()
    hub.decision, hub.rows = "APPROVED", ((BOT, "APPROVED", head),)
    assert run_with_mode(repo, outside)["status"] == "waiting" and "merge" not in outside.calls


def test_人が_Issue_に付けた指定だけなら_レビューで取る設定でも今までどおり回答で承認する(repo: Path) -> None:
    _declare(repo, "web-trunk", approval={"via": "review"})
    outside = OnGitHub(repo)
    outside.required = "ラベル ndf: approve-before-merge"
    data = run_with_mode(repo, outside)
    assert "on_github" not in data["approval"] and outside.draft
    assert approved_at(repo, outside, "approve_merge")["status"] == "done"


@pytest.mark.parametrize(
    ("row", "asks"),
    [
        ("decide: この 2 ファイルの差分をマージの前に承認するか", True),
        ("decide: マージ前に、A と B のどちらにするか", True),
        ("decide: オーナーの承認を得るまでマージしない", True),
        ("decide: approve the diff before merging", True),
        (LATER, False),
        ("decide: マージ前の値へ戻すか", False),
        ("decide: 設計の承認: https://github.com/o/r/pull/70", False),
    ],
)
def test_decide_の行がマージの前の判断を求めているかは文で決まる(row: str, asks: bool) -> None:
    assert approval_text.asks_before_merge(row) is asks


@pytest.mark.parametrize(("paths", "ok"), [(["AGENTS.md", ".github/**"], True), ([], False), ([""], False), ("AGENTS.md", False)])
@pytest.mark.parametrize("kind", ["web-develop", "web-trunk"])
def test_承認の要る所は設定にパスの並びで書ける(kind: str, paths: object, ok: bool) -> None:
    declared = section(kind)
    declared["approval"]["required_paths"] = paths
    assert (branch_strategy.validate(declared) == []) is ok
