"""`child_reap._drain` の今の振る舞いを固定する（I-005 の手直しの前）。

読めた分を捨てて fd を返す・待っても来なければ fd を返す・読み続けられない（EOF・EIO・閉じた fd・-1）なら None・
fd が None なら眠って None、を実の pipe と差し替えた `os.read` で確かめる。
"""

from __future__ import annotations

import errno
import os

import pytest

from ndf.domains.relay import child_reap


@pytest.fixture
def pipe():
    r, w = os.pipe()
    yield r, w
    for fd in (r, w):
        try:
            os.close(fd)
        except OSError:
            pass


def test_data_is_read_and_discarded_and_fd_is_kept(pipe):
    r, w = pipe
    os.write(w, b"hello")
    assert child_reap._drain(r, 1.0) == r
    os.write(w, b"x")  # 読み捨て済み: 次に読めるのは新しい分だけ
    assert os.read(r, 100) == b"x"


def test_reads_at_most_drain_bytes_per_call(pipe, monkeypatch):
    r, w = pipe
    os.write(w, b"abc")
    asked = []
    real_read = os.read

    def recording_read(fd, n):
        asked.append((fd, n))
        return real_read(fd, n)

    monkeypatch.setattr(child_reap.os, "read", recording_read)
    assert child_reap._drain(r, 1.0) == r
    assert asked == [(r, child_reap.DRAIN_BYTES)]
    assert child_reap.DRAIN_BYTES == 65536


def test_nothing_within_wait_keeps_fd(pipe):
    r, _ = pipe
    assert child_reap._drain(r, 0.0) == r


def test_eof_returns_none(pipe):
    r, w = pipe
    os.close(w)
    assert child_reap._drain(r, 1.0) is None


def test_eio_on_read_returns_none(pipe, monkeypatch):
    r, w = pipe
    os.write(w, b"x")

    def eio(fd, n):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(child_reap.os, "read", eio)
    assert child_reap._drain(r, 1.0) is None


def test_closed_fd_returns_none(pipe):
    r, _ = pipe
    os.close(r)
    assert child_reap._drain(r, 0.0) is None


def test_negative_fd_returns_none():
    assert child_reap._drain(-1, 0.0) is None


def test_select_oserror_returns_none(monkeypatch):
    def bad(*_a):
        raise OSError(errno.EBADF, "Bad file descriptor")

    monkeypatch.setattr(child_reap.select, "select", bad)
    assert child_reap._drain(5, 0.0) is None


def test_failure_does_not_sleep(pipe, monkeypatch):
    r, w = pipe
    os.close(w)
    slept = []
    monkeypatch.setattr(child_reap.time, "sleep", slept.append)
    assert child_reap._drain(r, 1.0) is None
    assert slept == []


def test_none_fd_sleeps_wait_and_returns_none(monkeypatch):
    slept = []
    monkeypatch.setattr(child_reap.time, "sleep", slept.append)
    assert child_reap._drain(None, 0.25) is None
    assert slept == [0.25]


def test_other_exceptions_propagate(pipe, monkeypatch):
    r, w = pipe
    os.write(w, b"x")

    def boom(fd, n):
        raise RuntimeError("boom")

    monkeypatch.setattr(child_reap.os, "read", boom)
    with pytest.raises(RuntimeError):
        child_reap._drain(r, 1.0)
