"""`ndf ci watch --head` が必須のチェックの成功の後に PR を読み直して確かめる経路と、リポジトリ名の決め方（`_watch`・`_hub`）。

成功の後の確かめ（`_confirm_target`）の結果ごとに、結果 JSON の種類と `metrics`（経過の秒は確かめの待ちを含む）を固定する。
リポジトリ名は `--repo` を使い、省けば作業場所の origin を読む。`watch` は待ちの予算の残りをクライアントへ渡し、
`merge` などの `_hub` は渡さない。ネットワークへ出ない。
"""

from __future__ import annotations

import argparse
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
OTHER = "b" * 40
REPO = "devbasex/ai-plugins"
ORIGIN = "example-owner/example-repo"
BASE = "develop"
INTERVAL = float(limits.policy("test-triage.check-wait").interval)


class Clock:
    """眠った分だけ進む時計（`Watch` の `clock` と `sleep`）。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


Respond = Callable[[], httpx.Response]


def _pull(head: str = HEAD, mergeable: object = True) -> Respond:
    """PR #7 の応答を作る関数（応答の本体は 1 度しか読めないので、読むたびに作る）。"""
    return lambda: httpx.Response(200, json={**pull_json(head), "mergeable": mergeable})


def _rate_limited() -> httpx.Response:
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"}
    return httpx.Response(403, json={"message": "rate"}, headers=headers)


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., list[str]]:
    """PR #7 の読み取りに `pulls` を順に返し（最後の 1 つを繰り返す）、チェックはどれも通った偽の GitHub と、眠った分だけ
    進む時計に差し替える。要求のパスの一覧を返す。"""
    monkeypatch.chdir(tmp_path)
    clock = Clock()
    monkeypatch.setattr(ci_cli, "Watch", functools.partial(ci.Watch, clock=clock, sleep=clock.sleep))

    def make(*pulls: Respond) -> list[str]:
        queue, paths = list(pulls), []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path.endswith("/check-runs"):
                return httpx.Response(200, json={"total_count": 1, "check_runs": [run("pytest")]})
            return (queue.pop(0) if len(queue) > 1 else queue[0])()

        monkeypatch.setattr(github, "client", lambda **_: offline_client(handler))
        return paths

    return make


def _argv(*extra: str, budget: str = "60") -> list[str]:
    return ["watch", "--pr", "7", "--repo", REPO, "--required", "pytest", "--test", "pytest", "--budget", budget, *extra]


def _pull_reads(paths: list[str]) -> int:
    return sum(p.endswith("/pulls/7") for p in paths)


def test_without_head_the_pull_is_not_read_again(serve, capsys, last_result) -> None:
    paths = serve(_pull(mergeable=None))
    assert ci_cli.main(_argv()) == 0
    out = last_result(capsys.readouterr().out)
    assert (out["status"], out["metrics"]) == ("ok", {"rounds": 1, "elapsed": 0.0, "queued_for": 0.0})
    assert _pull_reads(paths) == 1


def test_a_success_waits_for_the_mergeability_and_counts_that_wait_in_elapsed(serve, capsys, last_result) -> None:
    # 成功の後の読み直しで衝突の有無が計算中なら待ち、決まれば成功。経過の秒は読み直しを待った分を含める
    paths = serve(_pull(), _pull(mergeable=None), _pull())
    assert ci_cli.main(_argv("--head", HEAD, "--base", BASE)) == 0
    captured = capsys.readouterr()
    out = last_result(captured.out)
    assert out["status"] == "ok" and out["summary"] == "#7 の必須のチェックが通った"
    assert out["metrics"] == {"rounds": 1, "elapsed": round(INTERVAL, 1), "queued_for": 0.0}
    assert out["items"] == []
    assert _pull_reads(paths) == 3
    assert "CI は通った。#7 の衝突の判定を待っている（予算の残り 60 秒）" in captured.err


def test_a_head_moved_after_the_checks_passed_is_approval_stale_with_the_wait_metrics(serve, capsys, last_result) -> None:
    paths = serve(_pull(), _pull(head=OTHER))
    assert ci_cli.main(_argv("--head", HEAD)) == causes.exit_code("approval_stale")
    out = last_result(capsys.readouterr().out)
    assert out["status"] == "stopped" and out["cause"]["kind"] == "approval_stale"
    assert out["cause"]["detail"] == f"#7 の HEAD {OTHER[:12]} が待つ HEAD {HEAD[:12]} と違う（承認ゲートから質問し直す）"
    assert out["cause"]["instance"] == OTHER and out["items"] == [{"kind": "pr", "number": 7}]
    assert out["metrics"] == {"rounds": 1, "elapsed": 0.0, "queued_for": 0.0}
    assert _pull_reads(paths) == 2


def test_a_conflict_found_after_the_checks_passed_is_base_conflict(serve, capsys, last_result) -> None:
    serve(_pull(), _pull(mergeable=False))
    assert ci_cli.main(_argv("--head", HEAD, "--base", BASE)) == causes.exit_code("base_conflict")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "base_conflict" and out["cause"]["detail"] == f"#7 がマージ先 {BASE} と衝突している"
    assert out["metrics"] == {"rounds": 1, "elapsed": 0.0, "queued_for": 0.0}


def test_an_undecided_mergeability_until_the_budget_is_infra_wait_with_the_whole_wait(serve, capsys, last_result) -> None:
    serve(_pull(), _pull(mergeable=None))
    assert ci_cli.main(_argv("--head", HEAD, "--base", BASE, budget="30")) == causes.exit_code("infra_wait")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "infra_wait"
    assert out["cause"]["detail"] == f"#7 がマージ先 {BASE} と衝突しているかを、GitHub が待ちの予算内に決めなかった"
    assert out["cause"]["instance"] == HEAD and out["items"] == [{"kind": "pr", "number": 7}]
    assert out["metrics"] == {"rounds": 1, "elapsed": 30.0, "queued_for": 0.0}


def test_a_github_error_on_the_reread_is_stopped_with_the_wait_metrics(serve, capsys, last_result) -> None:
    serve(_pull(), _pull(mergeable=None), _rate_limited)
    assert ci_cli.main(_argv("--head", HEAD, "--base", BASE)) == causes.exit_code("infra_wait")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "infra_wait" and out["cause"]["retry_after"] > 0
    assert out["metrics"] == {"rounds": 1, "elapsed": round(INTERVAL, 1), "queued_for": 0.0}


def test_base_without_head_is_invalid_before_any_request(serve, capsys, last_result) -> None:
    paths = serve(_pull())
    assert ci_cli.main(_argv("--base", BASE)) == causes.exit_code("invalid")
    out = last_result(capsys.readouterr().out)
    assert (out["cause"]["kind"], out["cause"]["detail"]) == ("invalid", "--base は --head と組で渡す")
    assert paths == []


# --- リポジトリ名の決め方（`_watch` と `_hub`） ---


@pytest.fixture
def origin(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """作業場所の origin が `ORIGIN` の偽の git。読むたびに呼んだメソッドの名前を足す一覧を返す。"""
    read: list[str] = []

    class FakeGit:
        def remote_repo(self) -> str:
            read.append("remote_repo")
            return ORIGIN

    monkeypatch.setattr(ci_cli.git, "Git", FakeGit)
    return read


@pytest.mark.parametrize(("given", "repo", "reads"), [(REPO, REPO, []), (None, ORIGIN, ["remote_repo"])], ids=["given", "origin"])
def test_hub_uses_the_given_repo_or_else_the_origin_and_no_wait_budget(monkeypatch, origin, given, repo, reads) -> None:
    passed: list[dict] = []
    monkeypatch.setattr(github, "client", lambda **kw: passed.append(kw) or offline_client(lambda _: httpx.Response(404)))
    hub = ci_cli._hub(argparse.Namespace(repo=given))
    assert (hub.repo, origin, passed) == (repo, reads, [{}])


@pytest.mark.parametrize(("given", "repo", "reads"), [(REPO, REPO, []), (None, ORIGIN, ["remote_repo"])], ids=["given", "origin"])
def test_watch_reads_the_given_repo_or_else_the_origin_with_the_wait_budget(
    serve, monkeypatch, origin, capsys, last_result, given, repo, reads
) -> None:
    paths = serve(_pull())
    passed: list[dict] = []
    patched = github.client
    monkeypatch.setattr(github, "client", lambda **kw: passed.append(kw) or patched(**kw))
    argv = ["watch", "--pr", "7", "--required", "pytest", "--test", "pytest", "--budget", "60", "--head", HEAD]
    assert ci_cli.main([*argv, "--repo", given] if given else argv) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"
    assert paths and all(p.startswith(f"/repos/{repo}/") for p in paths)
    assert origin == reads
    assert list(passed[0]) == ["remaining"]
    assert callable(passed[0]["remaining"]) and passed[0]["remaining"]() == 60.0
