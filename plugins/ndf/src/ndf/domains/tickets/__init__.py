"""Redmine のチケットの読み書き（#5418）。

文脈は `context.py`、読み取りとコピーは `read.py`、書き込みと読み直しは `write.py`。`ticket_io` は、本文の保存先
（`core/issue_body.RedmineBodies`）へ渡す口を作る。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ndf.adapters.redmine import RedmineError
from ndf.core import issue_body, tracker
from ndf.domains.tickets import read, write
from ndf.domains.tickets.context import TicketsContext, context_of

__all__ = ["FAILURES", "TicketsContext", "context_of", "io_of", "ticket_io"]

# チケットの読み書きが止まるときの例外（呼び出し側が、その 1 件の失敗として結果に出す）
FAILURES = (RedmineError, tracker.WriteError, tracker.CopyUnavailable, tracker.ConfigError)


@dataclass(frozen=True)
class _ContextIO:
    """`issue_body.TicketIO` の実装。1 つの文脈で `read.ticket` と `write.update_body` を呼ぶ。"""

    ctx: TicketsContext

    def ticket(self, number: int) -> tracker.Ticket:
        return read.ticket(self.ctx, number)

    def update_body(self, number: int, description: str, read: tracker.Ticket) -> tracker.WriteResult:
        return write.update_body(self.ctx, number, description, read)


def io_of(ctx: TicketsContext) -> issue_body.TicketIO:
    """文脈 `ctx` で読み書きする、チケットの読み書きの口。"""
    return _ContextIO(ctx)


def ticket_io(main: Path) -> issue_body.TicketIO:
    """メインディレクトリと、呼んだプロセスの作業ディレクトリ・環境変数から作る、チケットの読み書きの口。"""
    return io_of(context_of(main))
