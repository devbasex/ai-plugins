"""中継のテストに共通する補助。"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import Any, Callable, Optional

import pytest
from ndf.adapters import cli_floor
from ndf.contracts import limits
from ndf.domains.relay import account_effective, accounts, made_files, wrapper, wrapper_launch
from relay_children import Patrol
from relay_hub_fakes import hub_context


@pytest.fixture(autouse=True)
def installed_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    """テストを流す機械に claude が無くても古くても、子の起動の引数（`--autocompact`）が変わらないよう、下限以上の claude が入っていることにする（#7023）。"""
    monkeypatch.setattr(cli_floor, "meets", lambda *a, **k: True)


def _hold_lock(path: Path) -> int:
    """親の保存先を作って錠のファイルを開き、排他を持つ。閉じるのは呼んだ側。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


@pytest.fixture
def hold_lock() -> Callable[[Path], int]:
    """錠を持つ関数（ラッパーやリレーハブの代わりに錠を持つ）。"""
    return _hold_lock


class HeldWrites:
    """取得が通した認証の書き込みを溜めておき、一覧が保存待ち（`FetchGate.wait_started`）に入ったときに進める差し替え。

    本物では、取得は別のスレッドで書き込みを続け、一覧は保存待ちの間にその終わりを待つ。テストは本物のスレッドと時間を使わずに
    1 本の流れで進めるので、`hold` で差し替えた書き込みと、書き込みの終わり（`end_write`）を溜め、保存待ちに入った時点で順に走らせる。
    保存待ちを飛ばす実装では、書き込みが行われずに残る。溜めた処理を進めた後も待ちの条件（通した書き込みがすべて終わった）が
    成り立たなければ、本物の条件変数で止まらずに、その場でテストを失敗させる（同じ 1 本の流れには書き込みの数を減らすスレッドが無い）。
    `waits` は保存待ちに入った回数、`on_wait` は保存待ちに入った直後（溜めた書き込みを進める前）に呼ぶ関数である。
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.held: list[Callable[[], Any]] = []
        self.waits = 0
        self.on_wait: Optional[Callable[[], None]] = None
        real_end, real_wait = accounts.FetchGate.end_write, accounts.FetchGate.wait_started

        def wait_started(gate: accounts.FetchGate) -> None:
            self.waits += 1
            if self.on_wait is not None:
                self.on_wait()
            while self.held:
                self.held.pop(0)()

            def wait_for(predicate: Callable[[], bool], timeout: Optional[float] = None) -> bool:
                if not predicate():
                    pytest.fail("保存待ちの条件が成り立たない（通した書き込みの end_write が呼ばれていない）")
                return True

            gate._cv.wait_for = wait_for  # type: ignore[method-assign]
            real_wait(gate)

        monkeypatch.setattr(accounts.FetchGate, "end_write", lambda gate: self.held.append(lambda: real_end(gate)))
        monkeypatch.setattr(accounts.FetchGate, "wait_started", wait_started)

    def hold(self, owner: object, name: str, result: Any) -> None:
        """`owner` の関数 `name` の呼び出しを溜め、すぐに `result` を返す（書き込みは保存待ちに入ってから行う）。"""
        real = getattr(owner, name)

        def held(*args: Any, **kwargs: Any) -> Any:
            self.held.append(lambda: real(*args, **kwargs))
            return result

        self._monkeypatch.setattr(owner, name, held)


@pytest.fixture
def held_writes(monkeypatch) -> HeldWrites:
    """認証の書き込みを、一覧が保存待ちに入るまで溜めておく差し替え（`HeldWrites`）。"""
    return HeldWrites(monkeypatch)


@pytest.fixture(autouse=True)
def close_owned(monkeypatch):
    """テストで `key_target` が作った `Owned`（開いた記述子）を、テストの終わりに必ず閉じる（アサーションが失敗しても）。"""
    made: list[made_files.Owned] = []
    real = made_files.Owned.__init__

    def keep(self, dir_fd, files):
        real(self, dir_fd, files)
        made.append(self)

    monkeypatch.setattr(made_files.Owned, "__init__", keep)
    yield
    for owned in made:
        owned.close()


@pytest.fixture(autouse=True)
def no_managed_settings(tmp_path, monkeypatch):
    """管理の設定の保存先を一時ディレクトリへ替える（手元と CI の /etc の管理の設定で起動の前の確かめを落とさない）。"""
    etc = tmp_path / "etc" / "claude-code"
    monkeypatch.setattr(account_effective, "MANAGED_FILES", (etc / "managed-settings.json",))
    monkeypatch.setattr(account_effective, "MANAGED_DIR", etc / "managed-settings.d")


@pytest.fixture(autouse=True)
def no_rewake_versions(monkeypatch):
    """起床の hook を登録するバージョンの一覧を空にし、子の claude のバージョンを分からなくする（手元の claude のバージョンで
    起動の引数を変えない。一覧に無いバージョンにも計画の見張りの登録を渡すので、バージョンも消す。#6506）。

    一覧とバージョンを使うテストは、自分で差し替える（`test_relay_wrapper_rewake.py` の `gate`）。"""
    real = limits.texts
    monkeypatch.setattr(limits, "texts", lambda name, *keys: () if name == "cache.rewake" else real(name, *keys))
    monkeypatch.setattr(wrapper_launch, "recorded_version", lambda exe, env, cwd: None)


@pytest.fixture
def patrol(tmp_path, monkeypatch):
    """見回りを 1 回ずつ打つラッパーを作る関数（`Patrol` の引数を渡す）。"""
    made: list[Patrol] = []
    monkeypatch.setattr(wrapper.observe, "context_tokens", lambda path, size: made[-1].tokens if made else 0)

    def make(**changes) -> Patrol:
        made.append(Patrol(tmp_path, **changes))
        return made[-1]

    yield make
    for p in made:
        for child in p.spawn.made + p.spawn.children:
            child.close()


@pytest.fixture
def ctx(tmp_path, hold_lock):
    """偽の tmux と時計で動くリレーハブの文脈（test_relay_hub.py・test_relay_hub_versions.py が使う）。"""
    c = hub_context(tmp_path, hold_lock)
    yield c
    c.tmux.close()
