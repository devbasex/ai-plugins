"""健全さの見張りの見るもの `unused-features`（#7204）: 使われない機能の数。

何を機能と数えるかはリポジトリごとに違うので、NDF は数えない。リポジトリが数えて書いたファイル（形は `unused-features.schema.json`）を、
設定の `file` の場所から読む。場所を決めていないか、ファイルが無いリポジトリでは見張らない。
"""

from __future__ import annotations

import json
from typing import Optional

from ndf import contracts
from ndf.domains.queue.health import Asked, Reading

SCHEMA = contracts.schema_path("unused-features")


def measure_health(asked: Asked) -> Optional[Reading]:
    """リポジトリが数えた数字を読む。形が違えば `ContractError`。"""
    if asked.file is None or not asked.file.is_file():
        return None
    found = json.loads(asked.file.read_text(encoding="utf-8"))
    contracts.require_schema(found, SCHEMA, contracts.ContractError, str(asked.file))
    scope = [f"数えた時刻 {found['counted_at']}"]
    scope += [f"見た期間 {found['days']} 日"] if "days" in found else []
    scope += [f"数えた機能 {found['total']} 個"] if "total" in found else []
    names = [f"使われない機能: {name}" for name in (found["names"] if "names" in found else [])]
    return Reading(found["unused"], ("・".join(scope), *names))
