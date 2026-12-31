"""初見の確かめ: 人へのリクエストの文だけを、道具を持たない小型の AI に 1 回読ませ、初めて読む人に通じるかを返す（#7825）。

読ませる文と断る条件と回数は `ask.first_read` が持つ。呼べないときと、続けて断る回数の上限に当たったときは、リクエストを止めずに「確かめていない」と返す。
使用量は計画の履歴に残し、`token-use` の「初見の確かめ」に数える。まだどのエントリポイントからも呼ばない（つなぐのは #7795 の後の Issue）。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters.run_log import redact_values
from ndf.contracts import limits
from ndf.domains.ask import first_read
from ndf.domains.ask.first_read import LIMIT, Section
from ndf.domains.hooks import queue_watch
from ndf.domains.queue import history
from ndf.domains.run import ai
from ndf.domains.run.spend import Spend

# 結果: 通じた・断る・確かめていない（呼び出しの失敗）・確かめていない（断る回数の上限）
UNDERSTOOD, REFUSED, FAILED, LIMITED = "understood", "refused", "failed", "limit"


class Request(NamedTuple):
    """確かめるリクエスト。`folder` は質問の保存先、`main` は使用量を数えるリポジトリ、`key` は断った回数のキー（`first_read` の `open_key` か `kept_question_key`）。"""

    folder: Path
    main: Path
    key: str
    sections: Sequence[Section]
    is_verification: bool = False


class Outcome(NamedTuple):
    """確かめの結果。`refused` は続けて断った回数、`items` は断ったときの直す所、`reason` は確かめていない理由。"""

    result: str
    refused: int
    items: tuple[dict[str, str], ...] = ()
    reason: Optional[str] = None


def check_first_read(request: Request) -> Outcome:
    """リクエストが初めて読む人に通じるかを確かめる。断るのは、続けて上限の回数までである。"""
    folder, key = request.folder, request.key
    refused = first_read.refused_count(folder, key, datetime.now(timezone.utc))
    if refused >= limits.value(LIMIT, "attempts"):
        return Outcome(LIMITED, refused, reason=f"{refused} 回断られた後に出した")
    sections = [s._replace(text=redact_values(s.text)) for s in request.sections]
    prompt = first_read.reading_prompt(sections, request.is_verification)
    try:
        answer, spent, _account = ai.call_without_tools(
            first_read.SYSTEM, prompt, limits.value(LIMIT, "per_call"), first_read.SCHEMA, model=limits.policy(LIMIT).model
        )
    except ai.Failed as exc:
        # 失敗の文には AI の回答の末尾が入ることがあり、出していないリクエストの文が残るので、履歴には種類だけを書く
        _write_usage(request.main, exc.spent, type(exc).__name__)
        return Outcome(FAILED, refused, reason=exc.reason)
    _write_usage(request.main, spent)
    if items := first_read.unclear_items(sections, answer):
        return Outcome(REFUSED, first_read.add_refusal(folder, key, datetime.now(timezone.utc)), tuple(items))
    first_read.forget_refusals(folder, key)
    return Outcome(UNDERSTOOD, 0)


def _write_usage(main: Path, spent: Spend, error: Optional[str] = None) -> None:
    row = history.Row(
        history.ASK_FIRST_READ, history.END, reason="リクエストが初めて読む人に通じるかを確かめた", error=error, usage=spent.fields()
    )
    history.write(queue_watch.queue_folder(), str(main), row)
