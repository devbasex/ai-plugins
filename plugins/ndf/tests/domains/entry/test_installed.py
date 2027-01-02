"""uv が置いたリンクと導入記録の確かめ（`entry.installed`）を、一時のディレクトリに置いたファイルで確かめる（#5214）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.domains.entry import installed
from self_support import put


@pytest.fixture
def tools(tmp_path):
    return tmp_path / "tools"


@pytest.fixture
def link(tmp_path, tools):
    """uv が `ndf-cli` のツールの環境から置く形のリンク（導入記録にそのパスを書く）。"""
    path = tmp_path / "bin" / "ndf"
    path.parent.mkdir()
    target = put(tools / "ndf-cli" / "bin" / "ndf", "#!/bin/sh\n", 0o755)
    put(tools / "ndf-cli" / "uv-receipt.toml", receipt(path))
    path.symlink_to(target)
    return path


def receipt(link: Path) -> str:
    return f'[tool]\nentrypoints = [{{ name = "ndf", install-path = "{link}" }}]\n'


def is_uv_link(link: Path, tools: Path) -> bool:
    return installed.is_uv_link(link, tools, installed.uv_entrypoints(tools))


def test_link_recorded_in_the_receipt_is_of_uv(link, tools):
    assert is_uv_link(link, tools)


def test_link_repointed_to_another_executable_is_not_of_uv(link, tools):
    mine = put(tools / "ndf-cli" / "bin" / "mine", "#!/bin/sh\n", 0o755)
    link.unlink()
    link.symlink_to(mine)
    assert not is_uv_link(link, tools)


def test_link_outside_the_checked_tool_dir_is_not_of_uv(link, tools):
    entries = installed.uv_entrypoints(tools)
    assert not installed.is_uv_link(link, tools.parent / "elsewhere", entries)


def test_linked_receipt_is_not_read(link, tools):
    path = tools / "ndf-cli" / "uv-receipt.toml"
    path.symlink_to(path.rename(tools.parent / "receipt.toml"))
    assert installed.uv_entrypoints(tools) is None and not is_uv_link(link, tools)


def test_receipt_behind_a_linked_tool_env_is_not_read(link, tools):
    env = tools / "ndf-cli"
    env.symlink_to(env.rename(tools.parent / "elsewhere"))
    assert installed.uv_entrypoints(tools) is None and not is_uv_link(link, tools)


def test_receipt_with_a_broken_entry_is_not_used_and_an_empty_one_is(tools):
    path = put(tools / "ndf-cli" / "uv-receipt.toml", '[tool]\nentrypoints = [{ install-path = "/x/ndf" }]\n')
    assert installed.uv_entrypoints(tools) is None
    put(path, "[tool]\nentrypoints = []\n")
    assert installed.uv_entrypoints(tools).items == ()


def test_receipt_read_before_the_tool_env_was_replaced_is_not_used(link, tools):
    entries = installed.uv_entrypoints(tools)
    env = tools / "ndf-cli"
    env.symlink_to(env.rename(tools / "old"))
    assert not installed.is_uv_link(link, tools, entries)
