"""リモートの URL からホストを読む振る舞い（`strict._remote_host` と、その下の `host_of_url`）を固定する。

`host_of_url` を `git_parse` へ移し、scp の形の正規表現を名前の付いた定数にする整理（cross-refactoring の I-007）の前に、
今の読み方をそのまま残す。scp の形の読み方は `git_parse._SCP_URL` と同じではない（パスが空でも、空白の前で切れていても
ホストを返す）ので、その違いもここで縛る。呼び出し口は移しても残る `strict._remote_host` にする。
"""

from __future__ import annotations

import pytest

from ndf.domains.hooks import strict


@pytest.mark.parametrize(
    "url, host",
    [
        # https・ssh の形は urlsplit のホスト（小文字。ユーザー情報とポートを除く）
        ("https://ghe.example.com", "ghe.example.com"),
        ("https://user:token@GHE.example.com/owner/repo", "ghe.example.com"),
        ("ssh://git@ghe.example.com:2222/owner/repo.git", "ghe.example.com"),
        ("https://[::1", None),
        # scp の形: 前後の空白を除き、ホストを小文字にする
        ("  git@GHE.example.com:owner/repo.git  ", "ghe.example.com"),
        ("ghe.example.com:owner/repo", "ghe.example.com"),
        ("git@ghe:owner/repo", "ghe"),
        # _SCP_URL と違う点: コロンの後のパスは空でよく、空白の後ろは見ない
        ("ghe.example.com:", "ghe.example.com"),
        ("git@host:owner/repo extra", "host"),
        # ユーザー部は 1 つ目の @ まで（ホスト側に @ が残っても読む）
        ("a@b@host:x", "b@host"),
        ("@host:x", "@host"),
        ("git@:x", "git@"),
        # ドライブ文字もホストとして読む
        ("C:\\repo", "c"),
        # 読めない形
        ("user name@host:path", None),
        ("/path/to/repo", None),
        ("./a:b", None),
        ("host", None),
    ],
)
def test_remote_host_of_a_non_github_url(url, host):
    assert strict._remote_host(url) == host


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:owner/repo.git",
        "GIT@GITHUB.COM:owner/repo",
        "https://github.com/owner",
        "git@github.com:owner",
    ],
)
def test_remote_host_of_github_urls_is_github_com(url):
    assert strict._remote_host(url) == "github.com"


@pytest.mark.parametrize("url", [None, ""])
def test_remote_host_of_no_url_is_none(url):
    assert strict._remote_host(url) is None
