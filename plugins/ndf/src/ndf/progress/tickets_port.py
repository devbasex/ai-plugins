"""progress がチケット（Redmine）を読み書きする口（#5418）。

`progress` は `domains` を読めないので、チケットの読み書きはこのモジュールの `tickets()` が返す口だけを通す。実装は `ndf.domains.tickets.progress_port` で、
一番上のエントリポイント（`ndf/__main__.py`）が `set_tickets` で差し込む。管理先が `github` の経路は、この口を呼ばない。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import result
from ndf.core import places, tracker
from ndf.core.issue_body import Rewritten, TicketIO
from ndf.core.tracker import ConfigError, CopyUnavailable, WriteError, WriteResult


class TicketsMissing(Exception):
    """Redmine の読み書きの部品が差し込まれていない。"""


# チケットの読み書きが止まるときの例外
FAILURES = (TicketsMissing, RedmineError, WriteError, CopyUnavailable, ConfigError)
# もう一度実行すれば通りうる Redmine の失敗の種類
_PASSING = (Kind.connect, Kind.timeout, Kind.server)


class Tickets(Protocol):
    """差し込む実装の形（どの関数も、メインディレクトリだけを受けて文脈を作る）。"""

    def ticket_io(self, main: Path) -> TicketIO: ...

    def ensure_copies(self, main: Path, numbers: Collection[int], since: datetime) -> None: ...

    def note(self, main: Path, number: int, kind: str, text: str, origin: str) -> WriteResult: ...

    def acceptance_bodies(self, main: Path, issues: Sequence[int]) -> dict[int, str]: ...

    def flush_pending(self, main: Path, issue: int) -> Rewritten: ...


_held: dict[str, Any] = {}


def set_tickets(impl: Optional[Any]) -> None:
    """実装を差し込む（起動時に 1 回）。None は差し込みを外す。"""
    _held["impl"] = impl


def tickets() -> Tickets:
    """差し込まれた実装。無ければ `TicketsMissing`（工程のコマンドは、手を進める前にも呼んで確かめる）。"""
    impl: Optional[Tickets] = _held.get("impl")
    if impl is None:
        raise TicketsMissing("Redmine の読み書きの部品が差し込まれていない（`ndf` のコマンドから実行する）")
    return impl


def stop_kind(exc: Exception) -> str:
    """チケットの読み書きの失敗の停止理由。もう一度実行すれば通りうるもの（不達・無応答・5xx）は transient、ほかは invalid。"""
    return "transient" if isinstance(exc, RedmineError) and exc.kind in _PASSING else "invalid"


def copies(tool: str, inputs: Mapping[str, Any], cwd: Path, since: Optional[datetime]) -> Optional[dict[str, Any]]:
    """子を起動する前に、工程の入力の Issue のコピーをそろえる。そろわなければ止まった結果。`since` は工程に入った時刻。"""
    main = tracker.redmine_main(cwd)
    issues = inputs["issues"] if "issues" in inputs else ()
    if main is None or not issues:
        return None
    try:
        tickets().ensure_copies(main, [int(n) for n in issues], since if since is not None else datetime.now(UTC))
    except (*FAILURES, places.PlaceError) as exc:
        return result.stopped(tool, stop_kind(exc), f"対象のチケットを読めない: {exc}")
    return None
