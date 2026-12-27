"""取得元の形・確かめのための取得（#5233 の受け入れ条件 9）。

どれも git の起動を差し替え、渡した引数と回数で確かめる（子のプロセスを起動しない）。
"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters import git, git_remote

C = "c" * 40
BLOB = "b" * 40
SHA = "a" * 40
PROBE_ARGS = (
    "--no-write-fetch-head",
    "--no-auto-maintenance",
    "--no-write-commit-graph",
    "--recurse-submodules=no",
    "--refmap=",
)


# ---- source_of_url


@pytest.mark.parametrize(
    ("url", "kind", "host", "port"),
    [
        ("https://github.com/o/r.git", "https", None, None),
        ("https://x-access-token:tok@github.com/o/r", "https", None, None),
        ("ssh://git@github.com/o/r", "ssh", "github.com", None),
        ("git@github.com:o/r.git", "ssh", "github.com", None),
        ("ssh://git@ssh.github.com:443/o/r.git", "ssh", "ssh.github.com", 443),
    ],
)
def test_source_of_url_accepts_github_https_and_ssh(url: str, kind: str, host: Any, port: Any) -> None:
    got = git.source_of_url(url)
    assert (got.repo, got.secure, got.kind, got.host, got.port) == ("o/r", True, kind, host, port)


def test_source_of_url_keeps_no_user_info() -> None:
    got = git.source_of_url("https://x-access-token:tok@github.com/o/r")
    assert got.match_url == "https://github.com/o/r"
    assert "tok" not in repr(got) and "x-access-token" not in repr(got)


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r",
        "git://github.com/o/r",
        "https://github.com.example.com/o/r",
        "https://example.com@github.com.evil/o/r",
        "https://github.com:8443/o/r",
        "https://github.com/o/r?x=1",
        "ssh://me@github.com/o/r",
        "me@github.com:o/r",
        "ssh://git@github.com:443/o/r",
        "ssh://git@ssh.github.com:22/o/r",
        "HTTPS://github.com/o/r",
    ],
)
def test_source_of_url_refuses_other_shapes(url: str) -> None:
    assert git.source_of_url(url).secure is False


def test_source_of_url_refuses_a_port_that_is_not_a_number() -> None:
    """現状固定（#7395）: ポートを読めない URL は例外にせず、`secure` が偽の形で返す。"""
    got = git.source_of_url("https://github.com:x/o/r")
    assert (got.secure, got.kind, got.match_url, got.host, got.port) == (False, "other", None, None, None)


# ---- fetch_ref の probe


def _runner(results: dict[str, git.Completed]):
    calls: list[list[str]] = []

    def runner(args: list[str], cwd: Any) -> git.Completed:
        calls.append(args)
        verb = next(a for a in args if a in ("ls-remote", "fetch", "config"))
        return results[verb]

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


def test_fetch_ref_probe_reads_ls_remote_and_fetches_the_sha_without_porcelain() -> None:
    runner = _runner({"ls-remote": git.Completed(0, f"{SHA}\trefs/heads/main\n", ""), "fetch": git.Completed(0, "", "")})
    assert git_remote.fetch_ref(git.Git(runner=runner), "origin", "refs/heads/main", probe=True) == SHA
    listing, fetching = runner.calls
    assert listing[:2] == ["-c", "http.followRedirects=false"] and "ls-remote" in listing
    assert "--porcelain" not in fetching
    for arg in (*PROBE_ARGS, "http.followRedirects=false", "fetch.bundleURI="):
        assert arg in fetching
    assert fetching[-2:] == ["origin", SHA]


def test_fetch_ref_without_probe_keeps_the_porcelain_fetch() -> None:
    runner = _runner({"fetch": git.Completed(0, f"* {'0' * 40} {SHA} FETCH_HEAD\n", "")})
    assert git_remote.fetch_ref(git.Git(runner=runner), "origin", "refs/heads/main") == SHA
    [fetching] = runner.calls
    assert "--porcelain" in fetching and "--no-write-fetch-head" not in fetching and "fetch.bundleURI=" not in fetching


@pytest.mark.parametrize(
    "results",
    [
        {"ls-remote": git.Completed(128, "", "fatal")},
        {"ls-remote": git.Completed(0, f"{SHA}\trefs/heads/other\n", "")},
        {"ls-remote": git.Completed(0, f"{SHA}\trefs/heads/main\n", ""), "fetch": git.Completed(128, "", "denied")},
    ],
)
def test_fetch_ref_probe_raises_git_error_not_fetch_unsupported(results: dict[str, git.Completed]) -> None:
    with pytest.raises(git.GitError) as err:
        git_remote.fetch_ref(git.Git(runner=_runner(results)), "origin", "refs/heads/main", probe=True)
    assert not isinstance(err.value, git_remote.FetchUnsupported)
