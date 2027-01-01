"""マージの後のクリーンアップの書き込みを、1 件ずつ Issue の管理先へ届ける（#7801）。

- 接続できずに届かなければ、失敗をそのまま上げる。`flow` が接続の戻りを待って同じ工程を続けるので、実行は終わったにならない
- 届いた書き込みは記録の `DELIVERED` に覚え、続けるときに繰り返さない
- 接続のほかの理由（権限が無いなど）で書けなければ、書き直しを続けず、書けなかった項目と理由を記録の `UNWRITTEN` に残す（結果の items に出る）
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from ndf.domains.run import approval_hold, outage, prior, remeasure
from ndf.domains.run.flow import Job

# 記録の項目: 済ませた書き込みの名前（クリーンアップが終われば消す）と、書けなかった書き込み（`what`・`reason`）
DELIVERED, UNWRITTEN = "delivered", "unwritten"


def deliver(job: Job, what: str, write: Callable[[], Any], required: bool = False) -> None:
    """書き込み `what` を 1 回だけ行う。もう済ませていれば何もしない。`required` なら、接続のほかの理由で書けないときも失敗を上げて工程を止める。"""
    done = job.data[DELIVERED] if DELIVERED in job.data else []
    if what not in done:
        _write_or_note(job, what, write, required)
        job.data[DELIVERED] = [*done, what]


def _write_or_note(job: Job, what: str, write: Callable[[], Any], required: bool = False) -> None:
    """書き込み `what` を行う。接続できなければ失敗を上げ、ほかの理由で書けなければ `UNWRITTEN` に残す。"""
    noted = job.data[UNWRITTEN] if UNWRITTEN in job.data else []
    left = [row for row in noted if row["what"] != what]
    try:
        write()
    except Exception as exc:  # GitHub: 接続のほかの失敗では、書けなかった項目を残してクリーンアップを続ける
        if outage.lost_place(exc) is not None:
            raise
        job.data[UNWRITTEN] = [*left, {"what": what, "reason": str(exc)}]
        if required:
            raise
        job.say(f"書けないので飛ばす（{what}）: {exc}")
        return
    if left != noted:  # 前の回に書けなかったものが書けた
        job.data[UNWRITTEN] = left


def drop_decided(job: Job, pull_text: Callable[[], tuple[str, str]]) -> None:
    """マージの前の判断を求めた `decide:` の行を、マージした後の残りから外し、PR の本文にも映す。済んだ質問を着手の条件に出さない。
    `pull_text` は、今の記録から PR の題と本文を組む。"""
    before = job.data.get("unmet")
    left = [row for row in before if not approval_hold.needs_decision(row)] if before else before
    if left == before:
        return
    job.data["unmet"] = left
    if not prior.is_authors_pull(job.data):  # 作者が書いた本文は書き換えない（#7119）
        try:
            deliver(job, "マージの前の判断の済んだ行を PR の本文から外す", lambda: job.outside.update_pr(job.data["pr"], *pull_text()))
        except Exception:
            job.data["unmet"] = before  # 接続が戻った後に、ここからやり直す
            raise
    job.save()


def wait_on(job: Job, unmet: list[str]) -> None:
    """残りの確かめ `unmet` を本文の `## 着手の条件` に書き、条件待ちのラベルを付ける（#6154）。接続のほかの理由で書けなければ知らせて続ける。
    改善の測り直しの行には、今日から数えた日付を書く（リリースでまとめへ移すときに数え直す。#6713）。"""
    today = datetime.now(timezone.utc).date()
    unmet = [remeasure.dated(u, today) for u in unmet]
    deliver(job, "満たしていない受け入れ条件を本文の着手の条件に書く", lambda: job.outside.wait_on(job.number, unmet))


def read_or_say(job: Job, failure: str, read: Callable[[], Any]) -> Any:
    """書き込みを決めるための読み取り。接続できなければ失敗を上げ、ほかの理由で読めなければ `failure` と理由を知らせて None。"""
    try:
        return read()
    except Exception as exc:  # GitHub: 接続のほかの失敗では、クリーンアップを止めない
        if outage.lost_place(exc) is not None:
            raise
        job.say(f"{failure}: {exc}")
        return None


def unmark_running(job: Job) -> None:
    """流しているラベル `ndf: running (<マシン>)` を外す。ロックは実行の終わりに外す（`claims.unlock_finished`）。
    もう一度流すと着手のときにラベルが付き直すので、記録には済ませたと覚えない。"""
    held = job.held
    if held is None:
        return
    _write_or_note(job, "流しているラベルを外す", lambda: job.outside.mark_running(job.number, held.lock.machine, False))
    held.unmarked = True
