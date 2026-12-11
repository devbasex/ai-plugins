"""正規化した JSON の SHA-256 を取る下位の部品。

キーを昇順に並べ、区切りの空白を無くした JSON のハッシュ。`core.branch_strategy`（計画・スナップショットのハッシュ）と
`core.ruleset_permission`（変更の識別子・提示のハッシュ）が同じ規則で使う。桁数が違う呼び手は `chars` で切り出す。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional


def canonical_json(value: Any) -> str:
    """正規化した JSON（キーの昇順・区切りの空白なし）。ハッシュの入力。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_of(value: Any, chars: Optional[int] = None) -> str:
    """正規化した JSON の SHA-256。`chars` を渡すと先頭の桁数だけ返す（既定は全桁）。"""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()[:chars]
