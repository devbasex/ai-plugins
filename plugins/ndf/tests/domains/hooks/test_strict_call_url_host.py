"""直の `gh pr merge` に渡した PR の URL から読むマージ先のホストとリポジトリ（`strict_call` の I-001 の前に今の振る舞いを固定する）。

ホストは小文字にし、ユーザー情報とポートを除く（GitHub CLI の `url.Hostname()` と同じ）。ホストを読めない URL は、URL の
ホストの部分をそのまま小文字にした値へ戻る。リポジトリは URL に書かれた字のまま。
"""

from __future__ import annotations

import pytest

from ndf.domains.hooks import strict


def _call(*args: str, gh_repo=None):
    call = strict._merge_call(["gh", "pr", "merge", *args], gh_repo)
    assert call is not None
    return call


@pytest.mark.parametrize(
    ("url", "host", "repo"),
    [
        ("https://GitHub.COM/OWNER/Repo/pull/1", "github.com", "OWNER/Repo"),
        ("https://user:tok@GHE.example.com/o/r/pull/2", "ghe.example.com", "o/r"),
        ("https://ghe.example.com:8443/o/r/pull/3", "ghe.example.com", "o/r"),
        ("http://ghe.example.com/o/r/pull/4", "ghe.example.com", "o/r"),
        ("https://[::1]/o/r/pull/5", "::1", "o/r"),
        ("https://ghe.example.com/o/r/pull/9/files", "ghe.example.com", "o/r"),
        # ポートが数でなくても、ホストは読める
        ("https://Ex.com:abc/o/r/pull/10", "ex.com", "o/r"),
    ],
)
def test_pr_url_host_drops_userinfo_and_port_and_lowercases(url, host, repo):
    call = _call(url, "--squash")
    assert (call.host, call.repo, call.target) == (host, repo, url)


@pytest.mark.parametrize(
    ("url", "host"),
    [
        # 閉じていない IPv6 の括弧はホストを読めず（ValueError）、URL のホストの部分へ戻る
        ("https://[::1/o/r/pull/6", "[::1"),
        # ホストが空の URL も、URL のホストの部分へ戻る
        ("https://@/o/r/pull/7", "@"),
        ("https://user@:99/o/r/pull/8", "user@:99"),
    ],
)
def test_unreadable_pr_url_host_falls_back_to_the_raw_part(url, host):
    call = _call(url, "--squash")
    assert (call.host, call.repo) == (host, "o/r")


def test_pr_url_overrides_repo_flag_and_gh_repo():
    call = _call("-R", "ghe.example.com/a/b", "https://github.com/o/r/pull/1", "--squash")
    assert (call.host, call.repo) == ("github.com", "o/r")
    call = _call("https://github.com/o/r/pull/1", "--squash", gh_repo="ghe.example.com/a/b")
    assert (call.host, call.repo) == ("github.com", "o/r")


def test_pr_url_after_a_number_still_decides_the_host():
    call = _call("12", "https://github.com/o/r/pull/1", "--squash")
    assert (call.host, call.repo, call.target, call.extra) == ("github.com", "o/r", "12", ("https://github.com/o/r/pull/1",))


def test_without_pr_url_the_host_comes_from_gh_repo():
    call = _call("12", "--squash", gh_repo="ghe.example.com/a/b")
    assert (call.host, call.repo) == ("ghe.example.com", "a/b")
