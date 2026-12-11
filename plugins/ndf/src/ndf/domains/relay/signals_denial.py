"""レーンで拒否した質問の記録（`denials-<起動の ID>.json`）と、上限を越えた質問（`denied.json`）。signals から分けた（#4304）。

書き方と排他は signals と同じ（質問のファイルの排他 `STOP_LOCK` の中で書く）。
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.domains.relay import signals

DENIALS_PREFIX = "denials-"
DENIED_FILE = "denied.json"


def _denials_path(directory: Path, launch: Optional[str]) -> Optional[Path]:
    """起動ごとの拒否の記録のファイル。起動の ID が無いか形が違えば None（環境変数の値をファイルの名前に使わない）。"""
    return directory / f"{DENIALS_PREFIX}{launch}.json" if launch is not None and signals.LAUNCH_ID_RE.fullmatch(launch) else None


def _denial_counts(data: Mapping[str, Any]) -> tuple[dict[str, int], int]:
    """拒否の記録の（理由のキーごとの回数, 通算）。形が違えば空と 0（数え直す）。"""
    reasons, total = data.get("reasons"), data.get("total")
    counts = {k: v for k, v in reasons.items() if isinstance(v, int)} if isinstance(reasons, dict) else {}
    return counts, total if isinstance(total, int) else 0


def bump_denial(directory: Path, launch: Optional[str], session_id: str, key: str, wait: float) -> Optional[tuple[int, int]]:
    """起動ごとの拒否の記録の、理由のキー `key` の回数を 1 つ進め、（その理由の回数, 区分の無い質問の通算）を返す（#4304）。

    通算は区分の無い質問（キーが `signals.NO_SOURCE` で始まる）でだけ進む。質問のファイルと同じ排他（`signals.STOP_LOCK`）を `wait` 秒まで
    待って取る。取れない・起動の ID が無いか形が違えば数えずに None。書けない `OSError` は呼び出し元へ送出する。
    """
    path = _denials_path(directory, launch)
    if path is None:
        return None
    with signals.held(directory / signals.STOP_LOCK, wait) as got:
        if not got:
            return None
        reasons, total = _denial_counts(signals.read_or_empty(path))
        counts = Counter(reasons)
        counts[key] += 1
        total += 1 if key.startswith(signals.NO_SOURCE) else 0
        signals.replace_json(path, {"session_id": session_id, "reasons": dict(counts), "total": total, "at": signals.now_iso()})
        return counts[key], total


def reset_denials(directory: Path, wait: float, total_only: bool = False) -> bool:
    """拒否の記録を 0 に戻す。`total_only` は区分の無い質問の通算だけを戻す（`ndf relay denials-reset`。#4304）。

    起動を問わず保存先の記録をすべて戻す（前の起動の記録は読まれない）。排他を `wait` 秒までに取れなければ偽。
    書けない `OSError` は呼び出し元へ送出する。
    """
    with signals.held(directory / signals.STOP_LOCK, wait) as got:
        if not got:
            return False
        for path in directory.glob(f"{DENIALS_PREFIX}*.json"):
            if not total_only:
                path.unlink(missing_ok=True)
                continue
            data = signals.read_or_empty(path)
            signals.replace_json(path, {**data, "reasons": _denial_counts(data)[0], "total": 0, "at": signals.now_iso()})
        return True


def write_denied(directory: Path, launch: Optional[str], session_id: str, payload: Mapping[str, Any], reason: str, wait: float) -> bool:
    """拒否が上限を越えた質問と理由を `denied.json` に書く（ラッパーが読んで子を止める。#4304）。

    質問のファイルと同じ排他を `wait` 秒まで待って取る。取れなければ偽。書けない `OSError` は呼び出し元へ送出する。
    """
    tool_use_id, questions, source = signals.question_fields(payload)
    data = {
        "launch": launch,
        "session_id": session_id,
        "tool_use_id": tool_use_id,
        "questions": questions,
        "source": source,
        "reason": reason,
        "at": signals.now_iso(),
    }
    with signals.held(directory / signals.STOP_LOCK, wait) as got:
        if got:
            signals.replace_json(directory / DENIED_FILE, data)
        return got


def read_denied(directory: Path) -> Optional[dict[str, Any]]:
    """`denied.json`（拒否が上限を越えた質問と理由）。無い・読めない・`reason` が文字列でなければ None（#4304）。"""
    return signals.strings(directory / DENIED_FILE, ("reason",))
