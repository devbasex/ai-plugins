"""`ndf run` のマージの工程: マージ先との衝突と遅れを直す・push した HEAD でマージする・必須のチェックを待つ。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters.github import Pull
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Answer, Behind, Conflict, Failed, Outside

from .conftest import git
from .test_run import Fake, drive


def test_マージ先との衝突は_AI_が直してからマージする(repo: Path, tmp_path: Path) -> None:
    outside = Fake(repo)
    other = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))

    def moved(*args: object, **kwargs: object) -> Answer:
        if not outside.prompts:  # 実装の間に、マージ先の同じ行が変わる
            (other / "a.txt").write_text("other\n")
            git(other, "commit", "-am", "別の変更")
            git(other, "push")
        return Fake.ask(outside, *args, **kwargs)  # type: ignore[arg-type]

    outside.ask = moved  # type: ignore[method-assign]
    outside.merge_errors = [Behind("衝突")]
    assert drive(repo, outside)["status"] == "done"
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]
    assert git(tmp_path / "origin.git", "log", "--format=%s", "main").splitlines() == ["別の変更", "始め"]


@pytest.mark.parametrize(
    ("failing", "states", "repairs"),
    [(1, ["done"], 1), (4, ["stopped", "done"], 3)],  # 直しの上限で止まっても、次の実行が検査から続けて push する
)
def test_衝突なくマージ先をマージした後の検査の落ちは_push_の前に_AI_が直す(
    repo: Path, tmp_path: Path, failing: int, states: list[str], repairs: int
) -> None:
    origin, other = tmp_path / "origin.git", tmp_path / "other"
    git(tmp_path, "clone", str(origin), str(other))
    pushed: list[list[str]] = []  # 検査のコマンドを流した時点で push 済みのブランチのファイル

    class Moving(Fake):
        def command(self, *args: Any, **kwargs: Any) -> Optional[str]:
            if "pr" in self.calls:
                pushed.append(git(origin, "ls-tree", "--name-only", "run/7").split())
            return super().command(*args, **kwargs)

        def merge(self, *args: Any, **kwargs: Any) -> None:
            if "merge" not in self.calls:  # CI を待つ間に、マージ先へ別のファイルが入る
                (other / "b.txt").write_text("other\n")
                git(other, "add", "-A")
                git(other, "commit", "-m", "別の変更")
                git(other, "push")
                self.failing = failing
                self.merge_errors = [Behind("遅れている")]
            super().merge(*args, **kwargs)

    outside = Moving(repo)
    runs = [drive(repo, outside) for _ in states]
    assert [d["status"] for d in runs] == states
    assert (runs[-1]["repairs"], runs[-1]["conflicts"]) == (repairs, 0)
    assert outside.calls[:6] == ["ask", "check", "pr", "merge", "check", "ask"] and outside.calls[-3:] == ["check", "merge", "close"]
    assert outside.calls.count("merge") == 2
    assert "だめな所" in outside.prompts[1]
    assert not any("b.txt" in files for files in pushed)  # どの検査も、マージ先の変更を push する前に流す


def test_マージキューへの追加が衝突で断られたら_マージ先をマージして衝突を解く(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ndf.adapters import github, github_queue

    origin, other = tmp_path / "origin.git", tmp_path / "other"
    git(tmp_path, "clone", str(origin), str(other))
    states = iter(["unknown", "dirty"])  # 断りの直後は、GitHub がまだ衝突を計算している
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)

    class Hub(github.GitHub):
        """REST のマージを 405 で断り、1 回目の追加を衝突で断る GitHub。2 回目の追加は受け、すぐにマージする。"""

        adds = 0

        def pull(self, number: int, timeout: Optional[float] = None) -> Pull:
            state = next(states, "clean") if self.adds == 1 else "clean"
            head = git(origin, "rev-parse", "run/7").strip()
            return Pull(number, "open", self.adds == 2, head, "run/7", "main", "", state, "octocat", "OWNER")

        def in_merge_queue(self, number: int) -> bool:
            return False

        def allowed_merge_methods(self, branch: str) -> tuple[str, ...]:
            return ("merge",)

        def rest(self, *args: object, **kwargs: object) -> object:
            raise github.GitHubError("merge queue", status=405)

        def graphql(self, query: str, variables: dict, every_error: bool = False) -> dict:
            if "reviewDecision" in query:
                return {"repository": {"pullRequest": {"reviewDecision": None}}}
            if "enqueuePullRequest" not in query:
                return {"repository": {"pullRequest": {"id": "PR", "isMergeQueueEnabled": True, "isInMergeQueue": False}}}
            self.adds += 1
            if self.adds == 1:
                raise github.GitHubError("GraphQL の誤り: Pull request has merge conflicts and Pull request not in mergeable state")
            return {"enqueuePullRequest": {}}

    class Queued(Fake):
        hub = Hub("o/r", github.client(auth="t"))

        def _hub(self) -> github.GitHub:
            return self.hub

        def merge(self, pr: int, *args: Any, **kwargs: Any) -> None:
            self.calls.append("merge")
            if self.hub.adds == 0:  # CI を待つ間に、マージ先の同じ行が変わる
                (other / "a.txt").write_text("other\n")
                git(other, "commit", "-am", "別の変更")
                git(other, "push")
            Outside.merge(self, pr, *args, **kwargs)

    outside = Queued(repo)
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 1)
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]


def test_衝突は直す回数と別に数え_文書の_AI_をやり直さない(repo: Path) -> None:
    outside, failures = Fake(repo), [Conflict("衝突", "a.txt")] * 4 + [Failed("CI", "ログ")] * 3
    workflow = flow.load("prototype")
    actions = dict(steps.ACTIONS)

    def merge(job: flow.Job, step: object, failure: object) -> None:
        outside.calls.append("merge")
        if failures:
            raise failures.pop(0)

    actions["merge"] = merge
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, workflow, actions)
    assert job.data["status"] == "done"  # 衝突 4 回と CI 3 回は、どちらも上限（5 回・3 回）の内
    assert (job.data["repairs"], [t["step"] for t in job.data["times"]].count("resolve")) == (3, 4)
    assert "docs" not in [t["step"] for t in job.data["times"]][3:]  # 直した後は check から進め、文書をやり直さない


def test_push_の直後に古い_HEAD_が返っても_push_した_HEAD_でマージする(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import outside as outside_mod

    reads = iter(["old", "old", "new"])
    merged: list[str] = []
    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha=next(reads, "new")),
        in_merge_queue=lambda pr: False,
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": None}},
        merge=lambda pr, expect_head, method: (
            merged.append((expect_head, method)) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="")
        ),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_checks", lambda *a: None)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    monkeypatch.setattr(outside_mod.time, "sleep", lambda s: None)
    out.merge(70, "new", [], 60, 1, "merge")
    assert merged == [("new", "merge")]  # 古い HEAD を前提にマージせず、渡した方式で送る


@pytest.mark.parametrize("appears", [True, False])
def test_名前の違う集計のジョブを待ってマージし_実行が終わっても現れなければ種類を分けて止まる(
    monkeypatch: pytest.MonkeyPatch, appears: bool
) -> None:
    from types import SimpleNamespace

    from ndf.adapters import ci

    def check(name: str, rid: int) -> dict[str, Any]:
        times = {"started_at": "2026-12-14T10:00:00Z", "completed_at": "2026-12-14T10:13:08Z"}
        return {"id": rid, "name": name, "status": "completed", "conclusion": "success", "check_suite": {"id": 5}, **times}

    shards = [check(f"e2e-shard ({k})", k) for k in (1, 2, 3)]
    reads = iter([shards, [*shards, check("e2e", 9)]] if appears else [])
    suites = {"check_suites": [{"id": 5, "status": "in_progress" if appears else "completed"}]}
    merged: list[str] = []
    hub = SimpleNamespace(
        repo="o/r",
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha="new", mergeable=True),
        in_merge_queue=lambda pr: False,
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": None}},
        check_runs=lambda sha: next(reads, shards),
        rest=lambda *a, **k: suites,
        merge=lambda pr, expect_head, method: (
            merged.append(expect_head) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="")
        ),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    real = ci.Watch
    monkeypatch.setattr(ci, "Watch", lambda *a, **k: real(*a, **k, sleep=lambda s: None))
    if appears:
        out.merge(641, "new", ["e2e"], 60, 1)
        assert merged == ["new"]
        return
    with pytest.raises(Failed, match="#641 の必須のチェック e2e が現れない") as stopped:
        out.merge(641, "new", ["e2e"], 60, 1)
    assert stopped.value.note == {"kind": "check_missing", "checks": ["e2e"]}
    assert merged == []


# conftest が GitHub を読まない偽物へ差し替える前の、承認の前に CI の落ちを読む本物（#6391）
_REFUSE_FAILED_CHECKS = Outside.refuse_failed_checks


@pytest.mark.parametrize("conclusion", ["failure", "success", None])
def test_承認の前の_CI_の読みは待たずに_落ちた必須の検査だけをログ付きで失敗にする(
    monkeypatch: pytest.MonkeyPatch, conclusion: Optional[str]
) -> None:
    from types import SimpleNamespace

    done = {"status": "completed", "started_at": "2026-12-18T01:00:00Z", "completed_at": "2026-12-18T01:05:00Z"}
    run = {
        "id": 3,
        "name": "test",
        "conclusion": conclusion,
        **(done if conclusion else {"status": "in_progress", "started_at": "", "completed_at": ""}),
    }
    hub = SimpleNamespace(check_runs=lambda sha: [run], job_log=lambda job: "落ちたテストのログ", rest=lambda *a, **k: {"check_suites": []})
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    if conclusion != "failure":  # 通った・まだ動いている検査では止めない（待つのはマージの工程）
        _REFUSE_FAILED_CHECKS(out, 70, "new", ["test"])
        return
    with pytest.raises(Failed) as failed:
        _REFUSE_FAILED_CHECKS(out, 70, "new", ["test"])
    assert failed.value.log is not None and "落ちたテストのログ" in failed.value.log
