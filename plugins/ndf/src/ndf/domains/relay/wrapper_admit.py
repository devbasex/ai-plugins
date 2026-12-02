"""対話セッションを中継するラッパーの排他と起動前の判定。"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from ndf.domains.relay import registry, signals, stop_signal
from ndf.domains.relay.wrapper_launch import STOP_REASON, Ended

STARTING_REASON = "錠を取った。バージョンの混ざりを確かめる"


@contextmanager
def open_wrapper(
    state_dir: Path,
    name: str,
    version: str,
    environ: Mapping[str, str],
    write_state: Callable[[str, str], None],
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Ended | None]:
    """ラッパーの錠を持つ。起動できないときは理由を返す。"""
    directory = registry.wrapper_dir(state_dir, name)
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
    except OSError as exc:
        yield Ended("precondition", f"中継の保存先（{directory}）を自分だけが読める 0700 のディレクトリにできない（{exc}）")
        return
    with signals.held(directory / registry.LOCK_FILE, 0) as got:
        if not got:
            yield Ended("refused", f"{name} のラッパーは既に動いている")
            return
        # 前の停止は消し、今の停止が届く間は起動成功と報告しない。
        stop_signal.drop_stop(directory)
        write_state(registry.STARTING, STARTING_REASON)
        _, mix = registry.checked_mix(state_dir, environ, version, name, clock, time.sleep)
        if not mix.ok:
            write_state("stopped", mix.reason)
            yield Ended("precondition", mix.reason)
            return
        if stop_signal.has_stop(directory):
            stop_signal.drop_stop(directory)
            write_state("stopped", STOP_REASON)
            yield Ended("", STOP_REASON)
            return
        yield None
