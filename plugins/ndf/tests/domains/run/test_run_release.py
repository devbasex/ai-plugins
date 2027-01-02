"""`ndf.domains.run.release`: バージョンを書いた PR を作って出し、途中からは続きだけを行う（本物の git と、偽の GitHub）。"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest
from strategy_fixture import section

from ndf.adapters import github
from ndf.adapters.github_merge import MERGE_COMMIT, MERGE_QUEUE_PENDING, MergeOutcome
from ndf.core import places
from ndf.domains.queue import release_run
from ndf.domains.release import ndf_settings
from ndf.domains.run import lock, release_approval, release_held
from ndf.domains.run import release as run_release
from ndf.domains.records.usage_decide import Usage
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.spend import Spend

PLUGIN = "plugins/sample/.claude-plugin/plugin.json"
# 手順のプロセスの終わりを待つ subprocess も time.sleep を使うので、手順を流すテストは本物へ戻す
REAL_SLEEP = time.sleep


class Hub:
    """リリースが使う分だけの GitHub。PR のマージで `cd` が真なら Release ができる。"""

    repo = "o/r"

    def __init__(self, origin: Path) -> None:
        self.origin = origin
        self.prs: list[github.Pull] = []
        self.released: set[str] = set()
        self.created: list[dict] = []
        self.merges: list[int] = []
        self.methods: dict[int, str | None] = {}  # PR ごとに送られたマージの方式
        self.conclusion = "success"
        self.runs: list[dict] = []
        self.deployed = {"status": "completed", "conclusion": "success"}  # 版上げの PR のマージで動いたデプロイ
        self.cd = True
        self.issues: list[dict] = []
        self.decision: str | None = None  # GitHub の reviewDecision
        self.approvals: list[str] = []  # レビューで承認したコミット
        self.refusal: Callable[[], object] | None = None  # 戻す PR のマージを断るときに呼ぶ関数
        self.bodies: dict[int, str] = {}  # 含む PR の本文（無ければ変更点だけ）
        self.files: dict[int, dict] = {}  # 含む PR の変えたファイル（無ければ読めない）
        self.issue_rows: dict[int, dict] = {}  # 番号ごとの Issue（`state`・`body`）
        self.comments: dict[int, list[str]] = {}  # Issue ごとに書いたコメント
        self.assignees: dict[int, list[str]] = {}  # Issue か PR に付けた担当者

    def add_pr(self, version: str, merged: bool) -> github.Pull:
        pr = github.Pull(len(self.prs) + 9, "open", merged, "a" * 40, f"release/v{version}", "main", "", "clean", "t", "OWNER", "b" * 40)
        self.prs.append(pr)
        return pr

    def add_sync(self) -> github.Pull:
        """main を develop へ戻す PR。先頭は本物の main の先頭。"""
        pr = self.add_pr("0.0.0", merged=False)._replace(head_ref="main", base_ref="develop", head_sha=self._tip("main"))
        self.prs[-1] = pr
        return pr

    def _tip(self, branch: str) -> str:
        return git_sandbox.sh(self.origin, "rev-parse", branch, strip=True)

    def open_pulls_of_head(self, branch: str, enough: int, base: str) -> list[github.Pull]:
        return [p for p in self.prs if not p.merged and (p.head_ref, p.base_ref) == (branch, base)][:enough]

    def rest(self, method: str, path: str, payload: dict | None = None) -> dict:
        if (assigned := re.fullmatch(r"/repos/o/r/issues/(\d+)/assignees", path)) is not None:
            self.assignees[int(assigned[1])] = (payload or {})["assignees"]
            return {"assignees": [{"login": name} for name in self.assignees[int(assigned[1])]]}
        if method == "POST" and path.endswith("/issues"):
            number = 100 + len(self.issues)
            self.issues.append(
                {**(payload or {}), "number": number, "state": "open", "html_url": f"https://example.invalid/issues/{number}"}
                | {"user": {"login": "runner", "id": 1}}
            )
            return self.issues[-1]
        if (issue := re.fullmatch(r"/repos/o/r/issues/(\d+)(/comments)?", path)) is not None:  # 元の Issue を読む・コメントする・閉じる
            if (filed := next((i for i in self.issues if i["number"] == int(issue[1])), None)) is not None:  # 起票した Issue
                if issue[2]:
                    self.comments.setdefault(int(issue[1]), []).append(payload["body"])
                elif method == "PATCH":
                    filed.update(payload)
                return filed
            row = self.issue_rows[int(issue[1])]
            if issue[2]:
                self.comments.setdefault(int(issue[1]), []).append(payload["body"])
            elif method == "PATCH":
                row["state"] = payload["state"].upper()
            return {"state": row["state"].lower()}
        if method == "POST":
            self.created.append(payload or {})
            if payload["head"] == "main":
                return {"number": self.add_sync().number}
            pr = self.add_pr(payload["head"].removeprefix("release/v"), merged=False)._replace(title=payload["title"])
            self.prs[-1] = pr
            return {"number": pr.number}
        tag = path.rpartition("/")[2]
        if tag not in self.released:
            raise github.GitHubError("Not Found", 404)
        return {"html_url": f"https://example.invalid/{tag}"}

    def close_pull(self, number: int) -> None:
        self.prs = [p._replace(state="closed") if p.number == number else p for p in self.prs]

    def viewer(self) -> github.Viewer:
        return github.Viewer("runner", 1)

    def pages(self, path: str, query: dict) -> list[dict]:
        if path.endswith("/pulls"):  # 開いた PR の一覧（REST の一覧は merged を持たない）
            return [{"number": p.number, "head": {"ref": p.head_ref}} for p in self.prs if not p.merged and p.base_ref == query["base"]]
        return [i for i in self.issues if "labels" not in query or query["labels"] in i.get("labels", [])]

    def pulls_by_head(self, branches: list[str]) -> dict[str, list[github.Pull]]:
        return {b: [p for p in self.prs if p.head_ref == b] for b in branches}

    def pull(self, number: int) -> github.Pull:
        return next(p for p in self.prs if p.number == number)

    def nodes(self, numbers: list[int], node: str, *_: object, **__: object) -> dict[int, dict]:
        if node == "issue":
            return {n: {"labels": {"nodes": []}, "milestone": None, **self.issue_rows[n]} if n in self.issue_rows else {} for n in numbers}
        return {
            n: {"title": f"変更 {n}", "body": self.bodies.get(n, "## 利用者向けの変化\n\n- 速くなる\n"), "files": self.files.get(n)}
            for n in numbers
        }

    def visibilities(self, repos: list[str]) -> dict[str, str]:
        return {r: "PUBLIC" for r in repos}

    def branch_rules(self, _branch: str) -> list[dict]:
        return [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "test"}]}}]

    def check_runs(self, _sha: str) -> list[dict]:
        return [
            {
                "id": 1,
                "name": "test",
                "status": "completed",
                "conclusion": self.conclusion,
                "started_at": "",
                "completed_at": "2026-12-12T00:00:00Z",
            }
        ]

    def merge(self, number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        self.merges.append(number)
        pr = self.pull(number)
        if pr.head_ref == "main":
            assert method == "merge"  # 戻す PR は祖先の関係を保つ
            if self.refusal is not None:
                self.refusal()
                return MergeOutcome(False, "refused", "衝突している", expect_head)
        self.methods[number] = method
        if git_sandbox.sh(self.origin, "branch", "--list", pr.head_ref):  # ブランチを送った PR は本物のマージをする
            try:
                tree = git_sandbox.sh(self.origin, "merge-tree", "--write-tree", pr.base_ref, pr.head_ref, strip=True)
            except subprocess.CalledProcessError:  # GitHub は衝突した PR のマージを 405 で断る
                return MergeOutcome(False, "refused", "衝突している", expect_head)
            # 方式を省けば、GitHub は許された方式の先頭（squash）を選び、元のブランチを親に持たないコミットを作る
            parents = ("-p", pr.base_ref, "-p", pr.head_ref) if method == MERGE_COMMIT else ("-p", pr.base_ref)
            subject = f"Merge pull request #{number} from o/{pr.head_ref}" if method == MERGE_COMMIT else f"{pr.title} (#{number})"
            made = git_sandbox.sh(self.origin, "commit-tree", tree, *parents, "-m", subject, strip=True, identity=True)
            pr = pr._replace(head_sha=self._tip(pr.head_ref))  # マージした PR の先頭は本物のコミット
            git_sandbox.sh(self.origin, "update-ref", f"refs/heads/{pr.base_ref}", made)
        self.prs[[p.number for p in self.prs].index(number)] = pr._replace(merged=True, merge_sha=self._tip(pr.base_ref))
        if self.cd and pr.head_ref != "main":
            self.released.add(f"sample--v{pr.head_ref.removeprefix('release/v')}")
        return MergeOutcome(False, MERGE_QUEUE_PENDING, "", expect_head)

    def repository(self, _query: str, _variables: dict) -> dict:
        return {"pullRequest": {"reviewDecision": self.decision}}

    def reviews(self, _number: int) -> list[dict]:
        return [{"state": "APPROVED", "user": {"login": "boss"}, "commit_id": c, "submitted_at": "t"} for c in self.approvals]

    def permission(self, _login: str) -> str:
        return "write"

    def merged_by_hand(self, number: int) -> None:
        """人が GitHub でマージした。"""
        sent = list(self.merges)
        self.merge(number, "", "merge")
        self.merges = sent

    def in_merge_queue(self, _number: int) -> bool:
        return False

    def merge_queue_place(self, _number: int) -> None:
        return None

    def workflow_runs(self, *_: object, timeout: float | None = None) -> list[dict]:
        return self.runs if timeout is None else [self.deployed]

    def branch_activity(self, branch: str) -> list[dict]:
        after, *before = git_sandbox.sh(self.origin, "rev-list", "--first-parent", "-2", branch).split()
        return [{"before": before[0], "after": after}]


def _write(root: Path, rel: str, data: object) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def made(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """1.2.3 を出した後に #5 が入ったリポジトリと、その GitHub。"""
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git_sandbox.sh(tmp_path, "clone", "-q", str(origin), str(work))
    for key, value in {"user.email": "t@example.invalid", "user.name": "t", "commit.gpgsign": "false"}.items():
        git_sandbox.sh(work, "config", key, value)
    git_sandbox.sh(work, "checkout", "-q", "-b", "main")
    strategy = section("plugin")
    strategy["branches"] = {"base": "main", "production": "main"}
    strategy["release"] |= {"plugin": "sample", "tag": "{plugin}--v{version}", "github_release": True, "cd": {"workflow": "cd.yml"}}
    _write(work, ".ndf/project.json", {"version": 1, "phase": "initial", "branch_strategy": strategy})
    _write(work, ".claude-plugin/marketplace.json", {"plugins": [{"name": "sample", "source": "./plugins/sample"}]})
    _write(work, PLUGIN, {"name": "sample", "version": "1.2.3"})
    for message in ("最初", "Merge pull request #5 from o/fast"):
        git_sandbox.sh(work, "add", "-A")
        git_sandbox.sh(work, "commit", "-q", "--allow-empty", "-m", message)
        if message == "最初":
            git_sandbox.sh(work, "tag", "sample--v1.2.3")
    git_sandbox.sh(work, "push", "-q", "origin", "main", "--tags")
    hub = Hub(origin)
    hub.released.add("sample--v1.2.3")
    monkeypatch.setattr(run_release.git.Git, "remote_repo", lambda *_: "o/r")
    monkeypatch.setattr(run_release.github, "client", lambda: None)
    monkeypatch.setattr(run_release.github, "GitHub", lambda *_: hub)
    monkeypatch.setattr(run_release.time, "sleep", lambda _: pytest.fail("待たずに終わるはず"))
    return SimpleNamespace(work=work, origin=origin, hub=hub, patch=monkeypatch)


def test_version_is_written_and_released(made: SimpleNamespace) -> None:
    got = run_release.release("major", made.work)
    want = {"version": "2.0.0", "pr": "https://github.com/o/r/pull/9", "release": "https://example.invalid/sample--v2.0.0"}
    assert {k: got[k] for k in want} == want
    assert got["debt"]["exceeded"] == [] and made.hub.issues == []  # 量を超えなければ起票しない
    assert json.loads(git_sandbox.sh(made.origin, "show", f"release/v2.0.0:{PLUGIN}"))["version"] == "2.0.0"
    body = made.hub.created[0]["body"]
    assert "速くなる（#5）" in body
    # CD は本文の変更点を、コミットに書いた値と照らしてから Release の本文にする
    recorded = run_release.notes_decide.notes_of_message(git_sandbox.sh(made.origin, "log", "-1", "--format=%B", "release/v2.0.0"))
    assert recorded and run_release.notes_decide.mismatched(body, recorded) == []
    assert not (made.work / ".worktrees/run/release-v2.0.0").exists()


def test_release_body_carries_medians_of_included_issues(made: SimpleNamespace) -> None:
    runs = [
        {"pr": 5, "lead_seconds": 600, "usd": 1.0, "usd_metered": 0.0, "tokens": Spend(tokens=Usage(1_000_000)).tokens_record()},
        {"pr": 5, "lead_seconds": 1800, "usd": 3.0, "usd_metered": 0.0, "tokens": Spend(tokens=Usage(0, 3_000_000)).tokens_record()},
        {"pr": 99, "lead_seconds": 60000, "usd": 50.0, "usd_metered": 0.0, "tokens": Spend().tokens_record()},  # このリリースに入っていない
    ]
    run_release.release("patch", made.work, runs)
    body = made.hub.created[0]["body"]
    assert "2 件の Issue: 着手からマージまでの中央値 20.0 分、トークンの量の中央値 2.0M（キャッシュの読み取りを除く）" in body
    assert "$" not in body  # サブスクリプションのアカウントだけなら、API の単価で換算したドルを書かない（#6351）
    recorded = run_release.notes_decide.notes_of_message(git_sandbox.sh(made.origin, "log", "-1", "--format=%B", "release/v1.2.4"))
    assert run_release.notes_decide.mismatched(body, recorded) == []


def test_open_pull_request_is_merged_without_a_new_one(made: SimpleNamespace) -> None:
    made.hub.add_pr("1.2.4", merged=False)
    assert run_release.release("patch", made.work)["release"].endswith("v1.2.4")
    assert (made.hub.created, made.hub.merges) == ([], [9])


def test_merged_version_only_waits_for_the_release(made: SimpleNamespace) -> None:
    made.hub.released.clear()
    made.hub.add_pr("1.2.3", merged=True)
    made.hub.runs = [{"conclusion": "failure", "html_url": "https://example.invalid/run"}]
    with pytest.raises(run_release.ReleaseError, match="example.invalid/run"):
        run_release.release("major", made.work)
    assert (made.hub.created, made.hub.merges) == ([], [])


def test_nothing_new_returns_the_current_release(made: SimpleNamespace) -> None:
    git_sandbox.sh(made.work, "push", "-q", "--force", "origin", "sample--v1.2.3^{commit}:refs/heads/main")
    made.hub.add_pr("1.2.3", merged=True)
    assert run_release.release("minor", made.work)["version"] == "1.2.3"
    assert made.hub.created == []


def test_failed_check_stops_before_the_merge(made: SimpleNamespace) -> None:
    made.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError, match="test"):
        run_release.release("patch", made.work)
    assert made.hub.merges == []


def test_report_steps_go_into_the_body_without_stopping(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """段階 report の手順の標準出力は本文へ載り、書いたファイルはコミットに入らず、失敗してもリリースは進む（#5782）。"""
    monkeypatch.setattr(run_release.time, "sleep", REAL_SLEEP)
    printed = ["python3", "-c", "open('left.txt', 'w').write('x'); print('ベンチマークの食い違い: carul の AGENTS.md')"]
    steps = [
        {"name": "ベンチマーク", "stage": "report", "command": printed},
        {"name": "落ちる", "stage": "report", "command": ["python3", "-c", "raise SystemExit(3)"]},
    ]
    _write(made.work, ".ndf/release.json", {"version": 1, "steps": steps})
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "リリースの設定")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    run_release.release("patch", made.work)
    body = made.hub.created[0]["body"]
    assert "ベンチマークの食い違い: carul の AGENTS.md" in body
    assert "手順 落ちる が終了コード 3 で失敗した" in body
    assert "left.txt" not in git_sandbox.sh(made.origin, "ls-tree", "--name-only", "release/v1.2.4")
    recorded = run_release.notes_decide.notes_of_message(git_sandbox.sh(made.origin, "log", "-1", "--format=%B", "release/v1.2.4"))
    assert recorded and run_release.notes_decide.mismatched(body, recorded) == []


def test_only_the_opted_in_report_reads_with_the_github_auth(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """版上げの経路で、`github_auth` が真の報告だけが `GH_TOKEN` を受け取り、本番の組み立てとほかの報告は受け取らない（#6125）。"""
    monkeypatch.setattr(run_release.time, "sleep", REAL_SLEEP)
    monkeypatch.setenv("GH_TOKEN", "t1")
    seen = "'認証あり' if 'GH_TOKEN' in os.environ else '認証なし'"
    built = ["python3", "-c", f"import os; open('built.txt', 'w', encoding='utf-8').write({seen})"]
    steps = [{"name": "組み立て", "stage": "production", "command": built, "writes": ["built.txt"]}]
    for name, extra in (("非公開を読む", {"github_auth": True}), ("ほか", {})):
        steps.append({"name": name, "stage": "report", "command": ["python3", "-c", f"import os; print('{name}:', {seen})"], **extra})
    _write(made.work, ".ndf/release.json", {"version": 1, "steps": steps})
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "リリースの設定")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    run_release.release("patch", made.work)
    body = made.hub.created[0]["body"]
    assert "非公開を読む: 認証あり" in body and "ほか: 認証なし" in body
    assert git_sandbox.sh(made.origin, "show", "release/v1.2.4:built.txt", strip=True) == "認証なし"


def _develop_to_main(made: SimpleNamespace, phase: str | None = "initial", strategy: str = "merge_base_branch") -> None:
    """開発のブランチが develop・本番ブランチが main のリリース方式 `strategy` の設定にし、develop へ #6 を入れる。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    branches = {"release_strategy": strategy, "branches": {"base": "develop", "production": "main"}}
    sprint = section("mobile" if strategy == "release_branch" else "web-develop")["sprint"]
    project["branch_strategy"] |= branches | {"sprint": sprint}
    project.pop("phase")
    _write(made.work, ".ndf/project.json", project | ({"phase": phase} if phase else {}))
    git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #6 from o/faster")
    git_sandbox.sh(made.work, "push", "-q", "origin", "HEAD:refs/heads/develop")


def _approved(made: SimpleNamespace) -> dict:
    """patch を出す。承認を待って止まれば、人が承認したとして続ける（develop から main へ出す設定は必ず待つ。#6065）。"""
    try:
        return run_release.release("patch", made.work)
    except run_release.ApprovalWaiting:
        return run_release.release("patch", made.work, approve=True)


@pytest.mark.parametrize("strategy", ["merge_base_branch", "release_branch"])
def test_bumps_on_base_and_targets_production(made: SimpleNamespace, strategy: str) -> None:
    """develop に入った変更を含むバージョンを main へ出す（release ブランチの型も同じ。#6009）。"""
    _develop_to_main(made, strategy=strategy)
    develop = git_sandbox.sh(made.origin, "rev-parse", "develop").strip()
    assert _approved(made)["version"] == "1.2.4"
    asked = made.hub.created[0]
    assert asked["base"] == "main"
    assert "（#6）" in asked["body"] and "（#5）" not in asked["body"]  # main に入った #5 は出し済み
    assert git_sandbox.sh(made.origin, "rev-parse", "release/v1.2.4^").strip() == develop


def _merge_into_develop(made: SimpleNamespace, number: int, path: str = "", text: str = "x") -> None:
    """develop の今の先頭へ、ファイル `path`（省けば `<number>.txt`）を `text` にする PR を入れる。"""
    git_sandbox.sh(made.work, "fetch", "-q", "origin")
    git_sandbox.sh(made.work, "checkout", "-q", "--detach", "origin/develop")
    (made.work / (path or f"{number}.txt")).write_text(text, encoding="utf-8")
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-qm", f"Merge pull request #{number} from o/more")
    git_sandbox.sh(made.work, "push", "-q", "origin", "HEAD:refs/heads/develop")


def _bumps(made: SimpleNamespace) -> list[dict]:
    return [c for c in made.hub.created if c["base"] == "main"]


def _unversioned(made: SimpleNamespace) -> None:
    """版数もタグも持たない設定にする（この後の `_develop_to_main` がコミットして develop へ送る）。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"] |= {"version_store": {"kind": "none"}, "tag": None, "github_release": False}
    _write(made.work, ".ndf/project.json", project)


@pytest.mark.parametrize(
    ("strategy", "first", "second"),
    [("merge_base_branch", "1.2.4", "1.2.5"), ("merge_base_branch", "0.0.1", "0.0.2"), ("release_branch", "1.2.4", "1.2.5")],
    ids=["merge_base_branch", "unversioned", "release_branch"],
)
def test_releases_new_changes_again(made: SimpleNamespace, strategy: str, first: str, second: str) -> None:
    """2 回目は新しいバージョンと PR で、間に develop へ入った PR だけを本番へ出す。版数を持たない設定でも同じ（#6008）。"""
    if first == "0.0.1":
        _unversioned(made)
    _develop_to_main(made, strategy=strategy)
    one = _approved(made)
    assert made.hub.created[1]["title"] == "Sync: main を develop へ戻す"
    git_sandbox.sh(made.origin, "merge-base", "--is-ancestor", "main", "develop")
    _merge_into_develop(made, 7)
    two = _approved(made)
    assert (one["version"], two["version"]) == (first, second)
    assert one["pr"] != two["pr"]
    body = _bumps(made)[1]["body"]
    assert "（#7）" in body and "（#6）" not in body and "（#10）" not in body  # 戻す PR（#10）も数えない
    assert git_sandbox.sh(made.origin, "show", "main:7.txt") == "x"
    # 新しい変更が無ければ、何も作らずに今のバージョンを返す
    assert _approved(made)["version"] == second
    assert len(_bumps(made)) == 2


@pytest.mark.parametrize("strategy", ["trunk", "merge_base_branch"])
def test_failed_deploy_is_not_done(made: SimpleNamespace, strategy: str) -> None:
    """版上げの PR を本番へ入れた後のデプロイが通るまで、Release があっても版数を持たなくても出し終えない。続きの実行でも同じ（#6014）。"""
    if strategy == "trunk":
        project = json.loads((made.work / ".ndf/project.json").read_text())
        row = {"target": "本番", "kind": "auto", "trigger": "main", "versioned": True, "result": {"workflow": "deploy.yml"}}
        project["branch_strategy"]["release"]["deliveries"] = [row]
        _write(made.work, ".ndf/project.json", project)
        git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #6 from o/faster")
        git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    else:
        _unversioned(made)
        _develop_to_main(made)
    made.hub.deployed["conclusion"] = "failure"
    for _ in range(2):
        with pytest.raises(run_release.ReleaseError, match="デプロイを確かめられない: .*失敗（failure）"):
            _approved(made)
    assert len(_bumps(made)) == 1  # 落ちたデプロイの続きで新しい版上げを作らない
    made.hub.deployed["conclusion"] = "success"
    assert _approved(made)["version"] == ("1.2.4" if strategy == "trunk" else "0.0.1")


def test_stopped_sync_is_finished_by_the_next_run(made: SimpleNamespace) -> None:
    """戻す PR のマージが断られたら PR を示して止まり、次の実行が同じ PR を戻してそのリリースを終え、その次の実行が新しいバージョンを出す。"""
    _develop_to_main(made)
    made.hub.refusal = lambda: None
    with pytest.raises(run_release.ReleaseError, match="main を develop へ戻せない.*/pull/10"):
        _approved(made)
    made.hub.refusal = None
    _merge_into_develop(made, 7)
    assert _approved(made)["version"] == "1.2.4"
    assert _approved(made)["version"] == "1.2.5"
    assert [c["base"] for c in made.hub.created] == ["main", "develop", "main", "develop"]
    assert made.hub.assignees == {9: ["runner"], 10: ["runner"], 11: ["runner"], 12: ["runner"]}  # 版上げと戻す PR の担当者は本人（#7114）


def test_remaining_names_the_steps_left_after_a_failed_release_and_is_empty_when_done(made: SimpleNamespace) -> None:
    """失敗した版上げの残りの工程を、何も書かず待たずに読む。戻す PR が残れば挙げ、済めば空（#6384）。"""
    _develop_to_main(made)
    made.hub.refusal = lambda: None
    with pytest.raises(run_release.ReleaseError, match="main を develop へ戻せない"):
        _approved(made)
    created = list(made.hub.created)
    assert run_release.remaining(made.work) == ["main を develop へ戻す PR のマージ"]
    assert made.hub.created == created  # 読むだけで PR を作らない
    made.hub.refusal = None
    assert _approved(made)["version"] == "1.2.4"
    assert run_release.remaining(made.work) == []


def test_remaining_names_a_deploy_that_has_not_passed(made: SimpleNamespace) -> None:
    """版上げの PR の後のデプロイが通っていなければ、残りの工程に挙げる（#6384）。"""
    _unversioned(made)
    _develop_to_main(made)
    made.hub.deployed["conclusion"] = "failure"
    with pytest.raises(run_release.ReleaseError, match="デプロイを確かめられない"):
        _approved(made)
    sync, deploy = run_release.remaining(made.work)  # デプロイで止まったので、戻す PR もまだ残る
    assert sync == "main を develop へ戻す PR のマージ" and "失敗（failure）" in deploy
    made.hub.deployed["conclusion"] = "success"
    assert run_release.remaining(made.work) == [sync]


def test_sync_is_sent_again_when_production_moved(made: SimpleNamespace) -> None:
    """戻す PR の先頭が動いて断られたら、新しい先頭で 1 度だけ送り直す。"""
    _develop_to_main(made)

    def move() -> None:
        made.hub.refusal = None
        made.hub.prs[-1] = made.hub.prs[-1]._replace(head_sha="c" * 40)

    made.hub.refusal = move
    assert _approved(made)["version"] == "1.2.4"
    assert made.hub.merges == [9, 10, 10]


def test_bump_lands_with_the_declared_method_and_sync_merges_after_develop_moved(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """版上げの PR を設定の `merge.commit`（merge）でマージし、main と develop の履歴をつなぐ。出した後に develop が同じファイルを
    変えても、main を develop へ戻す PR は衝突せずにマージされ、次のバージョンの承認の材料はその後に入った PR だけを数える（#6400）。"""
    _develop_to_main(made)
    _merge_into_develop(made, 7)
    sent = made.hub.merge

    def develop_moves(number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        out = sent(number, expect_head, method)
        if made.hub.pull(number).head_ref == "release/v1.2.4":  # 版上げの PR をマージした後、戻す前に develop へ #8 が入る
            _merge_into_develop(made, 8, "7.txt", "y")
        return out

    monkeypatch.setattr(made.hub, "merge", develop_moves)
    assert _approved(made)["version"] == "1.2.4"
    bump = next(p for p in made.hub.prs if p.head_ref == "release/v1.2.4")
    assert made.hub.methods[bump.number] == "merge"
    git_sandbox.sh(made.origin, "merge-base", "--is-ancestor", "release/v1.2.4", "main")
    git_sandbox.sh(made.origin, "merge-base", "--is-ancestor", "main", "develop")
    assert git_sandbox.sh(made.origin, "show", "develop:7.txt") == "y"
    with pytest.raises(run_release.ApprovalWaiting) as asked:
        run_release.release("patch", made.work)
    assert asked.value.approval["pulls"] == ["https://github.com/o/r/pull/8"]


def test_pull_requests_are_asked_with_title_head_base_and_body(made: SimpleNamespace) -> None:
    _develop_to_main(made)
    _approved(made)
    bump, sync = made.hub.created
    assert {k: v for k, v in bump.items() if k != "body"} == {"title": "Release: sample v1.2.4", "head": "release/v1.2.4", "base": "main"}
    assert sync == {"title": "Sync: main を develop へ戻す", "head": "main", "base": "develop", "body": ""}


def test_sync_pull_made_by_another_run_is_used(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """戻す PR を作るときに別の実行が先に作っていれば（422）、それをマージする。ほかの一時的でない失敗はそのまま止まる（5xx はやり直す。#6622）。"""
    _develop_to_main(made)
    real, status = made.hub.rest, 403

    def taken(method: str, path: str, payload: dict | None = None) -> dict:
        if method != "POST" or (payload or {}).get("head") != "main":
            return real(method, path, payload)
        if status == 422:
            made.hub.add_sync()
        raise github.GitHubError("already exists", status)

    monkeypatch.setattr(made.hub, "rest", taken)
    with pytest.raises(github.GitHubError):
        _approved(made)
    status = 422
    assert _approved(made)["version"] == "1.2.4"
    assert made.hub.merges == [9, 10]


def _debt_over_the_limit(made: SimpleNamespace) -> None:
    """前のバージョンから増えたコードが、負債の量（`max_net_lines`）を超える変更を main へ入れる。"""
    made.patch.setitem(ndf_settings.DEBT_DEFAULTS, "max_net_lines", 10)
    made.patch.setitem(ndf_settings.DEBT_DEFAULTS, "block_lines", 3)
    _write(
        made.work,
        ".ndf/release.json",
        {"version": 1, "debt": {"paths": ["src"], "exclude": ["**/*.json"]}},
    )
    code = "".join(f"value_{i} = {i}\n" for i in range(4))
    (made.work / "src").mkdir()
    (made.work / "src/a.py").write_text(code * 2 + "".join(f"x{i} = 1\n" for i in range(10)), encoding="utf-8")
    (made.work / "src/tests").mkdir()
    (made.work / "src/tests/test_a.py").write_text("t = 1\n" * 50, encoding="utf-8")  # テストは数えない
    # 足した exclude の .json も数えない。足しても既定のテストは外れない（#5822）
    (made.work / "src/limits.json").write_text("{}\n" * 50, encoding="utf-8")
    for rel in ("src/test/a.py", "src/e2e/a.py", "src/generated/a.py", "src/a.test.ts", "src/yarn.lock"):  # 数えない（#6682）
        (made.work / rel).parent.mkdir(exist_ok=True)
        (made.work / rel).write_text(code * 20, encoding="utf-8")
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "Merge pull request #6 from o/more")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")


def test_debt_over_the_limit_files_one_refactoring_issue(made: SimpleNamespace) -> None:
    """前のバージョンから増えたコードが量を超えたら、測った値と集中したファイルを載せた Issue を 1 件だけ起票する（#5800）。"""
    _debt_over_the_limit(made)
    got = run_release.release("patch", made.work)["debt"]
    assert got["net_lines"] == 18 and got["duplicates"] > 0
    assert got["hot"] == [("src/a.py", 1)]
    assert {"metric": "complexity", "language": "python", "reason": "tool_missing", "detail": "uvx（lizard）"} in got["unmeasured"]
    (issue,) = made.hub.issues
    assert got["issue"] == issue["html_url"]
    assert issue["title"] == "リファクタリング: sample v1.2.4 までに溜まった複雑さと重複を減らす"
    assert "+18" in issue["body"] and "`src/a.py`: 1 本の PR" in issue["body"] and "v1.2.4" in issue["body"]
    since, until = (git_sandbox.sh(made.origin, "rev-parse", ref, strip=True)[:12] for ref in ("sample--v1.2.3^{commit}", "main"))
    assert f"sample の前のバージョン（{since}）から v1.2.4（{until}）までの 4 コミット" in issue["body"]
    assert GitHubIssues.of(made.hub).file(issue["title"], "", "") == issue["html_url"]  # 同じバージョンで 2 件は作らない
    assert len(made.hub.issues) == 1


def test_debt_is_not_measured_when_the_previous_release_is_unknown(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """前のバージョンが分からなければ、測らずに理由を返し、Issue を起票しない（#6682）。"""
    _debt_over_the_limit(made)
    monkeypatch.setattr(run_release.gather, "measured_prev", lambda *_: None)
    got = run_release.release("patch", made.work)
    assert (got["version"], got["debt"], made.hub.issues) == ("1.2.4", {"skipped": run_release.release_debt.debt.UNKNOWN_PREV}, [])


OLD_DEBT = "リファクタリング: sample v1.2.3 までに溜まった複雑さと重複を減らす"


def test_debt_over_the_limit_rewrites_the_open_refactoring_issue(made: SimpleNamespace) -> None:
    """同じユニットの開いたリファクタリングの Issue があれば起票せず、題と本文を最新の測定で書き直し、バージョンの差をコメントに残す（#6534）。"""
    _debt_over_the_limit(made)
    old = GitHubIssues.of(made.hub).create(OLD_DEBT, "前の測定")
    other = GitHubIssues.of(made.hub).create("リファクタリング: other v1.0.0 までに溜まった複雑さと重複を減らす", "別のユニット")
    got = run_release.release("patch", made.work)["debt"]
    assert got["issue"] == old["html_url"]
    assert [i["number"] for i in made.hub.issues] == [old["number"], other["number"]]
    (issue, _) = made.hub.issues
    assert issue["title"] == "リファクタリング: sample v1.2.4 までに溜まった複雑さと重複を減らす"
    assert "+18" in issue["body"] and "v1.2.4" in issue["body"]
    ((number, [comment]),) = made.hub.comments.items()
    assert number == old["number"] and comment.startswith("v1.2.3 の測定を v1.2.4 の測定へ書き直した")


def test_debt_over_the_limit_only_comments_on_the_running_refactoring_issue(made: SimpleNamespace) -> None:
    """開いたリファクタリングの Issue を `ndf run` が流している最中なら、本文を書き直さずに最新の測定をコメントに足す（#6534）。"""
    _debt_over_the_limit(made)
    old = GitHubIssues.of(made.hub).create(OLD_DEBT, "前の測定")
    assert lock.take_lock(run_release.git.Git(made.work), "origin", old["number"], "other").lock is not None
    got = run_release.release("patch", made.work)["debt"]
    assert got["issue"] == old["html_url"]
    (issue,) = made.hub.issues
    assert (issue["title"], issue["body"]) == (OLD_DEBT, "前の測定")
    (comment,) = made.hub.comments[old["number"]]
    assert comment.startswith("v1.2.4 の測定（流している最中なので本文は v1.2.3 のまま）") and "+18" in comment


def test_production_phase_waits_for_approval_before_merging_into_production(made: SimpleNamespace) -> None:
    """運用中のフェーズの merge_base_branch は、版上げの PR を本番へマージする前に承認で止まる（#5851）。"""
    _develop_to_main(made, "production")
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    approval = waiting.value.approval
    assert made.hub.merges == []
    assert (approval["pr"], approval["pulls"], approval["head"]) == (
        "https://github.com/o/r/pull/9",
        ["https://github.com/o/r/pull/6"],
        "a" * 40,
    )
    assert approval["into"].startswith("承認すると main へマージし、本番へ反映され得る")
    assert approval["route"]["cause"]["key"] == "project.branch_strategy.branches"  # phase を替えても残る待ち（#7649）
    # 記録の無い #6 は PR と Issue から読み、CI も残りの確かめも無いので危険に出さない（#6422）。無い材料は名前で書く
    assert approval["risks"] == [run_release.gate.NO_RISK]
    assert approval["recommend"]["choice"] == "approve"
    with pytest.raises(run_release.ApprovalWaiting) as again:
        run_release.release("patch", made.work)  # 回答が無ければ止まり続ける
    # 手で打った版上げの承認待ちも ndf supervisor が承認の行に載せられるよう、幅と材料を記録に残す（#6475）
    folder = places.resolve("ndf-run", made.work)
    assert release_run.waiting_by_hand(folder, release_held.APPROVAL_FILE) == {"level": "patch", "approval": again.value.approval}
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"
    assert made.hub.merges == [9, 10]  # 10 は main を develop へ戻す PR
    assert release_run.waiting_by_hand(folder, release_held.APPROVAL_FILE) is None  # 承認した後は載せない


@pytest.mark.parametrize("strategy", ["merge_base_branch", "release_branch"])
@pytest.mark.parametrize("phase", [None, "initial"])
@pytest.mark.parametrize("level", ["patch", "minor"])
def test_release_into_separate_production_waits_for_approval_in_any_phase(
    made: SimpleNamespace, strategy: str, phase: str | None, level: str
) -> None:
    """承認の設定（approval）はバージョン種別とフェーズより先に見る。初期開発でも、フェーズが無くても止まる（#6012・#6065）。"""
    _develop_to_main(made, phase, strategy)
    for _ in range(2):  # 回答が無ければ止まり続ける
        with pytest.raises(run_release.ApprovalWaiting):
            run_release.release(level, made.work)
    assert made.hub.merges == []


def test_initial_trunk_releases_without_asking(made: SimpleNamespace) -> None:
    assert run_release.release("patch", made.work)["version"] == "1.2.4"
    assert made.hub.merges == [9]


def _declare(made: SimpleNamespace, phase: str, **over: dict) -> None:
    """main の設定のフェーズを変え、ブランチ戦略のセクションの項目 `over` へ値を足す。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    for key, values in over.items():
        project["branch_strategy"][key] |= values
    _write(made.work, ".ndf/project.json", {**project, "phase": phase})
    git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #6 from o/faster")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")


def test_pull_without_a_record_is_read_from_its_issue(made: SimpleNamespace) -> None:
    """ndf run の記録の無い PR は、閉じる Issue の人の確かめの行から危険を読み、Issue が閉じたら出さない（#6422）。"""
    _develop_to_main(made, "production")
    made.hub.bodies[6] = "## 利用者向けの変化\n\n- 速くなる\n\nCloses #3\n"
    made.hub.issue_rows[3] = {"number": 3, "state": "OPEN", "body": "## 着手の条件\n\n- human: 実機で画面を確かめる\n"}
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    assert waiting.value.approval["risks"] == ["#6: 確かめていない: human: 実機で画面を確かめる"]
    assert waiting.value.approval["recommend"]["choice"] == "approve"
    made.hub.issue_rows[3]["state"] = "CLOSED"
    with pytest.raises(run_release.ApprovalWaiting) as again:
        run_release.release("patch", made.work)
    assert again.value.approval["risks"] == [run_release.gate.NO_RISK]


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.parametrize(
    ("paths", "more", "drawn", "choice"),
    [
        (["issues/3/design.md"], False, None, "approve"),
        (["issues/3/design.md", "src/a.py"], False, None, "fix"),
        (["issues/3/design.md"], True, None, "fix"),  # 続きのページがあり、変えたファイルを読み切れない
        (None, False, None, "fix"),
        (["docs/a/design.md"], False, True, "approve"),  # 設計だけの回の記録がある（#7867）
        (["docs/a/design.md", "docs/glossary/terms/a.json"], False, True, "approve"),  # 用語集のデータも足した（#8110）
        (["docs/a/design.md", "src/a.py"], False, True, "fix"),
        (["docs/a/design.md"], False, None, "fix"),
    ],
    ids=["design", "with_code", "truncated", "unread", "drawn", "drawn_with_data", "drawn_with_code", "not_drawn"],
)
def test_leftovers_of_a_design_only_pull_do_not_recommend_a_fix(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, paths: list[str] | None, more: bool, drawn: Any, choice: str, recorded: bool
) -> None:
    """設計書だけの PR の残りは直す理由にせず、コードを含むか、変えたファイルを読めない PR の残りは直す理由にする（#7803）。"""
    _develop_to_main(made, "production")
    left = {"unmet": ["未実装の画面"], "unmet_code": True, "conditions": "0" * 16}
    made.hub.bodies[6] = run_release.gate.leftover.pull_note(left)
    if paths is not None:
        made.hub.files[6] = {"pageInfo": {"hasNextPage": more}, "nodes": [{"path": p} for p in paths]}
    monkeypatch.setattr(run_release.report, "issue_records", lambda *_: [{"issue": 3, "pr": 6, **left}] if recorded else [])
    monkeypatch.setattr(run_release.design_rows.record, "issue_turns", lambda *_: {3: [{"pr": 6, "drawing_design": drawn}, {"pr": 8}]})
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    approval = waiting.value.approval
    assert approval["recommend"]["choice"] == choice
    assert any("未実装の画面" in r for r in approval["risks"]) is (choice == "fix")
    assert ("design_only" in approval) is (choice == "approve")


def test_checks_left_in_included_issues_move_to_check_issues_and_the_originals_close_on_release(made: SimpleNamespace) -> None:
    """含む PR が閉じずに残した Issue の確認をバージョンの確認の Issue に分け、版上げのマージと同時に元の Issue を閉じる（#6453）。"""
    made.hub.bodies[5] = "## 利用者向けの変化\n\n- 速くなる\n\nRefs #3\n"
    labels = {"nodes": [{"name": run_release.release_checks.start_conditions.LABEL}]}
    made.hub.issue_rows[3] = {"number": 3, "state": "OPEN", "body": "## 着手の条件\n\n- human: 実機で画面を見る\n", "labels": labels}
    run_release.release("patch", made.work)
    (summary,) = made.hub.issues
    assert summary["title"].startswith("v1.2.4 の確認: ") and "- human: 実機で画面を見る（#3・PR #5）" in summary["body"]
    assert made.hub.issue_rows[3]["state"] == "CLOSED" and f"#{summary['number']}" in made.hub.comments[3][0]


STAGED_BODY = (
    "## 着手の条件\n\n"
    "- [x] check: qa: 一覧の画面を開き、件数が出ることを見る\n"
    "- check: qa: 保存した後に一覧へ戻ることを見る\n\n"
    "## 確かめの結果\n\n"
    "- 2026-12-18 ndf 12.4.11 qa #201: 通った（件数 12 が出た）\n"
)


def test_issue_6454_staging_のリポジトリは版上げの_PR_の承認資料にクラウド検証環境での確認の証跡が載る(made: SimpleNamespace) -> None:
    """verify.settled_at が staging なら、含む PR が閉じる Issue の済んだ行・残った行・確かめの結果を承認資料に載せ、残った行を危険に出す。"""
    _develop_to_main(made, "production")
    _write(made.work, ".ndf/settings.json", {"version": 1, "verify": {"settled_at": "staging"}})
    made.hub.bodies[6] = "## 利用者向けの変化\n\n- 速くなる\n\nCloses #3\n"
    made.hub.issue_rows[3] = {"number": 3, "state": "CLOSED", "body": STAGED_BODY}
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    approval = waiting.value.approval
    assert approval["staging_checks"] == {
        "done": ["#3: check: qa: 一覧の画面を開き、件数が出ることを見る"],
        "left": ["#3: check: qa: 保存した後に一覧へ戻ることを見る"],
        "evidence": ["#3: - 2026-12-18 ndf 12.4.11 qa #201: 通った（件数 12 が出た）"],
    }
    assert approval["risks"] == ["クラウド検証環境で確かめていない: #3: check: qa: 保存した後に一覧へ戻ることを見る"]


def test_staging_rows_of_a_design_only_pull_are_not_risks(made: SimpleNamespace) -> None:
    """verify.settled_at が staging でも、設計書だけの PR が閉じる Issue の残った行を危険に出さない（#7803）。"""
    _develop_to_main(made, "production")
    _write(made.work, ".ndf/settings.json", {"version": 1, "verify": {"settled_at": "staging"}})
    made.hub.bodies[6] = "Closes #3\n"
    made.hub.files[6] = {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "issues/3/design.md"}]}
    made.hub.issue_rows[3] = {"number": 3, "state": "OPEN", "body": STAGED_BODY}
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    assert waiting.value.approval["risks"] == [run_release.gate.NO_RISK]


def test_issue_6454_既定の_release_のリポジトリは版上げの_PR_の承認資料にクラウド検証環境の証跡を足さない(made: SimpleNamespace) -> None:
    _develop_to_main(made, "production")
    made.hub.bodies[6] = "## 利用者向けの変化\n\n- 速くなる\n\nCloses #3\n"
    made.hub.issue_rows[3] = {"number": 3, "state": "CLOSED", "body": STAGED_BODY}
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    assert "staging_checks" not in waiting.value.approval
    assert waiting.value.approval["risks"] == [run_release.gate.NO_RISK]


def test_trunk_asks_on_the_bump_pull_when_the_target_is_release_pr(made: SimpleNamespace) -> None:
    """運用中の trunk で approval.target が release_pr なら、版上げの PR で承認を取る（#6011）。"""
    _declare(made, "production")
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    assert made.hub.merges == [] and waiting.value.approval["pr"].endswith("/pull/9")
    assert "on_github" not in waiting.value.approval
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"
    assert made.hub.merges == [9]


def test_human_merges_the_bump_pull(made: SimpleNamespace) -> None:
    """merge.actor が human なら、承認の回答を添えても NDF はマージせず、人がマージした後の実行が続ける（#6011）。"""
    _declare(made, "production", merge={"actor": "human"})
    for approve in (False, True):
        with pytest.raises(run_release.ApprovalWaiting, match="マージするのを待っている") as waiting:
            run_release.release("patch", made.work, approve=approve)
    assert waiting.value.approval["on_github"]["wait"] == "merge" and waiting.value.approval["pulls"]
    made.hub.merged_by_hand(9)
    assert run_release.release("patch", made.work)["version"] == "1.2.4"
    assert made.hub.merges == []


def test_human_merges_the_sync_pull(made: SimpleNamespace) -> None:
    _develop_to_main(made)
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["merge"]["actor"] = "human"
    _write(made.work, ".ndf/project.json", project)
    git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #7 from o/human")
    git_sandbox.sh(made.work, "push", "-q", "origin", "HEAD:refs/heads/develop")
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", made.work)
    made.hub.merged_by_hand(9)
    with pytest.raises(run_release.ApprovalWaiting, match="pull/10 をマージするのを待っている"):  # main を develop へ戻す PR
        run_release.release("patch", made.work)
    made.hub.merged_by_hand(10)
    assert run_release.release("patch", made.work)["version"] == "1.2.4"
    assert made.hub.merges == []


def test_bump_pull_is_approved_by_a_github_review(made: SimpleNamespace) -> None:
    """approval.via が review なら、回答でなく、先頭を承認したレビューでだけ進む（#6011）。"""
    _declare(made, "production", approval={"via": "review"})
    made.hub.approvals = ["c" * 40]  # 前の先頭への承認
    with pytest.raises(run_release.ApprovalWaiting, match="レビューで承認するのを待っている"):
        run_release.release("patch", made.work, approve=True)
    assert made.hub.merges == []
    made.hub.approvals = ["a" * 40]
    assert run_release.release("patch", made.work)["version"] == "1.2.4"


def test_bump_pull_without_a_required_review_waits(made: SimpleNamespace) -> None:
    made.hub.decision = "REVIEW_REQUIRED"
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    assert (waiting.value.approval["on_github"]["wait"], made.hub.merges) == ("review", [])


def test_7280_取り下げた版上げは_直しを含む_PR_を作り直し_渡された承認では出さない(made: SimpleNamespace) -> None:
    _develop_to_main(made, "early")
    with pytest.raises(run_release.ApprovalWaiting) as first:
        run_release.release("patch", made.work)
    folder = places.resolve("ndf-run", made.work)
    for _ in range(2):  # 途中で落ちてやり直しても同じ結果になる
        release_approval.withdraw(made.hub, folder, first.value.approval["pr"])
    _merge_into_develop(made, 7)
    with pytest.raises(run_release.ApprovalWaiting) as again:
        run_release.release("patch", made.work, approve=True)
    assert again.value.approval["pr"] != first.value.approval["pr"]
    assert any(p.endswith("/pull/7") for p in again.value.approval["pulls"])  # 直しの PR を含む
    assert made.hub.merges == []
    run_release.release("patch", made.work, approve=True)
    assert made.hub.merges[0] == int(again.value.approval["pr"].rsplit("/", 1)[1])


def test_head_moved_after_asking_is_not_approved(made: SimpleNamespace) -> None:
    _develop_to_main(made, "early")
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", made.work)
    made.hub.prs[-1] = made.hub.prs[-1]._replace(head_sha="c" * 40)  # 承認を求めた後に PR の先頭が進む
    with pytest.raises(run_release.ApprovalWaiting) as again:
        run_release.release("patch", made.work, approve=True)
    assert "先頭が cccccccccccc に変わった" in again.value.approval["reask"]
    assert made.hub.merges == []


def test_approval_names_the_version_and_merges_the_approved_head(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """承認の材料はバージョンを持ち、`--approve` は承認したコミットを `expect_head` にしてマージする（#6010）。"""
    _develop_to_main(made, "production")
    assert run_release.next_versions(made.work) == {"patch": "1.2.4", "minor": "1.3.0", "major": "2.0.0"}
    assert made.hub.created == []  # 読むだけで、版上げの PR を作らない
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    sent: list[tuple[int, str]] = []
    merge = made.hub.merge
    monkeypatch.setattr(made.hub, "merge", lambda n, expect_head, **kw: (sent.append((n, expect_head)), merge(n, expect_head, **kw))[1])
    run_release.release("patch", made.work, approve=True)
    approval = waiting.value.approval
    assert approval["version"] == "1.2.4"
    assert sent[0] == (9, approval["head"])


def _other_machine_takes(made: SimpleNamespace, number: int, now: datetime | None = None) -> None:
    other = made.work.parent / "other"
    git_sandbox.sh(made.work.parent, "clone", "-q", str(made.origin), str(other))
    assert lock.take_lock(run_release.git.Git(other), "origin", number, "b", now).lock is not None


def test_release_does_not_start_while_another_machine_releases(made: SimpleNamespace) -> None:
    """版上げは 1 つのリポジトリにつき同時に 1 つだけ走る（#6015）。"""
    _other_machine_takes(made, lock.RELEASE)
    with pytest.raises(lock.LockError, match="他のマシン b が版上げを進めている"):
        run_release.release("patch", made.work)
    assert (made.hub.created, made.hub.merges) == ([], [])


def test_release_stops_before_the_merge_when_the_lock_was_retaken(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    waited = run_release._await_ci

    def slow(*args: Any) -> None:  # CI を待つ間に期限が切れ、別のマシンが取り直す
        waited(*args)
        _other_machine_takes(made, lock.RELEASE, datetime.now(timezone.utc) + timedelta(days=1))

    monkeypatch.setattr(run_release, "_await_ci", slow)
    with pytest.raises(run_release.ReleaseError, match="別のマシンが取り直した"):
        run_release.release("patch", made.work)
    assert made.hub.merges == []


def _squashed(made: SimpleNamespace) -> None:
    """版上げの PR を squash でマージする設定にする（この後の `_develop_to_main` がコミットして develop へ送る）。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["merge"]["commit"] = "squash"
    _write(made.work, ".ndf/project.json", project)


def _ours_into_develop() -> Callable[[SimpleNamespace], None]:
    """戻す PR を断り、代わりに人が main を develop へ `-s ours` でマージした履歴にする。"""

    def merge(made: SimpleNamespace) -> None:
        tree = git_sandbox.sh(made.origin, "rev-parse", "develop^{tree}", strip=True)
        message = "Merge branch 'main' into develop"
        made_sha = git_sandbox.sh(made.origin, "commit-tree", tree, "-p", "develop", "-p", "main", "-m", message, strip=True, identity=True)
        git_sandbox.sh(made.origin, "update-ref", "refs/heads/develop", made_sha)

    return merge


@pytest.mark.parametrize("back", ["sync_pull", "ours"])
def test_next_release_counts_only_pulls_after_the_squashed_release(made: SimpleNamespace, back: str) -> None:
    """版上げの PR を squash でマージした後も、次の版上げが含む PR は、前のリリースの後に develop へ入ったものだけになる。
    main を戻す PR でマージした履歴と、`-s ours` で戻した履歴の両方で同じ（#6422）。"""
    _squashed(made)
    if back == "ours":
        _unversioned(made)  # `-s ours` は develop の版数を戻さないので、版数を本番ブランチの題から数える設定で確かめる
    _develop_to_main(made)
    if back == "ours":
        made.hub.refusal = lambda: _ours_into_develop()(made)
        with pytest.raises(run_release.ReleaseError, match="main を develop へ戻せない"):
            _approved(made)
        made.hub.refusal = None
        _approved(made)  # 戻す所で止まったリリースを終える（次の版上げは始めない。#6822）
    else:
        _approved(made)
    assert not git_sandbox.sh(made.origin, "branch", "--contains", "develop~1", "--list", "main")  # main は develop の履歴を祖先に持たない
    _merge_into_develop(made, 7)
    with pytest.raises(run_release.ApprovalWaiting) as asked:
        run_release.release("patch", made.work)
    assert asked.value.approval["pulls"] == ["https://github.com/o/r/pull/7"]


def _date_versions(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, committed: str) -> None:
    """main の設定を日付と時刻のバージョンにし、`committed`（UTC）の時刻のコミットで #6 を入れる。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"]["version_form"] = "datetime"
    _write(made.work, ".ndf/project.json", project)
    monkeypatch.setenv("GIT_COMMITTER_DATE", committed)
    git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #6 from o/faster")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")


def test_datetime_version_is_the_commit_time_in_japan(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """設定の `version_form` が datetime なら、幅によらず版上げの起点のコミットの時刻を日本時間の `YYYY.MM.DD-HHMM` にして出す（#6422）。"""
    _date_versions(made, monkeypatch, "2027-01-05T00:03:00+00:00")
    assert run_release.next_versions(made.work) == dict.fromkeys(("major", "minor", "patch"), "2027.01.05-0903")
    got = run_release.release("major", made.work)
    assert got["version"] == "2027.01.05-0903"
    assert got["release"] == "https://example.invalid/sample--v2027.01.05-0903"
    assert made.hub.created[0]["title"] == "Release: sample v2027.01.05-0903"
    assert json.loads(git_sandbox.sh(made.origin, "show", f"main:{PLUGIN}"))["version"] == "2027.01.05-0903"


def test_open_datetime_release_is_continued_after_the_base_moved(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """日付と時刻のバージョンで、版上げの PR を開いた後に元の先頭が進んでも、2 つ目の版上げの PR を作らずに開いた PR を続ける。"""
    _date_versions(made, monkeypatch, "2027-01-05T00:03:00+00:00")
    made.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError):
        run_release.release("patch", made.work)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2027-01-06T00:00:00+00:00")  # main へ別の PR が入り、先頭のコミットの時刻が変わる
    git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", "Merge pull request #7 from o/more")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    made.hub.conclusion = "success"
    assert run_release.release("patch", made.work)["version"] == "2027.01.05-0903"
    assert len(made.hub.created) == 1
