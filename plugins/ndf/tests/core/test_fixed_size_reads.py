"""決まったバイト数だけ読む 2 か所（`places.read_checkout_id` と `issues_ask.refusal_secret`）の今の振る舞いを固定する（I-005）。

読み方を 1 つの関数へまとめても、読む量・リンクや特殊なファイルの拒み方・停止の種類が変わらないことを確かめる。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from ndf.core import places
from ndf.domains.records import issues_ask
from ndf.domains.records.issues_destination import AskError

ID = "0123456789abcdef" * 2
SECRET_ROW = "issues-refusal-key"


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ファイルの配置先をテスト用のディレクトリへ差し替える。読み取りとキーの作成は実ファイルで確かめる（Git は起動しない）。"""
    path = (tmp_path / "r").resolve()
    path.mkdir()

    def placed(row: str, cwd: Path, env: object = None) -> Path:
        assert cwd == path
        found = path / places.file_relpath(row)
        found.parent.mkdir(parents=True, exist_ok=True)
        return found

    monkeypatch.setattr(places, "file_path", placed)
    monkeypatch.setattr(places, "prepare_file", placed)
    return path


def _id_file(main: Path) -> Path:
    return places.prepare_file(places.CHECKOUT_ID, main)


def _id_stops(main: Path) -> places.PlaceError:
    with pytest.raises(places.PlaceError) as stopped:
        places.read_checkout_id(main)
    assert stopped.value.kind == "precondition", stopped.value.detail
    return stopped.value


def _secret_stops(main: Path) -> AskError:
    with pytest.raises(AskError) as stopped:
        issues_ask.refusal_secret(main)
    assert stopped.value.kind == "precondition", stopped.value.detail
    return stopped.value


# --- read_checkout_id ----------------------------------------------------------------------------------


def test_checkout_id_is_none_when_the_file_is_absent(main: Path) -> None:
    assert places.read_checkout_id(main) is None


def test_checkout_id_strips_surrounding_whitespace(main: Path) -> None:
    _id_file(main).write_text(f"  {ID}\n", encoding="utf-8")
    assert places.read_checkout_id(main) == ID


def test_checkout_id_reads_only_the_first_64_bytes(main: Path) -> None:
    # 64 バイトまでは識別と空白。65 バイト目以降のごみは読まないので識別として通る
    _id_file(main).write_bytes(ID.encode() + b" " * 32 + b"garbage")
    assert places.read_checkout_id(main) == ID
    # 64 バイトの内にごみがあれば識別の形でない
    _id_file(main).write_bytes(ID.encode() + b" " * 31 + b"garbage")
    stopped = _id_stops(main)
    assert "識別の形でない" in stopped.detail and stopped.paths == (_id_file(main),)


def test_checkout_id_with_invalid_utf8_is_not_an_id(main: Path) -> None:
    _id_file(main).write_bytes(b"\xff" * 32)
    _id_stops(main)


@pytest.mark.parametrize("value", ["", ID.upper(), ID[:-1], ID + "0"])
def test_checkout_id_of_the_wrong_shape_stops(main: Path, value: str) -> None:
    _id_file(main).write_text(value, encoding="utf-8")
    _id_stops(main)


def test_checkout_id_does_not_follow_a_link(main: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text(ID, encoding="utf-8")
    path = _id_file(main)
    path.symlink_to(target)
    stopped = _id_stops(main)
    assert "読めない" in stopped.detail and stopped.paths == (path,)
    assert stopped.__cause__ is None and stopped.__suppress_context__


def test_checkout_id_with_a_dangling_link_stops_instead_of_being_absent(main: Path, tmp_path: Path) -> None:
    _id_file(main).symlink_to(tmp_path / "missing")
    _id_stops(main)


def test_checkout_id_refuses_a_directory_and_a_fifo_without_blocking(main: Path) -> None:
    path = _id_file(main)
    path.mkdir()
    _id_stops(main)
    path.rmdir()
    os.mkfifo(path)
    _id_stops(main)


def test_checkout_id_closes_the_descriptor_after_reading(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _id_file(main).write_text(ID, encoding="utf-8")
    closed: list[int] = []
    real_close = os.close

    def close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(os, "close", close)
    assert places.read_checkout_id(main) == ID
    assert len(closed) == 1


def test_checkout_id_closes_the_descriptor_when_reading_fails(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _id_file(main).write_text(ID, encoding="utf-8")
    closed: list[int] = []
    real_close = os.close

    def close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def broken_read(fd: int, n: int) -> bytes:
        raise OSError(5, "I/O error")

    monkeypatch.setattr(os, "close", close)
    monkeypatch.setattr(os, "read", broken_read)
    stopped = _id_stops(main)
    assert "読めない" in stopped.detail
    assert len(closed) == 1


# --- refusal_secret ------------------------------------------------------------------------------------


def test_refusal_secret_is_made_once_with_32_bytes_and_mode_0600(main: Path) -> None:
    made = issues_ask.refusal_secret(main)
    path = places.prepare_file(SECRET_ROW, main)
    assert len(made) == 32 and path.read_bytes() == made
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert issues_ask.refusal_secret(main) == made


def test_refusal_secret_returns_the_existing_32_bytes_as_is(main: Path) -> None:
    value = bytes(range(32))
    places.prepare_file(SECRET_ROW, main).write_bytes(value)
    assert issues_ask.refusal_secret(main) == value


@pytest.mark.parametrize("size", [0, 31, 33, 64])
def test_refusal_secret_of_the_wrong_length_stops(main: Path, size: int) -> None:
    path = places.prepare_file(SECRET_ROW, main)
    path.write_bytes(b"k" * size)
    stopped = _secret_stops(main)
    assert "32 バイトでない" in stopped.detail
    assert path.read_bytes() == b"k" * size  # 長さの合わない値を作り直さない


def test_refusal_secret_does_not_follow_a_link(main: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_bytes(b"k" * 32)
    places.prepare_file(SECRET_ROW, main).symlink_to(target)
    stopped = _secret_stops(main)
    assert "読めない" in stopped.detail
    assert stopped.__cause__ is None and stopped.__suppress_context__


def test_refusal_secret_with_a_dangling_link_stops_and_does_not_create_the_target(main: Path, tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    places.prepare_file(SECRET_ROW, main).symlink_to(missing)
    _secret_stops(main)
    assert not missing.exists()


def test_refusal_secret_refuses_a_directory_and_a_fifo_without_blocking(main: Path) -> None:
    path = places.prepare_file(SECRET_ROW, main)
    path.mkdir()
    _secret_stops(main)
    path.rmdir()
    os.mkfifo(path)
    _secret_stops(main)


def test_refusal_secret_closes_the_descriptor_when_reading_fails(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    places.prepare_file(SECRET_ROW, main).write_bytes(b"k" * 32)
    closed: list[int] = []
    real_close = os.close

    def close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def broken_read(fd: int, n: int) -> bytes:
        raise OSError(5, "I/O error")

    monkeypatch.setattr(os, "close", close)
    monkeypatch.setattr(os, "read", broken_read)
    stopped = _secret_stops(main)
    assert "読めない" in stopped.detail
    assert len(closed) == 1
