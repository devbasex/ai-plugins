"""`pytest -n auto` のワーカーの数を、流すテストの数に合わせる（#8177）。

NDF の tests/conftest.py と、リポジトリの根の conftest.py が、下のフックを読み込む。ワーカーは 1 本ごとに Python と依存を読み込み直し、
1〜2 秒の CPU を使うので、少ないテストは並べずに流す。多いテストは xdist の既定（コアの数。`--maxprocesses` があればそこまで）のままにする。`-n <数>` と `-n logical`（CI）には効かない。
"""

from __future__ import annotations

import os
import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

# テストがこの本数の分に届けば、数を絞らない
MANY_WORKERS = 4
# 1 本のワーカーに割り当てるテストの関数の数。この 2 倍に届かなければ並べない
TESTS_PER_WORKER = 25
_TEST = re.compile(rb"^[ \t]*(?:async[ \t]+)?def test", re.MULTILINE)


def workers_for(tests: int) -> int | None:
    """テストの関数 `tests` 個に使うワーカーの数。0 はワーカーを起動せずに流し、None は数を絞らない。"""
    workers = tests // TESTS_PER_WORKER
    if workers >= MANY_WORKERS:
        return None
    return workers if workers > 1 else 0


def _tests_in(path: Path, config: pytest.Config) -> int:
    """ファイルかディレクトリの下にある、テストの関数の数（収集の前に決めるので、本文の `def test` を数える）。"""
    names = config.getini("python_files")
    files = [path] if path.is_file() else [p for p in path.rglob("*.py") if any(fnmatch(p.name, n) for n in names)]
    return sum(len(_TEST.findall(p.read_bytes())) for p in files)


def _selected_tests(config: pytest.Config) -> int:
    """引数が選ぶテストの関数の数。`<ファイル>::<関数>` は 1 個、`<ファイル>::<クラス>` はファイルの全部と数える。"""
    total = 0
    for arg in config.args:
        name, _, item = arg.partition("::")
        one = item.partition("[")[0].rpartition("::")[2].startswith("test")
        total += 1 if one else _tests_in(config.invocation_params.dir / name, config)
    return total


@pytest.hookimpl(optionalhook=True)  # xdist を読まない実行（`-p no:xdist`）では、知らないフックになる
def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """xdist が `-n auto` の数を決めるフック。None なら xdist の既定に任せる。"""
    if config.option.numprocesses != "auto" or os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"):
        return None
    return workers_for(_selected_tests(config))
