"""`ndf ci watch` の `--required` の決め方（#4011）。

省けば作業場所の設定の `ci.required_checks` を待ち、設定にも無ければ待たずに `invalid` で止まる。カンマでつないだ名前は
存在しないチェックとして待たず、分けた渡し方を添えて断る。偽の GitHub を使い、ネットワークへ出ない。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from ndf import ci_cli
from ndf.adapters import github
from ndf.contracts import causes

from ._ci_helpers import run
from ._github_helpers import offline_client

HEAD = "2bb66a6c14a618cbac108b61737ad49cfb1ac48b"
REPO = "example-owner/example-repo"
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


def _serve(monkeypatch: pytest.MonkeyPatch, runs: list[dict], calls: list[str]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if path.endswith("/pulls/7"):
            return httpx.Response(200, json=PULL)
        if path.endswith("/check-runs"):
            return httpx.Response(200, json={"total_count": len(runs), "check_runs": runs})
        return httpx.Response(404, json={"message": "not found"})

    api = offline_client(handler)
    monkeypatch.setattr(github, "client", lambda **_: api)


@pytest.fixture(autouse=True)
def _work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """空の設定ファイルを置いた作業場所へ移る。リポジトリの設定を読まない。"""
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_without_required_waits_for_the_configured_checks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict], _work: Path
) -> None:
    (_work / ".ndf" / "project.json").write_text(json.dumps({"ci": {"required_checks": ["pytest", "doc-lint"]}}), encoding="utf-8")
    calls: list[str] = []
    _serve(monkeypatch, [run("pytest", rid=1), run("doc-lint", rid=2)], calls)
    assert ci_cli.main(["watch", "--pr", "7", "--repo", REPO, "--budget", "60"]) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_without_required_waits_for_a_configured_check_that_has_not_appeared(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict], _work: Path
) -> None:
    # 設定の名前を本当に待つ: 設定にある lint が現れなければ通らない
    (_work / ".ndf" / "project.json").write_text(json.dumps({"ci": {"required_checks": ["pytest", "lint"]}}), encoding="utf-8")
    calls: list[str] = []
    _serve(monkeypatch, [run("pytest", rid=1)], calls)
    assert ci_cli.main(["watch", "--pr", "7", "--repo", REPO, "--budget", "0"]) != 0
    assert last_result(capsys.readouterr().out)["status"] != "ok"


def test_without_required_or_setting_is_invalid(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    calls: list[str] = []
    _serve(monkeypatch, [], calls)
    assert ci_cli.main(["watch", "--pr", "7", "--repo", REPO, "--budget", "60"]) == causes.exit_code("invalid")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "invalid" and "ci.required_checks" in out["cause"]["detail"]
    assert calls == []


def test_comma_joined_required_is_refused_with_the_split_form(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]
) -> None:
    calls: list[str] = []
    _serve(monkeypatch, [], calls)
    argv = ["watch", "--pr", "7", "--repo", REPO, "--required", "pytest,doc-lint", "--budget", "60"]
    assert ci_cli.main(argv) == causes.exit_code("invalid")
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "invalid"
    assert "--required pytest --required doc-lint" in out["cause"]["detail"]
    assert calls == []
