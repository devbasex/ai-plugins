"""共用のストア（`testenv.shared_store`）を設定したときの接頭辞の割り当て・生死の確認・消す処理を、一時の git のリポジトリと差し替えた実行系で確かめる。"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Callable, Mapping, Optional

import pytest
from worktree_fakes import FakeShell, compose_testenv_targets

from ndf.adapters.git import Completed
from ndf.domains.run.outside import Outside
from ndf.domains.worktree import (
    cli_env,
    container,
    testenv,
    testenv_decide,
)


# 共用のストアを設定したときの割り当てと生死の確認（#5456 の受け入れ条件 1・2・3・7、I1・I4・決定 10）
STORE_PROJECT = "shared-store"
STORE = {"project": STORE_PROJECT, "compose_files": ["docker/store.yml"], "services": ["mysql", "valkey"],
         "prefix_env": "TEST_DB_PREFIX", "drop_command": "true"}  # fmt: skip


class StoreShell(FakeShell):
    """`docker ps --filter label=<プロジェクト>` に、プロジェクトごとに決めた動いているサービスを返す。"""

    def __init__(self, running: Optional[dict[str, list[str]]] = None) -> None:
        super().__init__()
        self.running = running if running is not None else {STORE_PROJECT: ["mysql", "valkey"]}

    def runner(self, argv: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]]) -> Completed:
        head = f"label={container.PROJECT_LABEL}="
        label = next((a[len(head) :] for a in argv if a.startswith(head)), None)
        if argv[1:2] == ["ps"] and "-a" not in argv and label is not None:
            self.calls.append((argv, cwd, dict(env) if env else {}))
            return Completed(0, "\n".join(self.running.get(label, [])), "")
        return super().runner(argv, cwd, env)


def _store_targets(main_repo: Path, run_git: Callable, branches: list[str], fake: FakeShell, store: object = None) -> list[testenv.Target]:
    return compose_testenv_targets(main_repo, run_git, branches, fake, {"run": "exit 3"}, STORE if store is None else store)


def _passed_prefixes(fake: FakeShell) -> list[str]:
    return [env["TEST_DB_PREFIX"] for argv, _, env in fake.calls if argv[:2] == ["sh", "-c"]]


def test_shared_store_passes_distinct_prefixes_per_worktree_and_the_same_twice(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    a, b = _store_targets(main_repo, run_git, ["feat/a", "feat/b"], fake)
    for t in (a, a, b, b):
        assert testenv.run_test(t, "e2e") == 3
    first, again, other, other_again = _passed_prefixes(fake)
    assert first == again and other == other_again and first != other  # 条件 3・2
    row = a.book.current(a.key)
    assert row is not None and row["store_prefix"] == first == testenv_decide.store_prefix(row["environment"])
    assert testenv.compose_values(a, row)["NDF_STORE_PREFIX"] == first
    assert testenv.compose_env(b)["NDF_STORE_PREFIX"] == other


def test_shared_store_broken_setting_takes_no_row(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/bad"], fake, {**STORE, "project": "Bad.Name"})
    with pytest.raises(testenv.TestenvError, match="shared_store.project"):
        testenv.assign(t)
    assert t.book.current(t.key) is None and t.book.rows() == []


def test_shared_store_adds_prefix_to_a_row_taken_before_the_setting(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/old"], fake)
    name = testenv.environment_name(t, "feat/old")
    t.book.acquire(t.key, "feat/old", name)  # 共用のモードを設定する前に取った行（store_prefix が無い）
    assert "store_prefix" not in t.book.current(t.key)
    assert testenv.run_test(t, "e2e") == 3
    assert t.book.current(t.key)["store_prefix"] == testenv_decide.store_prefix(name) == _passed_prefixes(fake)[0]


def test_env_items_and_metrics_carry_store_prefix(main_repo: Path, run_git: Callable) -> None:
    from ndf.contracts import result

    (t,) = _store_targets(main_repo, run_git, ["feat/env"], StoreShell())
    out = cli_env._te_env("worktree", t, argparse.Namespace())
    assert result.errors(out) == []
    prefix = t.book.current(t.key)["store_prefix"]
    assert out["items"][0]["store_prefix"] == prefix and out["metrics"]["store_prefix"] == prefix


def test_shared_store_three_worktrees_send_only_ps_to_the_store_project(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    targets = _store_targets(main_repo, run_git, ["feat/x", "feat/y", "feat/z"], fake)
    for t in targets:
        assert testenv.run_test(t, "e2e") == 3
    to_store = [argv[1:] for argv, _, _ in fake.calls if argv[0] == "true" and any(STORE_PROJECT in a for a in argv)]
    assert to_store and all(args[0] == "ps" for args in to_store)  # 条件 1・I4: 共用のストアを起動も変更もしない
    assert len(_passed_prefixes(fake)) == 3


def test_shared_store_stopped_refuses_test_without_running_the_command(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell({STORE_PROJECT: ["mysql"]})
    (t,) = _store_targets(main_repo, run_git, ["feat/stop"], fake)
    with pytest.raises(testenv.TestenvError) as err:
        testenv.run_test(t, "e2e")
    message = str(err.value)
    assert STORE_PROJECT in message and "valkey" in message and "ndf worktree testenv store-up" in message and "ndf-shared" in message
    assert not [c for c in fake.calls if c[0][:1] == ["sh"]]  # 条件 7: テストのコマンドを起動しない
    with pytest.raises(testenv.TestenvError):
        testenv.up(t)
    assert not [c for c in fake.calls if "up" in c[0]]


def test_shared_store_refuses_when_the_worktree_project_runs_a_shared_service(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/i1"], fake)
    environment = testenv.assign(t)["environment"]
    fake.running[environment] = ["app", "mysql"]
    for action in (lambda: testenv.run_test(t, "e2e"), lambda: testenv.up(t)):
        with pytest.raises(testenv.TestenvError, match="mysql") as err:
            action()
        assert environment in str(err.value) and "app" not in str(err.value).split("動いている:")[-1]
    assert not [c for c in fake.calls if c[0][:1] == ["sh"] or "up" in c[0]]


# 破棄・worktree を外すとき・回収で、その接頭辞の DB とキーだけを消す（#5456 の受け入れ条件 4・5・6、決定 7・I3・I5）
def _drops(fake: FakeShell) -> list[str]:
    """`drop_command` に渡した接頭辞（打った順）。"""
    return [env["NDF_STORE_PREFIX"] for argv, _, env in fake.calls if argv == ["sh", "-c", STORE["drop_command"]]]


def _gone_row(t: testenv.Target, name: str, environment: str) -> str:
    """worktree の消えた未解放の行（共用のモードで割り当てた形）を足し、その worktree のパスを返す。"""
    gone = str(t.main_dir / ".worktrees" / "feat" / name)
    t.book.acquire(gone, f"feat/{name}", environment)
    t.book.update(gone, lambda r: r.update(store_prefix=testenv_decide.store_prefix(environment)))
    return gone


def test_shared_store_down_drops_only_the_prefix_of_its_worktree(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    a, b = _store_targets(main_repo, run_git, ["feat/da", "feat/db"], fake)
    pa, pb = testenv.assign(a)["store_prefix"], testenv.assign(b)["store_prefix"]
    assert testenv.down(a) == 0 and a.book.current(a.key) is None
    assert _drops(fake) == [pa] and pb != pa and b.book.current(b.key) is not None  # 条件 4


def test_shared_store_run_cleanup_drops_only_the_prefix_of_its_worktree(
    main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = StoreShell()
    a, b = _store_targets(main_repo, run_git, ["feat/ra", "feat/rb"], fake)
    prefix = testenv.assign(a)["store_prefix"]
    testenv.assign(b)
    monkeypatch.setattr(container.Shell, "from_env", fake.shell)
    outside = Outside(main_repo, "o/r", "")
    assert outside.drop_compose(a.path) == []
    assert _drops(fake) == [prefix] and a.book.current(a.key) is None and b.book.current(b.key) is not None
    fake.running = {}  # 共用のストアが止まっていても片付けは続き、割り当ては後の回収のために残る
    [said] = outside.drop_compose(b.path)
    assert STORE_PROJECT in said and b.book.current(b.key) is not None
    (main_repo / ".ndf" / "worktree.json").write_text("{", encoding="utf-8")  # 設定が壊れていても片付けは続く
    [said] = outside.drop_compose(b.path)
    assert "worktree.json" in said


def test_shared_store_down_volumes_does_not_touch_the_store_project(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/dv"], fake)
    testenv.assign(t)
    assert testenv.down(t, volumes=True) == 0
    docker = [argv[1:] for argv, _, _ in fake.calls if argv[0] == "true"]
    assert [args for args in docker if "down" in args]  # worktree のプロジェクトは破棄する
    to_store = [args for args in docker if any(STORE_PROJECT in a for a in args)]
    assert all(args[0] == "ps" for args in to_store)  # 条件 6・I4: 共用のストアへは読むだけの照会しか打たない
    assert all(STORE_PROJECT not in args for args in docker if "down" in args)


def test_shared_store_down_keeps_the_row_when_drop_fails(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/df"], fake)
    prefix = testenv.assign(t)["store_prefix"]
    fake.outputs["-c true"] = Completed(5, "", "denied")
    with pytest.raises(testenv.TestenvError) as err:
        testenv.down(t)
    assert STORE_PROJECT in str(err.value) and prefix in str(err.value) and "5" in str(err.value)
    assert t.book.current(t.key) is not None  # I5: 消せなければ解放しない


def test_shared_store_down_keeps_data_when_discard_volumes_is_false(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/dk"], fake)
    t = testenv.Target(t.path, t.main_dir, {**t.section, "discard_volumes": False}, t.compose_files, t.shell, t.book)
    testenv.assign(t)
    assert testenv.down(t) == 0 and _drops(fake) == []  # 決定 7: ボリュームを消す条件と同じ
    testenv.assign(t)
    assert testenv.down(t, volumes=True) == 0 and len(_drops(fake)) == 1


def test_shared_store_reclaim_drops_the_prefix_of_a_none_row(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/live"], fake)
    live = testenv.assign(t)["store_prefix"]
    gone = _gone_row(t, "gone-none", "env-gone-none")
    items = testenv.reclaim(t)
    assert [(i["name"], i["result"]) for i in items] == [("env-gone-none", "released")]
    assert _drops(fake) == [testenv_decide.store_prefix("env-gone-none")] and live not in _drops(fake)  # 条件 5
    assert t.book.current(gone) is None and t.book.current(t.key) is not None


def test_shared_store_reclaim_keeps_the_row_when_drop_fails(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/rk"], fake)
    gone = _gone_row(t, "gone-fail", "env-gone-fail")
    fake.outputs["-c true"] = Completed(5, "", "denied")
    [item] = testenv.reclaim(t)
    assert item["result"] == "kept" and STORE_PROJECT in item["reason"] and "5" in item["reason"]
    assert t.book.current(gone) is not None


def test_shared_store_reclaim_releases_two_rows_of_one_prefix_and_drops_once(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/rr"], fake)
    first = _gone_row(t, "gone-1", "env-same")
    second = _gone_row(t, "gone-2", "env-same")
    items = testenv.reclaim(t)
    assert [i["result"] for i in items] == ["released", "released"]
    assert _drops(fake) == [testenv_decide.store_prefix("env-same")]  # I3: 未解放の別の行がある間は消さない
    assert t.book.current(first) is None and t.book.current(second) is None


def test_shared_store_reclaim_keeps_a_prefix_used_by_a_live_row(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/same"], fake)
    environment = testenv.assign(t)["environment"]
    _gone_row(t, "gone-same", environment)  # 同じブランチを別のパスで作り直す前の行
    assert [i["result"] for i in testenv.reclaim(t)] == ["released"] and _drops(fake) == []


def test_shared_store_reclaim_refuses_a_broken_setting(main_repo: Path, run_git: Callable) -> None:
    fake = StoreShell()
    (t,) = _store_targets(main_repo, run_git, ["feat/rb"], fake, {**STORE, "drop_command": ""})
    gone = str(t.main_dir / ".worktrees" / "feat" / "gone-b")
    t.book.acquire(gone, "feat/gone-b", "env-gone-b")
    with pytest.raises(testenv.TestenvError, match="drop_command"):
        testenv.reclaim(t)
    assert t.book.current(gone) is not None and not fake.calls
