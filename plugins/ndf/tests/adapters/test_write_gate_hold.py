"""`WriteGate.hold` と `async_hold` の出口の振る舞いを同期・非同期で揃えて固定する（I-005 の前）。

- 文脈の中だけ `send_lock()` が送信のロックを取った結果を返し、出口（正常・例外・`Unsent`）で入る前の値へ戻す
- `Unsent` は同じ例外のまま外へ出し、予約を取り消して（`withdraw`）送信のロックを放す。送り終えた時刻は記録しない
- ほかの出口（正常・`Unsent` 以外の例外）は送り終えた時刻を記録して（`sent`）送信のロックを放す
- 非同期のクリーンアップは専用のスレッド（`_FINISHER`）で進む

偽の時計と記録の読み書きは `test_write_gate` のものを使う。
"""

from __future__ import annotations

import asyncio
from typing import Optional

import httpx
import pytest

from ndf.adapters import outward, write_gate
from ndf.adapters.write_gate import CONTENT, WRITE

from . import test_write_gate as base
from .test_write_gate import NOW, W, _Executor, _send_lock_is_free, _settled, record, seed

# 時計・記録の保存先・順番の fixture は `test_write_gate` のものを共用する（この名前に結んだ fixture を pytest が使う）
clock, path, gate, failing_lock = base.clock, base.path, base.gate, base.failing_lock


class _Boom(Exception):
    pass


def _spy_exits(gate, monkeypatch) -> list[str]:
    """`sent` と `withdraw` の呼ばれた順を返す一覧（中身は本物を呼ぶ）。"""
    calls: list[str] = []
    for name in ("sent", "withdraw"):
        real = getattr(gate, name)

        def spy(*args, _real=real, _name=name, **kwargs):
            calls.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(gate, name, spy)
    return calls


class _Seen:
    """順番の文脈の中と出口の後に読んだ `send_lock()` と、文脈から出た例外。出口の後は同じ文脈（非同期ならループの中）で読む。"""

    inside: object = "未読"
    after: object = "未読"
    raised: Optional[BaseException] = None


def _sync_body(gate, kind, raised=None, before=None) -> _Seen:
    seen = _Seen()
    token = write_gate._SEND_HELD.set(before)
    try:
        try:
            with gate.hold(kind):
                seen.inside = write_gate.send_lock()
                if raised is not None:
                    raise raised
        except BaseException as exc:  # noqa: BLE001 テスト: 出た例外をそのまま確かめる
            seen.raised = exc
        seen.after = write_gate.send_lock()
    finally:
        write_gate._SEND_HELD.reset(token)
    return seen


def _async_body(gate, kind, raised=None, before=None) -> _Seen:
    seen = _Seen()

    async def write() -> None:
        write_gate._SEND_HELD.set(before)
        try:
            async with gate.async_hold(kind):
                seen.inside = write_gate.send_lock()
                if raised is not None:
                    raise raised
        except BaseException as exc:  # noqa: BLE001 テスト: 出た例外をそのまま確かめる
            seen.raised = exc
        seen.after = write_gate.send_lock()

    asyncio.run(write())
    return seen


BODIES = [pytest.param(_sync_body, id="sync"), pytest.param(_async_body, id="async")]


def _unsent() -> write_gate.Unsent:
    return write_gate.Unsent(RuntimeError("断り"))


# send_lock の値の設定と戻し


@pytest.mark.parametrize("body", BODIES)
@pytest.mark.parametrize("raised", [None, _Boom, _unsent], ids=["ok", "error", "unsent"])
@pytest.mark.parametrize("before", [None, write_gate.SendLock(False, reason="外の順番")], ids=["outside", "nested"])
def test_send_lock_is_set_inside_and_returns_to_the_value_before_on_every_exit(gate, path, body, raised, before):
    # 出口は None へ書き換えるのでなく、入る前の値へ戻す（正常・例外・Unsent のどれでも）
    seed(path)
    error = None if raised is None else raised()

    seen = body(gate, WRITE, error, before)

    assert seen.raised is error
    assert seen.inside == write_gate.HELD
    assert seen.after is before
    assert _send_lock_is_free(path)


# Unsent の出口


@pytest.mark.parametrize("body", BODIES)
def test_unsent_is_reraised_as_is_and_withdraws_without_recording_the_send(gate, path, monkeypatch, body):
    seed(path)
    before = record(path)
    calls = _spy_exits(gate, monkeypatch)
    unsent = _unsent()

    seen = body(gate, WRITE, unsent)

    assert seen.raised is unsent and isinstance(seen.raised.cause, RuntimeError)
    assert calls == ["withdraw"]
    assert record(path)["sent_next"] == before["sent_next"]
    assert record(path)["next"] == before["next"]
    assert _send_lock_is_free(path)


@pytest.mark.parametrize("body", BODIES)
def test_unsent_content_write_leaves_the_window_list_untouched(gate, path, body):
    seed(path)

    seen = body(gate, CONTENT, _unsent())

    assert isinstance(seen.raised, write_gate.Unsent)
    assert record(path)["content"] == []
    assert record(path)["sent_next"] == 0.0


@pytest.mark.parametrize("body", BODIES)
def test_unsent_without_the_send_lock_still_withdraws(gate, path, monkeypatch, failing_lock, body):
    # 送信のロックを取れずに進んだ順番（I5）でも、Unsent は予約を取り消す（放すロックが無くても落ちない）
    failing_lock(write_gate.SEND_LOCK_FILE)
    seed(path)
    before = record(path)
    calls = _spy_exits(gate, monkeypatch)

    seen = body(gate, WRITE, _unsent())

    assert isinstance(seen.raised, write_gate.Unsent)
    assert not seen.inside.held and seen.after is None
    assert calls == ["withdraw"]
    assert record(path)["sent_next"] == 0.0
    assert record(path)["next"] == before["next"]


@pytest.mark.parametrize("body", BODIES)
def test_without_the_send_lock_the_turn_says_it_is_not_held_and_records_the_send(gate, path, monkeypatch, failing_lock, body):
    failing_lock(write_gate.SEND_LOCK_FILE)
    seed(path)
    calls = _spy_exits(gate, monkeypatch)

    seen = body(gate, WRITE)

    assert seen.raised is None
    assert not seen.inside.held and seen.after is None
    assert calls == ["sent"]
    assert record(path)["sent_next"] == pytest.approx(NOW + W)


# Unsent 以外の出口


@pytest.mark.parametrize("body", BODIES)
@pytest.mark.parametrize("raised", [None, _Boom], ids=["ok", "error"])
def test_other_exits_record_the_send_and_never_withdraw(gate, path, monkeypatch, body, raised):
    seed(path)
    calls = _spy_exits(gate, monkeypatch)
    error = None if raised is None else raised()

    seen = body(gate, WRITE, error)

    assert seen.raised is error
    assert calls == ["sent"]
    assert record(path)["sent_next"] == pytest.approx(NOW + W)
    assert _send_lock_is_free(path)


@pytest.mark.parametrize(
    ("body", "raised"),
    [
        pytest.param(_sync_body, KeyboardInterrupt, id="sync-interrupt"),
        pytest.param(_async_body, KeyboardInterrupt, id="async-interrupt"),
        pytest.param(_async_body, asyncio.CancelledError, id="async-cancelled"),
    ],
)
def test_a_base_exception_other_than_unsent_records_the_send(gate, path, monkeypatch, body, raised):
    seed(path)
    calls = _spy_exits(gate, monkeypatch)
    error = raised()

    seen = body(gate, WRITE, error)

    assert seen.raised is error and seen.after is None
    assert calls == ["sent"]
    assert record(path)["sent_next"] == pytest.approx(NOW + W)
    assert _send_lock_is_free(path)


# 非同期のクリーンアップの保存先


@pytest.mark.parametrize("raised", [None, _unsent], ids=["ok", "unsent"])
def test_async_cleanup_runs_once_on_the_finisher_while_the_default_pool_is_stuck(gate, path, monkeypatch, raised):
    # 送信のロックを待つ手順が既定のスレッドプールを埋めた状態（処理を進めない既定の実行器）でも、クリーンアップは専用のスレッドで 1 回進む
    default, finisher = _Executor(), _Executor()
    monkeypatch.setattr(write_gate, "_FINISHER", finisher)
    seed(path)
    before = record(path)
    error = None if raised is None else raised()
    ran: list[int] = []

    async def write() -> None:
        try:
            async with gate.async_hold(WRITE):
                default.frozen = True
                ran.append(len(finisher.ran))
                assert not _send_lock_is_free(path)
                if error is not None:
                    raise error
        except write_gate.Unsent as exc:
            assert exc is error

    async def main() -> bool:
        asyncio.get_running_loop().set_default_executor(default)
        task = asyncio.ensure_future(write())
        settled = await _settled(task)
        if not settled:  # クリーンアップが既定の実行器へ戻った退行。凍結を解いて終わらせ、待ち続けずに失敗にする
            default.frozen = False
            default.drain()
            await task
        return settled

    assert asyncio.run(main()), "クリーンアップが既定の実行器を待った"
    if error is None:
        assert record(path)["sent_next"] == pytest.approx(NOW + W)
    else:
        assert record(path)["sent_next"] == before["sent_next"] and record(path)["next"] == before["next"]
    assert default.pending == []
    assert len(finisher.ran) == ran[0] + 1
    assert _send_lock_is_free(path)


def test_async_unsent_cleanup_survives_a_cancelled_caller(gate, path, monkeypatch):
    # クリーンアップを投入した後に呼び出し元が取り消されても、投入済みの取り消しと放す処理は後で進む
    default, finisher = _Executor(), _Executor()
    monkeypatch.setattr(write_gate, "_FINISHER", finisher)
    seed(path)
    before = record(path)

    async def write() -> None:
        async with gate.async_hold(WRITE):
            finisher.frozen = True
            raise write_gate.Unsent(RuntimeError("断り"))

    async def main() -> None:
        asyncio.get_running_loop().set_default_executor(default)
        task = asyncio.ensure_future(write())
        for _ in range(50):
            if finisher.pending:
                break
            await asyncio.sleep(0)
        assert len(finisher.pending) == 1 and not _send_lock_is_free(path)
        task.cancel()
        for _ in range(50):
            if task.done():
                break
            await asyncio.sleep(0)
        assert task.done()
        finisher.drain()

    asyncio.run(main())

    assert _send_lock_is_free(path)
    assert record(path)["sent_next"] == before["sent_next"]
    assert record(path)["next"] == before["next"]


# 外へ書く直前の確かめ（#7019）


def _pass_sync(gate, request) -> None:
    with gate.acquire(request):
        pass


def _pass_async(gate, request) -> None:
    async def send() -> None:
        async with gate.async_acquire(request):
            pass

    asyncio.run(send())


@pytest.mark.parametrize("send", [_pass_sync, _pass_async])
def test_a_write_refused_by_the_outward_check_is_not_sent_and_withdraws(gate, path, monkeypatch, send):
    seed(path)
    calls = _spy_exits(gate, monkeypatch)
    merge = httpx.Request("PUT", "https://api.github.com/repos/o/r/pulls/1/merge")

    def refuse() -> None:
        raise _Boom("ロックを取り直された")

    with outward.checked_by(refuse):
        send(gate, httpx.Request("GET", "https://api.github.com/repos/o/r"))  # 読み取りは確かめない
        with pytest.raises(_Boom, match="取り直された"):
            send(gate, merge)

    assert calls == ["withdraw"]
    assert _send_lock_is_free(path)
    send(gate, merge)  # 確かめの外では送る
    assert calls == ["withdraw", "sent"]
