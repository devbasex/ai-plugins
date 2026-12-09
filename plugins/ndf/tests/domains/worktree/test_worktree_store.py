"""共用のストア（#5456）の設定の検査と、定義のファイルの引数。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from ndf.domains.worktree import testenv_store

REPO = "My_Repo"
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


def _store(*files: str) -> testenv_store.Store:
    return testenv_store.Store("example-store", tuple(files), ("mysql",), "P", "true", "")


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
