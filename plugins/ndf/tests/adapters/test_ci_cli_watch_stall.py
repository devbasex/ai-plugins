"""`ndf ci watch` が、必須のチェックが 1 つも現れない PR を上限まで待たない（#5230）。

チェックが 1 つも現れない間は PR を読み、衝突していれば（REST の `mergeable` が false）`base_conflict` で止まる。衝突して
いなくても、現れないままコントラクトの上限（`ci.no-checks`）を過ぎたら `no_checks` で止まる。偽の GitHub と眠った分だけ進む時計を使い、
ネットワークへ出ず本物の時間を待たない。
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from ndf import ci_cli
from ndf.adapters import ci, github
from ndf.contracts import causes, limits

from ._ci_helpers import run
from ._github_helpers import offline_client, pull_json

HEAD = "2bb66a6c14a618cbac108b61737ad49cfb1ac48b"
REPO = "devbasex/ai-plugins"
CAP = limits.seconds("ci.no-checks")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., list[str]]:
    """PR #7 の `mergeable` を `mergeable`、チェックの一覧を `checks(読んだ回数)` の偽の GitHub にし、時計を差し替える。"""
    monkeypatch.chdir(tmp_path)
    clock = Clock()
    monkeypatch.setattr(ci_cli, "Watch", functools.partial(ci.Watch, clock=clock, sleep=clock.sleep))

    def make(mergeable: object, checks: Callable[[int], list[dict]] = lambda n: []) -> list[str]:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path.endswith("/check-runs"):
                found = checks(sum(p.endswith("/check-runs") for p in paths))
                return httpx.Response(200, json={"total_count": len(found), "check_runs": found})
            return httpx.Response(200, json={**pull_json(HEAD), "mergeable": mergeable})

        monkeypatch.setattr(github, "client", lambda **_: offline_client(handler))
        return paths

    return make


def _argv(budget: float) -> list[str]:
    return ["watch", "--pr", "7", "--repo", REPO, "--required", "pytest", "--test", "pytest", "--budget", str(budget)]


def test_a_conflicting_pr_without_checks_stops_at_once_with_base_conflict(serve, capsys, last_result) -> None:
    serve(False)
    assert ci_cli.main(_argv(3600)) == causes.exit_code("base_conflict")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "base_conflict" and "衝突" in out["cause"]["detail"]
    assert out["items"] == [{"kind": "pr", "number": 7}]
    assert out["metrics"]["rounds"] == 1 and out["metrics"]["elapsed"] == 0.0


def test_no_checks_past_the_declared_cap_stops_with_no_checks_before_the_budget(serve, capsys, last_result) -> None:
    serve(True)
    assert ci_cli.main(_argv(CAP * 10)) == causes.exit_code("no_checks")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "no_checks"
    assert CAP <= out["metrics"]["elapsed"] < CAP * 10


def test_checks_that_appear_before_the_cap_are_waited_for(serve, capsys, last_result) -> None:
    # 2 回目の読み取りでチェックが現れ、3 回目で通る。現れるまでの待ちは上限に数えない
    serve(True, lambda n: [] if n < 2 else [run("pytest", status="in_progress")] if n == 2 else [run("pytest")])
    assert ci_cli.main(_argv(CAP * 10)) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_running_checks_do_not_read_the_pr_again(serve, capsys, last_result) -> None:
    paths = serve(None, lambda n: [run("pytest", status="in_progress")] if n < 3 else [run("pytest")])
    assert ci_cli.main(_argv(CAP * 10)) == 0
    assert sum(p.endswith("/pulls/7") for p in paths) == 1  # 最初の 1 回だけ
