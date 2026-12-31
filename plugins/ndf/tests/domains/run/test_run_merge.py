"""`ndf run` のマージの工程: マージ先との衝突と遅れを直す・push した HEAD でマージする・必須のチェックを待つ。"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any, Callable, Optional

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


def test_衝突を直した後の見分けとレビューには_マージ先の変更を載せず_この_Issue_の変更だけを載せる(repo: Path, tmp_path: Path) -> None:
    outside, other = Fake(repo), tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))

    def moved(*args: object, **kwargs: object) -> Answer:
        if not outside.prompts:  # 実装の間に、マージ先の同じ行が変わり、関係の無いファイルが入る
            (other / "a.txt").write_text("other\n")
            (other / "unrelated.py").write_text("x = 1\n")
            git(other, "add", "-A")
            git(other, "commit", "-m", "別の変更")
            git(other, "push")
        return Fake.ask(outside, *args, **kwargs)  # type: ignore[arg-type]

    outside.ask = moved  # type: ignore[method-assign]
    outside.merge_errors = [Behind("衝突")]
    outside.picks = ["skip", "review"]
    assert drive(repo, outside)["status"] == "done"
    triaged, reviewed = outside.triaged[1], outside.prompts[-1]
    for prompt in (triaged, reviewed):
        assert "+++ b/a.txt" in prompt and "unrelated.py" not in prompt


def test_衝突を自分の側で解いて変更が残らなくても_途中のマージをコミットする(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))

    class Kept(Fake):
        def ask(self, *args: Any, **kwargs: Any) -> Answer:
            answer = super().ask(*args, **kwargs)
            if len(self.prompts) == 1:  # 実装の間に、マージ先の同じ行が変わる
                (other / "a.txt").write_text("other\n")
                git(other, "commit", "-am", "別の変更")
                git(other, "push")
            else:
                (args[1] / "a.txt").write_text("1\n")  # 衝突を、実装した中身のまま解く
            return answer

    outside = Kept(repo)
    outside.merge_errors = [Behind("衝突")]
    assert drive(repo, outside)["status"] == "done"
    parents = git(tmp_path / "origin.git", "log", "-1", "--format=%P", outside.heads[-1]).split()
    assert len(parents) == 2  # PR の先頭がマージのコミットになる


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


def test_遅れの間に外でマージされた_PR_は_マージ先をマージせずにマージ済みとして終える(repo: Path, tmp_path: Path) -> None:
    origin, other = tmp_path / "origin.git", tmp_path / "other"
    git(tmp_path, "clone", str(origin), str(other))

    class Bypassed(Fake):
        def merge(self, *args: Any, **kwargs: Any) -> None:
            if "merge" not in self.calls:  # 人が ruleset を迂回して、マージコミットでマージした（#6468）
                git(other, "fetch", "-q", "origin", "run/7")
                git(other, "merge", "-q", "--no-ff", "-m", "Merge pull request #70", "FETCH_HEAD")
                git(other, "push", "-q")
                self.merge_errors = [Behind("遅れている")]
            super().merge(*args, **kwargs)

    outside = Bypassed(repo)
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert outside.calls.count("merge") == 2 and outside.heads[0] == outside.heads[1]  # PR の先頭より先へ進めない
    assert git(origin, "rev-parse", "main").strip() != outside.heads[1]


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
    assert all(t["skipped"] for t in job.data["times"] if t["step"] == "docs")  # 直した後に通っても、文書の AI を呼ばない


def test_push_の直後に古い_HEAD_が返っても_push_した_HEAD_でマージする(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import outside as outside_mod

    reads = iter(["old", "old", "new"])
    merged: list[str] = []
    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha=next(reads, "new"), mergeable=True),
        compare_contains=lambda base, head: False,  # 古い先頭は push した先頭を含まない
        in_merge_queue=lambda pr: False,
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": None}},
        merge=lambda pr, expect_head, method: (
            merged.append((expect_head, method)) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="", pending=())
        ),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_checks", lambda *a: None)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    monkeypatch.setattr(outside_mod.time, "sleep", lambda s: None)
    out.merge(70, "new", [], 60, 1, "merge")
    assert merged == [("new", "merge")]  # 古い HEAD を前提にマージせず、渡した方式で送る


def settings_at(required: dict[str, list[str]], path: str, params: dict[str, Any]) -> dict[str, Any]:
    """GitHub の内容の API の応答: `params` の `ref` の時点の、必須のチェックが `required[ref]` の設定。"""
    assert path.endswith("/contents/.ndf/project.json")
    text = json.dumps({"ci": {"required_checks": required[params["ref"]]}})
    return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}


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
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha="new", base_ref="main", mergeable=True),
        in_merge_queue=lambda pr: False,
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": None}},
        check_runs=lambda sha: next(reads, shards),
        rest=lambda method, path, **k: settings_at({"main": ["e2e"]}, path, **k) if "/contents/" in path else suites,
        merge=lambda pr, expect_head, method: (
            merged.append(expect_head) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="", pending=())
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


@pytest.mark.parametrize(
    ("at_fork", "at_base", "lint", "stops_on"),
    [
        pytest.param(["lint", "guard"], ["lint"], "success", None, id="マージ先で必須でなくなったチェックは待たない"),
        pytest.param(["lint", "guard"], ["lint"], "failure", "CI が 1 件落ちた", id="残りの必須のチェックが落ちれば止まる"),
        pytest.param(["lint", "guard"], ["lint", "guard"], "success", "guard が現れない", id="マージ先でも必須なら止まる"),
        pytest.param(["lint"], ["lint"], "success", "guard が現れない", id="作業ブランチが足したチェックなら止まる"),
    ],
)
def test_7339_現れない必須のチェックは_マージ先のブランチの今の設定と照らしてから止まる(
    monkeypatch: pytest.MonkeyPatch, at_fork: list[str], at_base: list[str], lint: str, stops_on: Optional[str]
) -> None:
    from types import SimpleNamespace

    done = {"started_at": "2026-12-14T10:00:00Z", "completed_at": "2026-12-14T10:13:08Z", "status": "completed"}
    runs = [{"id": 1, "name": "lint", "conclusion": lint, "check_suite": {"id": 5}, **done}]
    suites = {"check_suites": [{"id": 5, "status": "completed"}]}
    merged: list[str] = []
    hub = SimpleNamespace(
        repo="o/r",
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha="new", base_ref="main", mergeable=True),
        in_merge_queue=lambda pr: False,
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": None}},
        check_runs=lambda sha: runs,
        job_log=lambda job: "",
        merge_base=lambda base, head: {("main", "new"): "fork"}[(base, head)],
        rest=lambda method, path, **k: settings_at({"main": at_base, "fork": at_fork}, path, **k) if "/contents/" in path else suites,
        merge=lambda pr, expect_head, method: (
            merged.append(expect_head) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="", pending=())
        ),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    if stops_on is None:
        out.merge(7338, "new", ["lint", "guard"], 60, 1)
    else:
        with pytest.raises(Failed, match=stops_on):
            out.merge(7338, "new", ["lint", "guard"], 60, 1)
    assert merged == ([] if stops_on else ["new"])


class Conflicting:
    """マージを、必須のチェック `e2e` が待機と断る GitHub（#6822 の送り直しの待ち）。断った直後にマージ先が動き、PR は 1 回だけ衝突して読める
    （作業場所へマージ先をマージして push し直すと解ける）。`sent` は送ったマージの数、`conflicts` は衝突して読めた回数。"""

    repo = "o/r"

    def __init__(self, head: Any = "a" * 40) -> None:
        self.head, self.sent, self.conflicts, self.merged = head, 0, 0, False
        self.mergeable: Optional[bool] = True

    def pull(self, number: int) -> Any:
        from types import SimpleNamespace

        head = self.head() if callable(self.head) else self.head
        row = SimpleNamespace(number=number, state="open", merged=self.merged, head_sha=head, base_ref="main", mergeable=self.mergeable)
        if self.mergeable is False:
            self.conflicts += 1
            self.mergeable = True
        return row

    def in_merge_queue(self, number: int) -> bool:
        return False

    def merge_queue_place(self, number: int) -> None:
        return None

    def repository(self, query: str, variables: dict) -> dict:
        return {"pullRequest": {"reviewDecision": None}}

    def check_runs(self, sha: str) -> list[dict]:
        return [{"id": 1, "name": "e2e", "status": "queued", "conclusion": "", "started_at": "2026-12-22T04:09:00Z", "completed_at": ""}]

    def merge(self, number: int, expect_head: str, method: Optional[str]) -> Any:
        from ndf.adapters.github_merge import MergeOutcome

        self.sent += 1
        if self.sent == 1:
            self.mergeable = False  # 断った直後に、マージ先へ別の PR が入って衝突した
            return MergeOutcome(False, "not_ci", 'Required status check "e2e" is queued.', expect_head, pending=("e2e",))
        self.merged = True
        return MergeOutcome(True, None, "マージした", expect_head)


def _swap_sleep(monkeypatch: pytest.MonkeyPatch, module: Any, sleep: Callable[[float], None]) -> None:
    """`module` の待ちだけを差し替える。`time.sleep` そのものを替えると、記録の DB のスレッドの待ちまで数えてしまう（#7817）。"""
    from types import SimpleNamespace

    monkeypatch.setattr(module, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic))


def _never_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """マージの送り直しの待ちで眠れば落とす。"""
    from ndf.domains.run import on_github

    _swap_sleep(monkeypatch, on_github, lambda _s: pytest.fail("衝突した PR の待機のチェックを待ち続けている"))


def test_6947_マージの送り直しを待つ間に_PR_が衝突したら_待ち続けずに_Behind_で衝突を解く工程へ渡す(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, out = Conflicting(), Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    _never_sleep(monkeypatch)
    with pytest.raises(Behind, match="#70 がマージ先と衝突している"):
        out.merge(70, "a" * 40, [], 3600, 1)
    assert (hub.sent, hub.conflicts) == (1, 1)


def test_6947_必須のチェックが無くても_衝突した_PR_はマージを送らずに_Behind(monkeypatch: pytest.MonkeyPatch) -> None:
    hub, out = Conflicting(), Outside(Path("."), "o/r", "Read")
    hub.mergeable = False
    monkeypatch.setattr(out, "_hub", lambda: hub)
    with pytest.raises(Behind, match="#70 がマージ先と衝突している"):
        out.merge(70, "a" * 40, [], 3600, 1)
    assert hub.sent == 0


def test_6947_起動し直してマージの工程から続けても_CI_とマージを待つ間の衝突に気づいて解いてからマージする(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import order, upgrade

    from .test_run_order import DEAD, _put, _record

    folder, newer = repo / ".ndf/run", upgrade.Newer("12.0.1", "12.0.2", tmp_path / "12.0.2/bin/ndf")
    installed: list[Optional[upgrade.Newer]] = [None]
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: installed[0])
    _record(folder, 509, ["a.txt"])  # マージの工程で順番を待つ間に、新しいバージョンが入る
    monkeypatch.setattr(order, "time", SimpleNamespace(sleep=lambda _s: installed.__setitem__(0, newer), monotonic=time.monotonic))
    stopped = drive(repo, Fake(repo))
    assert (stopped["status"], stopped["step"], stopped["relaunch"]) == ("stopped", "merge", newer.fields())

    installed[0] = None  # 新しいバージョンで起動し直した別のプロセスが、マージの工程から続ける
    _put(folder, 7, hold={**stopped["hold"], "pid": DEAD})
    _put(folder, 509, status="done", hold=None)
    hub = Conflicting(lambda: git(tmp_path / "origin.git", "rev-parse", "run/7").strip())
    _never_sleep(monkeypatch)

    class Again(Fake):
        def _hub(self) -> Any:
            return hub

        def merge(self, pr: int, *args: Any, **kwargs: Any) -> Optional[str]:
            self.calls.append("merge")
            return Outside.merge(self, pr, *args, **kwargs)

    again = Again(repo)
    assert drive(repo, again)["status"] == "done"
    assert (hub.sent, hub.conflicts, again.calls.count("merge")) == (2, 1, 2)  # 衝突に気づいてマージ先をマージし、もう一度送る


class Shared:
    """リポジトリ `origin` を読む GitHub。PR #70 の先頭はリモートの `run/7` で、マージ先 `main` を含むまで衝突して読める。"""

    repo = "o/r"

    def __init__(self, origin: Path) -> None:
        self.origin, self.merged, self.sent, self.landed = origin, False, 0, ""

    def _ancestor(self, older: str, newer: str) -> bool:
        import subprocess

        return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=self.origin, check=False).returncode == 0

    def pull(self, number: int) -> Any:
        from types import SimpleNamespace

        head = git(self.origin, "rev-parse", "run/7").strip()
        mergeable = self._ancestor("main", "run/7")
        return SimpleNamespace(number=number, state="open", merged=self.merged, head_sha=head, base_ref="main", mergeable=mergeable)

    def compare_contains(self, base: str, head: str) -> bool:
        return self._ancestor(base, head)

    def in_merge_queue(self, number: int) -> bool:
        return False

    def merge_queue_place(self, number: int) -> None:
        return None

    def repository(self, query: str, variables: dict) -> dict:
        return {"pullRequest": {"reviewDecision": None}}

    def merge(self, number: int, expect_head: str, method: Optional[str]) -> Any:
        from ndf.adapters.github_merge import MergeOutcome

        assert expect_head == self.pull(number).head_sha
        self.sent, self.merged, self.landed = self.sent + 1, True, expect_head
        return MergeOutcome(True, None, "マージした", expect_head)


@pytest.mark.parametrize("local", [False, True])  # 真なら手元にもコミットがあり、リモートと分かれている（`prior.push` で合わせる）
def test_7011_作業場所が_PR_の先頭より古く_PR_が衝突していても_立て直すと衝突を解く工程まで進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, local: bool
) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import order, upgrade
    from ndf.domains.run import outside as outside_mod

    from .test_run_order import DEAD, _put, _record

    folder, newer = repo / ".ndf/run", upgrade.Newer("12.0.1", "12.0.2", tmp_path / "12.0.2/bin/ndf")
    installed: list[Optional[upgrade.Newer]] = [None]
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: installed[0])
    _record(folder, 509, ["a.txt"])  # マージの工程で順番を待つ間に、新しいバージョンが入って止まる
    clock = {name: getattr(time, name) for name in dir(time) if not name.startswith("_")}
    monkeypatch.setattr(order, "time", SimpleNamespace(**{**clock, "sleep": lambda _s: installed.__setitem__(0, newer)}))
    stopped = drive(repo, Fake(repo))
    assert (stopped["status"], stopped["step"]) == ("stopped", "merge")
    tree = Path(stopped["worktree"])
    if local:
        (tree / "c.txt").write_text("手元だけ\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-qm", "手元だけのコミット")
    stale = git(tree, "rev-parse", "HEAD").strip()

    origin, other = tmp_path / "origin.git", tmp_path / "other"  # 共有のリポジトリから PR の先頭へ足し、マージ先は同じ行を変える
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", "run/7")
    (other / "b.txt").write_text("足した\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "PR の先頭へ足す")
    git(other, "push", "-q", "origin", "run/7")
    git(other, "checkout", "-q", "main")
    (other / "a.txt").write_text("main\n")
    git(other, "commit", "-qam", "マージ先で同じ行を変える")
    git(other, "push", "-q", "origin", "main")
    ahead = git(origin, "rev-parse", "run/7").strip()

    installed[0] = None
    _put(folder, 7, hold={**stopped["hold"], "pid": DEAD})
    _put(folder, 509, status="done", hold=None)
    hub = Shared(origin)
    _never_sleep(monkeypatch)
    monkeypatch.setattr(outside_mod, "time", SimpleNamespace(**{**clock, "sleep": lambda _s: pytest.fail("古い先頭を待ち続けている")}))

    class Again(Fake):
        def _hub(self) -> Any:
            return hub

        def merge(self, pr: int, *args: Any, **kwargs: Any) -> Optional[str]:
            self.calls.append("merge")
            return Outside.merge(self, pr, *args, **kwargs)

    again = Again(repo)
    data = drive(repo, again)
    assert data["status"] == "done" and hub.sent == 1
    assert "resolve" in [t["step"] for t in data["times"]]  # 衝突を解く工程まで進んだ
    assert all(
        hub._ancestor(kept, hub.landed) for kept in (stale, ahead, "main")
    )  # 手元・足したコミット・マージ先をどれも残す  # 足したコミットを残す


def test_7011_PR_の先頭が渡した先頭を含んで先へ進んでいれば_待たずに_Ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import outside as outside_mod
    from ndf.domains.run.outside import Ahead

    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha="new" * 8, mergeable=False),
        compare_contains=lambda base, head: (base, head) == ("old" * 8, "new" * 8),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    _swap_sleep(monkeypatch, outside_mod, lambda s: pytest.fail("待ち続けている"))
    with pytest.raises(Ahead, match="先へ進んでいる"):
        out.merge(70, "old" * 8, [], 3600, 1)


def test_7011_push_した先頭を待つ間は_手元の先頭と_PR_の先頭を_status_の理由に出し_待ち終えたら消す(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import check_waits, children
    from ndf.domains.run import outside as outside_mod

    mine, theirs = "a" * 40, "b" * 40
    reads = iter([theirs, mine])
    seen: list[Optional[dict]] = []
    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha=next(reads, mine), mergeable=True),
        compare_contains=lambda base, head: False,  # push の直後の古い先頭
        in_merge_queue=lambda pr: False,
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": None}},
        merge=lambda pr, expect_head, method: SimpleNamespace(merged=True, behind=False, kind="merged", detail="", pending=()),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    _swap_sleep(monkeypatch, outside_mod, lambda s: seen.append(check_waits.checks_waiting(tmp_path, 7)))
    with children.owned_by_issue(tmp_path, 7):
        out.merge(70, mine, [], 60, 1, "merge")
    assert len(seen) == 1 and seen[0] is not None
    assert mine[:12] in seen[0]["reason"] and theirs[:12] in seen[0]["reason"]
    assert check_waits.checks_waiting(tmp_path, 7) is None
