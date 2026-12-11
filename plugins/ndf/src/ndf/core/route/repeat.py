"""同じ原因の続きを数える（`ndf route repeat`。`ndf.core.route` の行数の上限のため分けた）。

止まった結果から同じ原因のキー（種類と落ちたテスト・静的解析の suite の集まり）を作り、記録の末尾から続いた回数を数える。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import causes, exit_codes
from ndf.core.route import local_tests


def _failed_suites(found: Mapping[str, Any]) -> list[str]:
    """結果 JSON の落ちた静的解析の suite の名前（`metrics.failed_suites`）。無いか形が違えば空。"""
    metrics = found.get("metrics")
    names = metrics.get("failed_suites") if isinstance(metrics, Mapping) else None
    return sorted(str(n) for n in names) if isinstance(names, list) else []


def cause_key(found: Mapping[str, Any]) -> Optional[str]:
    """止まった結果の同じ原因のキー（種類と落ちたテストの集まり。静的解析が落ちていればその suite の集まりも）。

    止まっていなければ None。文（summary）を読まない。落ちた suite が無ければ今までと同じキーにする（#5007 の決定 6）。
    """
    kind = causes.kind_of(found.get("cause"))
    if found.get("status") != exit_codes.STOPPED or kind is None:
        return None
    key: list[Any] = [kind, sorted(local_tests.failed_tests_in(found))]
    suites = _failed_suites(found)
    if suites:
        key.append(suites)
    return json.dumps(key, ensure_ascii=False)


def streak(history: Sequence[str], key: str) -> int:
    """記録の末尾から `key` が続いた回数。"""
    count = 0
    for past in reversed(history):
        if past != key:
            break
        count += 1
    return count


def repeated(history: Sequence[str], key: str, same_cause: int) -> bool:
    """`key` を足すと続いた回数が `same_cause` を超えるか。"""
    return streak(history, key) + 1 > same_cause


def read_keys(path: Path) -> list[str]:
    """記録の各行のキー。記録が無ければ空。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    return [json.loads(line)["key"] for line in text.splitlines() if line.strip()]


def append_key(log: Path, key: str) -> None:
    """記録の末尾へキーを 1 行足す。"""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"key": key}, ensure_ascii=False) + "\n")
