"""承認かマージを待つ間に、人が PR を GitHub で直接マージしたか閉じた後の `ndf run` の続き（#7180）。

本物の Git のリモートへマージし、PR の状態だけを偽物で返す。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import fake_redmine
import pytest
from ndf.adapters.github import Pull
from ndf.domains.run import approval_text, claims, flow, merged_outside, report
from ndf.domains.run.outside import Outside

from .conftest import git
from .test_run import _with_phase, run_with_mode
from .test_run_deploys import NG, OK, DeployFake, _with_delivery
from .test_run_on_github import LIGHT, OnGitHub, _declare
from .test_run_redmine import RedmineFake, redmine_repo  # noqa: F401 fixture

BRANCH = "run/7"


class Outer(OnGitHub):
    """PR 70 を人が GitHub で操作できる偽物。`ended` は、マージされたか閉じた PR。"""

    ended: Optional[Pull] = None

    def ended_pull(self, pr: int) -> Optional[Pull]:
        return self.ended

    def pull_merged(self, pr: int) -> bool:
        return self.ended is not None and self.ended.merged

    def set_draft(self, pr: int, draft: bool) -> None:
        assert self.ended is None, "終わった PR の下書きを変えた"
        super().set_draft(pr, draft)

    def finish(self, merged: bool, head: str) -> None:
        self.ended = Pull(70, "closed", merged, head, BRANCH, "main", "", "", "octocat", "OWNER")


def _origin(repo: Path) -> Path:
    return repo.parent / "origin.git"


def _merge(repo: Path, outside: Outer, squash: bool = False, more: bool = False, delete: bool = True) -> None:
    """人が GitHub で PR をマージする。`more` なら、マージの前に PR へコミットを足す。`delete` なら GitHub が作業ブランチを消す。"""
    other = repo.parent / "other"
    git(repo.parent, "clone", "-q", str(_origin(repo)), str(other))
    git(other, "switch", "-q", BRANCH)
    if more:
        (other / "b.txt").write_text("人が足した\n")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "人が足した")
        git(other, "push", "-q")
    head = git(other, "rev-parse", "HEAD").strip()
    git(other, "switch", "-q", "main")
    if squash:
        git(other, "merge", "-q", "--squash", BRANCH)
        git(other, "commit", "-qm", "PR 70")
    else:
        git(other, "merge", "-q", "--no-ff", "-m", "PR 70", BRANCH)
    git(other, "push", "-q", "origin", "main")
    # GitHub は、消えた作業ブランチの先頭を refs/pull/ に残し、ID での取得も受ける
    git(_origin(repo), "update-ref", "refs/pull/70/head", head)
    git(_origin(repo), "config", "uploadpack.allowAnySHA1InWant", "true")
    if delete:
        git(_origin(repo), "update-ref", "-d", f"refs/heads/{BRANCH}")
    outside.finish(True, head)


def _review_wait(repo: Path, outside: Outer) -> dict[str, Any]:
    _declare(repo, "web-trunk", approval={"via": "review"})
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    return data


def _branches(repo: Path) -> list[str]:
    return git(_origin(repo), "for-each-ref", "--format=%(refname:short)", "refs/heads").split()


@pytest.mark.parametrize("squash", [False, True])
@pytest.mark.parametrize("more", [False, True])
@pytest.mark.parametrize("advanced", [False, True])
def test_レビューの承認の無いまま外でマージされた_PR_は_待たずに片付けまで進み_作業ブランチを_push_し直さない(
    repo: Path, squash: bool, more: bool, advanced: bool
) -> None:
    outside = Outer(repo)
    tree = Path(_review_wait(repo, outside)["worktree"])
    _merge(repo, outside, squash=squash, more=more)
    if advanced:  # 作業場所の先頭が、マージの後のコミットへ進む
        git(tree, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main")
    git(_origin(repo), "config", "core.logAllRefUpdates", "always")
    data = run_with_mode(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls[-1] == "close" and "merge" not in outside.calls
    assert outside.calls.count("ask") == 1 and not tree.exists()
    assert _branches(repo) == ["main"]
    assert not (_origin(repo) / "logs/refs/heads" / BRANCH).exists()  # 一度も push し直していない


def test_記録と_Issue_に_レビューの承認でなく人が外でマージしたことを_1_行残す(repo: Path) -> None:
    outside = Outer(repo)
    _review_wait(repo, outside)
    _merge(repo, outside)
    data = run_with_mode(repo, outside)
    assert data.get("merge_approved_head") is None and data["approvals"] == []
    assert next(t for t in data["times"][::-1] if t["step"] == "approve_merge")["skipped"]
    note = data[merged_outside.KEY]
    assert note["pr"] == 70 and "人が GitHub で PR #70 をマージした" in note["note"]
    assert outside.notes == [(7, merged_outside.HEADING, note["note"])] and "\n" not in note["note"]
    assert approval_text.asking_line(f"{merged_outside.HEADING}\n\n{note['note']}", 7) is None  # 次の実行が指定と読まない


def test_Issue_に_1_行を書けなくても片付けまで進む(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Outer(repo)
    _review_wait(repo, outside)
    _merge(repo, outside)

    def broken(number: int, heading: str, text: str) -> None:
        raise RuntimeError("届かない")

    monkeypatch.setattr(outside, "note_in_issue", broken)
    assert run_with_mode(repo, outside)["status"] == "done"


def _commit(tree: Path) -> str:
    (tree / "late.txt").write_text("後から\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "後から足した")
    return git(tree, "rev-parse", "--short", "HEAD").strip()


@pytest.mark.parametrize("human", [False, True])
def test_作業の一部がマージに入っていなければ_入っていないコミットだけを挙げて止まる(repo: Path, human: bool) -> None:
    outside = Outer(repo)
    data = _human_wait(repo, outside) if human else _review_wait(repo, outside)
    first = git(Path(data["worktree"]), "rev-parse", "--short", "HEAD").strip()
    _merge(repo, outside, squash=True)
    late = _commit(Path(data["worktree"]))
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "merge" if human else "approve_merge")
    assert f"{late} 後から足した" in data["reason"] and first not in data["reason"]
    assert "close" not in outside.calls and _branches(repo) == ["main"]


def _human_wait(repo: Path, outside: Outer) -> dict[str, Any]:
    _declare(repo, "web-trunk", merge={"actor": "human"})
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "merge"), data.get("reason")
    return data


def _answer_wait(repo: Path, outside: Outer) -> dict[str, Any]:
    _with_phase(repo, "initial")
    outside.required = "ラベルによる指定"
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], outside.draft) == ("waiting", "approve_merge", True)
    return data


WAITS = [_review_wait, _answer_wait, _human_wait]


@pytest.mark.parametrize("wait", WAITS)
def test_承認の後に続きが流れる前に外でマージされても_残す_1_行は承認の有無を述べない(repo: Path, wait: Any) -> None:
    outside = Outer(repo)
    wait(repo, outside)
    outside.approved = True  # GitHub のレビューでの承認
    if wait is _answer_wait:
        flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    _merge(repo, outside)
    data = run_with_mode(repo, outside)
    assert data["status"] == "done" and len(data["approvals"]) == (wait is _answer_wait), data["reason"]
    text = "承認を待つ間に人が GitHub で PR #70 をマージした"
    assert data[merged_outside.KEY]["note"] == text and outside.notes == [(7, merged_outside.HEADING, text)]


@pytest.mark.parametrize("wait", WAITS)
def test_マージされずに閉じた_PR_は_待ちに戻らず理由を出して止まる(repo: Path, wait: Any) -> None:
    outside = Outer(repo)
    data = wait(repo, outside)
    outside.finish(False, git(Path(data["worktree"]), "rev-parse", "HEAD").strip())
    for _ in range(2):  # 流し直しても、待ちにはならない
        data = run_with_mode(repo, outside)
        assert data["status"] == "stopped" and "PR #70 がマージされずに閉じられた" in data["reason"]
    assert "close" not in outside.calls and outside.calls.count("ask") == 1


@pytest.mark.parametrize("wait", WAITS[1:])
def test_回答を待つ形と人がマージする設定でも_外でマージされれば片付けまで進み_1_行残す(repo: Path, wait: Any) -> None:
    outside = Outer(repo)
    wait(repo, outside)
    _merge(repo, outside, squash=True)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["approvals"]) == ("done", []), data["reason"]
    assert data.get("merge_approved_head") is None and len(outside.notes) == 1
    assert outside.calls[-1] == "close" and _branches(repo) == ["main"]


def test_マージの後に却下の回答があれば_却下を先に扱い実装からやり直す(repo: Path) -> None:
    outside = Outer(repo)
    _answer_wait(repo, outside)
    _merge(repo, outside, delete=False)
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "作り直す")
    run_with_mode(repo, outside)
    assert outside.calls.count("ask") == 2 and "作り直す" in outside.prompts[-1]


@pytest.mark.parametrize("conclusion", [OK, NG])
def test_外でマージされた後も_デプロイの結果を確かめ_落ちていれば_Issue_を閉じない(repo: Path, conclusion: dict) -> None:
    class Deployed(Outer, DeployFake):
        def __init__(self) -> None:
            DeployFake.__init__(self, repo, conclusion)
            self.issue_text, self.merged, self.approved = LIGHT, False, False

    _with_delivery(repo)
    outside = Deployed()
    data = _review_wait_as_is(repo, outside)
    head = git(Path(data["worktree"]), "rev-parse", "HEAD").strip()
    DeployFake.merge(outside, 70, head)  # リモートの main へ入れる（`calls` の merge はこの 1 回だけ）
    outside.finish(True, head)
    data = run_with_mode(repo, outside)
    assert outside.asked and outside.calls.count("merge") == 1
    want = ("done", "close") if conclusion is OK else ("stopped", "merge")
    assert (data["status"], outside.calls[-1]) == want


def _review_wait_as_is(repo: Path, outside: Outer) -> dict[str, Any]:
    """届け先を持つ今の設定のまま、承認をレビューで取る形にして待たせる。"""
    path = repo / ".ndf/project.json"
    project = json.loads(path.read_text())
    project["branch_strategy"]["approval"]["via"] = "review"
    path.write_text(json.dumps({**project, "phase": "production"}))
    git(repo, "commit", "-qam", "レビューで承認する")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    return data


def test_設計の承認が決まっていない続きは_外でマージされても止まる(repo: Path) -> None:
    """#6551 の止まりは、マージ済みの PR でも変えない。"""
    outside = Outer(repo)
    _review_wait(repo, outside)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    row = "decide: 設計の承認: https://github.com/o/r/pull/60"
    job.data["before"] = {"pr": 60, "unmet": [row], "unmet_code": True}
    flow.keep(job)
    _merge(repo, outside)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "merge") and "設計の承認がまだ決まっていない" in data["reason"]
    assert report.status_row(data)["route"]["cause"]["kind"] == "issue"  # 設定を変えても無くならない待ち（#7649）


def test_待つ間にマージされた_Issue_は_本文が書き換えられても実装からやり直さない(repo: Path) -> None:
    outside = Outer(repo)
    _review_wait(repo, outside)
    outside.issue_text = {**LIGHT, "body": "書き換えた本文"}
    _merge(repo, outside)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    claims.redo_if_edited(job, outside)
    assert job.data["step"] == "approve_merge"
    assert run_with_mode(repo, outside)["status"] == "done" and outside.calls.count("ask") == 1


def test_Redmine_のチケットでも_外でマージされれば_チケットを閉じ_外でマージしたことを残す(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],  # noqa: F811
) -> None:
    repo, fake = redmine_repo

    class Ticketed(RedmineFake, Outer):
        def __init__(self) -> None:
            RedmineFake.__init__(self, repo)

    outside = Ticketed()
    _review_wait(repo, outside)
    branch = outside.pushed[0]
    head = git(_origin(repo), "rev-parse", branch).strip()
    git(repo, "fetch", "-q")
    git(repo, "merge", "-q", "--no-ff", "-m", "PR 70", f"origin/{branch}")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(_origin(repo), "update-ref", "-d", f"refs/heads/{branch}")
    outside.finish(True, head)
    data = run_with_mode(repo, outside)
    assert data["status"] == "done", data["reason"]
    ticket = fake.issues[7]
    assert ticket["status_id"] == 5 and "人が GitHub で PR #70 をマージした" in outside.tracker().body(7)
    assert any("人が GitHub で https://github.com/o/r/pull/70 をマージした" in j["notes"] for j in ticket["journals"])


def test_承認した後に先頭が進んで聞き直す間に外でマージされても_人が外でマージしたことが残る(repo: Path) -> None:
    outside = Outer(repo)
    data = _review_wait(repo, outside)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.data["merge_approved_head"] = git(Path(data["worktree"]), "rev-parse", "HEAD~1").strip()
    flow.keep(job)
    _merge(repo, outside)
    data = run_with_mode(repo, outside)
    assert data["status"] == "done" and data[merged_outside.KEY]["pr"] == 70


def test_開いている_PR_は今までどおり承認を待つ(repo: Path) -> None:
    outside = Outer(repo)
    _review_wait(repo, outside)
    assert run_with_mode(repo, outside)["status"] == "waiting"


def test_PR_の状態は_開いていれば_None_で_マージか閉じていれば_PR(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # conftest の差し替えを外して本物を読む
    out = Outside(Path("."), "o/r", "Read")
    for merged, state, ended in ((False, "open", False), (True, "closed", True), (False, "closed", True)):
        pull = SimpleNamespace(merged=merged, state=state)
        out._hub = lambda pull=pull: SimpleNamespace(pull=lambda pr: pull)  # type: ignore[method-assign,misc]
        assert out.ended_pull(70) is (pull if ended else None)
