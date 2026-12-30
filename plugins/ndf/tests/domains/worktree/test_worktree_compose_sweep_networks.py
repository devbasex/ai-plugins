"""ネットワークだけが残った compose の環境の片付け（#7678）: `testenv sweep`・`ndf worktree merged`・`ndf worktree sweep`。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest

from ndf.adapters.git import Completed, Git
from ndf.core import places
from ndf.domains.run import record
from ndf.domains.worktree import allocations, cli, compose_sweep, container, create, merged, sweep
from ndf.domains.worktree.compose_sweep import Options

GONE = {"api-run-5": ("absent", "reclaimed")}


class Docker:
    """docker の代わり。ネットワーク（ID → プロジェクト）と、つながるコンテナ（ネットワークの ID → コンテナの ID）を持つ。"""

    def __init__(self) -> None:
        self.networks: dict[str, str] = {}
        self.attached: dict[str, str] = {}
        self.rows: list[str] = []  # compose のコンテナの `docker ps -a` の行
        self.fails: tuple[str, ...] = ()
        self.acts: list[list[str]] = []

    def add(self, *projects: str) -> None:
        self.networks.update({f"n-{p}": p for p in projects})

    def __call__(self, argv: list[str], cwd: Path | None, env: Any) -> Completed:
        args = argv[1:]
        if self.fails and tuple(args[: len(self.fails)]) == self.fails:
            return Completed(1, "", "boom")
        if args[:2] == ["network", "ls"]:
            return self._out(f"{p}\t{n}" for n, p in self.networks.items() if p)
        if args[:2] == ["ps", "-aq"]:
            asked = [a.removeprefix("network=") for a in args if a.startswith("network=")]
            return self._out(self.attached[n] for n in asked if n in self.attached)
        if args[:2] == ["ps", "-a"]:
            return self._out(self.rows)
        self.acts.append(args)
        if args[:2] == ["network", "rm"]:
            self.networks = {n: p for n, p in self.networks.items() if n not in args}
        return Completed(0, "", "")

    @staticmethod
    def _out(lines: Iterable[str]) -> Completed:
        return Completed(0, "".join(f"{x}\n" for x in lines), "")


class Hub:
    repo = "o/api"

    def pulls(self, numbers: Iterable[int], spare: Iterable[int] = ()) -> dict[int, Any]:
        return {}

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Any]]:
        return {b: [] for b in branches}

    def nodes(self, numbers: Iterable[int], node: str, fields: str) -> dict[int, dict]:
        return {}


@pytest.fixture
def docker(monkeypatch: pytest.MonkeyPatch) -> Docker:
    fake = Docker()
    monkeypatch.setattr(container.Shell, "from_env", classmethod(lambda cls: container.Shell(runner=fake, docker="sh")))
    return fake


@pytest.fixture
def ran(main_repo: Path, monkeypatch: pytest.MonkeyPatch) -> dict[int, Path]:
    """`ndf run` の記録（Issue の番号 → 作業場所）。記録の DB の代わりで、このリポジトリの保存先だけに回答する。"""
    trees: dict[int, Path] = {}
    folder = places.resolve("ndf-run", main_repo)
    monkeypatch.setattr(record, "read", lambda at, n: {"worktree": str(trees[n])} if at == folder and n in trees else None)
    return trees


@pytest.fixture
def repo(main_repo: Path, run_git: Callable, ran: dict[int, Path]) -> Path:
    """GitHub の `o/api` で、#5 を `ndf run` で流して作業場所を消し終えたメインディレクトリ。"""
    run_git(main_repo, "remote", "set-url", "origin", "https://github.com/o/api.git")
    ran[5] = main_repo / ".worktrees/run/5"
    return main_repo


def _look(main: Path, apply: bool = True) -> dict[str, tuple[str, str]]:
    items = compose_sweep.sweep(main, lambda branches: set(), Options(apply=apply))
    return {i["name"]: (i["verdict"], i["result"]) for i in items}


def test_testenv_sweep_removes_the_networks_only_with_apply(
    repo: Path, docker: Docker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_hub", lambda main: Hub())
    docker.add("api-run-5")
    docker.networks["n-second"] = "api-run-5"

    def run(*more: str) -> dict[str, Any]:
        assert cli.main(["--cwd", str(repo), "testenv", "sweep", *more]) == 0
        return json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert [(i["name"], i["verdict"], i["result"]) for i in run()["items"]] == [("api-run-5", "absent", "kept")]
    assert docker.acts == []
    assert [(i["name"], i["result"]) for i in run("--apply")["items"]] == [("api-run-5", "reclaimed")]
    assert docker.networks == {}


def test_merged_removes_the_networks_and_tells_the_unknown_ones(repo: Path, docker: Docker, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(merged, "sync_main", lambda *args: None)  # origin は GitHub の URL なので読みに行かない
    docker.add("api-run-5", "5")
    rec = merged.after_merge(repo, [], Hub())
    assert {i["name"]: (i["verdict"], i["result"]) for i in rec.items} == {**GONE, "5": ("unidentified", "kept")}
    assert set(docker.networks.values()) == {"5"}


def test_worktree_sweep_removes_the_networks_without_repeating_the_unknown_ones(repo: Path, docker: Docker) -> None:
    docker.add("api-run-5", "5")
    rec = sweep.sweep(repo, Hub(), lambda branch: False)
    assert [(i["name"], i["result"]) for i in rec.items] == [("api-run-5", "reclaimed")]
    assert set(docker.networks.values()) == {"5"}


def test_networks_of_an_environment_with_a_worktree_are_kept(repo: Path, run_git: Callable, docker: Docker, ran: dict[int, Path]) -> None:
    create.create(repo, "run/6")
    ran[6] = repo / "moved"  # 記録の場所に無くても、既定の保存先に残っている
    ran[7] = create.create(repo, "fix/elsewhere").path  # ほかの会話が開いた作業場所
    locked = create.create(repo, "run/8").path
    ran[8] = locked
    run_git(repo, "worktree", "lock", str(locked))
    shutil.rmtree(locked)
    docker.add("api-run-6", "api-run-7", "api-run-8")
    assert _look(repo) == dict.fromkeys(("api-run-6", "api-run-7", "api-run-8"), ("keep", "kept"))
    assert docker.acts == []


def test_networks_with_a_container_are_kept(repo: Path, docker: Docker) -> None:
    docker.add("api-run-5")
    docker.attached["n-api-run-5"] = "c1"  # 止まったものと、compose のラベルの無いものも `ps -a` に出る
    assert _look(repo) == {}
    del docker.attached["n-api-run-5"]
    docker.rows = [f"api-run-5\t{repo}\tFalse\t\texited\tc1"]  # ネットワークを外したコンテナだけが残る
    assert _look(repo) == {}
    assert docker.acts == []


def test_networks_of_main_assigned_and_unlabelled_are_not_touched(repo: Path, docker: Docker) -> None:
    allocations.Allocations.of(Git(repo)).acquire(str(repo / ".worktrees/run/5"), "run/5", "api-run-5")
    docker.add("main", "api-run-5")
    docker.networks["bridge"] = ""
    assert _look(repo) == {}
    assert docker.acts == []


def test_networks_of_an_unknown_owner_are_kept_and_told(repo: Path, run_git: Callable, docker: Docker) -> None:
    docker.add("5", "web-run-5", "api-run-9", "my_api-run-5")  # 番号だけ・ほかのリポジトリ・`ndf run` の記録が無い・別の名前
    assert _look(repo) == dict.fromkeys(("5", "web-run-5", "api-run-9", "my_api-run-5"), ("unidentified", "kept"))
    run_git(repo, "remote", "set-url", "origin", "/srv/api.git")
    docker.add("api-run-5")
    assert _look(repo)["api-run-5"] == ("unidentified", "kept")  # リポジトリの名前が分からない
    assert docker.acts == []


@pytest.mark.parametrize("fails", [("network", "ls"), ("ps", "-aq"), ("network", "rm")])
def test_docker_failures_keep_the_networks_and_are_told(repo: Path, docker: Docker, fails: tuple[str, ...]) -> None:
    docker.add("api-run-5")
    docker.fails = fails
    [item] = compose_sweep.sweep(repo, lambda branches: set(), Options(apply=True))
    assert item["result"] == "kept" and set(docker.networks.values()) == {"api-run-5"}
