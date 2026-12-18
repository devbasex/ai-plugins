"""`ndf verify` の確かめの手順を、ステップごとに進めて続きから再開する（#6386。設計は docs/ndf/detail/queue-verify.md の
「待つステップと AI のステップ」「続きから進む」）。

手順はステップの並びで、種類は 2 つある。

| ステップ | 中身 | スロット |
| --- | --- | --- |
| 待つ（`wait`） | 時間の経過（`seconds`）か、読み取りのコマンドの成功（`until`）を、上限（`cap` の秒）まで待つ。AI を呼ばない | 返す |
| AI（`ai`） | 環境を操作して見る。AI を呼び、行ごとの結果を受け取る | 使う |

記録（`job`）は `steps`・`done`（済んだステップの数）・`waiting_since`（待ち始めた時刻）・`answers`（行の文 → 回答）・
`written`（元の Issue へ結果を書いた行の文）を持つ。
済んだステップは行わず、`done` の次から進む。待ち始めた時刻は残し、続きで数え直さない。待つ長さが、ステップの上限と
`contracts/limits/verify.wait.json` の秒の短いほうを超えたら、まだ回答の無い行を確かめられなかったとして記録して手順を終える。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue.verify_results import unverified_answer

WAIT, AI = "wait", "ai"
# 待つ長さの上限の秒
WAIT_LIMIT = "verify.wait"
# `proceed` の終わり方: 全部済んだ・待つ（スロットを返す）
FINISHED, WAITING = "finished", "waiting"


def new_job(steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """手順 `steps` を始める前の記録。"""
    return {"steps": [dict(s) for s in steps], "done": 0, "waiting_since": None, "answers": {}, "written": []}


def holds_slot(job: Mapping[str, Any]) -> bool:
    """次のステップが AI のステップか（スロットに数える）。待つステップの間と済んだ後は数えない。"""
    return job["done"] < len(job["steps"]) and job["steps"][job["done"]]["kind"] == AI


def wait_cap(step: Mapping[str, Any]) -> float:
    """待つステップの長さの上限の秒。"""
    return min(float(step["cap"]), limits.seconds(WAIT_LIMIT))


def resume_at(job: Mapping[str, Any], now: datetime, poll: float) -> str:
    """待つステップの `ndf verify` を、次に起動して見直す時刻。時間の経過を待つなら待ち終わる時刻、読み取りのコマンドを待つなら
    `poll` 秒の後。どちらも上限を超えたことを書くため、待つ長さの上限の時刻より後にしない。"""
    step = job["steps"][job["done"]]
    since = datetime.fromisoformat(job["waiting_since"])
    due = since + timedelta(seconds=float(step["seconds"])) if "seconds" in step else now + timedelta(seconds=poll)
    return min(due, since + timedelta(seconds=wait_cap(step))).isoformat()


def proceed(
    job: dict[str, Any],
    rows: Sequence[str],
    ask_ai: Callable[[int, Mapping[str, Any]], Sequence[Mapping[str, Any]]],
    probe: Callable[[str], bool],
    now: datetime,
    save: Callable[[Mapping[str, Any]], None],
) -> str:
    """記録 `job` の手順を、`done` の次のステップから進める。済んだステップは行わない。

    AI のステップは `ask_ai(番号, ステップ)` で行ごとの回答（`row`・`result`・…）を受け取り、記録に足す。待つステップは、
    待ち終わっていれば次へ進み、まだなら `WAITING` を返してスロットを返す（`ndf supervisor` が後で続きを起動する）。
    上限を超えて待ったら、まだ回答の無い行 `rows` を確かめられなかったとして手順を終える。全部済めば `FINISHED`。
    記録はステップを終えるたび（と待ち始めたとき）に `save` へ渡す。途中で止まっても、続きは済んだステップを行わない。"""
    while job["done"] < len(job["steps"]):
        index = job["done"]
        step = job["steps"][index]
        if step["kind"] == WAIT:
            state = _waited(job, step, probe, now)
            if state is None:
                save(job)
                return WAITING
            if not state:
                _expire(job, rows, step, now)
                save(job)
                return FINISHED
        else:
            for answer in ask_ai(index, step):
                job["answers"].setdefault(str(answer["row"]), dict(answer))
        job["done"], job["waiting_since"] = index + 1, None
        save(job)
    return FINISHED


def _waited(job: dict[str, Any], step: Mapping[str, Any], probe: Callable[[str], bool], now: datetime) -> Optional[bool]:
    """待つステップが待ち終わったか（真）・上限を超えたか（偽）・まだ待つか（None）。待ち始めた時刻を記録に残す。"""
    if job["waiting_since"] is None:
        job["waiting_since"] = now.isoformat()
    spent = (now - datetime.fromisoformat(job["waiting_since"])).total_seconds()
    if ("seconds" in step and spent >= float(step["seconds"])) or ("until" in step and probe(str(step["until"]))):
        return True
    return False if spent >= wait_cap(step) else None


def _expire(job: dict[str, Any], rows: Sequence[str], step: Mapping[str, Any], now: datetime) -> None:
    """上限を超えて待った: まだ回答の無い行を確かめられなかったにして、手順を終える。"""
    what = step["until"] if "until" in step else f"{step['seconds']} 秒"
    reason = f"待つステップ（{what}）が上限の {wait_cap(step):.0f} 秒を超えた（{job['waiting_since']} から {now.isoformat()} まで）"
    for row in rows:
        job["answers"].setdefault(row, unverified_answer(row, reason))
    job["done"], job["waiting_since"] = len(job["steps"]), None
