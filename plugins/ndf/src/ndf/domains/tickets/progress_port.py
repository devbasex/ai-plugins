"""progress の口（`ndf.progress.tickets_port`）へ差し込む、チケットの読み書きの実装（#5418）。

文脈は `cwd` を渡さずに作る。検査するworktreeの根は、`ndf` を打ったプロセスの作業ディレクトリから決まる。
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from pathlib import Path

from ndf.core import issue_body
from ndf.core.tracker import CopyUnavailable, WriteResult
from ndf.domains import tickets
from ndf.domains.tickets import read, write


class ProgressTickets:
    """`tickets_port.Tickets` の実装。"""

    def ticket_io(self, main: Path) -> issue_body.TicketIO:
        return tickets.ticket_io(main)

    def ensure_copies(self, main: Path, numbers: Collection[int], since: datetime) -> None:
        read.ensure_copies(tickets.context_of(main), numbers, since)

    def note(self, main: Path, number: int, kind: str, text: str, origin: str) -> WriteResult:
        return write.note(tickets.context_of(main), number, kind, text, origin)

    def acceptance_bodies(self, main: Path, issues: Sequence[int]) -> dict[int, str]:
        # `loop/acceptance` はこの確認でだけ使うので、起動のたびには読み込まない
        from ndf.domains.loop import acceptance
        from ndf.domains.loop.acceptance_decide import AcceptanceError

        try:
            return acceptance.read_bodies(main, issues)
        except AcceptanceError as exc:  # Redmine に無いチケット。progress は loop の例外を読めない
            raise CopyUnavailable(str(exc)) from None

    def flush_pending(self, main: Path, issue: int) -> issue_body.Rewritten:
        from ndf.domains.loop import acceptance

        return acceptance.flush_pending(main, issue)
