"""HMAC のキーのファイルの読み出し `lint_secret._read_secret`（I-003 の前に今の振る舞いを固定する）。

開いた後の `fstat` のし直しをやめ、`open_regular_stat` が返す状態で所有者とモードを確かめるようにしても、使うキー・使わない
キーと、開いた記述子を閉じ忘れないことが変わらないことを確かめる。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ndf.core.route import lint_secret

KEY = b"k" * lint_secret.HMAC_KEY_BYTES


def _open_fds() -> set[str]:
    """この処理が今開いている記述子の番号。"""
    return set(os.listdir("/proc/self/fd"))


def _key(tmp_path: Path, data: bytes = KEY, mode: int = 0o600) -> Path:
    path = tmp_path / lint_secret.HMAC_KEY_FILE
    path.write_bytes(data)
    path.chmod(mode)
    return path


def test_a_private_key_of_the_right_length_is_returned(tmp_path: Path) -> None:
    assert lint_secret._read_secret(_key(tmp_path)) == KEY


def test_an_owner_only_read_key_is_returned(tmp_path: Path) -> None:
    assert lint_secret._read_secret(_key(tmp_path, mode=0o400)) == KEY


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o602, 0o610, 0o601, 0o644])
def test_a_key_with_any_group_or_other_permission_is_not_used(tmp_path: Path, mode: int) -> None:
    assert lint_secret._read_secret(_key(tmp_path, mode=mode)) is None


def test_a_key_owned_by_another_user_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _key(tmp_path)
    owner = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: owner + 1)
    assert lint_secret._read_secret(path) is None


@pytest.mark.parametrize("size", [0, lint_secret.HMAC_KEY_BYTES - 1, lint_secret.HMAC_KEY_BYTES + 1, lint_secret.HMAC_KEY_BYTES * 2])
def test_a_key_of_another_length_is_not_used(tmp_path: Path, size: int) -> None:
    assert lint_secret._read_secret(_key(tmp_path, data=b"k" * size)) is None


def test_a_link_to_a_private_key_is_not_followed(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.write_bytes(KEY)
    real.chmod(0o600)
    link = tmp_path / lint_secret.HMAC_KEY_FILE
    link.symlink_to(real)
    assert lint_secret._read_secret(link) is None


def test_a_directory_is_not_used(tmp_path: Path) -> None:
    path = tmp_path / lint_secret.HMAC_KEY_FILE
    path.mkdir(mode=0o700)
    assert lint_secret._read_secret(path) is None


def test_a_fifo_is_not_used_and_does_not_block(tmp_path: Path) -> None:
    path = tmp_path / lint_secret.HMAC_KEY_FILE
    os.mkfifo(path, 0o600)
    assert lint_secret._read_secret(path) is None


def test_a_missing_key_is_none(tmp_path: Path) -> None:
    assert lint_secret._read_secret(tmp_path / lint_secret.HMAC_KEY_FILE) is None


def test_read_secret_does_not_create_a_missing_key(tmp_path: Path) -> None:
    assert lint_secret.read_secret(tmp_path) is None
    assert not (tmp_path / lint_secret.HMAC_KEY_FILE).exists()


def test_read_secret_returns_an_existing_private_key(tmp_path: Path) -> None:
    _key(tmp_path)
    assert lint_secret.read_secret(tmp_path) == KEY


def test_stamp_secret_creates_a_private_key_and_reads_it_back(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    made = lint_secret.stamp_secret(log_dir)
    key = log_dir / lint_secret.HMAC_KEY_FILE
    assert made is not None and len(made) == lint_secret.HMAC_KEY_BYTES
    assert key.read_bytes() == made and key.stat().st_mode & 0o077 == 0
    assert lint_secret.stamp_secret(log_dir) == made


@pytest.mark.parametrize("mode,data", [(0o600, KEY), (0o644, KEY), (0o600, b"short")])
def test_no_descriptor_is_left_open(tmp_path: Path, mode: int, data: bytes) -> None:
    path = _key(tmp_path, data=data, mode=mode)
    before = _open_fds()
    lint_secret._read_secret(path)
    assert _open_fds() == before
