"""割り当ての無い環境の見回り（#5458）: 判定・対象の絞り込み・`ndf worktree merged` と `testenv sweep` からの片付け。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest

from ndf.adapters.git import Completed, Git
from ndf.adapters.github import GitHubError, Pull
from ndf.domains.worktree import allocations, cli, compose_sweep, container, create, merged, ndf_settings
from ndf.domains.worktree.compose_sweep import Options
from ndf.domains.worktree.compose_sweep_decide import Facts, decide

OLD, NEW = "2020-01-01T00:00:00.123456789Z", "2021-01-01T00:00:00Z"


class Docker:
    """docker の代わり。コンテナの表を持ち、`stop`・`rm` を表へ反映して打たれた順に残す。"""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.networks: set[str] = set()
        self.acts: list[list[str]] = []

    def add(self, project: str, workdir: Path, **over: Any) -> None:
        row = {"project": project, "workdir": str(workdir), "oneoff": "False", "dev": "", "state": "running", "started": OLD}
        self.rows.append({**row, **over, "id": f"c{len(self.rows)}"})
        self.networks.add(project)

    def __call__(self, argv: list[str], cwd: Path | None, env: Any) -> Completed:
        args = argv[1:]
        wanted = [a.removeprefix("label=").split("=") for a in args if a.startswith("label=") and a.count("=") == 2]
        match = {k.rsplit(".", 1)[-1]: v for k, v in wanted}
        hit = [r for r in self.rows if all(r[k] == v for k, v in match.items())]
        if args[0] == "inspect":
            return self._out(f"{r['id']} {r['started']}" for r in self.rows if r["id"] in args)
        if args[:2] == ["network", "ls"] and "project" not in match:
            return self._out(f"{n}\t{n}" for n in self.networks)
        if args[:2] == ["network", "ls"]:
            return self._out(n for n in self.networks if n == match["project"])
        if args[0] == "ps" and "{{.State}}" in args[-1]:
            return self._out("\t".join(r[k] for k in ("project", "workdir", "oneoff", "dev", "state", "id")) for r in self.rows)
        if args[0] == "ps":
            return self._out(r["id"] for r in hit if "a" in args[1] or r["state"] == "running")
        self.acts.append(args)
        if args[0] == "stop":
            for r in self.rows:
                r["state"] = "exited" if r["id"] in args else r["state"]
        elif args[0] == "rm":
            self.rows = [r for r in self.rows if r["id"] not in args]
        elif args[:2] == ["network", "rm"]:
            self.networks -= set(args)
        return Completed(0, "", "")

    @staticmethod
    def _out(lines: Iterable[str]) -> Completed:
        return Completed(0, "".join(f"{x}\n" for x in lines), "")

    @property
    def projects(self) -> set[str]:
        return {r["project"] for r in self.rows}


@pytest.fixture
def docker(monkeypatch: pytest.MonkeyPatch) -> Docker:
    fake = Docker()
    monkeypatch.setattr(container.Shell, "from_env", classmethod(lambda cls: container.Shell(runner=fake, docker="sh")))
    return fake


def _pull(number: int, branch: str) -> Pull:
    return Pull(number, "closed", True, "0" * 40, branch, "develop", "", "clean", "u", "MEMBER")


class Hub:
    repo = "o/r"

    def __init__(self, *pulls: Pull) -> None:
        self.all = pulls

    def pulls(self, numbers: Iterable[int], spare: Iterable[int] = ()) -> dict[int, Pull | None]:
        return {n: next((p for p in self.all if p.number == n), None) for n in [*numbers, *spare]}

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        return {b: [p for p in self.all if p.head_ref == b] for b in branches}


def _none(branches: Iterable[str]) -> set[str]:
    return set()


def _verdicts(items: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    return {i["name"]: (i["verdict"], i["result"]) for i in items}


def test_decide_takes_the_first_matching_verdict() -> None:
    envs = [
        Facts("t", running=True, testing=True, absent=True, merged=True, last_used=0),
        Facts("a", running=False, testing=False, absent=True, merged=True, last_used=0),
        Facts("m", running=True, testing=False, absent=False, merged=True, last_used=0),
        Facts("i", running=True, testing=False, absent=False, merged=False, last_used=10),
        Facts("k", running=True, testing=False, absent=False, merged=False, last_used=99),
        Facts("s", running=False, testing=False, absent=False, merged=False, last_used=0),
    ]
    got = {"t": "testing", "a": "absent", "m": "merged", "i": "idle", "k": "keep", "s": "keep"}
    assert decide(envs, now=100, idle=50, limit=None) == got
    assert decide(envs, now=100, idle=None, limit=2) == {**got, "i": "over"}  # 実行中のものも数えるが止めない


def test_merged_removes_absent_and_merged_environments_outside_the_book(main_repo: Path, run_git: Callable, docker: Docker) -> None:
    done, live = create.create(main_repo, "feat/done").path, create.create(main_repo, "feat/live").path
    (done / ".gitignore").write_text("changed\n", encoding="utf-8")  # 未コミットの変更で残る worktree の環境も外す
    docker.add("gone", main_repo / ".worktrees" / "feat" / "gone")
    docker.add("done", done)
    docker.add("live", live)
    rec = merged.after_merge(main_repo, [7], Hub(_pull(7, "feat/done")))
    assert done.exists() and docker.projects == {"live"} and docker.networks == {"live"}
    assert not [a for a in docker.acts if a[0] == "volume"]
    assert _verdicts([i for i in rec.items if i["kind"] == "testenv"]) == {"gone": ("absent", "reclaimed"), "done": ("merged", "reclaimed")}


def test_running_test_is_not_stopped(main_repo: Path, docker: Docker) -> None:
    gone = main_repo / ".worktrees" / "gone"
    docker.add("gone", gone)
    docker.add("gone", gone, oneoff="True")
    assert _verdicts(compose_sweep.sweep(main_repo, _none, Options(limit=1, idle=0, apply=True))) == {"gone": ("testing", "kept")}
    assert docker.acts == []


def test_test_started_after_the_verdict_is_not_stopped(main_repo: Path, docker: Docker) -> None:
    wt = create.create(main_repo, "feat/a").path
    docker.add("a", wt)

    def landed(branches: Iterable[str]) -> set[str]:
        docker.add("a", wt, oneoff="True")
        return set(branches)

    assert _verdicts(compose_sweep.sweep(main_repo, landed, Options(apply=True))) == {"a": ("merged", "kept")}
    assert docker.acts == []


def test_over_the_limit_stops_the_least_recently_used_first(main_repo: Path, run_git: Callable, docker: Docker) -> None:
    for name, started, index in (("a", OLD, 1), ("b", NEW, 1), ("c", OLD, 4_000_000_000)):  # c は起動は古いが使い続けている
        wt = create.create(main_repo, f"feat/{name}").path
        os.utime(wt / run_git(wt, "rev-parse", "--git-path", "index").strip(), (index, index))
        docker.add(name, wt, started=started)
    got = _verdicts(compose_sweep.sweep(main_repo, _none, Options(limit=1, apply=True)))
    assert got == {"a": ("over", "stopped"), "b": ("over", "stopped"), "c": ("keep", "kept")}
    assert docker.projects == {"a", "b", "c"} and docker.acts == [["stop", "c0"], ["stop", "c1"]]
    docker.rows[0]["state"] = "running"
    assert _verdicts(compose_sweep.sweep(main_repo, _none, Options(limit=2, apply=True)))["a"] == ("keep", "kept")


def test_environments_that_are_not_of_a_worktree_are_never_touched(main_repo: Path, run_git: Callable, docker: Docker) -> None:
    trees = main_repo / ".worktrees"
    docker.add("main", main_repo)
    docker.add("other", main_repo.parent / "other" / ".worktrees" / "gone")
    docker.add("dev", trees / "gone", dev="/x")
    docker.add("devdir", trees / "gone" / ".devcontainer")
    docker.add("mixed", trees / "gone")
    docker.add("mixed", main_repo)
    docker.add("scratch", trees / ".ndf" / "gone")
    docker.add("assigned", trees / "gone")
    allocations.Allocations.of(Git(main_repo)).acquire(str(trees / "gone"), "feat/gone", "assigned")
    locked = create.create(main_repo, "feat/locked").path
    run_git(main_repo, "worktree", "lock", str(locked))
    shutil.rmtree(locked)
    docker.add("locked", locked)
    assert compose_sweep.sweep(main_repo, _none, Options(limit=1, idle=0, apply=True, volumes=True)) == []
    assert docker.acts == []


def test_unreadable_pulls_leave_the_other_verdicts_working(main_repo: Path, docker: Docker) -> None:
    docker.add("a", create.create(main_repo, "feat/a").path)
    docker.add("gone", main_repo / ".worktrees" / "gone")

    def landed(branches: Iterable[str]) -> set[str]:
        raise GitHubError("down")

    items = compose_sweep.sweep(main_repo, landed, Options(apply=True))
    assert "down" in items[0]["reason"] and docker.projects == {"a"}


def test_cli_only_looks_unless_apply_is_given(
    main_repo: Path, run_git: Callable, docker: Docker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`testenv` の設定が無いリポジトリでも働き、既定では何も止めず・外さない。"""
    monkeypatch.setattr(cli, "_hub", lambda main: Hub())
    docker.add("gone", main_repo / ".worktrees" / "gone")
    wt = create.create(main_repo, "feat/idle").path
    os.utime(wt / run_git(wt, "rev-parse", "--git-path", "index").strip(), (1, 1))
    docker.add("idle", wt)
    argv = ["--cwd", str(main_repo), "testenv", "sweep", "--idle", "1d"]

    def run(*more: str) -> dict[str, Any]:
        assert cli.main([*argv, *more]) == 0
        return json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert _verdicts(run()["items"]) == {"gone": ("absent", "kept"), "idle": ("idle", "kept")} and docker.acts == []
    assert _verdicts(run("--apply")["items"]) == {"gone": ("absent", "reclaimed"), "idle": ("idle", "stopped")}


def test_max_running_is_read_from_the_settings() -> None:
    assert ndf_settings.NdfSettings({"testenv": {"max_running": 3}}).max_running == 3
    assert ndf_settings.NdfSettings({}).max_running is None
    for bad in (0, True, "3"):
        with pytest.raises(ndf_settings.NdfSettingsError, match="max_running"):
            _ = ndf_settings.NdfSettings({"testenv": {"max_running": bad}}).max_running


def test_現状固定_docker_が無ければ何も返さず_docker_ps_の失敗は1件の理由で返す(main_repo: Path, tmp_path: Path) -> None:
    absent = container.Shell(docker=str(tmp_path / "no-docker"))
    assert compose_sweep.sweep(main_repo, _none, Options(), absent) == []
    broken = container.Shell(runner=lambda argv, cwd, env: Completed(1, "", "boom"), docker="sh")
    assert compose_sweep.sweep(main_repo, _none, Options(), broken) == [
        {"kind": "testenv", "name": "sweep", "result": "kept", "reason": "compose の環境を調べられない（docker ps が失敗した）"}
    ]
