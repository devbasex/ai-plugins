"""共用のストアの失敗（`testenv_store.StoreError`）を `testenv.TestenvError` へ包み直す振る舞い（`shared_store`・`_check_store`・`_drop_data`）を、差し替えたストアの関数で確かめる。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ndf.domains.worktree import testenv, testenv_store

STORE = object()


class _Book:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def rows(self) -> list[dict[str, Any]]:
        return self._rows


def _target(rows: list[dict[str, Any]] | None = None) -> Any:
    return SimpleNamespace(section={"shared_store": {}}, main_dir=Path("/tmp/main-repo"), shell=object(), book=_Book(rows or []))


def _raise(exc: BaseException) -> Any:
    def fn(*_a: Any, **_k: Any) -> Any:
        raise exc

    return fn


def test_shared_store_returns_the_parsed_store_and_passes_the_main_dir_name(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[Any, str]] = []
    monkeypatch.setattr(testenv_store, "parse", lambda section, name: seen.append((section, name)) or STORE)
    t = _target()
    assert testenv.shared_store(t) is STORE
    assert seen == [(t.section, "main-repo")]


def test_shared_store_returns_none_without_a_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(testenv_store, "parse", lambda *_: None)
    assert testenv.shared_store(_target()) is None


def test_shared_store_wraps_store_error_with_the_same_message_and_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    err = testenv_store.StoreError("shared_store.project が不正")
    monkeypatch.setattr(testenv_store, "parse", _raise(err))
    with pytest.raises(testenv.TestenvError) as info:
        testenv.shared_store(_target())
    assert type(info.value) is testenv.TestenvError
    assert str(info.value) == "shared_store.project が不正"
    assert info.value.__cause__ is err


def test_shared_store_does_not_wrap_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(testenv_store, "parse", _raise(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        testenv.shared_store(_target())


def test_check_store_skips_ensure_running_without_a_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(testenv_store, "parse", lambda *_: None)
    monkeypatch.setattr(testenv_store, "ensure_running", _raise(AssertionError("呼ばれない")))
    assert testenv._check_store(_target(), "env-a") is None


def test_check_store_calls_ensure_running_with_store_shell_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(testenv_store, "parse", lambda *_: STORE)
    monkeypatch.setattr(testenv_store, "ensure_running", lambda *a: calls.append(a))
    t = _target()
    assert testenv._check_store(t, "env-a") is None
    assert calls == [(STORE, t.shell, "env-a")]


def test_check_store_wraps_ensure_running_error_with_the_same_message_and_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    err = testenv_store.StoreError("共用のストアが動いていない")
    monkeypatch.setattr(testenv_store, "parse", lambda *_: STORE)
    monkeypatch.setattr(testenv_store, "ensure_running", _raise(err))
    with pytest.raises(testenv.TestenvError) as info:
        testenv._check_store(_target(), "env-a")
    assert type(info.value) is testenv.TestenvError
    assert str(info.value) == "共用のストアが動いていない"
    assert info.value.__cause__ is err


def test_check_store_wraps_a_parse_error_before_ensure_running(monkeypatch: pytest.MonkeyPatch) -> None:
    err = testenv_store.StoreError("設定の誤り")
    monkeypatch.setattr(testenv_store, "parse", _raise(err))
    monkeypatch.setattr(testenv_store, "ensure_running", _raise(AssertionError("呼ばれない")))
    with pytest.raises(testenv.TestenvError) as info:
        testenv._check_store(_target(), "env-a")
    assert str(info.value) == "設定の誤り" and info.value.__cause__ is err


def test_check_store_does_not_wrap_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(testenv_store, "parse", lambda *_: STORE)
    monkeypatch.setattr(testenv_store, "ensure_running", _raise(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        testenv._check_store(_target(), "env-a")


ROW = {"worktree": "/wt/a", "environment": "env-a", "store_prefix": "p_a"}


def test_drop_data_calls_drop_prefix_with_the_row_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(testenv_store, "parse", lambda *_: STORE)
    monkeypatch.setattr(testenv_store, "drop_prefix", lambda *a: calls.append(a))
    t = _target([ROW])
    assert testenv._drop_data(t, ROW) is None
    assert calls == [(STORE, t.main_dir, t.shell, "p_a")]


@pytest.mark.parametrize("store, row", [(None, ROW), (STORE, {**ROW, "store_prefix": None})])
def test_drop_data_skips_without_a_store_or_a_prefix(monkeypatch: pytest.MonkeyPatch, store: Any, row: dict[str, Any]) -> None:
    monkeypatch.setattr(testenv_store, "parse", lambda *_: store)
    monkeypatch.setattr(testenv_store, "drop_prefix", _raise(AssertionError("呼ばれない")))
    assert testenv._drop_data(_target([row]), row) is None


def test_drop_data_wraps_drop_error_with_the_not_released_suffix_and_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    err = testenv_store.StoreError("消せない")
    monkeypatch.setattr(testenv_store, "parse", lambda *_: STORE)
    monkeypatch.setattr(testenv_store, "drop_prefix", _raise(err))
    with pytest.raises(testenv.TestenvError) as info:
        testenv._drop_data(_target([ROW]), ROW)
    assert type(info.value) is testenv.TestenvError
    assert str(info.value) == "消せない。スロットは解放していない: env-a"
    assert info.value.__cause__ is err


def test_drop_data_wraps_a_parse_error_without_the_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    err = testenv_store.StoreError("設定の誤り")
    monkeypatch.setattr(testenv_store, "parse", _raise(err))
    monkeypatch.setattr(testenv_store, "drop_prefix", _raise(AssertionError("呼ばれない")))
    with pytest.raises(testenv.TestenvError) as info:
        testenv._drop_data(_target([ROW]), ROW)
    assert str(info.value) == "設定の誤り" and info.value.__cause__ is err


def test_drop_data_does_not_wrap_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(testenv_store, "parse", lambda *_: STORE)
    monkeypatch.setattr(testenv_store, "drop_prefix", _raise(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        testenv._drop_data(_target([ROW]), ROW)
