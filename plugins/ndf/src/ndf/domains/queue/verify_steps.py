"""`ndf verify` の確かめの手順を、ステップごとに進めて続きから再開する（#6386。設計は docs/ndf/detail/queue-verify.md の
「待つステップと AI のステップ」「続きから進む」）。

手順はステップの並びで、種類は 2 つある。

| ステップ | 中身 | スロット |
| --- | --- | --- |
| 待つ（`wait`） | 時間の経過（`seconds`）か、読み取りのコマンドの成功（`until`）を、上限（`cap` の秒）まで待つ。AI を呼ばない | 返す |
| AI（`ai`） | 環境を操作して見る。AI を呼び、行ごとの結果を受け取る | 使う |

記録（`job`）は `steps`・`done`（済んだステップの数）・`waiting_since`（待ち始めた時刻）・`answers`（行の文 → 回答）・
`parts`（行の文 → 場面ごとの回答。1 行を複数の AI のステップで確かめるときは、まとめた 1 つを `answers` に置く。#7348）・
`written`（元の Issue へ結果を書いた行の文）を持つ。
済んだステップは行わず、`done` の次から進む。待ち始めた時刻は残し、続きで数え直さない。待つ長さが、ステップの上限と
`contracts/limits/verify.wait.json` の秒の短いほうを超えたら、まだ回答の無い行を確かめられなかったとして記録して手順を終える。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue.verify_results import STEP_FAILED, joined, unverified_answer

WAIT, AI = "wait", "ai"
# 待つ長さの上限の秒
WAIT_LIMIT = "verify.wait"
# `proceed` の終わり方: 全部済んだ・待つ（スロットを返す）
FINISHED, WAITING = "finished", "waiting"


def new_job(steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """手順 `steps` を始める前の記録。"""
    return {"steps": [dict(s) for s in steps], "done": 0, "waiting_since": None, "answers": {}, "parts": {}, "written": []}


def holds_slot(job: Mapping[str, Any]) -> bool:
    """次のステップが AI のステップか（スロットに数える）。待つステップの間と済んだ後は数えない。"""
    return job["done"] < len(job["steps"]) and job["steps"][job["done"]]["kind"] == AI


def rows_to_check(step: Mapping[str, Any]) -> list[str]:
    """ステップが確かめる行。待つステップは持たない。"""
    return [str(t) for t in step["rows"]] if step["kind"] == AI else []


def wait_cap(step: Mapping[str, Any]) -> float:
    """待つステップの長さの上限の秒。"""
    return min(float(step["cap"]), limits.seconds(WAIT_LIMIT))


def kept_until(retry_at: str) -> float:
    """待つステップで終えた回の一時領域とプロセスを、続きのために残す期限（`time.time` の時刻。#7359）。次に起動してよい時刻 `retry_at` から
    待つステップの上限の秒までに続きが始まらなければ、続かないものとして片付ける。"""
    return datetime.fromisoformat(retry_at).timestamp() + limits.seconds(WAIT_LIMIT)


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

    AI のステップは `ask_ai(番号, ステップ)` で行ごとの回答（`row`・`result`・…。前の場面があれば `add_parts` でまとめたもの）を受け取り、記録に置く。待つステップは、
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
                job["answers"][str(answer["row"])] = dict(answer)
        job["done"], job["waiting_since"] = index + 1, None
        save(job)
    return FINISHED


def add_parts(job: dict[str, Any], answers: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """AI のステップの回答 `answers` を場面ごとの回答として記録に足し、行ごとに前の場面とまとめた回答を返す（#7348）。"""
    parts = job.setdefault("parts", {})  # 前のバージョンの記録は持たない
    for answer in answers:
        parts.setdefault(str(answer["row"]), []).append(dict(answer))
    return [joined(parts[str(a["row"])]) for a in answers]


def later_rows(job: Mapping[str, Any], done: int) -> set[str]:
    """手順の `done` 番目から後の AI のステップが確かめる行。"""
    return {t for step in job["steps"][done:] for t in rows_to_check(step)}


def failures(job: Mapping[str, Any]) -> list[str]:
    """済んだ AI のステップの失敗の理由（#7348）。"""
    parts = job["parts"] if "parts" in job else {}
    return list(dict.fromkeys(str(p[STEP_FAILED]) for answers in parts.values() for p in answers if STEP_FAILED in p))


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
    left = later_rows(job, job["done"])
    for row in rows:
        if row in left:  # 前の場面だけが済んだ行を、済んだ場面の結果のままにしない
            job["answers"][row] = add_parts(job, [unverified_answer(row, reason)])[0]
        else:
            job["answers"].setdefault(row, unverified_answer(row, reason))
    job["done"], job["waiting_since"] = len(job["steps"]), None
