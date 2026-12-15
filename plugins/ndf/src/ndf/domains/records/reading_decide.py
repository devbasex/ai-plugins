"""`AskUserQuestion` の質問を見分ける値（質問の前に動く hook が使う）。

質問の前に動く hook も使うので、標準ライブラリだけで書く。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def question_key(questions: Any) -> str:
    """`AskUserQuestion` の `questions` の SHA-256。

    質問の文・複数選択か・選択肢の名前と説明だけを使い、文字列の前後の空白を除く。区分（`metadata`）や見出しは含めない。
    """
    kept = [
        {
            "question": _stripped(q.get("question")),
            "multi": q.get("multiSelect") is True,
            "options": [
                {"label": _stripped(o.get("label")), "description": _stripped(o.get("description"))} for o in _objects(q.get("options"))
            ],
        }
        for q in _objects(questions)
    ]
    text = json.dumps(kept, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def has_multi_select(questions: Any) -> bool:
    """`AskUserQuestion` の `questions` に、複数を選ぶ質問があるか。"""
    return any(q.get("multiSelect") is True for q in _objects(questions))


def _objects(value: Any) -> list[Mapping[str, Any]]:
    """配列の中のオブジェクト。配列でなければ空。"""
    return [x for x in value if isinstance(x, Mapping)] if isinstance(value, list) else []


def _stripped(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""
