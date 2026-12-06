"""読めない起動引数のプロセスを外すかの判定（`procinfo._blind_start` とその下の `_started`・`_still_same`）の例外の振り分け（I-005 の前）。

終わったプロセス（NoSuchProcess と、その子の ZombieProcess）は None、ほかの psutil.Error と OSError は `_Unreadable`（元の例外を `__cause__` に持つ）。
"""

from __future__ import annotations

import psutil
import pytest

from ndf.domains.relay import procinfo
from proc_fakes import MY_UID, fake_mac

OTHER_UID = 2000

ENDED = [psutil.NoSuchProcess, psutil.ZombieProcess]
UNREADABLE = [psutil.AccessDenied, psutil.Error, OSError, PermissionError]


@pytest.fixture
def mac(monkeypatch):
    return fake_mac(monkeypatch)


def _raise_unreadable_from(fn, p, error):
    with pytest.raises(procinfo._Unreadable) as info:
        fn(p)
    cause = info.value.__cause__
    assert isinstance(cause, error)
    return info


# --- _started ---------------------------------------------------------------------------------------


def test_i005_started_rounds_the_create_time(mac):
    assert procinfo._started(mac(11, create_time=100.126)) == 100.13


@pytest.mark.parametrize("error", ENDED)
def test_i005_started_is_none_when_the_process_ended(mac, error):
    assert procinfo._started(mac(11, create_time=error)) is None


@pytest.mark.parametrize("error", UNREADABLE)
def test_i005_started_raises_unreadable_from_the_error(mac, error):
    _raise_unreadable_from(procinfo._started, mac(11, create_time=error), error)


# --- _still_same ------------------------------------------------------------------------------------


def test_i005_still_same_is_true_for_the_same_process(mac):
    assert procinfo._still_same(mac(11)) is True


def test_i005_still_same_is_false_when_the_pid_points_to_another_process(mac):
    p = mac(11)
    mac(11)  # 同じ pid が別のプロセスへ
    assert procinfo._still_same(p) is False


@pytest.mark.parametrize("error", ENDED)
def test_i005_still_same_is_none_when_the_process_ended(mac, monkeypatch, error):
    p = mac(11)

    def process(pid=None):
        raise error(pid)

    monkeypatch.setattr(procinfo.psutil, "Process", process)
    assert procinfo._still_same(p) is None


@pytest.mark.parametrize("error", UNREADABLE)
def test_i005_still_same_raises_unreadable_from_the_error(mac, monkeypatch, error):
    p = mac(11)

    def process(pid=None):
        raise error(pid) if issubclass(error, psutil.Error) and error is not psutil.Error else error()

    monkeypatch.setattr(procinfo.psutil, "Process", process)
    _raise_unreadable_from(procinfo._still_same, p, error)


# --- _blind_start -----------------------------------------------------------------------------------


def test_i005_blind_start_returns_the_rounded_start_of_another_uid_on_macos(mac):
    assert procinfo._blind_start(mac(11, uid=OTHER_UID, create_time=100.004)) == 100.0


@pytest.mark.parametrize("error", ENDED)
def test_i005_blind_start_is_none_when_the_process_ended_while_reading_its_owner(mac, error):
    assert procinfo._blind_start(mac(11, uid=error)) is None


@pytest.mark.parametrize("error", UNREADABLE)
def test_i005_blind_start_raises_unreadable_from_the_owner_error(mac, error):
    _raise_unreadable_from(procinfo._blind_start, mac(11, uid=error), error)


@pytest.mark.parametrize("error", ENDED)
def test_i005_blind_start_is_none_when_the_process_ended_before_its_start_time(mac, error):
    assert procinfo._blind_start(mac(11, uid=OTHER_UID, create_time=error)) is None


@pytest.mark.parametrize("error", UNREADABLE)
def test_i005_blind_start_raises_unreadable_from_the_start_time_error(mac, error):
    _raise_unreadable_from(procinfo._blind_start, mac(11, uid=OTHER_UID, create_time=error), error)


@pytest.mark.parametrize("error", ENDED)
def test_i005_blind_start_is_none_when_the_process_ended_before_the_identity_check(mac, monkeypatch, error):
    def process(pid=None):
        raise error(pid)

    def end():
        monkeypatch.setattr(procinfo.psutil, "Process", process)  # 開始時刻を読んだ後に終わる
        return 100.0

    assert procinfo._blind_start(mac(11, uid=OTHER_UID, create_time=end)) is None


@pytest.mark.parametrize("error", UNREADABLE)
def test_i005_blind_start_raises_unreadable_from_the_identity_check_error(mac, monkeypatch, error):
    p = mac(11, uid=OTHER_UID, create_time=100.0)

    def process(pid=None):
        raise error(pid) if issubclass(error, psutil.Error) and error is not psutil.Error else error()

    monkeypatch.setattr(procinfo.psutil, "Process", process)
    _raise_unreadable_from(procinfo._blind_start, p, error)


def test_i005_blind_start_raises_unreadable_without_cause_when_the_pid_was_reused(mac):
    def reuse():
        mac(11, uid=OTHER_UID, create_time=300.0)
        return 100.0

    with pytest.raises(procinfo._Unreadable) as info:
        procinfo._blind_start(mac(11, uid=OTHER_UID, create_time=reuse))
    assert info.value.__cause__ is None


@pytest.mark.parametrize("ids", [{"uid": MY_UID}, {"uid": OTHER_UID, "euid": MY_UID}, {"uid": OTHER_UID, "suid": MY_UID}])
def test_i005_blind_start_raises_unreadable_without_cause_for_my_uid(mac, ids):
    with pytest.raises(procinfo._Unreadable) as info:
        procinfo._blind_start(mac(11, **ids))
    assert info.value.__cause__ is None


def test_i005_blind_start_raises_unreadable_without_cause_off_macos(mac, monkeypatch):
    monkeypatch.setattr(procinfo.sys, "platform", "linux")
    with pytest.raises(procinfo._Unreadable) as info:
        procinfo._blind_start(mac(11, uid=OTHER_UID))
    assert info.value.__cause__ is None
