"""正規化した JSON の SHA-256 を取る下位の部品。

キーを昇順に並べ、区切りの空白を無くした JSON のハッシュ。`core.branch_strategy`（計画・スナップショットのハッシュ）と
`core.ruleset_permission`（変更の識別子・提示のハッシュ）が同じ規則で使う。桁数が違う呼び手は `chars` で切り出す。
`question_key` は `AskUserQuestion` の質問を指すハッシュで、読み手役の記録・質問の前に動く hook・`ndf progress recover` の
承認の確かめが同じ値を使う（hook が読むので、このモジュールは標準ライブラリだけで書く）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, Optional


def canonical_json(value: Any) -> str:
    """正規化した JSON（キーの昇順・区切りの空白なし）。ハッシュの入力。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_of(value: Any, chars: Optional[int] = None) -> str:
    """正規化した JSON の SHA-256。`chars` を渡すと先頭の桁数だけ返す（既定は全桁）。"""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()[:chars]


def single_choice(question: str, header: str, options: list[dict[str, str]]) -> dict[str, Any]:
    """`AskUserQuestion` の、1 つを選ぶ質問 1 件。"""
    return {"question": question, "header": header, "multiSelect": False, "options": options}


def question_key(questions: Any) -> str:
    """`AskUserQuestion` の `questions` の SHA-256。

    質問の文・複数選択か・選択肢の名前と説明だけを使い、文字列の前後の空白を除く。区分（`metadata`）や見出しは含めない。
    """
    kept = [
        {
            "question": _stripped(q.get("question")),
            "multi": q.get("multiSelect") is True,
            "options": [
                {"label": _stripped(o.get("label")), "description": _stripped(o.get("description"))} for o in objects(q.get("options"))
            ],
        }
        for q in objects(questions)
    ]
    return hashlib.sha256(canonical_json(kept).encode("utf-8", "surrogatepass")).hexdigest()


def objects(value: Any) -> list[Mapping[str, Any]]:
    """配列の中のオブジェクト。配列でなければ空。"""
    return [x for x in value if isinstance(x, Mapping)] if isinstance(value, list) else []


def _stripped(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""
