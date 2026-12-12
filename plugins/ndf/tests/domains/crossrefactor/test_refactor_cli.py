"""サブコマンド `ndf refactor`（touched・tests・collected）の結果 JSON と止まり方。

- I9: テストのスロットの待ちの諦めとメモリの停止は、落ちたテストと別の停止理由で結果 JSON を出す
- #4716: `run --pr-base` はスプリントの開いた PR を選び、選べなければ担当を起動せずに `precondition` で止まる
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from merge_hub import MergeHub, pull

from ndf.adapters import git, github
from ndf.adapters.github import Pull
from ndf.contracts import causes, result
from ndf.domains.crossrefactor import cli, collect, drive
from ndf.testing import slots

from ._drive_world import BRANCH, PR, Definitions, FakeAgents, FakeCi, Watched, World, base_acts, fake_ci, make_world, sh

SOURCE = "def f():\n    return 1\n\n\ndef g():\n    return 2\n"
FILES = {
    "lib/foo.py": SOURCE,
    "tests/test_foo.py": "from lib import foo\n\n\ndef test_f():\n    assert foo.f() == 1\n",
    "tests/foo_helpers.py": "def test_hidden():\n    assert True\n",
}


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(list(argv))
    out = capsys.readouterr().out.strip().splitlines()[-1]
    got = json.loads(out)
    assert result.errors(got, code) == []
    return code, got


def test_scope_reports_touched_functions_and_scope_test_files(gitwork, capsys):
    base = gitwork.make(FILES)
    gitwork.commit({"lib/foo.py": SOURCE.replace("return 1", "return 3")})
    code, got = run(capsys, "touched", "--base", base, "--scope", "lib", "tests", "--work", str(gitwork.work))
    assert code == 0 and got["status"] == "ok"
    assert got["items"][0]["symbols"] == {"lib/foo.py": ["f"]}
    assert got["items"][1]["files"] == ["tests/foo_helpers.py", "tests/test_foo.py"]


def test_scope_with_explicit_symbols_skips_the_diff(gitwork, capsys):
    gitwork.make(FILES)
    code, got = run(capsys, "touched", "--base", "nope", "--scope", "lib", "--symbols", "lib/foo.py:g", "--work", str(gitwork.work))
    assert code == 0 and got["items"][0]["symbols"] == {"lib/foo.py": ["g"]}


def test_scope_stops_on_an_unreadable_file(gitwork, capsys):
    base = gitwork.make(FILES)
    gitwork.commit({"lib/foo.py": SOURCE + "def broken(:\n"})
    code, got = run(capsys, "touched", "--base", base, "--scope", "lib", "--work", str(gitwork.work))
    assert got["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid")


def test_tests_picks_the_importing_test(gitwork, capsys):
    gitwork.make(FILES)
    code, got = run(capsys, "tests", "--changed", "lib/foo.py", "--work", str(gitwork.work))
    assert code == 0 and got["items"][0]["files"] == ["tests/test_foo.py"]


def test_collected_without_a_ndf_settings_is_undecided(gitwork, capsys):
    gitwork.make(FILES)
    code, got = run(capsys, "collected", "--paths", "tests/foo_helpers.py", "--work", str(gitwork.work))
    assert code == 0 and got["items"][0]["undecided"] == ["tests/foo_helpers.py"]


def test_collected_that_gives_up_waiting_for_a_test_slot_stops_with_its_cause(gitwork, capsys, monkeypatch):
    gitwork.make(FILES)

    def gave_up(*_args, **_kw):
        raise slots.Stopped(slots.GAVE_UP, 30.0, 100)

    monkeypatch.setattr(collect, "collected", gave_up)
    code, got = run(capsys, "collected", "--paths", "tests/test_foo.py", "--timeout", "5", "--work", str(gitwork.work))
    cause = slots.CAUSE_OF[slots.GAVE_UP]
    assert got["cause"]["kind"] == cause and code == causes.exit_code(cause) != causes.exit_code("test_failed")


def test_bad_arguments_exit_with_the_invalid_code(capsys):
    assert cli.main(["touched"]) == causes.exit_code("invalid")


def test_run_reads_scope_paths_with_a_leading_dot_slash_as_repo_relative(tmp_path):
    # 既定の起動は先頭がハイフンのパスをオプションと分けるため `./` を前置して渡す（#3908 の r2-4）
    argv = ["run", "--pr", "7", "--branch", "feat/x", "--base", "origin/main", "--required", "ci", "--work", str(tmp_path)]
    got = cli.run_config(cli._parser().parse_args([*argv, "--scope", "./-x.py", "./lib/foo.py", "tests"]))
    assert got.scope == ("-x.py", "lib/foo.py", "tests")


# --- #4716: `run --pr-base` はブランチとマージ先から開いた PR を選ぶ ---


class PickHub(MergeHub):
    """PR を選ぶ照会と、最終ゲートの PR の読み取りを受ける GitHub の代わり。読んだ PR の番号を `read` に並べる。"""

    def __init__(self, *pulls: Pull) -> None:
        super().__init__(pulls_of={p.number: p for p in pulls})
        self.read: list[int] = []

    def aliased(self, selections: dict[str, str], *_: Any) -> dict[str, Any]:
        return Definitions().aliased(selections)

    def pull(self, number: int) -> Pull:
        self.read.append(number)
        return self.pulls_of[number]._replace(head_sha="")


def sprint_pull(number: int = PR, base: str = "main", merged: bool = False) -> Pull:
    return pull(number=number, base=base, ref=BRANCH, merged=merged)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


@dataclass
class Picked:
    """`run --pr-base main` を 1 回打つための外との接続の代わり。"""

    hub: PickHub
    agents: FakeAgents = field(default_factory=lambda: FakeAgents(base_acts()))
    ci: FakeCi = field(default_factory=lambda: fake_ci(Watched(None)))
    commented: list[int] = field(default_factory=list)
    made: int = 0

    def comment(self, work: Any, pr: int, body: str) -> str:
        self.commented.append(pr)
        return f"https://example.com/pull/{pr}#c{len(self.commented)}"

    def make_hub(self, work: Any) -> PickHub:
        self.made += 1
        return self.hub

    def ports(self) -> drive.Ports:
        return drive.Ports(launcher=self.agents, hub=self.make_hub, sleep=lambda s: None, comment=self.comment, ci=self.ci.port())


def picking_argv(world: World, monkeypatch: pytest.MonkeyPatch, picked: Picked) -> list[str]:
    ports_of = picked.ports()
    monkeypatch.setattr(drive, "Ports", lambda: ports_of)
    argv = ["run", "--pr-base", "main", "--branch", BRANCH, "--base", "origin/main", "--scope", "src"]
    return [*argv, "--required", "pytest", "--ci-test", "pytest", "--work", str(world.main)]


@pytest.mark.parametrize(
    "pulls",
    [
        pytest.param((sprint_pull(number=5, merged=True),), id="マージ済みの PR だけ"),
        pytest.param((sprint_pull(number=6, base="develop"),), id="マージ先の違う開いた PR だけ"),
    ],
)
def test_4716_run_without_an_open_sprint_pull_stops_before_any_work(world, monkeypatch, capsys, pulls) -> None:
    head = sh(world.origin, "rev-parse", f"refs/heads/{BRANCH}")
    picked = Picked(PickHub(*pulls))
    code, got = run(capsys, *picking_argv(world, monkeypatch, picked))
    assert got["cause"]["kind"] == "precondition" and code == causes.exit_code("precondition") == 3
    assert "PR（Draft でよい）を作ってから、もう一度実行する" in got["summary"]
    assert picked.agents.seen == [] and picked.commented == [] and picked.ci.waited == []
    assert sh(world.origin, "rev-parse", f"refs/heads/{BRANCH}") == head
    assert not (world.main / ".ndf" / "var" / "work").exists()


@pytest.mark.parametrize(
    "others",
    [
        pytest.param((), id="開いた PR だけ"),
        pytest.param((sprint_pull(number=5, merged=True),), id="マージ済みの PR もある"),
    ],
)
def test_4716_run_proceeds_on_the_open_sprint_pull(world, monkeypatch, others) -> None:
    picked = Picked(PickHub(*others, sprint_pull()))
    got = cli._run(cli._parser().parse_args(picking_argv(world, monkeypatch, picked)))
    assert got["status"] == "ok", got
    assert set(picked.commented) == {PR} and set(picked.hub.read) == {PR}
    assert picked.ci.waited == [sh(world.origin, "rev-parse", f"refs/heads/{BRANCH}")]
    assert world.root().is_dir()
    # 選択に使った GitHub の部品を実行でも使い、作り直さない
    assert picked.made == 1


def test_4716_a_failed_query_stops_as_precondition_without_telling_to_open_a_pull(world, monkeypatch, capsys) -> None:
    class Failing(PickHub):
        def open_pulls_of_head(self, *args: Any, **kwargs: Any) -> list[Pull]:
            raise github.GitHubError("届かない")

    picked = Picked(Failing())
    code, got = run(capsys, *picking_argv(world, monkeypatch, picked))
    assert (got["cause"]["kind"], got["cause"]["detail"], code) == ("precondition", "届かない", 3)
    assert "照会に失敗した" in got["summary"] and "作ってから" not in got["summary"]
    assert picked.agents.seen == []


def test_4716_without_github_credentials_stops_as_precondition(world, monkeypatch, capsys) -> None:
    def no_token() -> None:
        raise github.GitHubError("トークンが無い")

    monkeypatch.setattr(github, "client", no_token)
    monkeypatch.setattr(git.Git, "remote_repo", lambda self, remote=None: "o/r")
    argv = ["run", "--pr-base", "main", "--branch", BRANCH, "--base", "origin/main", "--scope", "src"]
    code, got = run(capsys, *argv, "--required", "pytest", "--work", str(world.main))
    assert got["cause"]["kind"] == "precondition" and code == 3
    assert got["summary"] == "o/r の PR を探す GitHub の認証を取得できない"
    assert not (world.main / ".ndf" / "var" / "work").exists()


def test_4716_run_with_a_pr_number_does_not_query_github() -> None:
    args = cli._parser().parse_args(["run", "--pr", "7", "--branch", BRANCH, "--base", "origin/main", "--scope", "src"])
    ports_of = drive.Ports(hub=lambda work: pytest.fail("GitHub の部品を作った"))
    assert cli._picked_pr(args, ports_of) is ports_of and args.pr == 7


@pytest.mark.parametrize("which", [(), ("--pr", "7", "--pr-base", "main")], ids=["どちらも無い", "両方"])
def test_4716_run_takes_exactly_one_of_pr_and_pr_base(which) -> None:
    assert cli.main(["run", *which, "--branch", BRANCH, "--base", "origin/main", "--scope", "src"]) == causes.exit_code("invalid")
