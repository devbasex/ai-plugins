"""リンク数 1 で記録した実体と同じかの判定（I-001 の前に振る舞いを固定する）。

`account_files._open_fixed`・`account_files._cred_in_place`・`account_sync._open_side`・`account_sync._recheck`
が、同じ実体・リンク数 2・別の実体・記録なし・symlink・無いファイルをどう扱うかを確かめる。"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest

from ndf.domains.relay import account_files as af
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import account_sync as sync


def _ids(path: Path) -> tuple[int, int]:
    st = os.lstat(path)
    return (st.st_dev, st.st_ino)


@pytest.fixture
def place(tmp_path: Path):
    d = tmp_path / "acc"
    d.mkdir()
    f = d / reg.CRED_FILE
    f.write_text("{}")
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield SimpleNamespace(dir=d, file=f, dfd=fd, tmp=tmp_path)
    finally:
        os.close(fd)


def _other(place) -> tuple[int, int]:
    o = place.tmp / "other.json"
    o.write_text("{}")
    return _ids(o)


# --- account_files._open_fixed ---


def test_open_fixed_returns_fd_for_same_entity_with_one_link(place):
    got = af._open_fixed(place.dfd, reg.CRED_FILE, _ids(place.file))
    assert isinstance(got, tuple)
    fd, st = got
    try:
        assert (st.st_dev, st.st_ino) == _ids(place.file)
        assert st.st_nlink == 1
    finally:
        os.close(fd)


def test_open_fixed_rejects_hard_link(place):
    want = _ids(place.file)
    os.link(place.file, place.tmp / "hard.json")
    assert af._open_fixed(place.dfd, reg.CRED_FILE, want) is None


def test_open_fixed_rejects_other_entity(place):
    assert af._open_fixed(place.dfd, reg.CRED_FILE, _other(place)) is None


def test_open_fixed_rejects_when_nothing_was_recorded(place):
    assert af._open_fixed(place.dfd, reg.CRED_FILE, None) is None


def test_open_fixed_rejects_symlink(place):
    target = place.tmp / "real.json"
    target.write_text("{}")
    place.file.unlink()
    place.file.symlink_to(target)
    assert af._open_fixed(place.dfd, reg.CRED_FILE, _ids(target)) is None


def test_open_fixed_missing_file_is_none(place):
    want = _ids(place.file)
    place.file.unlink()
    assert af._open_fixed(place.dfd, reg.CRED_FILE, want) is None


# --- account_files._cred_in_place ---


def _local(place, want: Optional[tuple[int, int]]):
    return SimpleNamespace(account=place.dir, ids={reg.CRED_FILE: want})


def test_cred_in_place_true_for_same_entity_with_one_link(place):
    assert af._cred_in_place(place.dfd, _local(place, _ids(place.file))) is True


def test_cred_in_place_false_for_hard_link(place):
    want = _ids(place.file)
    os.link(place.file, place.tmp / "hard.json")
    assert af._cred_in_place(place.dfd, _local(place, want)) is False


def test_cred_in_place_false_for_other_entity(place):
    assert af._cred_in_place(place.dfd, _local(place, _other(place))) is False


def test_cred_in_place_false_when_present_but_nothing_recorded(place):
    assert af._cred_in_place(place.dfd, _local(place, None)) is False


def test_cred_in_place_false_for_symlink(place):
    target = place.tmp / "real.json"
    target.write_text("{}")
    place.file.unlink()
    place.file.symlink_to(target)
    assert af._cred_in_place(place.dfd, _local(place, _ids(target))) is False


def test_cred_in_place_false_for_directory(place):
    place.file.unlink()
    place.file.mkdir()
    assert af._cred_in_place(place.dfd, _local(place, _ids(place.file))) is False


def test_cred_in_place_missing_matches_only_when_nothing_recorded(place):
    want = _ids(place.file)
    place.file.unlink()
    assert af._cred_in_place(place.dfd, _local(place, None)) is True
    assert af._cred_in_place(place.dfd, _local(place, want)) is False


# --- account_sync._recheck ---


def test_recheck_true_for_same_entity_with_one_link(place):
    assert sync._recheck(place.file, _ids(place.file)) is True


def test_recheck_false_for_hard_link(place):
    want = _ids(place.file)
    os.link(place.file, place.tmp / "hard.json")
    assert sync._recheck(place.file, want) is False


def test_recheck_false_for_other_entity(place):
    assert sync._recheck(place.file, _other(place)) is False


def test_recheck_false_when_present_but_nothing_recorded(place):
    assert sync._recheck(place.file, None) is False


def test_recheck_false_for_symlink(place):
    target = place.tmp / "real.json"
    target.write_text("{}")
    place.file.unlink()
    place.file.symlink_to(target)
    assert sync._recheck(place.file, _ids(target)) is False


def test_recheck_false_for_directory(place):
    place.file.unlink()
    place.file.mkdir()
    assert sync._recheck(place.file, _ids(place.file)) is False


def test_recheck_missing_matches_only_when_nothing_recorded(place):
    want = _ids(place.file)
    place.file.unlink()
    assert sync._recheck(place.file, None) is True
    assert sync._recheck(place.file, want) is False


# --- account_sync._open_side ---


def test_open_side_returns_fd_for_same_entity_and_narrows_mode(place):
    os.chmod(place.file, 0o644)
    fd = sync._open_side(place.file, _ids(place.file))
    assert isinstance(fd, int)
    try:
        assert stat.S_IMODE(os.fstat(fd).st_mode) == 0o600
    finally:
        os.close(fd)


def test_open_side_rejects_hard_link_without_changing_mode(place):
    os.chmod(place.file, 0o644)
    want = _ids(place.file)
    os.link(place.file, place.tmp / "hard.json")
    with pytest.raises(sync._Lost):
        sync._open_side(place.file, want)
    assert stat.S_IMODE(os.stat(place.file).st_mode) == 0o644


def test_open_side_rejects_other_entity(place):
    with pytest.raises(sync._Lost):
        sync._open_side(place.file, _other(place))


def test_open_side_rejects_when_present_but_nothing_recorded(place):
    with pytest.raises(sync._Lost):
        sync._open_side(place.file, None)


def test_open_side_rejects_symlink(place):
    target = place.tmp / "real.json"
    target.write_text("{}")
    place.file.unlink()
    place.file.symlink_to(target)
    with pytest.raises(sync._Lost):
        sync._open_side(place.file, _ids(target))


def test_open_side_missing_file(place):
    want = _ids(place.file)
    place.file.unlink()
    assert sync._open_side(place.file, None) is None
    with pytest.raises(sync._Lost):
        sync._open_side(place.file, want)
