"""定義ファイルのパス検査（`testenv_store._file_args`・`testenv.compose_file_args`・`testenv._row_files`）の今の振る舞い。

3 つは同じ検査（字面の外・symlink・実体の外）を持つが、誤りの扱い（例外の型・飛ばす）と、
無いファイル・ディレクトリの扱いが違う。共通の関数へ寄せても、それぞれの違いが保たれることを固定する。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, cast

import pytest

from ndf.domains.worktree import testenv, testenv_store

# 外を指す・symlink を通る相対パス（3 つとも受けない）
OUTSIDE = ("../x.yml", "/abs.yml", ".", "link.yml", "inner_link.yml", "sub/x.yml")


def _tree(tmp_path: Path) -> Path:
    """`base` の下に a.yml・b.yml・ディレクトリ dir.yml と、外・中を指す symlink を置き、`base` を返す。"""
    root = tmp_path.resolve()
    base = root / "base"
    (base / "docker").mkdir(parents=True)
    for name in ("a.yml", "b.yml"):
        (base / "docker" / name).write_text("services: {}\n", encoding="utf-8")
    (base / "dir.yml").mkdir()
    (root / "x.yml").write_text("services: {}\n", encoding="utf-8")
    (base / "link.yml").symlink_to(root / "x.yml")  # 外の実体
    (base / "inner_link.yml").symlink_to(base / "docker" / "a.yml")  # 中の実体でも symlink は受けない
    (base / "sub").symlink_to(root)  # 親が外を指す
    return base


def _target(base: Path, *files: str) -> testenv.Target:
    # 検査は path と compose_files だけを使う（shell・book は触らない）
    return testenv.Target(base, base, {}, tuple(files), cast(Any, None), cast(Any, None))


def _store(*files: str) -> testenv_store.Store:
    return testenv_store.Store("example-store", tuple(files), ("mysql",), "P", "true", "")


def _real(base: Path, rel: str) -> str:
    return os.path.realpath(base / rel)


# ---- 受けるもの: 順序どおり `-f <実体の絶対パス>` ----


def test_all_three_return_real_paths_in_order(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    files = ("docker/b.yml", "docker/a.yml")
    want = ["-f", _real(base, "docker/b.yml"), "-f", _real(base, "docker/a.yml")]
    assert testenv_store._file_args(_store(*files), base) == want
    assert testenv.compose_file_args(_target(base, *files)) == want
    assert testenv._row_files(_target(base, *files), base) == want


def test_all_three_return_empty_without_files(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    assert testenv_store._file_args(_store(), base) == []
    assert testenv.compose_file_args(_target(base)) == []
    assert testenv._row_files(_target(base), base) == []


# ---- _file_args: 誤りは StoreError（設定の項目名とパスを載せる） ----


@pytest.mark.parametrize("rel", [*OUTSIDE, "missing.yml", "dir.yml"])
def test_file_args_refuses_with_store_error(tmp_path: Path, rel: str) -> None:
    base = _tree(tmp_path)
    with pytest.raises(testenv_store.StoreError) as err:
        testenv_store._file_args(_store("docker/a.yml", rel), base)
    assert rel in str(err.value) and "testenv.shared_store.compose_files" in str(err.value)


# ---- compose_file_args: 誤りは TestenvError。無いファイル・ディレクトリは検査せず渡す ----


@pytest.mark.parametrize("rel", OUTSIDE)
def test_compose_file_args_refuses_with_testenv_error(tmp_path: Path, rel: str) -> None:
    base = _tree(tmp_path)
    with pytest.raises(testenv.TestenvError) as err:
        testenv.compose_file_args(_target(base, "docker/a.yml", rel))
    assert rel in str(err.value) and "compose_files" in str(err.value)


@pytest.mark.parametrize("rel", ["missing.yml", "dir.yml"])
def test_compose_file_args_passes_missing_and_directory(tmp_path: Path, rel: str) -> None:
    base = _tree(tmp_path)
    assert testenv.compose_file_args(_target(base, rel)) == ["-f", _real(base, rel)]


# ---- _row_files: 誤り・無いもの・ディレクトリは例外にせず飛ばし、残りの順序を保つ ----


def test_row_files_skips_bad_entries_and_keeps_the_rest(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    files = ("docker/b.yml", *OUTSIDE, "missing.yml", "dir.yml", "docker/a.yml")
    got = testenv._row_files(_target(base, *files), base)
    assert got == ["-f", _real(base, "docker/b.yml"), "-f", _real(base, "docker/a.yml")]


def test_row_files_resolves_against_the_given_base_not_the_worktree(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    other = tmp_path.resolve() / "other"
    other.mkdir()
    (other / "only.yml").write_text("services: {}\n", encoding="utf-8")
    t = _target(base, "only.yml", "docker/a.yml")
    assert testenv._row_files(t, other) == ["-f", str(other / "only.yml")]
