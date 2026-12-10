"""`ndf cross-review run --pr-base`（#4716）: head のブランチとマージ先から開いた PR を選んでレビューする。

選べなければ相手役を起動せずに `precondition`（終了コード 3）で止まる。GitHub は `MergeHub` で代え、選ぶ処理は本物の
`sprint_pr.pick` を通す。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from merge_hub import MergeHub, pull

from ndf.adapters import github
from ndf.contracts import causes
from ndf.domains.crossreview import cli, store

from ._repos import BRANCH, Repos, previous_output, run_cli, sh
from .conftest import FakeHub
from .test_crossreview_run import PR, Fake

MAKE_A_PULL = "PR（Draft でよい）を作ってから、もう一度実行する"


def sprint_pull(number: int = PR, base: str = "main", merged: bool = False, fork: bool = False) -> github.Pull:
    return pull(number=number, base=base, ref=BRANCH, merged=merged)._replace(cross_repository=fork)


class Picking:
    """`HUB` の代わり。`FakeHub` の口に、`MergeHub` を照会する本物の `sprint_pr.pick` を足し、口を作った回数を数える。"""

    def __init__(self, hub: FakeHub, *pulls: github.Pull) -> None:
        from ndf.core.converge import sprint_pr

        self.hub = hub
        self.github = MergeHub(pulls_of={p.number: p for p in pulls})
        self.made: list[tuple[Any, ...]] = []
        self.pick = lambda branch, base: sprint_pr.pick(self.github, branch, base)

    def __call__(self, *args: Any) -> cli.Hub:
        self.made.append(args)
        return self.hub.make(*args)._replace(pick=self.pick)


def _run(capsys, monkeypatch, fake: Fake, wt: Path, picking: Any, *extra: str) -> tuple[int, dict]:
    monkeypatch.setattr(cli, "LAUNCH", fake)
    monkeypatch.setattr(cli, "HUB", picking)
    monkeypatch.delenv(cli.GH_REPO_ENV, raising=False)
    argv = ["run", "--state-dir", str(fake.state_dir), "--base", "origin/main", "--worktree", str(wt), "--branch", BRANCH]
    return run_cli(capsys, *argv, "--reviewer", "codex", "--reviewer", "kiro", *extra)


@pytest.mark.parametrize("purpose", ["cross-review", "code"])
@pytest.mark.parametrize(
    "pulls",
    [
        pytest.param((sprint_pull(merged=True),), id="マージ済みの PR だけ"),
        pytest.param((sprint_pull(base="develop"),), id="マージ先の違う開いた PR だけ"),
        pytest.param((), id="PR が無い"),
    ],
)
def test_4716_without_an_open_sprint_pull_no_reviewer_is_launched(hub, wt, tmp_path, capsys, monkeypatch, pulls, purpose) -> None:
    """受け入れ条件 2・3: 開いていてマージ先が合う PR が無ければ、相手役を起動せずに precondition と終了コード 3 で止まる。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    head = sh(wt, "rev-parse", "HEAD").strip()
    picking = Picking(hub, *pulls)
    code, got = _run(capsys, monkeypatch, fake, wt, picking, "--pr-base", "main", "--repo", "o/r", "--purpose", purpose)
    assert (got["cause"]["kind"], code) == ("precondition", causes.exit_code("precondition")) and code == 3
    assert f"{BRANCH} から main への {MAKE_A_PULL}" in got["summary"]
    assert fake.calls == [] and hub.comments == []
    assert sh(wt, "rev-parse", "HEAD").strip() == head
    assert not (tmp_path / "st").exists()


@pytest.mark.parametrize(
    "others",
    [
        pytest.param((), id="開いた PR だけ"),
        pytest.param((sprint_pull(number=5, merged=True),), id="マージ済みの PR もある"),
        pytest.param((sprint_pull(number=6, fork=True),), id="フォークの同名ブランチの PR もある"),
    ],
)
def test_4716_reviews_the_open_sprint_pull(hub, wt, tmp_path, capsys, monkeypatch, others) -> None:
    """受け入れ条件 4・5: 開いたスプリントの PR を選んでレビューし、その PR へ記録を書く。口は 1 回の run で 1 回だけ作る。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    picking = Picking(hub, *others, sprint_pull())
    code, got = _run(capsys, monkeypatch, fake, wt, picking, "--pr-base", "main", "--repo", "o/r")
    assert (code, got["status"]) == (0, "ok"), got
    assert {pr for _slug, pr, _body, _prev in hub.comments} == {PR}
    assert store.state_pr(fake.state_dir, PR).path.is_file()
    assert len(picking.made) == 1


def test_4716_with_a_pr_number_github_is_not_queried(hub, wt, tmp_path, capsys, monkeypatch) -> None:
    """`--pr` を渡せば選ばない（照会しない）。これまでと同じくその番号で走る。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    picking = Picking(hub, sprint_pull(number=5))
    code, got = _run(capsys, monkeypatch, fake, wt, picking, "--pr", str(PR), "--repo", "o/r")
    assert (code, got["status"]) == (0, "ok")
    assert "open_pulls_of_head" not in picking.github.calls
    assert {pr for _slug, pr, _body, _prev in hub.comments} == {PR}


def test_4716_a_failed_query_does_not_tell_to_open_a_pull(hub, wt, tmp_path, capsys, monkeypatch) -> None:
    class Failing(MergeHub):
        def open_pulls_of_head(self, *args: Any, **kwargs: Any) -> list[github.Pull]:
            raise github.GitHubError("届かない")

    fake = Fake(tmp_path / "st", {})
    picking = Picking(hub)
    picking.github = Failing()
    code, got = _run(capsys, monkeypatch, fake, wt, picking, "--pr-base", "main", "--repo", "o/r")
    assert (got["cause"]["kind"], got["cause"]["detail"], code) == ("precondition", "届かない", 3)
    assert "照会に失敗した" in got["summary"] and "作ってから" not in got["summary"]
    assert fake.calls == []


def test_4716_without_github_credentials_stops_as_precondition(wt, tmp_path, capsys, monkeypatch) -> None:
    def no_token(*_args: Any) -> cli.Hub:
        raise github.GitHubError("トークンが無い")

    fake = Fake(tmp_path / "st", {})
    code, got = _run(capsys, monkeypatch, fake, wt, no_token, "--pr-base", "main", "--repo", "o/r")
    assert (got["cause"]["kind"], got["cause"]["detail"], code) == ("precondition", "トークンが無い", 3)
    assert got["summary"] == "o/r の PR を探す GitHub の認証を取得できない"
    assert fake.calls == [] and not (tmp_path / "st").exists()


def test_4716_the_repository_comes_from_the_worktree_remote_without_repo(repos: Repos, wt, tmp_path, monkeypatch) -> None:
    """`--repo` を省いた `--pr-base` の起動は、作業場所のリモートから決めたリポジトリを `args.repo` と `GH_REPO` に入れる。"""
    sh(wt, "remote", "set-url", "origin", "git@github.com:acme/app.git")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(cli.GH_REPO_ENV, raising=False)
    args = cli.cli_args.review_parser(cli.TOOL).parse_args(["run", "--pr-base", "main", "--base", "origin/main", "--worktree", str(wt)])
    assert cli._begin_run(args) is None
    assert args.repo == "acme/app" and cli.os.environ[cli.GH_REPO_ENV] == "acme/app"


def test_4716_an_unreadable_remote_keeps_the_previous_outputs(wt, tmp_path, capsys, monkeypatch) -> None:
    """`--repo` を省き、作業場所のリモートを読めなければ、前の起動の出力を消さずに invalid で止まる。"""
    out, out_pr = tmp_path / "reviewed", tmp_path / "reviewed-pr"
    previous_output(out, "a" * 40 + "\n")
    previous_output(out_pr, "o/r#1\n")
    fake = Fake(tmp_path / "st", {})
    extra = ("--pr-base", "main", "--reviewed-out", str(out), "--reviewed-pr-out", str(out_pr))
    code, got = _run(capsys, monkeypatch, fake, wt, Picking(FakeHub()), *extra)
    assert (got["cause"]["kind"], code) == ("invalid", causes.exit_code("invalid"))
    assert (out.read_text(), out_pr.read_text()) == ("a" * 40 + "\n", "o/r#1\n")
    assert fake.calls == []


@pytest.mark.parametrize("which", [(), ("--pr", "7", "--pr-base", "main")], ids=["どちらも無い", "両方"])
def test_4716_run_takes_exactly_one_of_pr_and_pr_base(which) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["run", *which, "--base", "origin/main"])
    assert stopped.value.code == causes.exit_code("invalid")
