"""必須のチェックの結果が足りないとき、`ndf run --release` が設定 `release.ci` の CI を起動して待つ（#7372。本物の git と、偽の GitHub・偽の時計）。"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Optional

import git_sandbox
import pytest

from ndf.adapters import ci, github
from ndf.domains.run import release as run_release
from ndf.domains.run import release_approval
from ndf.domains.run import release_ci

from . import test_run_release, test_run_release_commit

made, tagged = test_run_release.made, test_run_release_commit.tagged
commit = test_run_release_commit._commit
asked = test_run_release_commit._asked

URL = "https://example.invalid/runs/1"
MINUTE = 60.0


def check(name: str, conclusion: Optional[str] = "success") -> dict:
    """チェック `name` の行。`conclusion` が None なら動いている。"""
    ended = "" if conclusion is None else "2027-01-08T00:00:00Z"
    status = "in_progress" if conclusion is None else "completed"
    return {"id": 1, "name": name, "status": status, "conclusion": conclusion, "started_at": "", "completed_at": ended}


class Actions:
    """必須のチェックが `test` と `lint` の GitHub の、チェックとワークフローの実行。`takes` は CI の所要の秒。"""

    def __init__(self, origin: object) -> None:
        self.origin, self.now, self.takes = origin, 0.0, 10 * MINUTE
        self.checks: dict[str, Callable[[], list[dict]]] = {}
        self.result = [check("test"), check("lint")]  # 起動した CI が終わると付くチェック
        self.runs: list[dict] = []
        self.dispatched: list[tuple[str, str]] = []
        self.at_dispatch: Callable[[], object] = lambda: None
        self.refusal: Optional[github.GitHubError] = None
        self.unreadable: Callable[[], int] = lambda: 0  # 実行を 1 件読むと GitHub が返す拒否の状態（0 なら読める）

    def rules(self, _branch: str) -> list[dict]:
        required = {"required_status_checks": [{"context": "test"}, {"context": "lint"}]}
        return [{"type": "required_status_checks", "parameters": required}]

    def check_runs(self, sha: str) -> list[dict]:
        return self.checks[sha]() if sha in self.checks else []

    def add_run(self, conclusion: Optional[str] = "success", event: str = "workflow_dispatch") -> None:
        """今の先頭の実行を足す。`takes` 秒の後に、`conclusion` で終わる。"""
        sha = git_sandbox.sh(self.origin, "rev-parse", "main", strip=True)
        ends, before = self.now + self.takes, self.checks.get(sha, list)
        self.runs.insert(0, {"id": len(self.runs) + 1, "head_sha": sha, "ends": ends, "conclusion": conclusion, "event": event})
        self.checks[sha] = lambda: before() + (self.result if self.now >= ends and conclusion != "cancelled" else [])

    def _row(self, run: dict) -> dict:
        ended = self.now >= run["ends"]
        return {
            **{k: run[k] for k in ("id", "head_sha")},
            "html_url": URL,
            "status": "completed" if ended else "in_progress",
            "conclusion": run["conclusion"] if ended else None,
        }

    def workflow_runs(self, _workflow: str, _branch: str, sha: str, timeout: object = None, event: Optional[str] = "push") -> list[dict]:
        return [self._row(r) for r in self.runs if r["head_sha"] == sha and event in (None, r["event"])]

    def workflow_run(self, number: int) -> dict:
        if status := self.unreadable():
            raise github.GitHubError(f"GitHub が断った（{status}）: GET /repos/o/r/actions/runs/{number}", status)
        return self._row(next(r for r in self.runs if r["id"] == number))

    def dispatch_workflow(self, workflow: str, branch: str) -> tuple[int, str]:
        if self.refusal is not None:
            raise self.refusal
        self.dispatched.append((workflow, branch))
        self.at_dispatch()
        self.add_run()
        return self.runs[0]["id"], URL

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def repo(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """CI の設定を書いた先頭（`head`）と、その前のコミット（`older`）に、チェックの結果が 1 つも無いリポジトリ。"""
    tagged.older = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    tagged.actions = actions = Actions(tagged.origin)
    monkeypatch.setattr(tagged.hub, "branch_rules", actions.rules)
    for name in ("check_runs", "workflow_runs", "workflow_run", "dispatch_workflow"):
        monkeypatch.setattr(tagged.hub, name, getattr(actions, name), raising=False)
    monkeypatch.setattr(ci, "check_suite_states", lambda *_: {})
    monkeypatch.setattr(ci, "Watch", functools.partial(ci.Watch, clock=lambda: actions.now, sleep=actions.sleep))
    monkeypatch.setattr(release_ci, "time", SimpleNamespace(monotonic=lambda: actions.now, sleep=actions.sleep))
    tagged.configure = lambda setting: _configure(tagged, monkeypatch, setting)
    tagged.configure({"workflow": "ci.yml"})
    return tagged


def _configure(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, setting: Optional[dict]) -> None:
    """設定 `release.ci` を `setting`（None なら無し）にした先頭のコミットを作る。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"].pop("ci", None)
    if setting is not None:
        project["branch_strategy"]["release"]["ci"] = setting
    test_run_release._write(made.work, ".ndf/project.json", project)
    made.head = commit(made, monkeypatch, "Merge pull request #7 from o/ci", "2027-01-06T00:00:00+00:00")


def stopped(made: SimpleNamespace, **given: object) -> str:
    """承認を求めず、タグも Release も作らずに停止理由を返す。"""
    with pytest.raises(run_release.ReleaseError) as caught:
        run_release.release("patch", made.work, **given)
    assert not isinstance(caught.value, run_release.ApprovalWaiting)
    assert made.releases == [] and git_sandbox.sh(made.origin, "tag", "--list", "sample--v2*", strip=True) == ""
    return str(caught.value)


def has(made: SimpleNamespace, sha: str, *rows: dict) -> None:
    made.actions.checks[sha] = lambda: list(rows)


@pytest.mark.parametrize("partial", [False, True], ids=["結果が無い", "一部だけ通った"])
@pytest.mark.parametrize("older_failed", [False, True], ids=["古い方も無い", "古い方が失敗"])
def test_7372_結果が足りなければ_最も新しいコミットで_1_回だけ起動し_通れば承認を求める(
    repo: SimpleNamespace, partial: bool, older_failed: bool
) -> None:
    if partial:
        has(repo, repo.head, check("lint"))
    if older_failed:
        has(repo, repo.older, check("test", "failure"), check("lint"))
    assert asked(repo)["head"] == repo.head
    assert repo.actions.dispatched == [("ci.yml", "main")]


def test_7372_起動した_CI_が落ちれば_落ちたチェックの名前と実行の_URL_を出して止まり_もう一度実行しても起動し直さない(
    repo: SimpleNamespace,
) -> None:
    repo.actions.result = [check("test"), check("lint", "failure")]
    reason = stopped(repo)
    assert "lint（check_failed）" in reason and "test" not in reason and URL in reason
    stopped(repo)
    assert len(repo.actions.dispatched) == 1


def test_7372_終わった_CI_が必要なチェックを作らなければ_足りない名前を出し_もう一度実行しても起動し直さない(repo: SimpleNamespace) -> None:
    repo.actions.result = [check("test")]
    for _ in range(2):
        reason = stopped(repo)
        assert "lint（missing）" in reason and URL in reason
    assert len(repo.actions.dispatched) == 1


@pytest.mark.parametrize("setting", [None, {"checks": ["leak"]}])
def test_7372_起動するワークフローの設定が無ければ_今までの理由で止まる(repo: SimpleNamespace, setting: Optional[dict]) -> None:
    repo.configure(setting)
    assert "必須のチェックがすべて通ったものが無い" in stopped(repo)
    assert repo.actions.dispatched == []


@pytest.mark.parametrize("conclusion", ["failure", "cancelled"])
def test_7372_最も新しいコミットが失敗していれば_起動せず今までの理由で止まる(repo: SimpleNamespace, conclusion: str) -> None:
    has(repo, repo.head, check("test", conclusion))
    reason = stopped(repo)
    assert "必須のチェックがすべて通ったものが無い" in reason and "test（check_failed）" in reason
    assert repo.actions.dispatched == []


def test_7372_待つ上限まで動き続けたコミットでは_起動しない(repo: SimpleNamespace) -> None:
    has(repo, repo.head, check("test", None))
    assert "必須のチェックがすべて通ったものが無い" in stopped(repo)
    assert repo.actions.dispatched == []


def test_7372_古い方が通っていれば_起動せずにそれを選ぶ(repo: SimpleNamespace) -> None:
    has(repo, repo.older, check("test"), check("lint"))
    assert asked(repo)["head"] == repo.older
    assert repo.actions.dispatched == []


@pytest.mark.parametrize("leak", [[], [check("leak", "failure")]], ids=["結果が無い", "落ちた"])
def test_7372_足して待つチェックが通らないコミットは_渡されても出さない(repo: SimpleNamespace, leak: list[dict]) -> None:
    has(repo, repo.head, check("test"), check("lint"), *leak)
    assert asked(repo)["head"] == repo.head  # 設定に書かなければ、必須のチェックだけで決まる
    release_approval.withdraw(repo.hub, run_release.places.resolve("ndf-run", repo.work), "")
    repo.configure({"checks": ["leak"]})
    has(repo, repo.head, check("test"), check("lint"), *leak)
    assert "leak" in stopped(repo)
    assert "leak" in stopped(repo, commit=repo.head)
    has(repo, repo.head, check("test"), check("lint"), check("leak"))
    assert asked(repo, commit=repo.head)["head"] == repo.head


def test_7372_渡されたコミットでは起動しない(repo: SimpleNamespace) -> None:
    assert "必須のチェックが通っていない" in stopped(repo, commit=repo.head)
    assert repo.actions.dispatched == []


def test_7372_起動の直前に_main_が進めば_CI_が確かめたコミットを出す(repo: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    pushed = []
    repo.actions.at_dispatch = lambda: pushed.append(
        commit(repo, monkeypatch, "Merge pull request #8 from o/x", "2027-01-07T00:00:00+00:00")
    )
    approval = asked(repo)
    assert [approval["head"]] == pushed
    assert "https://github.com/o/r/pull/8" in approval["pulls"]


def test_7372_待つ間に_main_が進んでも_出すコミットは変えない(repo: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    real, pushed = repo.actions.sleep, []

    def sleep(seconds: float) -> None:
        if not pushed:
            pushed.append(commit(repo, monkeypatch, "Merge pull request #8 from o/x", "2027-01-07T00:00:00+00:00"))
        real(seconds)

    monkeypatch.setattr(release_ci.time, "sleep", sleep)
    assert asked(repo)["head"] == repo.head and pushed


def test_7372_起動した_CI_の待つ上限は_前の待ちを差し引かずに数える(repo: SimpleNamespace) -> None:
    """古いコミットのチェックを 50 分待ってから起動した CI が 55 分かかっても（合わせて 105 分）、承認へ進む。"""
    actions = repo.actions
    actions.checks[repo.older] = lambda: [check("test", None if actions.now < 50 * MINUTE else "failure")]
    actions.takes = 55 * MINUTE
    assert asked(repo)["head"] == repo.head
    assert actions.now >= 105 * MINUTE and len(actions.dispatched) == 1


def test_7372_起動から上限を過ぎれば止まり_もう一度実行すると同じ実行の続きを待つ(repo: SimpleNamespace) -> None:
    repo.actions.takes = 70 * MINUTE
    reason = stopped(repo)
    assert "終わっていない" in reason and URL in reason
    assert asked(repo)["head"] == repo.head
    assert len(repo.actions.dispatched) == 1


def test_7372_起動した_CI_が取り消されれば_そう言って止まり_もう一度実行すると起動し直す(
    repo: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = repo.actions.add_run
    monkeypatch.setattr(repo.actions, "add_run", lambda: real("cancelled"))
    assert "取り消された" in stopped(repo)
    monkeypatch.setattr(repo.actions, "add_run", real)
    assert asked(repo)["head"] == repo.head
    assert len(repo.actions.dispatched) == 2


def test_7372_起動を断られたら_今までの理由に_GitHub_の回答を足して止まる(repo: SimpleNamespace) -> None:
    repo.actions.refusal = github.GitHubError("Workflow does not have 'workflow_dispatch' trigger", 422)
    reason = stopped(repo)
    assert "必須のチェックがすべて通ったものが無い" in reason
    assert "ci.yml" in reason and "workflow_dispatch" in reason


def test_7437_起動した直後の実行が_404_でも_読み直して終わりまで待ち_起動し直さない(repo: SimpleNamespace) -> None:
    actions = repo.actions
    actions.unreadable = lambda: 404 if actions.now < 30 else 0
    assert asked(repo)["head"] == repo.head
    assert actions.now >= actions.takes and len(actions.dispatched) == 1


def test_7437_起動した実行が_404_のままなら_実行の_ID_と理由を出して止まり_起動し直さない(repo: SimpleNamespace) -> None:
    actions = repo.actions
    actions.unreadable = lambda: 404
    with pytest.raises(github.GitHubError, match=r"404.*/actions/runs/1$"):
        run_release.release("patch", repo.work)
    assert MINUTE <= actions.now < 2 * MINUTE and len(actions.dispatched) == 1


@pytest.mark.parametrize(("found", "status"), [(False, 403), (True, 404)], ids=["起動した実行の 403", "見つけた実行の 404"])
def test_7437_起動した実行の_404_のほかは_読み直さずに止まる(repo: SimpleNamespace, found: bool, status: int) -> None:
    actions = repo.actions
    if found:
        actions.add_run()
    actions.unreadable = lambda: status
    with pytest.raises(github.GitHubError, match=str(status)):
        run_release.release("patch", repo.work)
    assert actions.now == 0 and len(actions.dispatched) == (0 if found else 1)
