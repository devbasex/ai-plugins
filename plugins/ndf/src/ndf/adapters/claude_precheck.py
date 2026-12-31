"""`claude -p` の起動の直前の確かめ（#1959。`claude.py` から分けた）。

スロットを取った後、子を起動する直前に、中継の確かめ直し（`recheck`）・CLI の下限（`claude --version`）の順に確かめる。
止めたときは、止めた確かめ（`Check`）と理由の 1 行を返す。
回答（`claude.ClaudeReply`）と失敗の理由（`claude.Failure`）への直しは呼び手の `claude` が持つ（このモジュールは
`claude` を読まない。読むと import の輪になる）。
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Callable, Mapping, NamedTuple, Optional, Protocol, Sequence

from ndf.adapters import cli_floor


class Check(StrEnum):
    """起動を止めた確かめ。"""

    RECHECK = "recheck"  # 中継の確かめ直し（`AccountRun.recheck`）
    FLOOR = "floor"  # CLI の下限（`cli_floor.require`）


class Stop(NamedTuple):
    """起動を止めた確かめと、理由の 1 行。"""

    check: Check
    detail: str


class PrecheckRun(Protocol):
    """確かめる起動（`claude.AccountRun` が満たす）。"""

    @property
    def argv(self) -> Sequence[str]: ...

    @property
    def env(self) -> Mapping[str, str]: ...

    @property
    def recheck(self) -> Optional[Callable[[], Optional[str]]]: ...


class PrecheckOptions(Protocol):
    """確かめの選び方（`claude.LaunchOptions` が満たす）。"""

    @property
    def cli_floor(self) -> bool: ...


def require_claude(run: PrecheckRun, cwd: Optional[Path], check: bool) -> Optional[Stop]:
    """CLI の下限を確かめる。古ければ `Check.FLOOR` の `Stop`、下限を満たすか `check` が偽（確かめない）なら None。"""
    try:
        if check:
            cli_floor.require("claude", run.argv[0], run.env, cwd)
    except cli_floor.TooOld as exc:
        return Stop(Check.FLOOR, str(exc))
    return None


def precheck_claude(run: PrecheckRun, cwd: Optional[Path], options: PrecheckOptions) -> Optional[Stop]:
    """起動の直前の確かめ。`run.recheck` が 1 行を返せば `Check.RECHECK`、次に CLI の下限（`require_claude`）。すべて通れば None。"""
    refused = run.recheck() if run.recheck is not None else None
    if refused is not None:
        return Stop(Check.RECHECK, refused)
    return require_claude(run, cwd, options.cli_floor)
