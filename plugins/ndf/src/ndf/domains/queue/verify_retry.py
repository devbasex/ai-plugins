"""確かめのサイクルの AI 呼び出し（`check:` の行の仕分けと、利用の記録の突き合わせ）が続けて失敗したときに、次に呼ぶまでの間隔を延ばし、
上限の回数でやめる（#7491。間隔と回数は `verify.ai-retry`）。

失敗は計画の `verify.ai_failures` に種類ごとに残す（`first_failures`）。時計と AI に触れない。

- 同じ材料（AI に渡す行・記録・環境の設定。`material_digest`）で上限の回数まで失敗したら、材料が変わるまで呼ばない
- 上限の前は、材料が変わっても次に呼んでよい時刻まで待つ（記録は増え続けるので、増えるたびに呼ぶと毎周呼ぶことになる）。
  変わった材料での失敗は 1 回目から数える
- 成功したら初めの値に戻す
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from ndf.contracts import limits

# 失敗を残す AI 呼び出しの種類
SORTING, MATCHING = "sort", "usage"
# 人へ知らせる文の、種類ごとの呼び名と、変われば呼び直す材料
SHOWN = {SORTING: ("check: の行の仕分け", "行か環境の設定"), MATCHING: ("利用の記録の突き合わせ", "行か記録")}
# 回数の上限と間隔の方針
LIMIT = "verify.ai-retry"


def _no_failure() -> dict[str, Any]:
    return {"count": 0, "reason": None, "material": None, "next_at": None}


def first_failures() -> dict[str, dict[str, Any]]:
    """種類ごとの失敗の初めの値。`count` は同じ材料で続けて失敗した回数、`reason` は最後の理由、`material` は失敗した材料のハッシュ値、
    `next_at` は次に呼んでよい時刻（失敗していないときと、上限に達して材料が変わるまで呼ばないときは None）。"""
    return {kind: _no_failure() for kind in SHOWN}


def material_digest(*parts: Any) -> str:
    """AI に渡す材料のハッシュ値。"""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def gave_up(failure: Mapping[str, Any]) -> bool:
    """同じ材料での失敗が上限の回数に達したか。"""
    return bool(failure["count"] >= limits.value(LIMIT, "attempts"))


def held(failure: Mapping[str, Any], material: str, now: datetime) -> bool:
    """材料 `material` の AI 呼び出しを、この周では見送るか。"""
    if gave_up(failure):
        return bool(failure["material"] == material)
    return failure["next_at"] is not None and now < datetime.fromisoformat(failure["next_at"])


def note_failed(got: dict[str, Any], kind: str, material: str, exc: Exception, now: datetime) -> None:
    """計画の `verify` の値 `got` に、種類 `kind` の失敗を 1 回足す。"""
    before = got["ai_failures"][kind]
    count = before["count"] + 1 if before["material"] == material else 1
    failure = {"count": count, "reason": f"{type(exc).__name__}: {exc}", "material": material, "next_at": None}
    if not gave_up(failure):
        wait = limits.value(LIMIT, "interval") * limits.value(LIMIT, "factor") ** (count - 1)
        failure["next_at"] = (now + timedelta(seconds=wait)).isoformat(timespec="seconds")
    got["ai_failures"][kind] = failure


def note_succeeded(got: dict[str, Any], kind: str) -> None:
    """種類 `kind` の失敗を初めの値に戻す。"""
    got["ai_failures"][kind] = _no_failure()


def stopped_texts(got: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """呼ぶのをやめている種類ごとの、種類・材料のハッシュ値・人へ知らせる文。"""
    return [
        (
            kind,
            failure["material"],
            f"確かめのサイクルの{SHOWN[kind][0]}の AI 呼び出しが同じ材料で {failure['count']} 回続けて失敗したので、呼ぶのをやめた: "
            f"{failure['reason']}。{SHOWN[kind][1]}が変われば呼び直す",
        )
        for kind, failure in got["ai_failures"].items()
        if gave_up(failure)
    ]
