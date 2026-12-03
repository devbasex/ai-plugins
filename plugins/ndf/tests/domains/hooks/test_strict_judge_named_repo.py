"""マージ先を明示した直の `gh pr merge` の判定（`strict._judge` の `call.repo` の分岐）を固定する。

分岐の中身を `_unconfirmed_repo_denial` へ切り出し、リモートのホストを返り値で受ける整理（cross-refactoring の I-012）の前に、
今の振る舞いをそのまま残す。止めた理由の前半（マージ先・作業ディレクトリ・リモートの所有者名とリポジトリ名）と、案内に渡す
ホスト（リモートのホストを含む `_guide_host` の値）と `undecided` を縛り、作業ディレクトリと同じだと確かめられた後の、設定での
判定へ進む経路も縛る。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import pytest

from ndf.domains.hooks import strict, strict_guide

from ._hooks import AUTO, MANUAL, make_repo

_STOPPED = "マージ先の設定を読めないため、直の gh pr merge を止めた。"


def _call(words: List[str], gh_repo: Optional[str] = None):
    call = strict._merge_call(words, gh_repo)
    assert call is not None
    return call


def _unconfirmed(call, here: Optional[Path], origin: Optional[str], guide_host: Optional[str], undecided: bool) -> str:
    """作業ディレクトリと同じだと確かめられないときの理由（今の文の組み立てを写す）。"""
    shown_origin = strict._shown_repo(origin) if origin else "不明"
    return (
        f"マージ先 {strict._shown_repo(call.repo)}（-R・--repo・GH_REPO か Pull Request の URL）は作業ディレクトリ"
        f" {here or '（決められない）'} のリポジトリ（{shown_origin}）と同じだと確かめられず、"
        + _STOPPED
        + strict_guide._guide(call, call.repo, guide_host, undecided)
    )


def _set_remote(repo: Path, url: Optional[str]) -> None:
    config = "[core]\n\tbare = false\n" + (f'[remote "origin"]\n\turl = {url}\n' if url else "")
    (repo / ".git" / "config").write_text(config, encoding="utf-8")


def test_named_target_without_a_working_directory_is_denied_with_unknown_origin():
    call = _call(["gh", "pr", "merge", "-R", "other/repo", "1", "--merge"])
    got = strict._judge(None, call, "github.com")
    assert got is not None and got.kind == "deny"
    assert got.reason == _unconfirmed(call, None, None, "github.com", False)


def test_named_target_outside_a_repository_is_denied_with_unknown_origin(tmp_path):
    call = _call(["gh", "pr", "merge", "-R", "owner/repo", "1", "--merge"])
    got = strict._judge(tmp_path, call, "github.com")
    assert got is not None and got.reason == _unconfirmed(call, tmp_path, None, "github.com", False)


@pytest.mark.parametrize("deliveries", [MANUAL, AUTO, None])
def test_named_target_with_an_unreadable_remote_is_denied(tmp_path, deliveries):
    repo = make_repo(tmp_path / "r", deliveries=deliveries)
    _set_remote(repo, None)
    call = _call(["gh", "pr", "merge", "-R", "owner/repo", "1", "--merge"])
    got = strict._judge(repo, call, "github.com")
    assert got is not None and got.reason == _unconfirmed(call, repo, None, "github.com", False)


def test_named_target_of_another_repository_is_denied_with_the_origin(tmp_path):
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    call = _call(["gh", "pr", "merge", "-R", "other/repo", "3", "--squash"])
    got = strict._judge(repo, call, "GitHub.com")  # GH_HOST は小文字にして照らす
    assert got is not None and got.reason == _unconfirmed(call, repo, "owner/repo", "github.com", False)
    assert "`ndf ci merge --repo other/repo --pr 3 --method squash`" in got.reason


def test_named_target_with_an_undecided_host_is_denied_even_when_the_slug_matches(tmp_path):
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    call = _call(["gh", "pr", "merge", "-R", "OWNER/Repo", "3"])
    got = strict._judge(repo, call, None)
    assert got is not None and got.reason == _unconfirmed(call, repo, "owner/repo", None, True)


def test_the_remote_host_is_passed_to_the_guide_when_the_slug_differs(tmp_path):
    """リモートが github.com でなければ、マージ先が github.com でも案内はリモートのホストを理由にしてコマンドを示さない。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    _set_remote(repo, "git@GHE.example.com:owner/repo.git")
    call = _call(["gh", "pr", "merge", "-R", "other/repo", "3", "--squash"])
    got = strict._judge(repo, call, "github.com")
    assert got is not None and got.reason == _unconfirmed(call, repo, "owner/repo", "ghe.example.com", False)
    assert "ndf ci merge --repo" not in got.reason and "ghe.example.com" in got.reason


def test_the_remote_host_differing_from_the_target_host_is_denied(tmp_path):
    """所有者名・リポジトリ名が同じでも、マージ先のホスト（github.com）とリモートのホストが違えば止める。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    _set_remote(repo, "https://ghe.example.com/owner/repo.git")
    call = _call(["gh", "pr", "merge", "-R", "owner/repo", "3", "--squash"])
    got = strict._judge(repo, call, "github.com")
    assert got is not None and got.reason == _unconfirmed(call, repo, "owner/repo", "ghe.example.com", False)


@pytest.mark.parametrize(
    "words, gh_repo, gh_host",
    [
        (["gh", "pr", "merge", "-R", "owner/repo", "3", "--squash"], None, "ghe.example.com"),
        (["gh", "pr", "merge", "-R", "ghe.example.com/owner/repo", "3", "--squash"], None, None),
        (["gh", "pr", "merge", "https://ghe.example.com/owner/repo/pull/3", "--squash"], None, "github.com"),
        (["gh", "pr", "merge", "3", "--squash"], "ghe.example.com/owner/repo", None),
    ],
)
def test_a_confirmed_target_on_another_host_is_judged_by_the_setting(tmp_path, words, gh_repo, gh_host):
    """マージ先と作業ディレクトリのリモートが同じホスト・所有者名・リポジトリ名なら、worktreeの設定で決める。"""
    manual = make_repo(tmp_path / "m", slug="owner/repo", deliveries=MANUAL)
    _set_remote(manual, "git@ghe.example.com:owner/repo.git")
    call = _call(words, gh_repo)
    assert strict._judge(manual, call, gh_host) is None
    auto = make_repo(tmp_path / "a", slug="owner/repo", deliveries=AUTO)
    _set_remote(auto, "git@ghe.example.com:owner/repo.git")
    got = strict._judge(auto, call, gh_host)
    assert got is not None and got.kind == "deny" and "自動で本番へ届く" in got.reason
    assert got.reason.endswith(strict_guide._guide(call, call.repo, "ghe.example.com", False))
    unread = make_repo(tmp_path / "u", slug="owner/repo")
    _set_remote(unread, "git@ghe.example.com:owner/repo.git")
    assert strict._judge(unread, call, gh_host) is None  # 設定を読めなければ通す（#5133 の決定 5）


def test_a_confirmed_github_target_in_an_automatic_repository_shows_the_command(tmp_path):
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    call = _call(["gh", "pr", "merge", "-R", "Owner/Repo", "3", "--squash"])
    got = strict._judge(repo, call, "github.com")
    assert got is not None and "自動で本番へ届く" in got.reason
    assert got.reason.endswith(strict_guide._guide(call, call.repo, "github.com", False))
    assert "同じだと確かめられず" not in got.reason


def test_help_passes_before_the_named_target_is_compared(tmp_path, monkeypatch):
    def unread(_root):
        raise AssertionError("ヘルプの表示でリモートを読んだ")

    monkeypatch.setattr(strict, "_remote_url", unread)
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    assert strict._judge(repo, _call(["gh", "pr", "merge", "-R", "other/repo", "-h"]), "github.com") is None
