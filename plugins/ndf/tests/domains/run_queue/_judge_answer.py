"""`ndf supervisor` の判断の AI の回答（`workflow/queue/judge.schema.json`）の偽物。項目の既定値に、テストが変える値を重ねる。"""

from __future__ import annotations

from typing import Any


def answer(**over: Any) -> dict[str, Any]:
    return {
        "close": [],
        "merge": [],
        "append": [],
        "queue": [],
        "drop": [],
        "ask": [],
        "decide": [],
        "to_check": [],
        "stocktake": [],
        "stuck": [],
        "approvals": [],
        "require_approval": [],
        "wait_human": [],
        "hold": [],
        "merge_first": [],
        "blocked_by": [],
        "remove_blocked_by": [],
        "release": None,
        "release_basis": "library",  # minor・major を選べるリポジトリ。人に使われるものの扱いは test_queue_release_basis が見る
        "release_answered": False,
        "release_until": None,
        "release_changes": [],
        "release_resolved": False,
        "release_approval": False,
        "release_material": None,
        "ndf_bugs": [],
        "pairs": [],
        "counterparts": [],
        "themes": [],
        "policy_order": [],
        "stopping_bugs": [],
        "theme_clashes": [],
        "out_of_scope": [],
        "evidence": "値",
        **over,
    }
