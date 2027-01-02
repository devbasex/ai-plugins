"""テストのスロットの待ちのマーカーを読む 3 つの関数の、今の振る舞いを固定する（#8161）。

オーナーの落ちたマーカーと、`ndf run` から読む経路は `tests/domains/run/test_run_test_slot.py` が確かめる。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.testing import wait_marks


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """マーカーが読む時刻。`now` を書き換えて進める。"""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(wait_marks, "time", SimpleNamespace(time=lambda: clock.now))
    return clock


def test_folder_without_marks_has_no_waiting_and_no_running(tmp_path: Path):
    assert wait_marks.paused_seconds(tmp_path) == 0.0
    assert wait_marks.waiting_since(tmp_path) is None
    assert not wait_marks.has_running(tmp_path)


def test_paused_seconds_adds_finished_waits_and_the_wait_in_progress(tmp_path: Path, clock: SimpleNamespace):
    env = {wait_marks.ENV: str(tmp_path)}
    with wait_marks.marking(env) as finished, wait_marks.marking(env):
        finished.done(30)
        clock.now = 105.0

        assert wait_marks.paused_seconds(tmp_path) == 35.0
        assert wait_marks.paused_seconds(tmp_path, now=110.0) == 40.0


def test_waiting_since_is_the_earliest_start_among_those_still_waiting(tmp_path: Path, clock: SimpleNamespace):
    env = {wait_marks.ENV: str(tmp_path)}
    with wait_marks.marking(env) as first:
        clock.now = 200.0
        with wait_marks.marking(env):
            clock.now = 300.0
            with wait_marks.marking(env):
                assert wait_marks.waiting_since(tmp_path) == 100.0
                first.done(0)
                assert wait_marks.waiting_since(tmp_path) == 200.0


def test_has_running_only_between_the_end_of_the_wait_and_the_end_of_the_run(tmp_path: Path):
    with wait_marks.marking({wait_marks.ENV: str(tmp_path)}) as mark:
        assert not wait_marks.has_running(tmp_path)
        mark.done(0)
        assert wait_marks.has_running(tmp_path)
    assert not wait_marks.has_running(tmp_path)
