"""使用率の取得の停止と GET の開始と更新の予約と認証の書き込みの排他（`accounts.FetchGate`。#5215 の決定 6）。

`accounts` の行数の上限（1,000 行）のため分けた。`accounts` が同じ名前で引く。
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional


class FetchGate:
    """停止と GET の開始と更新の予約と認証の書き込みの排他。`close` の後は GET も更新も始めない。

    ラッパーは期限を渡さずに 1 つ持つ。一覧と最初のセグメントの取得（`fetch_fresh_all`）は単調時計の期限を 2 つ渡す
    （#5215 の決定 6）。`get_until` の後は GET を、`refresh_until` の後は更新の予約・POST の開始・保留の書き戻し・
    `needs_relogin` の記録（`begin_write`）を始めない。判定は呼ばれたその場で時計を見て行う。`halt` は 2 つの期限を今へ縮める。
    """

    def __init__(
        self,
        get_until: Optional[float] = None,
        refresh_until: Optional[float] = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cv = threading.Condition()
        self._closed = False
        self._gets = 0
        self._refreshes = 0
        self._writes = 0
        self._get_until = get_until
        self._refresh_until = refresh_until
        self.monotonic = monotonic
        self.bounded = get_until is not None or refresh_until is not None

    def _before(self, until: Optional[float]) -> bool:
        return until is None or self.monotonic() < until

    def _enter(self, attr: str, until_attr: str) -> bool:
        """期限の読み取り（`until_attr` の属性）と開始の判定を同じロックの中で行う（`halt` が縮めた期限を見落とさない）。"""
        with self._cv:
            if self._closed or not self._before(getattr(self, until_attr)):
                return False
            setattr(self, attr, getattr(self, attr) + 1)
            return True

    def _leave(self, attr: str) -> None:
        with self._cv:
            setattr(self, attr, getattr(self, attr) - 1)
            self._cv.notify_all()

    def start_get(self) -> bool:
        return self._enter("_gets", "_get_until")

    def may_get(self) -> bool:
        """`start_get` と同じ判定を、送信中の GET の数を変えずに返す。"""
        with self._cv:
            return not self._closed and self._before(self._get_until)

    def end_get(self) -> None:
        self._leave("_gets")

    def begin_refresh(self) -> bool:
        return self._enter("_refreshes", "_refresh_until")

    def end_refresh(self) -> None:
        self._leave("_refreshes")

    def begin_write(self) -> bool:
        """認証の書き込み（更新の POST・保留の書き戻し・`needs_relogin` の記録）を始めてよいか。通せば `wait_started` が待つ数に入れる。

        `close` は見ない（ラッパーの `close` は予約済みの更新の終わりを待つので、予約の後の POST は今どおり送る）。
        """
        with self._cv:
            if not self._before(self._refresh_until):
                return False
            self._writes += 1
            return True

    def end_write(self) -> None:
        self._leave("_writes")

    def halt(self) -> None:
        """2 つの期限を今へ縮める（利用者の中断）。送信中の GET も予約も書き込みも待たない。"""
        with self._cv:
            now = self.monotonic()
            self._get_until = now if self._get_until is None else min(self._get_until, now)
            self._refresh_until = now if self._refresh_until is None else min(self._refresh_until, now)
            self._cv.notify_all()

    def lock_wait(self, refresh: bool) -> Optional[float]:
        """登録の排他を待つ上限の秒数。期限が無ければ None（`claude-accounts.lock` まで待つ）。"""
        if not self.bounded:
            return None
        with self._cv:
            until = self._refresh_until if refresh else self._get_until
        return None if until is None else max(0.0, until - self.monotonic())

    def wait_started(self) -> None:
        """`begin_write` が通した書き込みがすべて終わるまで待つ（送信中の GET と、予約だけの更新は待たない）。"""
        with self._cv:
            self._cv.wait_for(lambda: self._writes == 0)

    def close(self) -> None:
        """閉じたことを記録し、送信中の GET と更新の予約がどちらも 0 になるまで待つ（どちらの往復も期限を持つ）。"""
        with self._cv:
            self._closed = True
            self._cv.wait_for(lambda: self._gets == 0 and self._refreshes == 0)
