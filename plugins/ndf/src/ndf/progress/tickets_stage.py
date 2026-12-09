"""管理先が Redmine のときに、工程の手の前後で行うチケットの読み書き（#5418）。

`ndf.progress.run` の行数の上限のため分けた。どの関数も、管理先が Redmine でなければ何もしない。

- `write_back`: 前景のコマンド（API キーを持つプロセス）が、`## 進行`・手元の受け入れ条件の記録・振り返りを指す注記を書く
- `missing_pr`・`retro_gap`: 工程「振り返り」の、記録の PR と `retro_url` の確かめ
- `finished_wait`: 前景の `wait` が、バックグラウンドで完了したスプリントの記録と文書の片付けを引き継ぐ
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import redmine
from ndf.adapters.git import GitError
from ndf.core import places, tracker
from ndf.progress import command, model, records, stages, store, tickets_port
from ndf.progress.run_view import RETRO_STAGE_ID, STARTED, View, event_payload, last_event

# 文脈のキー（振り返りの全文を投稿した PR のコメントの URL と、その PR）
RETRO_URL, PR = "retro_url", "pr"
# 工程の開始の事象の payload のキー。工程に入った時刻（コピーを読み直すかの境目）
ENTERED = "entered_at"


def require_tickets(cwd: Path) -> None:
    """管理先が Redmine なのに読み書きの部品が差し込まれていなければ `tickets_port.TicketsMissing`。"""
    if tracker.redmine_main(cwd) is not None:
        tickets_port.tickets()


def entering(cwd: Path) -> dict[str, str]:
    """工程の開始の事象に足す、工程に入った時刻（Redmine のときだけ）。子を起動する前の読み取りより先に求める。"""
    return {} if tracker.redmine_main(cwd) is None else {ENTERED: datetime.now(UTC).isoformat()}


def entered(v: View, stage: str) -> Optional[datetime]:
    """実行中の工程に入った時刻。記録が無ければ（更新の前に始めた工程など）開始の事象の時刻、始めていなければ None。"""
    started = last_event(v.row_events(stage), STARTED)
    if started is None:
        return None
    held = event_payload(started).get(ENTERED)
    return datetime.fromisoformat(held) if isinstance(held, str) else started.at


def write_back(v: View, cwd: Path, make: Callable[[Path], records.RecordsOf]) -> list[str]:
    """手元の進行の状態から、チケットの記録と注記を書く。書けなかった理由を返す（次の前景のコマンドがもう一度書く）。

    API キーを持たないプロセスは何も書かない。書く中身は手元の状態から作るので、何度打っても記録は重ならない。"""
    main = tracker.redmine_main(cwd)
    if main is None or redmine.held_key() is None:
        return []
    _, errors = records.sync_records(v, cwd, make)
    return [*map(str, errors), *_write_retro(main, v.context())]


def retro_written(v: View, cwd: Path) -> list[str]:
    """今の手の中で終えた工程「振り返り」の注記を書く。書けなかった理由を返す（API キーを持たないプロセスは何も書かない）。"""
    main = tracker.redmine_main(cwd)
    return [] if main is None or redmine.held_key() is None else _write_retro(main, v.context())


def unwritten(v: View, cwd: Path) -> list[str]:
    """`resync` が、進捗記録の後に書くチケットの注記のうち、書けなかったものの理由。API キーが無ければ、書けないことを返す。"""
    main = tracker.redmine_main(cwd)
    if main is None:
        return []
    if redmine.held_key() is None:
        return [f"チケットの記録を書けない: API キーが無い（環境変数 {redmine.KEY_ENV} のある会話で打つ）"]
    return _write_retro(main, v.context())


def _write_retro(main: Path, context: Mapping[str, Any]) -> list[str]:
    if RETRO_URL not in context or PR not in context:
        return []
    try:
        records.retro_notes(main, context["issues"], context[PR], context[RETRO_URL])
    except (*tickets_port.FAILURES, GitError, places.PlaceError) as exc:
        return [f"振り返りを指す注記をチケットへ書けない: {exc}"]
    return []


def missing_pr(stage: stages.StageDef, context: Mapping[str, Any], cwd: Path) -> Optional[str]:
    """工程「振り返り」で、全文を投稿する記録の PR が文脈に無いときの理由（Redmine のときだけ）。"""
    if stage.id != RETRO_STAGE_ID or PR in context or tracker.redmine_main(cwd) is None:
        return None
    return f"工程 {stage.name} の全文を投稿する記録の PR（文脈の {PR}）が無い。PR を作る工程を終えてから実行する"


def retro_gap(stage: stages.StageDef, outputs: Mapping[str, Any], context: Mapping[str, Any], cwd: Path) -> Optional[str]:
    """工程「振り返り」の出力 `retro_url` が、記録の PR のコメントを指していないときの理由（Redmine のときだけ）。"""
    main = tracker.redmine_main(cwd)
    if stage.id != RETRO_STAGE_ID or main is None:
        return None
    lacking = missing_pr(stage, context, cwd)
    if lacking is not None:
        return lacking
    if RETRO_URL not in outputs:
        return f"worker が振り返りの全文を PR #{context[PR]} のコメントへ投稿していない（結果の outputs に {RETRO_URL} が無い）"
    try:
        records.retro_comment(main, context[PR], outputs[RETRO_URL])
    except (tracker.ConfigError, GitError) as exc:
        return str(exc)
    return None


def finished_wait(
    out: dict[str, Any], v: View, st: store.Store, cwd: Optional[Path], make: Callable[[Path], records.RecordsOf]
) -> dict[str, Any]:
    """前景の `wait` の結果 `out` に、バックグラウンドの作業が書けなかったチケットの記録の書き込みと、終わったスプリントの退避した
    文書の片付け（#5300 の決定 5）の結果を足す。`cwd` が無いか管理先が Redmine でなければ `out` のまま。"""
    if cwd is None or tracker.redmine_main(cwd) is None:
        return out
    warnings = write_back(v, cwd, make)
    docs = command.issue_docs
    if docs is not None and model.is_terminal(v.whole):
        out = docs.with_purge(out, st, cwd, v.machine_id, warnings, launched=False)
    return command.with_warnings(out, after=warnings)
