"""サブコマンド `ndf ci watch`（`ndf.ci_cli`）の引数・GitHub への接続・標準出力のコントラクト。"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from githubkit import GitHub as Client

from ndf import ci_cli
from ndf.adapters import github
from ndf.contracts import causes

import merge_hub

from ._ci_helpers import LOG, run
from ._github_helpers import offline_client

HEAD = "2bb66a6c14a618cbac108b61737ad49cfb1ac48b"
REPO = "devbasex/ai-plugins"


PULL = {
    "number": 7,
    "state": "open",
    "merged": False,
    "body": "",
    "mergeable_state": "clean",
    "head": {"sha": HEAD, "ref": "x"},
    "base": {"ref": "develop"},
    "user": {"login": "octocat"},
    "author_association": "OWNER",
}


def _serve(
    monkeypatch: pytest.MonkeyPatch,
    runs: list[dict],
    log: str = "",
    log_status: int = 200,
    calls: list[str] | None = None,
    job_status: int = 200,
) -> None:
    # パスの末尾 → 応答を作る関数（ジョブはどれもワークフローの実行 9、実行は pytest.yml）
    responses = {
        "/pulls/7": lambda: httpx.Response(200, json=PULL),
        "/check-runs": lambda: httpx.Response(200, json={"total_count": len(runs), "check_runs": runs}),
        "/check-suites": lambda: httpx.Response(200, json={"total_count": 0, "check_suites": []}),
        "/logs": lambda: httpx.Response(log_status, text=log, headers={"content-type": "text/plain"}),
        "/actions/runs/9/artifacts": lambda: httpx.Response(200, json={"total_count": 0, "artifacts": []}),
        "/actions/runs/9": lambda: httpx.Response(200, json={"id": 9, "path": ".github/workflows/pytest.yml@refs/pull/7/merge"}),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if calls is not None:
            calls.append(path)
        if "/actions/jobs/" in path and not path.endswith("/logs"):
            return httpx.Response(job_status, json={"run_id": 9} if job_status == 200 else {"message": "no"})
        respond = next((r for tail, r in responses.items() if path.endswith(tail)), None)
        return respond() if respond else httpx.Response(404, json={"message": "not found"})

    api = offline_client(handler)
    monkeypatch.setattr(github, "client", lambda **_: api)


@pytest.fixture(autouse=True)
def _work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """設定ファイル（pytest の suite が pytest.yml に当たる）を置いた作業場所へ移る。リポジトリの設定を読まない。"""
    suite = {"name": "pytest", "runner": "pytest", "command": "pytest", "ci_jobs": [".github/workflows/pytest.yml#pytest"]}
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": [suite]}}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


ARGS = ["watch", "--pr", "7", "--repo", REPO, "--required", "pytest", "--required", "doc-lint", "--test", "pytest", "--budget", "60"]


def test_cli_watch_test_failure_lists_test_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    runs = [run("pytest (0/2)", conclusion="failure", rid=41), run("pytest", status="in_progress", rid=42), run("doc-lint", rid=43)]
    _serve(monkeypatch, runs, log=LOG)
    code = ci_cli.main(ARGS)
    out = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("test_failed")
    assert (out["status"], out["cause"]["kind"], out["cause"]["instance"]) == ("stopped", "test_failed", HEAD)
    assert out["metrics"]["test_files"] == ["tests/test_other.py", "tests/test_stage_check.py"]
    assert out["items"][0] == {"kind": "check", "name": "pytest (0/2)", "result": "failure", "job": 41, "test": True}


def test_cli_watch_keeps_test_failure_when_logs_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    # ログを読めない（権限・Actions 以外のチェック）ときも、test_failed の分類と落ちたチェックの一覧は残し、理由を記録に置く
    runs = [run("pytest (0/2)", conclusion="failure", rid=41), run("pytest", rid=42), run("doc-lint", rid=43)]
    _serve(monkeypatch, runs, log="forbidden", log_status=403)
    assert ci_cli.main(ARGS) == causes.exit_code("test_failed")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "test_failed"
    assert (out["metrics"]["failed_tests"], out["metrics"]["test_files"]) == ([], [])
    (read,) = out["metrics"]["failed_test_reads"]
    assert (read["check"], read["run_id"], read["runner"], read["source"]) == ("pytest (0/2)", 9, "pytest", "none")
    assert "403" in read["reason"]
    assert "log_error" not in out["metrics"] and "junit_artifacts" not in out["metrics"]
    assert out["items"][0]["name"] == "pytest (0/2)"


def test_cli_watch_puts_log_error_only_when_the_job_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    runs = [run("pytest (0/2)", conclusion="failure", rid=41), run("pytest", rid=42), run("doc-lint", rid=43)]
    _serve(monkeypatch, runs, log=LOG, job_status=404)
    assert ci_cli.main(ARGS) == causes.exit_code("test_failed")
    out = last_result(capsys.readouterr().out)
    assert "404" in out["metrics"]["log_error"]
    assert out["metrics"]["failed_test_reads"][0]["source"] == "none"
    assert out["metrics"]["failed_test_reads"][0]["run_id"] is None


def test_cli_watch_carries_the_declared_junit_glob(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    last_result: Callable[[str], dict],
    _work: Path,
) -> None:
    # 設定に glob があれば結果に写す。成果物が無ければログ（pytest のパーサー）で読む
    suite = {"name": "pytest", "runner": "pytest", "command": "pytest", "ci_jobs": [".github/workflows/pytest.yml"]}
    decl = {"test": {"ci": {"junit_artifacts": "junit-*"}, "suites": [suite]}}
    (_work / ".ndf" / "project.json").write_text(json.dumps(decl), encoding="utf-8")
    runs = [run("pytest (0/2)", conclusion="failure", rid=41), run("pytest", rid=42), run("doc-lint", rid=43)]
    _serve(monkeypatch, runs, log=LOG)
    assert ci_cli.main(ARGS) == causes.exit_code("test_failed")
    out = last_result(capsys.readouterr().out)
    assert out["metrics"]["junit_artifacts"] == "junit-*"
    (read,) = out["metrics"]["failed_test_reads"]
    assert read["source"] == "log" and read["found"] == 3
    assert "junit-*" in read["reason"]


def test_cli_watch_passes(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]) -> None:
    _serve(monkeypatch, [run("pytest", rid=1), run("doc-lint", rid=2)])
    assert ci_cli.main(ARGS) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_cli_watch_after_merge_with_failed_shard(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    _serve(monkeypatch, [run("pytest", rid=1), run("doc-lint", rid=2)])
    assert ci_cli.main([*ARGS, "--after-merge", "--merge-failed", "pytest (1/2)"]) == causes.exit_code("test_failed")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "test_failed"


def test_cli_watch_after_merge_with_failed_test_does_not_wait_for_pending(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    # マージの段階がテストの落ちを読んでいれば、まとめのチェックが終わっていなくても読み直さずに返す
    calls: list[str] = []
    _serve(monkeypatch, [run("pytest", status="in_progress", rid=1), run("doc-lint", rid=2)], calls=calls)
    assert ci_cli.main([*ARGS, "--after-merge", "--merge-failed", "pytest (1/2)"]) == causes.exit_code("test_failed")
    out = last_result(capsys.readouterr().out)
    assert (out["cause"]["kind"], out["metrics"]["rounds"]) == ("test_failed", 1)
    assert sum(p.endswith("/check-runs") for p in calls) == 1


def test_cli_watch_after_merge_without_failures_is_not_ci(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    _serve(monkeypatch, [run("pytest", rid=1), run("doc-lint", rid=2)])
    assert ci_cli.main([*ARGS, "--after-merge"]) == causes.exit_code("not_ci")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "not_ci"


def test_cli_watch_rate_limit_is_infra_wait(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    def limited(**_) -> Client:
        headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"}
        handler = lambda request: httpx.Response(403, json={"message": "rate"}, headers=headers)  # noqa: E731
        return offline_client(handler)

    monkeypatch.setattr(github, "client", limited)
    assert ci_cli.main(ARGS) == causes.exit_code("infra_wait")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "infra_wait" and out["cause"]["retry_after"] > 0


def test_cli_watch_lists_missing_and_stale_checks_with_test_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    # 現れない必須のチェック（missing）と、結論の無いまま終わったチェック（stale）を、テストのチェックかどうかとともに items へ並べる
    done_at = "2026-11-12T13:33:00Z"
    runs = [
        run("CI / pytest (0/2)", status="in_progress", completed_at=done_at, rid=1),
        run("W / lint", status="in_progress", completed_at=done_at, rid=2),
    ]
    _serve(monkeypatch, runs)
    argv = ["watch", "--pr", "7", "--repo", REPO, "--test", "pytest", "--budget", "60"]
    argv += [a for name in ("pytest", "lint", "pytest (1/2)", "doc-lint") for a in ("--required", name)]
    code = ci_cli.main(argv)
    out = last_result(capsys.readouterr().out)
    assert (code, out["status"], out["cause"]["kind"]) == (causes.exit_code("precondition"), "stopped", "precondition")
    assert out["items"] == [
        {"kind": "check", "name": "doc-lint", "result": "missing", "test": False},
        {"kind": "check", "name": "pytest (1/2)", "result": "missing", "test": True},
        {"kind": "check", "name": "CI / pytest (0/2)", "result": "stale", "test": True},
        {"kind": "check", "name": "W / lint", "result": "stale", "test": False},
    ]


def test_cli_items_marks_missing_and_stale_test_checks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    # 現状固定: missing・stale の行の test は、分割ジョブを含むテストのチェック（--test "pytest (0/2)"）かで決まる。
    # 以前は Reading（missing=["CI / pytest (1/2)", "doc-lint"]・stale=["pytest", "W / lint (0/2)"]）を作って
    # ci_cli._items を直接呼んでいた。公開の口では missing は前置きを外した検証のキーで、どちらも名前の順（大文字が先）に並ぶ
    done_at = "2026-11-12T13:33:00Z"
    runs = [
        run("pytest", status="in_progress", completed_at=done_at, rid=1),
        run("W / lint (0/2)", status="in_progress", completed_at=done_at, rid=2),
    ]
    _serve(monkeypatch, runs)
    argv = ["watch", "--pr", "7", "--repo", REPO, "--test", "pytest (0/2)", "--budget", "60"]
    argv += [a for name in ("CI / pytest (1/2)", "doc-lint", "pytest", "W / lint (0/2)") for a in ("--required", name)]
    code = ci_cli.main(argv)
    out = last_result(capsys.readouterr().out)
    assert (code, out["cause"]["kind"]) == (causes.exit_code("precondition"), "precondition")
    assert out["items"] == [
        {"kind": "check", "name": "doc-lint", "result": "missing", "test": False},
        {"kind": "check", "name": "pytest (1/2)", "result": "missing", "test": True},
        {"kind": "check", "name": "W / lint (0/2)", "result": "stale", "test": False},
        {"kind": "check", "name": "pytest", "result": "stale", "test": True},
    ]


NEW = "3cc77b7d25b729dcbc219848c38a57c98bd2c59c"


class _Hub:
    """PR の HEAD を読むたびに `heads` の順で返し（尽きたら最後のまま）、コミットごとのチェックを返す偽の GitHub。"""

    def __init__(self, heads: list[str], runs: dict[str, list[dict]]) -> None:
        self.heads, self.runs, self.read_shas = heads, runs, []

    def pull(self, number: int) -> github.Pull:
        sha = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
        return _pull(sha)

    def check_runs(self, sha: str) -> list[dict]:
        self.read_shas.append(sha)
        return self.runs[sha]


def _pull(sha: str) -> github.Pull:
    return github.Pull(7, "open", False, sha, "x", "develop", "", "clean", "octocat", "OWNER")


def test_watch_waits_until_the_pull_reaches_the_pushed_head() -> None:
    """push の直後に PR が前のコミット（HEAD）を指す間は、前のコミットの結果を読まず、結論を出さずに読み直す。"""
    hub = _Hub([HEAD, NEW], {HEAD: [run("pytest", conclusion="failure")], NEW: [run("pytest")]})
    reader = ci_cli.HeadReader(hub, _pull(HEAD), NEW, ["pytest"], ["pytest"])
    first = reader()
    assert first.verdict == "pending" and first.running == [ci_cli.BEHIND.format(sha=NEW[:12])]
    assert reader().verdict == "passed"
    assert hub.read_shas == [NEW] and reader.pull.head_sha == NEW


def test_watch_reads_the_pull_head_outside_its_branch() -> None:
    """作業場所の HEAD が分からない（PR のブランチの外で打った）ときは、PR の HEAD をそのまま読む。"""
    hub = _Hub([NEW], {HEAD: [run("pytest", conclusion="failure")]})
    assert ci_cli.HeadReader(hub, _pull(HEAD), None, ["pytest"], ["pytest"])().verdict == "test_failed"
    assert hub.read_shas == [HEAD]


def test_issue_3702_watch_head_pins_the_reads_to_the_checked_sha() -> None:
    """`pinned` があれば、作業場所の HEAD も PR の今の HEAD も追わず、渡した SHA のチェックだけを読む。"""
    hub = _Hub([NEW], {HEAD: [run("pytest")], NEW: [run("pytest", conclusion="failure")]})
    reader = ci_cli.HeadReader(hub, _pull(HEAD), None, ["pytest"], ["pytest"], pinned=HEAD)
    assert reader().verdict == "passed" and reader().verdict == "passed"
    assert hub.read_shas == [HEAD, HEAD]


def test_local_head_only_on_the_pull_branch(tmp_path: Path) -> None:
    from ndf.adapters import git

    g = git.Git(tmp_path)
    for args in (
        ("init", "-q", "-b", "x"),
        ("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "c"),
    ):
        g.run(*args)
    assert ci_cli.local_head("x", g) == g.rev_parse("HEAD")
    assert ci_cli.local_head("y", g) is None
    assert ci_cli.local_head("x", git.Git(tmp_path / "none")) is None


# --- ndf ci merge --reviewed（#3879 構成要素 8: レビューした HEAD でだけマージする） ---

REVIEWED = "1" * 40


def _merge_with(monkeypatch: pytest.MonkeyPatch, head: str, merged: list[tuple[int, str]]) -> None:
    """作業場所の HEAD が `head` で、ブランチ x に開いた PR #7 を持つ偽の GitHub（マージの要求を `merged` へ足す）。"""

    class FakeGit:
        def rev_parse(self, _rev: str) -> str:
            return head

        def remote_repo(self) -> str:
            return REPO

    hub = merge_hub.MergeHub(
        pulls_of={7: merge_hub.pull(head=head, base="develop", ref="x")},
        files={"develop": (merge_hub.project_text(merge_hub.strategy(base="develop")), "c1")},
    )

    class FakeHub:
        def __new__(cls, _repo: str, _client: object) -> merge_hub.MergeHub:
            return hub

    def record(number: int, expect_head: str, method: object = None, **_: object) -> github.MergeOutcome:
        merged.append((number, expect_head))
        return github.MergeOutcome(True, None, f"#{number} をマージした", expect_head)

    hub.merge = record  # type: ignore[method-assign]

    monkeypatch.setattr(ci_cli.git, "Git", FakeGit)
    monkeypatch.setattr(ci_cli, "GitHub", FakeHub)
    monkeypatch.setattr(github, "client", lambda **_: None)


@pytest.mark.parametrize("reviewed", [[], ["--reviewed", REVIEWED]], ids=["without-reviewed", "at-reviewed-head"])
def test_cli_merge_at_the_reviewed_head_or_without_it_merges(monkeypatch, capsys, last_result, reviewed) -> None:
    merged: list[tuple[int, str]] = []
    _merge_with(monkeypatch, REVIEWED, merged)
    assert ci_cli.main(["merge", "--branch", "x", *reviewed]) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"
    assert merged == [(7, REVIEWED)]


def test_cli_merge_refuses_a_head_other_than_the_reviewed_one(monkeypatch, capsys, last_result) -> None:
    merged: list[tuple[int, str]] = []
    _merge_with(monkeypatch, HEAD, merged)
    assert ci_cli.main(["merge", "--branch", "x", "--reviewed", REVIEWED]) == causes.exit_code("refused")
    found = last_result(capsys.readouterr().out)
    assert found["cause"]["kind"] == "refused" and REVIEWED[:12] in found["cause"]["detail"]
    assert merged == []


@pytest.mark.parametrize(("behind", "metrics"), [(True, {"behind": True}), (False, {})])
def test_cli_merge_tells_a_refusal_for_a_stale_head_from_other_refusals(behind, metrics) -> None:
    outcome = github.MergeOutcome(False, "not_ci", "断った", HEAD, behind=behind)

    got = ci_cli._merged(merge_hub.pull(), outcome)

    assert got["cause"]["kind"] == "not_ci" and got["metrics"] == metrics


# --- ndf ci merge は承認の記録を求めない（#5775。承認は ndf run の承認の工程が持つ） ---


def _use(monkeypatch: pytest.MonkeyPatch, hub: merge_hub.MergeHub, head: str = merge_hub.HEAD) -> merge_hub.MergeHub:
    class FakeGit:
        def __init__(self, *_: object) -> None:
            pass

        def rev_parse(self, _rev: str) -> str:
            return head

        def remote_repo(self) -> str:
            return merge_hub.REPO

    class FakeHub:
        def __new__(cls, _repo: str, _client: object) -> merge_hub.MergeHub:
            return hub

    monkeypatch.setattr(ci_cli.git, "Git", FakeGit)
    monkeypatch.setattr(ci_cli, "GitHub", FakeHub)
    monkeypatch.setattr(github, "client", lambda **_: None)
    return hub


def _out(capsys, last_result) -> dict:
    return last_result(capsys.readouterr().out)


@pytest.mark.parametrize("deliveries", ["auto", None, "manual", []], ids=["automatic", "unset", "manual", "no-delivery"])
def test_merge_to_production_without_an_approval_record_merges(monkeypatch, capsys, last_result, deliveries) -> None:
    """工程の外の PR（sprint/x → 本番の main）を、本番へ自動で反映される設定でも承認の記録なしでマージする。"""
    text = merge_hub.project_text(merge_hub.strategy(deliveries=deliveries))
    hub = _use(monkeypatch, merge_hub.MergeHub(files={"main": (text, "c1")}))
    assert ci_cli.main(["merge", "--branch", "sprint/x"]) == 0
    assert hub.merged == [7] and _out(capsys, last_result)["metrics"]["merge"] == "merged"
    assert "comments" not in hub.calls


def test_merge_by_pr_to_production_without_an_approval_record_merges(monkeypatch, capsys, last_result) -> None:
    hub = _use(monkeypatch, merge_hub.MergeHub())
    assert ci_cli.main(["merge", "--pr", "7"]) == 0
    assert hub.merged == [7] and _out(capsys, last_result)["status"] == "ok"


def test_merge_to_a_non_production_base_merges(monkeypatch, capsys, last_result) -> None:
    hub = _use(
        monkeypatch,
        merge_hub.MergeHub(
            pulls_of={7: merge_hub.pull(base="develop")},
            files={"develop": (merge_hub.project_text(merge_hub.strategy(base="develop")), "c1")},
        ),
    )
    assert ci_cli.main(["merge", "--branch", "sprint/x"]) == 0
    assert hub.merged == [7]


def test_merge_by_pr_does_nothing_for_a_merged_pr(monkeypatch, capsys, last_result) -> None:
    hub = _use(monkeypatch, merge_hub.MergeHub(pulls_of={7: merge_hub.pull(merged=True)}))
    assert ci_cli.main(["merge", "--pr", "7"]) == 0
    assert _out(capsys, last_result)["metrics"]["merge"] == "already" and hub.merged == []


@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_merge_waits_for_the_checks_of_the_head(monkeypatch, capsys, last_result, conclusion) -> None:
    """--required があれば、PR の HEAD のチェックが通ったときだけマージする。"""
    hub = _use(monkeypatch, merge_hub.MergeHub(conclusions={merge_hub.HEAD: conclusion}))
    code = ci_cli.main(["merge", "--pr", "7", "--required", "pytest", "--budget", "60"])
    assert (code == 0) is (conclusion == "success") and (hub.merged == [7]) is (conclusion == "success")


def test_merge_moved_right_before_sending_is_refused(monkeypatch, capsys, last_result) -> None:
    """マージの直前の確かめで HEAD が動いたら、マージせずに refused で止まる。"""
    hub = _use(monkeypatch, merge_hub.MergeHub(pull_at_merge=merge_hub.pull(head="f" * 40)))
    assert ci_cli.main(["merge", "--pr", "7"]) == causes.exit_code("refused")
    assert hub.merged == []


@pytest.mark.parametrize("removed", [["--production-gate", "stale"], ["--approved-head", merge_hub.HEAD], ["--verify-merged"]])
def test_merge_no_longer_takes_the_approval_arguments(monkeypatch, capsys, removed) -> None:
    hub = _use(monkeypatch, merge_hub.MergeHub())
    with pytest.raises(SystemExit):
        ci_cli.main(["merge", "--pr", "7", *removed])
    assert hub.merged == []


def _serve_heads(monkeypatch: pytest.MonkeyPatch, heads: list[str], runs: list[dict]) -> list[str]:
    """PR を読むたびに `heads` の次の HEAD を返す（尽きたら最後）。読んだ HEAD の並びを返す。"""
    read: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/pulls/7"):
            sha = heads[min(len(read), len(heads) - 1)]
            read.append(sha)
            return httpx.Response(200, json={**PULL, "head": {"sha": sha, "ref": "x"}})
        if path.endswith("/check-runs"):
            return httpx.Response(200, json={"total_count": len(runs), "check_runs": runs})
        return httpx.Response(404, json={"message": "not found"})

    monkeypatch.setattr(github, "client", lambda **_: offline_client(handler))
    return read


OTHER_HEAD = "3" * 40


def test_issue_3702_watch_head_passes_while_the_pr_stays_at_the_head(monkeypatch, capsys, last_result) -> None:
    _serve_heads(monkeypatch, [HEAD], [run("pytest", rid=1), run("doc-lint", rid=2)])
    assert ci_cli.main([*ARGS, "--head", HEAD]) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


@pytest.mark.parametrize("heads", [[OTHER_HEAD], [HEAD, OTHER_HEAD]], ids=["at-start", "at-success"])
def test_issue_3702_watch_head_is_approval_stale_when_the_pr_moves(monkeypatch, capsys, last_result, heads: list[str]) -> None:
    """`--head` があれば、待ちの開始か成功の確定の時点で PR の HEAD が違うと成功にせず approval_stale で止まる。"""
    _serve_heads(monkeypatch, heads, [run("pytest", rid=1), run("doc-lint", rid=2)])
    assert ci_cli.main([*ARGS, "--head", HEAD]) == causes.exit_code("approval_stale")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "approval_stale"


def _serve_targets(monkeypatch: pytest.MonkeyPatch, targets: list[tuple[str, str]]) -> None:
    """PR を読むたびに `targets` の次の（マージ先, mergeable_state）を返す（尽きたら最後）。HEAD は変えず、チェックは通る。"""
    runs = [run("pytest", rid=1), run("doc-lint", rid=2)]
    left = list(targets)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/pulls/7"):
            base, state = left.pop(0) if len(left) > 1 else left[0]
            mergeable = {"clean": True, "dirty": False}.get(state)
            shut = {"state": "closed", "merged": state == "merged"} if state in ("closed", "merged") else {}
            return httpx.Response(200, json={**PULL, **shut, "base": {"ref": base}, "mergeable_state": state, "mergeable": mergeable})
        if path.endswith("/check-runs"):
            return httpx.Response(200, json={"total_count": len(runs), "check_runs": runs})
        return httpx.Response(404, json={"message": "not found"})

    monkeypatch.setattr(github, "client", lambda **_: offline_client(handler))


@pytest.mark.parametrize(
    ("targets", "kind"),
    [
        ([("main", "dirty")], "approval_stale"),
        ([("develop", "clean"), ("main", "clean")], "approval_stale"),
        ([("develop", "dirty")], "base_conflict"),
        ([("develop", "unknown"), ("develop", "dirty")], "base_conflict"),
    ],
    ids=["retargeted-and-dirty", "retargeted-at-success", "dirty-at-start", "dirty-at-success"],
)
def test_issue_3702_watch_base_checks_the_target_before_the_conflict(monkeypatch, capsys, last_result, targets, kind: str) -> None:
    """`--base` があれば、マージ先が違えば approval_stale、同じマージ先との衝突は base_conflict で、成功にしない。"""
    _serve_targets(monkeypatch, targets)
    assert ci_cli.main([*ARGS, "--head", HEAD, "--base", "develop"]) == causes.exit_code(kind)
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == kind


@pytest.mark.parametrize(
    ("targets", "budget", "kind", "waits"),
    [
        ([("develop", "unknown"), ("develop", "unknown"), ("develop", "clean")], "60", None, 1),
        ([("develop", "unknown"), ("develop", "unknown"), ("develop", "dirty")], "60", "base_conflict", 1),
        ([("develop", "unknown")], "15", "infra_wait", 2),
        ([("develop", "unknown"), ("develop", "unknown"), ("develop", "closed")], "60", "precondition", 1),
        ([("develop", "unknown"), ("develop", "unknown"), ("develop", "merged")], "60", None, 1),
    ],
    ids=["settles-clean", "settles-dirty", "never-settles", "closed-while-waiting", "merged-while-waiting"],
)
def test_issue_3702_watch_base_does_not_pass_while_mergeability_is_unknown(
    monkeypatch, capsys, last_result, targets, budget: str, kind: str | None, waits: int
) -> None:
    """必須チェックが通っても衝突の判定が出ていなければ、待ちの予算の残りで読み直し、出なければ infra_wait で止まる。"""
    _serve_targets(monkeypatch, targets)
    slept: list[float] = []
    monkeypatch.setattr(ci_cli, "Watch", functools.partial(ci_cli.Watch, sleep=slept.append, clock=lambda: sum(slept)))
    code = ci_cli.main([*ARGS, "--budget", budget, "--head", HEAD, "--base", "develop"])
    assert code == (causes.exit_code(kind) if kind else 0) and len(slept) == waits
    captured = capsys.readouterr()
    assert captured.err.count("衝突の判定を待っている") == waits
    got = last_result(captured.out)
    assert got["metrics"]["elapsed"] == sum(slept)
    assert kind is None or got["cause"]["kind"] == kind


def test_issue_3702_watch_keeps_elapsed_when_the_reread_hits_the_api_limit(monkeypatch, capsys, last_result) -> None:
    """衝突の判定の読み直しが API の上限で失敗した停止も、経過の秒と retry_after を持つ。"""
    _serve_targets(monkeypatch, [("develop", "unknown")])
    slept: list[float] = []
    monkeypatch.setattr(ci_cli, "Watch", functools.partial(ci_cli.Watch, sleep=slept.append, clock=lambda: sum(slept)))
    read_pull = ci_cli.GitHub.pull

    def limited(hub, number: int):
        if slept:
            raise github.GitHubError("API の利用上限", 403, retry_after=900.0)
        return read_pull(hub, number)

    monkeypatch.setattr(ci_cli.GitHub, "pull", limited)
    code = ci_cli.main([*ARGS, "--budget", "60", "--head", HEAD, "--base", "develop"])
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("infra_wait") and got["cause"]["retry_after"] == 900.0
    assert len(slept) == 1 and got["metrics"]["elapsed"] == sum(slept)


def test_issue_3702_watch_base_needs_head(monkeypatch, capsys, last_result) -> None:
    """`--base` だけの起動は、PR を読まずに invalid。"""
    read = _serve_heads(monkeypatch, [HEAD], [])
    assert ci_cli.main([*ARGS, "--base", "develop"]) == causes.exit_code("invalid") and read == []


def test_issue_3702_watch_without_head_reads_the_pr_once(monkeypatch, capsys, last_result) -> None:
    """引数が無ければ今のまま、成功の確定で PR を読み直さない。"""
    read = _serve_heads(monkeypatch, [HEAD, OTHER_HEAD], [run("pytest", rid=1), run("doc-lint", rid=2)])
    assert ci_cli.main(ARGS) == 0 and read == [HEAD]
