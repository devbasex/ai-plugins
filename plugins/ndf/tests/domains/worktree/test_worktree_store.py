"""共用のストア（#5456）の設定の検査と、定義のファイルの引数。"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters.git import Completed
from ndf.domains.worktree import container, testenv_decide, testenv_store

REPO = "My_Repo"
PREFIX = testenv_decide.store_prefix("my_repo-wt-a")
GOOD: dict[str, Any] = {
    "project": "example-store",
    "compose_files": ["docker/compose.store.yml"],
    "services": ["mysql", "valkey"],
    "prefix_env": "TEST_DB_PREFIX",
    "drop_command": "sh scripts/drop-test-data.sh",
}


def _section(**over: Any) -> dict[str, Any]:
    store = {**GOOD, **over}
    return {"shared_network": "example-test-net", testenv_store.KEY: {k: v for k, v in store.items() if v is not None}}


def test_parse_returns_store_with_network() -> None:
    got = testenv_store.parse(_section(), REPO)
    assert got == testenv_store.Store(
        project="example-store", compose_files=("docker/compose.store.yml",), services=("mysql", "valkey"),
        prefix_env="TEST_DB_PREFIX", drop_command="sh scripts/drop-test-data.sh", network="example-test-net",
    )  # fmt: skip


def test_parse_without_shared_store_is_none_and_network_defaults_to_empty() -> None:
    assert testenv_store.parse({"shared_network": "n"}, REPO) is None
    section = _section()
    del section["shared_network"]
    store = testenv_store.parse(section, REPO)
    assert store is not None and store.network == ""


def test_parse_accepts_a_project_matching_only_before_wt_dash() -> None:
    store = testenv_store.parse(_section(project="my_repo-wtx"), REPO)
    assert store is not None and store.project == "my_repo-wtx"


@pytest.mark.parametrize(
    ("over", "word"),
    [
        ({"project": None}, "project"),
        ({"project": 1}, "project"),
        ({"project": ""}, "project"),
        ({"project": "Example"}, "project"),  # 大文字
        ({"project": "a.b"}, "project"),
        ({"project": "my-repo-wt-store"}, "my-repo-wt-"),  # worktree の環境名の頭（I6）
        ({"compose_files": None}, "compose_files"),
        ({"compose_files": "x.yml"}, "compose_files"),
        ({"compose_files": []}, "compose_files"),
        ({"compose_files": [""]}, "compose_files"),
        ({"compose_files": ["../x.yml"]}, "compose_files"),
        ({"compose_files": ["/abs/x.yml"]}, "compose_files"),
        ({"services": []}, "services"),
        ({"services": ["mysql", 1]}, "services"),
        ({"services": None}, "services"),
        ({"prefix_env": "1X"}, "prefix_env"),
        ({"prefix_env": "A-B"}, "prefix_env"),
        ({"prefix_env": None}, "prefix_env"),
        ({"drop_command": ""}, "drop_command"),
        ({"drop_command": None}, "drop_command"),
        ({"drop_command": ["sh"]}, "drop_command"),
    ],
)
def test_parse_refuses_broken_items(over: dict[str, Any], word: str) -> None:
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.parse(_section(**over), REPO)
    assert word in str(err.value) and "testenv.shared_store" in str(err.value)


def test_parse_lists_all_errors_at_once() -> None:
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.parse(_section(project="Bad", prefix_env="1X", services=[]), REPO)
    text = str(err.value)
    assert all(f"testenv.shared_store.{k}" in text for k in ("project", "prefix_env", "services"))


@pytest.mark.parametrize("value", ["x", 1, ["a"], None])
def test_parse_refuses_shared_store_that_is_not_an_object(value: Any) -> None:
    with pytest.raises(testenv_store.StoreError):
        testenv_store.parse({testenv_store.KEY: value}, REPO)


def _store(*files: str, **over: Any) -> testenv_store.Store:
    base = testenv_store.Store("example-store", (), ("mysql",), "P", "true", "")
    return dataclasses.replace(base, compose_files=tuple(files), **over)


def test_file_args_points_at_the_real_files_under_the_main_directory(tmp_path: Path) -> None:
    (tmp_path / "docker").mkdir()
    for name in ("a.yml", "b.yml"):
        (tmp_path / "docker" / name).write_text("services: {}\n", encoding="utf-8")
    got = testenv_store._file_args(_store("docker/a.yml", "docker/b.yml"), tmp_path)
    real = os.path.realpath(tmp_path / "docker")
    assert got == ["-f", f"{real}/a.yml", "-f", f"{real}/b.yml"]


def test_file_args_refuses_outside_symlink_and_missing(tmp_path: Path) -> None:
    main = tmp_path / "main"
    main.mkdir()
    (tmp_path / "x.yml").write_text("services: {}\n", encoding="utf-8")
    (main / "link.yml").symlink_to(tmp_path / "x.yml")
    (main / "sub").symlink_to(tmp_path)  # 親が外を指す
    for rel in ("../x.yml", "/abs.yml", "link.yml", "missing.yml", "sub/x.yml"):
        with pytest.raises(testenv_store.StoreError) as err:
            testenv_store._file_args(_store(rel), main)
        assert rel in str(err.value)


# ---- 起動・生死の確認・消すコマンド（docker は起動せず、runner が引数・作業ディレクトリ・環境変数を受ける） ----


class Fake:
    """`container.Shell` の runner。呼ばれた (argv, cwd, env) を残し、`ps` には動いているサービスを返す。"""

    def __init__(self, running: dict[str, list[str]] | None = None, rc: int = 0, ps_rc: int = 0) -> None:
        self.calls: list[tuple[list[str], Path | None, Any]] = []
        self.running = running or {}
        self.rc = rc
        self.ps_rc = ps_rc

    def __call__(self, argv: list[str], cwd: Path | None, env: Any) -> Completed:
        self.calls.append((argv, cwd, env))
        if "ps" in argv:
            label = next(a for a in argv if a.startswith("label=com.docker.compose.project="))
            names = self.running.get(label.split("=", 2)[2], [])
            return Completed(self.ps_rc, "".join(f"{n}\n" for n in names) if self.ps_rc == 0 else "", "")
        return Completed(self.rc, "out", "secret-stderr")

    def shell(self) -> container.Shell:
        return container.Shell(runner=self, docker="sh")


def _full(tmp_path: Path) -> testenv_store.Store:
    (tmp_path / "docker").mkdir()
    (tmp_path / "docker" / "compose.store.yml").write_text("services: {}\n", encoding="utf-8")
    return testenv_store.parse(_section(), REPO) or pytest.fail("parse")


def test_services_asks_docker_ps_once_with_the_project_label_only() -> None:
    fake = Fake({"p": ["mysql", "valkey"]})
    assert fake.shell().services("p") == ["mysql", "valkey"]
    assert fake.calls == [(["sh", "ps", "--filter", "label=com.docker.compose.project=p", "--format",
                            '{{.Label "com.docker.compose.service"}}'], None, None)]  # fmt: skip
    assert Fake({}).shell().services("p") == []
    assert Fake(ps_rc=1).shell().services("p") == []


def test_start_store_runs_compose_up_wait_in_the_main_directory_with_the_network(tmp_path: Path) -> None:
    store = _full(tmp_path)
    fake = Fake()
    testenv_store.start_store(store, tmp_path, fake.shell())
    real = os.path.realpath(tmp_path / "docker" / "compose.store.yml")
    argv, cwd, env = fake.calls[0]
    assert argv == ["sh", "compose", "-p", "example-store", "-f", real, "up", "-d", "--wait", "mysql", "valkey"]
    assert cwd == tmp_path and env == {"NDF_SHARED_NETWORK": "example-test-net"}


def test_start_store_fails_without_docker_and_on_nonzero_exit(tmp_path: Path) -> None:
    store = _full(tmp_path)
    with pytest.raises(testenv_store.StoreError, match="実行系"):
        testenv_store.start_store(store, tmp_path, container.Shell(runner=Fake(), docker="no-such-docker-cmd"))
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.start_store(store, tmp_path, Fake(rc=1).shell())
    assert "example-store" in str(err.value) and "1" in str(err.value) and "secret-stderr" not in str(err.value)


def test_stopped_services_calls_ps_once_and_lists_missing_services_in_config_order() -> None:
    store = _store("x.yml", services=("mysql", "valkey"))
    fake = Fake({"example-store": ["mysql", "valkey"]})
    assert testenv_store.stopped_services(store, fake.shell()) == [] and len(fake.calls) == 1
    assert testenv_store.stopped_services(store, Fake({"example-store": ["valkey"]}).shell()) == ["mysql"]
    assert testenv_store.stopped_services(store, Fake(ps_rc=1).shell()) == ["mysql", "valkey"]


def test_strays_lists_store_services_running_in_the_worktree_project() -> None:
    store = _store("x.yml", services=("mysql", "valkey"))
    assert testenv_store.strays(store, Fake().shell(), "my-repo-wt-a") == []
    fake = Fake({"my-repo-wt-a": ["web", "valkey", "mysql"]})
    assert testenv_store.strays(store, fake.shell(), "my-repo-wt-a") == ["mysql", "valkey"] and len(fake.calls) == 1
    assert testenv_store.strays(store, Fake(ps_rc=1).shell(), "my-repo-wt-a") == []


def test_ensure_running_passes_when_running_and_only_ps_reaches_docker() -> None:
    store = _store("x.yml", network="net")
    fake = Fake({"example-store": ["mysql"]})
    testenv_store.ensure_running(store, fake.shell(), "my-repo-wt-a")
    assert len(fake.calls) == 2 and all("ps" in c[0] for c in fake.calls)
    fake = Fake({"example-store": ["mysql"]})
    testenv_store.ensure_running(store, fake.shell())
    assert len(fake.calls) == 1


def test_ensure_running_stopped_message_names_project_services_network_and_store_up() -> None:
    store = _store("x.yml", services=("mysql", "valkey"), network="net")
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.ensure_running(store, Fake({"example-store": ["valkey"]}).shell(), "e")
    text = str(err.value)
    assert all(w in text for w in ("example-store", "mysql", "net", testenv_store.STORE_UP))
    with pytest.raises(testenv_store.StoreError, match="実行系"):
        testenv_store.ensure_running(store, container.Shell(runner=Fake(), docker="no-such-docker-cmd"))


def test_ensure_running_refuses_when_a_worktree_project_runs_a_store_service() -> None:
    store = _store("x.yml")
    fake = Fake({"example-store": ["mysql"], "e": ["mysql"]})
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.ensure_running(store, fake.shell(), "e")
    assert "mysql" in str(err.value) and "--no-deps" in str(err.value)


def test_drop_prefix_runs_the_command_in_the_main_directory_with_prefix_and_project(tmp_path: Path) -> None:
    store = _store("x.yml", prefix_env="TEST_DB_PREFIX", drop_command="secret-cmd -p123")
    fake = Fake({"example-store": ["mysql"]})
    testenv_store.drop_prefix(store, tmp_path, fake.shell(), PREFIX)
    argv, cwd, env = fake.calls[-1]
    assert argv == ["sh", "-c", "secret-cmd -p123"] and cwd == tmp_path
    assert env == {"NDF_STORE_PREFIX": PREFIX, "NDF_STORE_PROJECT": "example-store", "TEST_DB_PREFIX": PREFIX}


def test_drop_prefix_does_not_run_when_the_store_is_stopped_and_hides_the_command_on_failure(tmp_path: Path) -> None:
    store = _store("x.yml", drop_command="secret-cmd -p123")
    fake = Fake()
    with pytest.raises(testenv_store.StoreError):
        testenv_store.drop_prefix(store, tmp_path, fake.shell(), PREFIX)
    assert all("-c" not in c[0] for c in fake.calls)
    fake = Fake({"example-store": ["mysql"]}, rc=1)
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.drop_prefix(store, tmp_path, fake.shell(), PREFIX)
    text = str(err.value)
    assert all(w in text for w in ("example-store", PREFIX, "1"))
    assert "secret-cmd" not in text and "secret-stderr" not in text


@pytest.mark.parametrize(
    "prefix", ["", "wt", "w", PREFIX[:-1], PREFIX + "0", PREFIX.upper(), "xx" + PREFIX[2:], PREFIX + "*", " " + PREFIX]
)
def test_drop_prefix_refuses_a_prefix_not_made_by_store_prefix_without_running_anything(tmp_path: Path, prefix: str) -> None:
    store = _store("x.yml", drop_command="secret-cmd")
    fake = Fake({"example-store": ["mysql"]})
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.drop_prefix(store, tmp_path, fake.shell(), prefix)
    assert fake.calls == [] and "secret-cmd" not in str(err.value)


def test_現状固定_すべての項目の誤りを決まった順と文で並べ_drop_command_の値は載せない() -> None:
    broken = {"project": "p", "compose_files": ["../x"], "services": [1], "prefix_env": 3, "drop_command": ["secret"]}
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store.parse({testenv_store.KEY: broken, "shared_network": 5}, REPO)
    where = "testenv.shared_store"
    assert str(err.value) == (
        "共用のストアの設定が誤っている: "
        f"{where}.compose_files がメインディレクトリの中を指す相対パスの配列（1 件以上）でない: ['../x']; "
        f"{where}.services が空でない文字列の配列（1 件以上）でない: [1]; "
        f"{where}.prefix_env が環境変数の名前の形（[A-Za-z_][A-Za-z0-9_]*）でない: 3; "
        f"{where}.drop_command が空でない文字列でない"
    )
    store = testenv_store.parse({**_section(), "shared_network": 5}, REPO)
    assert store is not None and store.network == ""
