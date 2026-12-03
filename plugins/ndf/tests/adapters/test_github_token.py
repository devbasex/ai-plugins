"""`github.token` が、送信先（github.com）の資格情報だけを取ることを確かめる（#5133）。"""

from __future__ import annotations

import subprocess

import pytest

from ndf.adapters import github


def test_token_prefers_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "from-env")
    assert github.token() == "from-env"


def test_token_asks_gh_for_the_github_com_credentials_only(monkeypatch: pytest.MonkeyPatch) -> None:
    # GH_HOST が Enterprise を指していても、送信先（github.com）のホストの資格情報だけを取る（#5133 の r2-1）
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GH_HOST", "ghe.example.com")
    monkeypatch.setattr(github.cli_floor, "refuse_old", lambda *a, **k: None)
    calls: list[list[str]] = []

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "from-gh\n", "")

    monkeypatch.setattr(github.subprocess, "run", run)
    assert github.token() == "from-gh"
    assert calls == [["gh", "auth", "token", "--hostname", "github.com"]]


def test_token_without_any_source_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(github.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "not logged in"))
    with pytest.raises(github.GitHubError, match="認証"):
        github.token()
