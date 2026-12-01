"""同じ原因の続きを数える（`ndf route repeat`。`ndf.core.route` の行数の上限のため分けた）。

止まった結果から同じ原因のキー（種類と落ちたテストの集まり）を作り、記録の末尾から続いた回数を数える。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import causes, exit_codes
from ndf.core.route import local_tests


def cause_key(found: Mapping[str, Any]) -> Optional[str]:
    """止まった結果の同じ原因のキー（種類と落ちたテストの集まり）。止まっていなければ None。文（summary）を読まない。"""
    kind = causes.kind_of(found.get("cause"))
    if found.get("status") != exit_codes.STOPPED or kind is None:
        return None
    return json.dumps([kind, sorted(local_tests.failed_tests_in(found))], ensure_ascii=False)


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
