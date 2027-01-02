"""現状固定: GitHub の要求の失敗で止まる結果の `cause`（#8144）。待つ秒があれば `infra_wait`、無ければ `unknown`。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn

import pytest

from ndf import ci_cli
from ndf.adapters.github import GitHubError
from ndf.contracts import causes
from ndf.domains.release import cli as release_cli
from ndf.domains.release import record_unversioned
from ndf.domains.worktree import cli as worktree_cli

import git_sandbox

Main = Callable[[list[str]], int]

# 待つ秒の有無だけで決まる（0 秒も待つ秒が有る。上限の種類・HTTP の状態・不達では変わらない）
FAILURES = [
    pytest.param(GitHubError("上限", 403, retry_after=900.0, quota="rest"), "infra_wait", id="待つ秒がある"),
    pytest.param(GitHubError("上限", 429, retry_after=0.0), "infra_wait", id="待つ秒が0"),
    pytest.param(GitHubError("上限", 403, quota="rest"), "unknown", id="上限だが待つ秒が無い"),
    pytest.param(GitHubError("bad gateway", 502), "unknown", id="5xx"),
    pytest.param(GitHubError("届かない", unreached=True), "unknown", id="不達"),
]


def _raising(exc: GitHubError) -> Callable[..., NoReturn]:
    def fail(*_: Any, **__: Any) -> NoReturn:
        raise exc

    return fail


@pytest.fixture
def stopped_cause(capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]) -> Callable[[Main, list[str]], dict]:
    """コマンドを打ち、終了コードが停止理由の種類と合うことを確かめて `cause` を返す。"""

    def call(main: Main, argv: list[str]) -> dict:
        code = main(argv)
        cause = last_result(capsys.readouterr().out)["cause"]
        assert code == causes.exit_code(cause["kind"])
        return cause

    return call


def _check(cause: dict, exc: GitHubError, kind: str) -> None:
    assert (cause["kind"], cause["detail"], cause.get("retry_after")) == (kind, str(exc), exc.retry_after)


@pytest.mark.parametrize(("exc", "kind"), FAILURES)
def test_ci_watch_stops_with_the_kind(monkeypatch, stopped_cause, exc: GitHubError, kind: str) -> None:
    monkeypatch.setattr(ci_cli, "GitHub", _raising(exc))
    monkeypatch.setattr(ci_cli.github_mod, "client", lambda **_: None)
    _check(stopped_cause(ci_cli.main, ["watch", "--pr", "7", "--repo", "o/r", "--required", "pytest", "--budget", "60"]), exc, kind)


@pytest.mark.parametrize(("exc", "kind"), FAILURES)
def test_release_notes_check_stops_with_the_kind(monkeypatch, stopped_cause, exc: GitHubError, kind: str) -> None:
    monkeypatch.setattr(release_cli, "_hub", _raising(exc))
    _check(stopped_cause(release_cli.main, ["notes-check", "--file", "x"]), exc, kind)


@pytest.mark.parametrize(("exc", "kind"), FAILURES)
def test_release_record_with_a_comment_left_stops_with_the_kind(monkeypatch, stopped_cause, exc: GitHubError, kind: str) -> None:
    """自分のコメントを消せなかった停止は、元の失敗の待つ秒で種類が決まる。"""
    left = record_unversioned.CommentLeft(exc, ["https://example.invalid/11"])
    monkeypatch.setattr(release_cli, "_strategy", lambda _: SimpleNamespace(has_version_number=False, section={"release": {}}))
    monkeypatch.setattr(release_cli, "_remote_name", lambda _: "origin")
    monkeypatch.setattr(release_cli, "_hub", lambda *_: None)
    monkeypatch.setattr(release_cli, "_hands", lambda *_: None)
    monkeypatch.setattr(record_unversioned, "write_unversioned", _raising(left))
    _check(
        stopped_cause(release_cli.main, ["record", "--pr", "7", "--production", "main", "--version", "1", "--environment", "web"]),
        left,
        kind,
    )


@pytest.mark.parametrize("exc", [p.values[0] for p in FAILURES], ids=[p.id for p in FAILURES])
def test_release_notes_always_stops_with_github(monkeypatch, stopped_cause, exc: GitHubError) -> None:
    """変更点を組み直すサブコマンドは、待つ秒の有無によらず `github` で止まる。"""
    monkeypatch.setattr(release_cli, "_hub", _raising(exc))
    _check(stopped_cause(release_cli.main, ["notes", "--pr", "7"]), exc, "github")


@pytest.mark.parametrize(("exc", "kind"), FAILURES)
def test_worktree_cleanup_stops_with_the_kind(monkeypatch, stopped_cause, tmp_path: Path, exc: GitHubError, kind: str) -> None:
    git_sandbox.sh(tmp_path, "init", "-q")
    monkeypatch.setattr(worktree_cli, "_hub", _raising(exc))
    _check(stopped_cause(worktree_cli.main, ["--cwd", str(tmp_path), "cleanup"]), exc, kind)
