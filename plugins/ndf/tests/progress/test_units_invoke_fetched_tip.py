"""開始前の確かめで、手元の HEAD とリモートから取得したブランチの HEAD を決める `_fetched_tip` のテスト。

取得に失敗したときの分かれ目（ブランチが無いと確かめられたか、照会も失敗したか）と、止めるときの理由の文字列の選び方
（取得の誤りの文を先に使い、空なら照会の誤りの文を使う）を固定する。git は偽にして、取得・照会の結果を直接与える。
"""

from __future__ import annotations

import pytest

from ndf.adapters.git import Completed, GitError
from ndf.progress import units_invoke
from ndf.progress.plan_runs import UnitsStopped

REMOTE = "origin"
BRANCH = "sprint/s1"
HEAD = "a" * 40
TIP = "b" * 40


class _Git:
    """取得（`fetch_branch`）・照会（`remote_head`）・コミットの解決（`commits_of`）だけを持つ git の偽。呼ばれた順を `calls` に残す。"""

    def __init__(self, fetched: Completed, remote_head=None):
        self.fetched = fetched
        self.head = remote_head
        self.calls: list[tuple] = []

    def fetch_branch(self, remote, branch):
        self.calls.append(("fetch_branch", remote, branch))
        return self.fetched

    def remote_head(self, remote, branch):
        self.calls.append(("remote_head", remote, branch))
        if isinstance(self.head, Exception):
            raise self.head
        return self.head

    def commits_of(self, *refs):
        self.calls.append(("commits_of", *refs))
        return HEAD, TIP


def _failed(stderr: str) -> Completed:
    return Completed(128, "", stderr)


def test_a_fetched_branch_returns_the_local_head_and_the_tracking_head_without_asking_the_remote():
    g = _Git(Completed(0, "", ""))

    got = units_invoke._fetched_tip(g, REMOTE, BRANCH)

    assert got == (HEAD, TIP)
    assert g.calls == [("fetch_branch", REMOTE, BRANCH), ("commits_of", "HEAD", f"refs/remotes/{REMOTE}/{BRANCH}")]


def test_a_failed_fetch_of_a_branch_confirmed_absent_returns_none():
    g = _Git(_failed("fatal: couldn't find remote ref"), remote_head=None)

    assert units_invoke._fetched_tip(g, REMOTE, BRANCH) is None
    assert g.calls == [("fetch_branch", REMOTE, BRANCH), ("remote_head", REMOTE, BRANCH)]


@pytest.mark.parametrize(
    ("stderr", "head", "reason"),
    [
        ("  fatal: unable to access  \n", "c" * 40, "fatal: unable to access"),
        ("fatal: unable to access", GitError("照会できない: 認証"), "fatal: unable to access"),
        ("", GitError("origin の sprint/s1 を照会できない: 認証"), "origin の sprint/s1 を照会できない: 認証"),
        ("   ", GitError("照会の誤り"), "照会の誤り"),
        ("", "c" * 40, ""),
    ],
    ids=[
        "ブランチはあるが取得できない（取得の誤りの文）",
        "照会も失敗し取得の誤りの文がある（取得の誤りの文を先に使う）",
        "照会も失敗し取得の誤りの文が空（照会の誤りの文）",
        "取得の誤りの文が空白だけ（照会の誤りの文）",
        "ブランチはあり取得の誤りの文も空（理由は空）",
    ],
)
def test_a_failed_fetch_otherwise_stops_with_the_fetch_error_first_then_the_query_error(stderr, head, reason):
    g = _Git(_failed(stderr), remote_head=head)

    with pytest.raises(UnitsStopped) as raised:
        units_invoke._fetched_tip(g, REMOTE, BRANCH)

    assert raised.value.kind == "precondition"
    assert raised.value.detail == f"{REMOTE} の {BRANCH} を取得できない: {reason}"
    assert g.calls == [("fetch_branch", REMOTE, BRANCH), ("remote_head", REMOTE, BRANCH)]


def test_the_fetch_error_in_the_stop_reason_has_the_credentials_masked():
    g = _Git(_failed("fatal: unable to access 'https://user:secret@example.com/o/r.git/?token=abc'"), remote_head="c" * 40)

    with pytest.raises(UnitsStopped) as raised:
        units_invoke._fetched_tip(g, REMOTE, BRANCH)

    assert "secret" not in raised.value.detail and "abc" not in raised.value.detail
    assert "***@example.com" in raised.value.detail


def test_an_error_other_than_git_error_from_the_query_is_not_turned_into_a_stop():
    g = _Git(_failed("fatal: unable to access"), remote_head=RuntimeError("想定外"))

    with pytest.raises(RuntimeError, match="想定外"):
        units_invoke._fetched_tip(g, REMOTE, BRANCH)
