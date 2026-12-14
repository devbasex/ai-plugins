"""テスト環境とコンテナの実行系へ渡す引数と、実行系が無いとき・基準を作れないときの文言の現状固定テスト（#5967）。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest
from ndf.adapters.git import Completed
from ndf.domains.worktree import container, testenv
from worktree_fakes import FakeShell, compose_testenv_targets

PROJECT = "label=com.docker.compose.project=p"
SERVICE = "label=com.docker.compose.service=app"


def _target(main_repo: Path, run_git: Callable, fake: FakeShell) -> testenv.Target:
    (t,) = compose_testenv_targets(main_repo, run_git, ["feat/live"], fake, {"run": "exit 3"})
    return t


def _argv(fake: FakeShell) -> list[list[str]]:
    return [call[0][1:] for call in fake.calls]


def test_動いているコンテナとサービスをラベルで探す() -> None:
    fake = FakeShell({"ps --filter": Completed(0, "b\na\nb\n", "")})
    shell = fake.shell()
    assert (shell.containers("p"), shell.containers("p", "app"), shell.services("p")) == (["b", "a", "b"],) * 3
    assert _argv(fake) == [
        ["ps", "--filter", PROJECT, "--format", "{{.Names}}"],
        ["ps", "--filter", PROJECT, "--filter", SERVICE, "--format", "{{.Names}}"],
        ["ps", "--filter", PROJECT, "--format", '{{.Label "com.docker.compose.service"}}'],
    ]
    failed = FakeShell({"ps --filter": Completed(1, "a\n", "boom")}).shell()
    assert failed.containers("p") == [] and failed.services("p") == []


def test_環境の作業ディレクトリは停止済みのコンテナも含めて読む(main_repo: Path, run_git: Callable) -> None:
    fake = FakeShell({"ps -a": Completed(0, "c1\nc2\n", ""), "inspect -f": Completed(0, "/w\n/w\n", "")})
    t = _target(main_repo, run_git, fake)
    assert testenv._workdirs(t, "p") == ["/w", "/w"]
    assert _argv(fake) == [
        ["ps", "-a", "--filter", PROJECT, "--format", "{{.Names}}"],
        ["inspect", "-f", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', "c1", "c2"],
    ]


def test_残っているボリュームをラベルで探し_残っていれば基準のタグを書かない(main_repo: Path, run_git: Callable) -> None:
    fake = FakeShell({"volume ls": Completed(0, "v1\n", "")})
    t = _target(main_repo, run_git, fake)
    assert testenv._tag_to_record(t, {"environment": "p"}, "t1") is None
    assert _argv(fake) == [["volume", "ls", "-q", "--filter", PROJECT]]


def test_compose_は環境名と定義を添えて作業場所で打つ(main_repo: Path, run_git: Callable) -> None:
    fake = FakeShell({"compose -p": Completed(4, "", "")})
    t = _target(main_repo, run_git, fake)
    row = testenv.assign(t)
    fake.calls.clear()
    assert (testenv.compose(t, row, "stop"), testenv.compose_row(t, row, "stop")) == (4, 4)
    assert testenv.compose_row(t, {**row, "worktree": str(t.path / "gone")}, "stop") == 4
    runs = [(argv[1:], cwd, env["NDF_WORKTREE"]) for argv, cwd, env in fake.calls if argv[1] == "compose"]

    def want(base: Path, worktree: str) -> tuple:
        return ["compose", "-p", row["environment"], "-f", str(base / "compose.yml"), "stop"], base, worktree

    assert runs == [want(t.path, t.key), want(t.path, t.key), want(t.main_dir, str(t.path / "gone"))]


def test_証跡の保存先そのものが外を指しても_渡した保存先が外を指しても断る(main_repo: Path, run_git: Callable, tmp_path: Path) -> None:
    t = _target(main_repo, run_git, FakeShell())
    with pytest.raises(testenv.TestenvError, match=f"^証跡の保存先が worktree の外を指す: {tmp_path / 'out'}$"):
        testenv._prepare_evidence(t, "p", tmp_path / "out")
    (t.path / testenv.EVIDENCE).parent.mkdir(parents=True, exist_ok=True)
    (t.path / testenv.EVIDENCE).symlink_to(tmp_path / "linked")
    with pytest.raises(testenv.TestenvError, match=f"^証跡の保存先が worktree の外を指す: {tmp_path / 'linked'}$"):
        testenv._prepare_evidence_root(t)


def test_コンテナを調べられなければ_compose_の環境を消さずに知らせる(tmp_path: Path) -> None:
    fake = FakeShell({"ps -a": Completed(1, "", "boom\n")})
    assert container.Shell(runner=fake.runner, docker="true").drop_compose(tmp_path) == [
        "compose の環境を調べられない（docker ps が失敗した）: boom"
    ]
