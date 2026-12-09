"""`testenv.reclaim` が行を「残した」ときに返す 1 件の形を、理由ごとに辞書全体で確かめる（I-004 の振る舞いの固定）。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest
from worktree_fakes import FakeShell, compose_testenv_targets

from ndf.adapters.git import Completed
from ndf.domains.worktree import container, testenv
from ndf.testing import testenv as placement

STORE = {"project": "shared-store", "compose_files": ["docker/store.yml"], "services": ["mysql"],
         "prefix_env": "TEST_DB_PREFIX", "drop_command": "true"}  # fmt: skip


def _target(main_repo: Path, run_git: Callable, fake: FakeShell, store: object = None) -> testenv.Target:
    (t,) = compose_testenv_targets(main_repo, run_git, ["feat/live"], fake, {"run": "exit 3"}, store)  # type: ignore[arg-type]
    return t


def _gone(t: testenv.Target, name: str = "gone") -> str:
    path = str(t.main_dir / ".worktrees" / "feat" / name)
    t.book.acquire(path, f"feat/{name}", f"env-{name}")
    return path


def _kept(path: str, reason: str, name: str = "gone") -> dict:
    return {"kind": "testenv", "name": f"env-{name}", "worktree": path, "result": "kept", "reason": reason}


def _assert_kept_only(t: testenv.Target, path: str, expected: dict) -> None:
    assert testenv.reclaim(t) == [expected]
    assert t.book.current(path) is not None  # 残した行は解放しない


def test_kept_when_the_location_cannot_be_seen(main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch) -> None:
    t = _target(main_repo, run_git, FakeShell())
    path = _gone(t)
    monkeypatch.setattr(placement, "location_seen", lambda wt, main: False)
    _assert_kept_only(t, path, _kept(path, "worktree の保存先をここから確かめられない"))


def test_kept_while_exposed(main_repo: Path, run_git: Callable) -> None:
    t = _target(main_repo, run_git, FakeShell())
    path = _gone(t)
    t.book.update(path, lambda r: r.update(expose={"url": "https://x", "closed_at": None}))
    _assert_kept_only(t, path, _kept(path, "公開が開いている（unexpose で閉じてから回収する）"))


def test_kept_without_docker(main_repo: Path, run_git: Callable) -> None:
    fake = FakeShell()
    t = _target(main_repo, run_git, fake)
    shell = container.Shell(runner=fake.runner, attached=fake.attached, docker="ndf-no-such-docker")
    t = testenv.Target(t.path, t.main_dir, t.section, t.compose_files, shell, t.book)
    path = _gone(t)
    _assert_kept_only(t, path, _kept(path, "コンテナの実行系が見つからず、破棄できたか確かめられない"))


def test_kept_when_docker_ps_fails(main_repo: Path, run_git: Callable) -> None:
    t = _target(main_repo, run_git, FakeShell({"ps -a": Completed(1, "", "cannot connect")}))
    path = _gone(t)
    _assert_kept_only(t, path, _kept(path, "コンテナを調べられない（docker ps が失敗した）"))


def test_kept_when_containers_belong_to_another_worktree(main_repo: Path, run_git: Callable) -> None:
    other = str(main_repo / ".worktrees" / "feat" / "someone-else")
    fake = FakeShell({"ps -a": Completed(0, "c1\n", ""), "inspect -f": Completed(0, f"{other}\n", "")})
    t = _target(main_repo, run_git, fake)
    path = _gone(t)
    owner, why = placement.owner_of([other], [path])
    assert owner == placement.FOREIGN and why
    _assert_kept_only(t, path, _kept(path, why))
    assert not [c for c in fake.calls if "down" in c[0]]  # 他人のコンテナは破棄しない


def test_kept_when_down_fails(main_repo: Path, run_git: Callable) -> None:
    fake = FakeShell({"ps -a": Completed(0, "c1\n", "")})
    t = _target(main_repo, run_git, fake)
    path = _gone(t)
    fake.outputs["inspect -f"] = Completed(0, f"{path}\n", "")
    real_runner = fake.runner

    def runner(argv, cwd, env):  # type: ignore[no-untyped-def]
        if "down" in argv:
            fake.calls.append((argv, cwd, dict(env) if env else {}))
            return Completed(7, "", "boom")
        return real_runner(argv, cwd, env)

    shell = container.Shell(runner=runner, attached=fake.attached, docker="true")
    t = testenv.Target(t.path, t.main_dir, t.section, t.compose_files, shell, t.book)
    _assert_kept_only(t, path, _kept(path, "破棄に失敗した（終了コード 7）"))


def test_kept_when_dropping_store_data_fails(main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeShell({"ps -a": Completed(0, "", "")})
    t = _target(main_repo, run_git, fake)
    path = _gone(t)
    monkeypatch.setattr(testenv, "_discarding", lambda target: True)

    def fail(target, row):  # type: ignore[no-untyped-def]
        raise testenv.TestenvError("消せなかった: 理由")

    monkeypatch.setattr(testenv, "_drop_data", fail)
    _assert_kept_only(t, path, _kept(path, "消せなかった: 理由"))


def test_kept_rows_do_not_count_toward_the_limit(main_repo: Path, run_git: Callable) -> None:
    t = _target(main_repo, run_git, FakeShell({"ps -a": Completed(0, "", "")}))
    exposed = _gone(t, "a")
    t.book.update(exposed, lambda r: r.update(expose={"url": "https://x", "closed_at": None}))
    released = _gone(t, "b")
    _gone(t, "c")
    items = testenv.reclaim(t, limit=1)
    assert [(i["name"], i["result"]) for i in items] == [("env-a", "kept"), ("env-b", "released")]
    assert set(items[1]) == {"kind", "name", "worktree", "result"}  # 解放した件は reason を持たない
    assert t.book.current(released) is None
