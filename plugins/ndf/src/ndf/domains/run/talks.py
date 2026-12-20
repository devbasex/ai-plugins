"""会話の記録から、`ndf run --status <番号> --json` と `ndf supervisor --status --json` の `talks` を作り、残す期間を過ぎた会話の記録を消す（#6564・#6565）。

SSOT は記録（`ndf run` は Issue の記録の `talk_calls`、`ndf supervisor` は計画のリポジトリごとの `talk_calls`）で、ここは読んで会話ごとにまとめるだけにする。
会話を残さない形（`fresh`）の呼び出しは、会話の記録が残らないので `talks` に出さない。ただし、同じ会話のキーの前の会話をそこで終える。

会話が終わるのは、同じ会話のキーで別の会話（会話を残さない形を含む）を始めた時か、会話のキーが閉じた時（`ndf run` の Issue の実行が
進行中でも承認待ちでもなくなった時）である。会話の記録（`transcript`）は、終わってから `run.talk-keep` の日数だけ残し、過ぎたら片付け（`expired`）が消す。
セクレタリーの会話は中継の名前（`relay`）を出す（#6566）。A/B テストの群（`arm`）は、設定が `ab` のときに呼び出しの記録に残した群を出す（#6567）。
"""

from __future__ import annotations

import shutil
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.records.usage_decide import parse_time
from ndf.domains.run import talk_form_decide

# 会話の記録を、会話のキーが終わってから残す日数（#6565）
KEEP = "run.talk-keep"
# 呼び出しの記録の項目（`ndf run` の Issue の記録と、計画のリポジトリごとの項目）
CALLS = "talk_calls"


def calls_of(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """記録 `data` の呼び出しの記録（`talk_calls`）。項目を足す前の形の記録には無いので、会話の無い記録として空を返す（#6623）。"""
    return list(data[CALLS]) if CALLS in data else []


def rows(calls: Iterable[Mapping[str, Any]], closed: Optional[str] = None, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """呼び出しの記録 `calls`（工程・会話のキー・形・会話の ID・替えた理由・時刻・額）を、会話（キーと会話の ID）ごとにまとめた一覧。

    `closed` は会話のキーが閉じた時刻（閉じていなければ None）。残す期間を過ぎた会話は、記録のファイルを null で出す。"""
    listed = list(calls)
    found: dict[tuple[str, Any], dict[str, Any]] = {}
    for at, call in enumerate(listed):
        if call["form"] == talk_form_decide.FRESH:
            continue
        row = found.get((call["key"], call["session"]))
        if row is None:
            row = found[(call["key"], call["session"])] = _first_row(call)
        row["calls"].append({k: call.get(k) for k in ("step", "at", "usd", "fallback", "reset")})
        row["transcript"] = call.get("transcript") or row["transcript"]
        row["ended_at"] = _end_of(listed[at + 1 :], call, closed)
    when = now or datetime.now(timezone.utc)
    for row in found.values():
        row["keep_until"] = _keep_until(row["ended_at"])
        if row["keep_until"] is not None and parse_time(row["keep_until"]) <= when:  # type: ignore[operator]  # 自分で書いた時刻
            row["transcript"] = None  # 片付けが消した（消す）ので読めない
    return list(found.values())


def _first_row(first: Mapping[str, Any]) -> dict[str, Any]:
    """会話の最初の呼び出し `first` から作る、会話 1 つの行（呼び出しの一覧は空）。"""
    return {
        "key": first["key"],
        "form": first["form"],
        "arm": first.get("arm"),  # A/B テストの群を持たない前の記録には項目が無い
        "session": first["session"],
        "transcript": None,
        "relay": talk_form_decide.relay_name(first["key"]) if first["form"] == talk_form_decide.SECRETARY else None,
        "started_at": first["at"],
        "ended_at": None,
        "keep_until": None,
        "calls": [],
    }


def _end_of(after: Sequence[Mapping[str, Any]], call: Mapping[str, Any], closed: Optional[str]) -> Optional[str]:
    """呼び出し `call` の会話が終わった時刻: 後の呼び出し `after` のうち同じ会話のキーで別の会話を始めたものの時刻か、キーが閉じた時刻 `closed`。"""
    later = next((c["at"] for c in after if c["key"] == call["key"] and c["session"] != call["session"]), None)
    return later or closed


def _keep_until(ended: Optional[str]) -> Optional[str]:
    """終わった時刻 `ended` から、会話の記録を消す予定の時刻。終わっていなければ None。"""
    at = parse_time(ended)
    return None if at is None else (at + timedelta(days=limits.value(KEEP, "count"))).isoformat(timespec="seconds")


def expired(calls: Iterable[Mapping[str, Any]], closed: Optional[str] = None, now: Optional[datetime] = None) -> list[Path]:
    """呼び出しの記録 `calls` の会話のうち、残す期間を過ぎた会話の記録のファイル（呼び出しの記録が持つもの。重ねない）。"""
    listed = list(calls)
    gone = {(r["key"], r["session"]) for r in rows(listed, closed, now) if r["transcript"] is None and r["keep_until"]}
    paths = [c["transcript"] for c in listed if c.get("transcript") and (c["key"], c["session"]) in gone]
    return [Path(p) for p in dict.fromkeys(paths)]


def drop_transcript(talk: Path) -> None:
    """会話の記録と、その隣のサブエージェントの記録を消す。無ければ何もしない。"""
    talk.unlink(missing_ok=True)
    shutil.rmtree(talk.with_suffix(""), ignore_errors=True)


def swept(calls: Iterable[Mapping[str, Any]], closed: Optional[str] = None, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """残す期間を過ぎた会話の記録を消し、その会話の呼び出しを除いた呼び出しの記録を返す（計画の判断の会話の片付け。#6565）。"""
    listed = list(calls)
    gone = expired(listed, closed, now)
    for path in gone:
        drop_transcript(path)
    dropped = {str(p) for p in gone}
    ended = {(c["key"], c["session"]) for c in listed if c.get("transcript") in dropped}
    return [c for c in listed if (c["key"], c["session"]) not in ended]


def fallback_count(calls: Iterable[Mapping[str, Any]]) -> int:
    """呼び出しの記録 `calls` のうち、選んだ形から今の形（`fresh`）へ戻した呼び出しの数（A/B テストの戻した割合。#6567）。"""
    return sum(1 for c in calls if c.get("fallback"))


def transcript_of(call: Optional[Mapping[str, Any]]) -> Optional[Path]:
    """呼び出しの記録 `call` が指す会話の記録のファイル。記録が無い・ファイルを指さなければ None。"""
    path = call.get("transcript") if call else None
    return Path(path) if path else None


def judge_added(calls: Iterable[Mapping[str, Any]], talk: Mapping[str, Any], at: str, usd: float) -> list[dict[str, Any]]:
    """計画の判断の会話の呼び出しの記録 `calls` に、判断 1 回の会話の記録 `talk`（時刻 `at`・額 `usd`）を足した一覧。

    会話を残さない形の呼び出しは、前の会話をそこで終えたとき（`reset` がある）だけ足す。判断のたびに記録が伸び続けないため（#6565）。"""
    listed = [dict(c) for c in calls]
    if talk["form"] == talk_form_decide.FRESH and not talk.get("reset"):
        return listed
    return [*listed, {**talk, "step": "judge", "at": at, "usd": usd}]


def judge_rows(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """計画のリポジトリごとの判断の会話の呼び出し（`talk_calls`）を、会話ごとにまとめた一覧。"""
    return [row for entry in entries for row in rows(calls_of(entry))]
