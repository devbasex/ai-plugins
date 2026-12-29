"""CI の一時的な失敗で落ちたジョブの再実行（#6362）: 落ちたジョブだけを再実行して進む・上限で止まる・コードの失敗は直す工程へ進む。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.contracts import limits
from ndf.domains.run import ai, ci_rerun, design_docs, flow, outcome, outside, reviews, steps
from ndf.domains.run.outside import Answer, Failed, Outside

from .conftest import git
from .test_run import Fake, drive

REASON = "検査の道具を取るときに 504 が返った"
LOG = "## test: failure\ncurl: (22) The requested URL returned error: 504"


class Actions:
    """1 つの実行（ID 9）の必須のジョブ `test` と、ほかのジョブを持つ GitHub。`passes` は、再実行の何回目で `test` が通るか（None は通らない）。"""

    repo = "o/r"
    log = LOG  # マージの工程が返す、落ちた必須のチェックの記録

    def __init__(self, passes: Optional[int] = 1) -> None:
        self.passes = passes
        self.attempt, self.polls = 1, 1  # `polls` は、実行が終わるまでに読まれる残りの回数
        self.posts: list[str] = []
        self.extra: list[str] = []  # ほかのジョブが終わった後に現れる、落ちた必須のチェック
        self.suite = 5

    @property
    def green(self) -> bool:
        return self.passes is not None and self.attempt > self.passes

    def check_runs(self, sha: str) -> list[dict]:
        names = ["test", *(self.extra if self.polls == 0 else [])]
        ended = {"status": "completed", "conclusion": "success" if self.green else "failure", "completed_at": "2026-12-16T00:00:00Z"}
        return [{"id": i, "name": n, "started_at": None, "check_suite": {"id": self.suite}, **ended} for i, n in enumerate(names, 1)]

    def _run(self) -> dict:
        status = "completed" if self.polls == 0 else "in_progress"
        return {"id": 9, "check_suite_id": 5, "run_attempt": self.attempt, "status": status, "html_url": "https://x/runs/9"}

    def workflow_run(self, run_id: int) -> dict:
        got = self._run()
        self.polls = max(0, self.polls - 1)
        return got

    def rest(self, method: str, path: str, payload: Any = None, params: Optional[dict] = None) -> Any:
        if method == "GET":
            return {"workflow_runs": [self._run(), {**self._run(), "id": 10, "check_suite_id": 6}]}
        assert self.polls == 0, "動いている実行の再実行は GitHub が断る"
        self.posts.append(path)
        self.attempt, self.polls = self.attempt + 1, 1
        return None


class Clock:
    """`sleep` で進む、待たない時計。"""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class TwoRuns(Actions):
    """落ちた必須のジョブが 2 つの実行（ID 9 の `test`・ID 10 の `lint`）に分かれた GitHub。

    `before` は時計の 0 から最初の回が終わるまでの秒、`after` は再実行を頼んでから終わるまでの秒（どちらも実行 9・10 の順）。再実行すれば通る。"""

    log = f"{LOG}\n## lint: failure\n504"

    def __init__(self, clock: Clock, before: tuple[float, float], after: tuple[float, float]) -> None:
        super().__init__()
        self.clock = clock
        self.after = dict(zip((9, 10), after, strict=True))
        self.ends = dict(zip((9, 10), before, strict=True))
        self.attempts = {9: 1, 10: 1}

    @property
    def green(self) -> bool:
        return all(self.attempts[i] == 2 and self.clock.now >= self.ends[i] for i in self.ends)

    def check_runs(self, sha: str) -> list[dict]:
        [row] = super().check_runs(sha)
        return [row, {**row, "id": 2, "name": "lint", "check_suite": {"id": 6}}]

    def workflow_run(self, run_id: int) -> dict:
        status = "completed" if self.clock.now >= self.ends[run_id] else "in_progress"
        url = f"https://x/runs/{run_id}"
        return {"id": run_id, "check_suite_id": run_id - 4, "run_attempt": self.attempts[run_id], "status": status, "html_url": url}

    def rest(self, method: str, path: str, payload: Any = None, params: Optional[dict] = None) -> Any:
        if method == "GET":
            return {"workflow_runs": [self.workflow_run(i) for i in self.ends]}
        run_id = int(path.split("/")[-2])
        assert self.workflow_run(run_id)["status"] == "completed", "動いている実行の再実行は GitHub が断る"
        self.posts.append(path)
        self.attempts[run_id], self.ends[run_id] = 2, self.clock.now + self.after[run_id]


class Flaky(Fake):
    """CI が落ちている間はマージが失敗する。直す工程の AI は `reason` があれば再実行を求め、無ければコードを直す。"""

    def __init__(self, main: Path, hub: Actions, reason: Optional[str] = REASON) -> None:
        super().__init__(main)
        self.hub, self.reason = hub, reason

    def pull_reader(self) -> Any:
        return self.hub

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if "then" not in step or self.reason is None:
            return super().ask(prompt, worktree, step, env)
        self.calls.append("rerun?")
        return Answer("s", "題", flow.Spend(0.5), ci_rerun=self.reason)

    def merge(self, *args: Any, **kwargs: Any) -> None:
        if not self.hub.green and (self.reason is not None or self.calls.count("ask") == 1):
            self.merge_errors = [Failed("#70 の CI が落ちた", self.hub.log)]
        super().merge(*args, **kwargs)


@pytest.fixture(autouse=True)
def _required(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `ci_rerun` の待ちだけを替える。標準の `time.sleep` を替えると、DBOS の裏のスレッドが間隔を置かずに回り続ける（#7418）
    monkeypatch.setattr(ci_rerun, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda seconds: None))
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "ci": {"required_checks": ["test", "lint"]}}))
    git(repo, "commit", "-qam", "必須のチェック")
    git(repo, "push", "-q")


def test_一時的な失敗と返ったら_落ちたジョブだけを再実行し_通ればマージまで進む(repo: Path) -> None:
    hub = Actions()
    outside = Flaky(repo, hub)
    data = drive(repo, outside)
    assert (data["status"], data["repairs"]) == ("done", 0), data["reason"]
    assert hub.posts == ["/repos/o/r/actions/runs/9/rerun-failed-jobs"]
    assert outside.calls == ["ask", "check", "pr", "merge", "rerun?", "merge", "close"]  # 検査と PR は作り直さない
    assert outside.heads[0] == outside.heads[1]
    [row] = data["ci_reruns"]
    assert (row["head"], row["reason"], row["checks"]) == (outside.heads[0], REASON, ["test"])
    [(pr, _, body)] = outside.updated
    assert pr == 70 and REASON in body and "https://x/runs/9/attempts/1" in body  # 落ちた回は PR からたどれる
    assert outcome.job_item(flow.Job(7, repo, repo, outside, data))["ci_reruns"] == [row]


def test_承認を求める前に_CI_が一時的な失敗で落ちていたら_再実行して通ってから承認を求める(repo: Path) -> None:
    hub = Actions()
    outside = Flaky(repo, hub)
    outside.required = "ラベル"
    outside.fallen_log = lambda head, checks: None if hub.green else LOG  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert (data["status"], data["step"], data["repairs"]) == ("waiting", "approve_merge", 0), data["reason"]
    assert hub.posts == ["/repos/o/r/actions/runs/9/rerun-failed-jobs"] and "merge" not in outside.calls


def test_上限の回数を超えたら_理由と回数を示して止まる(repo: Path) -> None:
    hub = Actions(passes=None)
    outside = Flaky(repo, hub)
    data = drive(repo, outside)
    most = int(limits.value(ci_rerun.LIMIT, "attempts"))
    assert (data["status"], data["step"], len(hub.posts), len(data["ci_reruns"])) == ("stopped", "merge", most, most)
    assert REASON in data["reason"] and f"{most} 回" in data["reason"]


@pytest.mark.parametrize(
    ("before", "after", "stuck"),
    [
        ((0, 0), (3000, float("inf")), 10),  # 1 つ目は上限の内に終わり、2 つ目が終わらない
        ((3000, 3000), (3000, 3000), 9),  # 再実行の前と後の待ちは、それぞれなら上限の内
        ((1200, 2400), (1200, 2400), None),  # すべての待ちの合計が上限の内
    ],
)
def test_実行が_2_つでも_再実行の前後の待ちの合計が工程の上限を超えたときだけ止まる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, before: tuple[float, float], after: tuple[float, float], stuck: Optional[int]
) -> None:
    clock = Clock()
    monkeypatch.setattr(ci_rerun, "time", clock)
    hub = TwoRuns(clock, before, after)
    outside = Flaky(repo, hub)
    data = drive(repo, outside)
    assert len(hub.posts) == 2
    if stuck is None:
        assert (data["status"], clock.now) == ("done", 4800), data["reason"]
        assert outside.calls[-4:] == ["merge", "rerun?", "merge", "close"]
    else:
        assert (data["status"], data["step"], clock.now) == ("stopped", "merge", 5400)
        assert f"CI の実行 https://x/runs/{stuck} が 5400 秒のうちに終わらない" in data["reason"]


def test_コードの失敗では再実行せず_直して検査から進む(repo: Path) -> None:
    hub = Actions()
    outside = Flaky(repo, hub, reason=None)
    data = drive(repo, outside)
    assert (data["status"], data["repairs"], hub.posts) == ("done", 1, [])
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]
    assert "ci_reruns" not in data


def test_再実行と返しても作業場所を変えていれば_直しとして進める(repo: Path) -> None:
    hub = Actions()
    outside = Flaky(repo, hub, reason=None)
    asked = outside.ask
    outside.ask = lambda *a, **k: asked(*a, **k)._replace(ci_rerun=REASON)  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert (data["status"], data["repairs"], hub.posts) == ("done", 1, [])


def test_待つ間に_AI_の読んでいない失敗が増えたら_再実行せずに読み直す(repo: Path) -> None:
    hub = Actions()
    hub.extra = ["lint"]
    job = flow.Job(7, repo, repo, Flaky(repo, hub), {"worktree": str(repo), "ci_rerun": REASON, "pr": 70})
    ci_rerun.rerun_fallen(job, {"seconds": 60, "interval": 0}, LOG, lambda j: pytest.fail("PR は変えない"))
    assert (hub.posts, job.data["ci_rerun"], "ci_reruns" in job.data) == ([], None, False)


def test_GitHub_Actions_でない_CI_の失敗は_再実行できない理由を示して止まる(repo: Path) -> None:
    hub = Actions()
    hub.suite = 77
    data = drive(repo, Flaky(repo, hub))
    assert (data["status"], hub.posts) == ("stopped", []) and "再実行できない" in data["reason"]


@pytest.mark.parametrize(("step", "stops"), [({"seconds": 1, "then": "check"}, False), ({"seconds": 1}, True)])
def test_回答の_ci_rerun_は直す工程だけが使い_blocked_より先に見る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: dict, stops: bool
) -> None:
    answer = {"summary": "s", "pr_title": "t", "blocked": "再実行が必要", "unmet": [], "unmet_code": False, "approval_material": None}
    monkeypatch.setattr(outside, "call_talk", lambda *a, **k: ai.Called({**answer, "ci_rerun": REASON}, flow.Spend(), None, None))
    ask = Outside(tmp_path, "o/r", "Read").ask
    if stops:
        with pytest.raises(Failed, match="再実行が必要"):
            ask("p", tmp_path, step)
    else:
        assert ask("p", tmp_path, step).ci_rerun == REASON


def test_PR_に載せる理由の秘密の値は伏せる() -> None:
    row = {"head": "a" * 40, "reason": "504\ntoken = abcdefghijklmnop", "checks": ["test"], "runs": []}  # 作り物の値
    assert "504" in ci_rerun.note({"ci_reruns": [row]}) and "abcdefghijklmnop" not in ci_rerun.note({"ci_reruns": [row]})
    assert ci_rerun.note({}) == "" and "rerun_ci" in steps.ACTIONS


@pytest.mark.parametrize("show", [reviews.redacted_lines, design_docs._shown_diff])
def test_PR_と承認の材料に載せる文は_複数行のキーを本体まで伏せる(show: Any) -> None:
    text = "\n".join(["前", "-----BEGIN PRIVATE KEY" + "-----", "MIIEbody", "-----END PRIVATE KEY-----", "後"])  # 作り物の値
    assert show(text) == "前\n（伏せた）\n後"
