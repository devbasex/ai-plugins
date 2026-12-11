"""`ndf ci watch` と `ndf ci merge --required` が、チェックの一覧が空の PR を予算の終わりまで待たない（#5230）。

一覧が空の間だけ数える（必須のチェックより先に動くジョブがあれば数えない）。待ちの始めに読んだ PR が衝突していれば
（REST の `mergeable` が false）`base_conflict` で止まる。一覧が空のまま上限（作業場所の設定の `ci.no_checks_seconds`、無ければ
上限の設定 `ci.no-checks`）を過ぎたら PR を読み直し、`no_checks` で止まる。偽の GitHub と眠った分だけ進む時計を使い、
ネットワークへ出ず本物の時間を待たない。
"""

from __future__ import annotations

import argparse
import functools
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from ndf import ci_cli
from ndf.adapters import ci, github
from ndf.contracts import causes, limits

from ._ci_helpers import run
from ._github_helpers import hub, offline_client, pull_json

HEAD = "c0ffee000000000000000000000000000000523a"
MOVED = "c0ffee000000000000000000000000000000523b"
REPO = "example-owner/example-repo"
CAP = limits.seconds("ci.no-checks")
INTERVAL = float(limits.policy("test-triage.check-wait").interval)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


Pulls = Callable[[int], dict]


def _pull(mergeable: object, head: str = HEAD, state: str = "open") -> Pulls:
    """読んだ回数によらず同じ PR #7 を返す関数。"""
    return lambda n: {**pull_json(head), "mergeable": mergeable, "state": state}


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., list[str]]:
    """PR #7 を `pulls(読んだ回数)`、チェックの一覧を `checks(読んだ回数)` の偽の GitHub にし、時計を差し替える。"""
    monkeypatch.chdir(tmp_path)
    clock = Clock()
    monkeypatch.setattr(ci_cli, "Watch", functools.partial(ci.Watch, clock=clock, sleep=clock.sleep))

    def make(pulls: object, checks: Callable[[int], list[dict]] = lambda n: []) -> list[str]:
        paths: list[str] = []
        pull_of = pulls if callable(pulls) else _pull(pulls)

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path.endswith("/check-runs"):
                found = checks(sum(p.endswith("/check-runs") for p in paths))
                return httpx.Response(200, json={"total_count": len(found), "check_runs": found})
            return httpx.Response(200, json=pull_of(sum(p.endswith("/pulls/7") for p in paths)))

        monkeypatch.setattr(github, "client", lambda **_: offline_client(handler))
        return paths

    return make


def _argv(budget: float, *extra: str) -> list[str]:
    return ["watch", "--pr", "7", "--repo", REPO, "--required", "pytest", "--test", "pytest", "--budget", str(budget), *extra]


def _pull_reads(paths: list[str]) -> int:
    return sum(p.endswith("/pulls/7") for p in paths)


def test_a_conflicting_pr_without_checks_stops_at_once_with_base_conflict(serve, capsys, last_result) -> None:
    paths = serve(False)
    assert ci_cli.main(_argv(3600)) == causes.exit_code("base_conflict")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "base_conflict" and "衝突" in out["cause"]["detail"]
    assert out["items"] == [{"kind": "pr", "number": 7}]
    assert out["metrics"]["rounds"] == 1 and out["metrics"]["elapsed"] == 0.0
    assert _pull_reads(paths) == 1  # 待ちの始めに読んだ PR をそのまま使う


@pytest.mark.parametrize("merge_state", ["blocked", "behind"])
def test_a_mergeable_pr_that_is_blocked_or_behind_is_not_a_conflict(serve, capsys, last_result, merge_state: str) -> None:
    # 衝突は `mergeable` だけで決める。`mergeStateStatus` の BLOCKED・BEHIND は衝突ではなく、一覧が空なら上限まで待つ（#5231）
    serve(lambda n: {**pull_json(HEAD, mergeable_state=merge_state), "mergeable": True})
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("no_checks")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "no_checks"


def test_a_pr_whose_mergeable_stays_unknown_is_not_a_conflict(serve, capsys, last_result) -> None:
    # 計算中（null）のまま上限を過ぎても、衝突とは決めずに CI が始まらないとして止まる（#5231）
    serve(None)
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("no_checks")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "no_checks"


def test_no_checks_stops_at_the_cap_and_reads_the_pr_only_at_the_start_and_the_cap(serve, capsys, last_result) -> None:
    paths = serve(True)
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("no_checks")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "no_checks"
    assert out["metrics"]["elapsed"] == pytest.approx(CAP, abs=0.1)  # 次の読み取りまでの眠りを上限までに縮める
    assert _pull_reads(paths) == 2


def test_a_project_declared_cap_replaces_the_default(serve, capsys, last_result, tmp_path) -> None:
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"ci": {"no_checks_seconds": CAP * 2}}), encoding="utf-8")
    serve(True)
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("no_checks")
    assert last_result(capsys.readouterr().out)["metrics"]["elapsed"] == pytest.approx(CAP * 2, abs=0.1)


def test_the_argument_cap_replaces_the_declared_one(serve, capsys, last_result) -> None:
    serve(True)
    assert ci_cli.main(_argv(CAP * 10, "--no-checks", str(CAP / 2))) == causes.exit_code("no_checks")
    assert last_result(capsys.readouterr().out)["metrics"]["elapsed"] == pytest.approx(CAP / 2, abs=0.1)


def test_checks_that_appear_before_the_cap_are_waited_for(serve, capsys, last_result) -> None:
    # 2 回目の読み取りでチェックが現れ、3 回目で通る。現れるまでの待ちは上限に数えない
    serve(True, lambda n: [] if n < 2 else [run("pytest", status="in_progress")] if n == 2 else [run("pytest")])
    assert ci_cli.main(_argv(CAP * 10)) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_an_earlier_job_running_past_the_cap_keeps_the_wait(serve, capsys, last_result) -> None:
    # 必須のチェックより先に動くジョブ（build）が上限より長く動き、その後に必須のチェックが現れて通る
    reads = int(CAP / INTERVAL) + 2  # 上限を過ぎるのに十分な回数（眠りは最初の間隔より短くならない）
    paths = serve(True, lambda n: [run("build", status="in_progress")] if n < reads else [run("build"), run("pytest", rid=2)])
    assert ci_cli.main(_argv(CAP * 100)) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"
    assert _pull_reads(paths) == 1


def test_running_checks_do_not_read_the_pr_again(serve, capsys, last_result) -> None:
    paths = serve(None, lambda n: [run("pytest", status="in_progress")] if n < 3 else [run("pytest")])
    assert ci_cli.main(_argv(CAP * 10)) == 0
    assert _pull_reads(paths) == 1  # 最初の 1 回だけ


def test_a_pr_moved_while_waiting_is_approval_stale_not_base_conflict(serve, capsys, last_result) -> None:
    # 待つ間に HEAD が動き、動いた先が衝突している。固定した古い HEAD の一覧と新しい PR の衝突を組み合わせない
    serve(lambda n: {**pull_json(HEAD if n < 2 else MOVED), "mergeable": True if n < 2 else False})
    argv = _argv(CAP * 10, "--head", HEAD, "--base", "develop")
    assert ci_cli.main(argv) == causes.exit_code("approval_stale")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "approval_stale"


def test_a_pinned_head_moved_while_mergeable_is_computed_stops_at_once(serve, capsys, last_result) -> None:
    # HEAD を固定して待つ間に、衝突の計算中（null）の読み直しで PR が新しい HEAD へ動いたと分かった。固定した古い PR に戻して
    # 数え直さず、その時点で承認した対象との違いを返す
    paths = serve(lambda n: {**pull_json(HEAD if n < 2 else MOVED), "mergeable": None if n < 2 else True})
    assert ci_cli.main(_argv(CAP * 10, "--head", HEAD)) == causes.exit_code("approval_stale")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "approval_stale" and out["metrics"]["elapsed"] == 0.0
    assert _pull_reads(paths) == 2


def test_an_unpinned_wait_moves_to_the_new_head_found_by_the_stall(serve, monkeypatch, capsys, last_result) -> None:
    # 作業場所の HEAD に追いついた後に、見張りの読み直しで PR が新しい HEAD へ動いたと分かった。新しい HEAD のチェックを読み、
    # 古い HEAD を待つための PR の読み直しを続けない
    monkeypatch.setattr(ci_cli, "local_head", lambda _ref: HEAD)
    paths = serve(
        lambda n: {**pull_json(HEAD if n < 2 else MOVED), "mergeable": None if n < 2 else True}, lambda n: [] if n < 2 else [run("pytest")]
    )
    assert ci_cli.main(_argv(CAP * 10)) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"
    assert _pull_reads(paths) == 2
    assert [p for p in paths if p.endswith("/check-runs")][-1].split("/")[-2] == MOVED


def test_a_pr_closed_without_merging_while_waiting_is_a_precondition(serve, capsys, last_result) -> None:
    serve(lambda n: {**pull_json(HEAD), "mergeable": True, "state": "open" if n < 2 else "closed"})
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("precondition")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "precondition" and "閉じて" in out["cause"]["detail"]


def test_a_non_test_failure_from_the_merge_wins_over_no_checks(serve, capsys, last_result) -> None:
    # マージの段階から引き継いだ lint の落ちで理由が決まっていれば、一覧が空のまま上限まで待たない
    paths = serve(True)
    argv = _argv(CAP * 10, "--after-merge", "--merge-failed", "lint")
    assert ci_cli.main(argv) == causes.exit_code("check_failed")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "check_failed" and out["metrics"]["elapsed"] == 0.0
    assert _pull_reads(paths) == 1


def test_the_conflict_is_read_from_the_pr_the_checks_were_read_for(serve, monkeypatch, capsys, last_result) -> None:
    # push の直後に起動し、読み手が PR を読み直して新しい HEAD に追いついた。起動時に読んだ古い HEAD の衝突では止まらない
    monkeypatch.setattr(ci_cli, "local_head", lambda _ref: MOVED)
    serve(lambda n: {**pull_json(HEAD if n < 2 else MOVED), "mergeable": n >= 2}, lambda n: [] if n < 2 else [run("pytest")])
    assert ci_cli.main(_argv(CAP * 10)) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


@pytest.mark.parametrize("stale", [False, None], ids=["前の HEAD の衝突", "計算中"])
def test_a_pr_still_behind_the_pushed_head_is_not_judged_and_is_not_read_again(serve, monkeypatch, capsys, last_result, stale) -> None:
    # push の直後は PR が前の HEAD を指し、その衝突の状態を返す。追いつくまで衝突を判定せず、PR を読むのは読み手の読み直しだけ（#5231）
    monkeypatch.setattr(ci_cli, "local_head", lambda _ref: MOVED)
    paths = serve(
        lambda n: {**pull_json(HEAD if n < 4 else MOVED), "mergeable": stale if n < 4 else True},
        lambda n: [run("pytest")],
    )
    assert ci_cli.main(_argv(CAP * 10)) == 0
    out = last_result(capsys.readouterr().out)
    assert out["status"] == "ok"
    # 待ちの始めの 1 回と、読み手が周ごとに読み直す 3 回
    assert out["metrics"]["rounds"] == 3 and _pull_reads(paths) == 4


def test_a_conflict_of_the_pushed_head_stops_with_base_conflict(serve, monkeypatch, capsys, last_result) -> None:
    # 追いついた PR が衝突していれば、GitHub の判定どおり `base_conflict` で止まる（#5231）
    monkeypatch.setattr(ci_cli, "local_head", lambda _ref: MOVED)
    paths = serve(lambda n: {**pull_json(HEAD if n < 3 else MOVED), "mergeable": False})
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("base_conflict")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "base_conflict" and out["metrics"]["rounds"] == 2
    assert _pull_reads(paths) == 3


@pytest.mark.parametrize("stale", [False, None], ids=["前の HEAD の衝突", "計算中"])
def test_the_stall_neither_judges_nor_reads_the_pr_while_the_reader_is_behind(stale) -> None:
    # 読み手が追いついていない間は、手元の PR の `mergeable` は前の HEAD の値なので、判定にも読み直しにも使わない（#5231）
    pull = github.Pull(7, "open", False, HEAD, "feature", "develop", "", "dirty", "octocat", "OWNER", mergeable=stale)
    behind = [True]
    stall = ci.NoChecks(None, pull, CAP, Clock(), behind=lambda: behind[0])  # type: ignore[arg-type]
    empty = ci.Reading([], [], [], [], [], ["pytest"], False)
    assert not stall(empty) and stall.kind is None and stall.since is None
    if stale is False:
        behind[0] = False
        assert stall(empty) and stall.kind == "base_conflict"


def test_the_merge_wait_stops_with_no_checks_before_the_budget(monkeypatch, tmp_path) -> None:
    # `ndf ci merge --required` のマージの前の待ちも、同じ見張りで止まる
    monkeypatch.chdir(tmp_path)
    clock = Clock()
    monkeypatch.setattr(ci_cli, "Watch", functools.partial(ci.Watch, clock=clock, sleep=clock.sleep))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/check-runs"):
            return httpx.Response(200, json={"total_count": 0, "check_runs": []})
        return httpx.Response(200, json={**pull_json(HEAD), "mergeable": True})

    gh = hub(REPO, handler)
    pull = gh.pull(7)
    args = argparse.Namespace(required=["pytest"], test=["pytest"], budget=CAP * 10, no_checks=None, approved_head=None)
    got = ci_cli._failed_checks(args, gh, pull, ci_cli._pr_target(gh, pull))
    assert got is not None and got["cause"]["kind"] == "no_checks"
    assert got["metrics"]["elapsed"] == pytest.approx(CAP, abs=0.1)


def test_a_known_conflict_stops_before_reading_the_cap() -> None:
    # 読んである PR で衝突が決まっていれば、上限（戻し先の設定）を読まずに止める
    asked: list[str] = []

    def limit_of() -> float:
        asked.append("limit")
        return CAP

    pull = github.Pull(7, "open", False, HEAD, "feature", "develop", "", "dirty", "octocat", "OWNER", mergeable=False)
    stall = ci.NoChecks(None, pull, 0.0, Clock(), limit_of=limit_of)  # type: ignore[arg-type]
    assert stall(ci.Reading([], [], [], [], [], ["pytest"], False)) and stall.kind == "base_conflict"
    assert asked == []


def test_a_failed_read_of_the_sync_settings_is_raised_and_not_kept() -> None:
    # 戻し先の設定が無ければ既定値、GitHub を読めない一時的な失敗は覚えずに上げる（呼び手が打ち直せる停止にする）
    calls: list[str] = []

    def read(branch: str):
        calls.append(branch)
        if len(calls) == 1:
            raise github.GitHubError("一時的な失敗")
        return None

    of = ci.no_checks_of("main", {"ci": {"no_checks_seconds": 30}}, read)
    assert of("main") == 30
    with pytest.raises(github.GitHubError):
        of("develop")
    assert of("develop") == CAP and calls == ["develop", "develop"]
