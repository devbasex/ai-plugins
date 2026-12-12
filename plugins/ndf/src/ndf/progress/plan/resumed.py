"""`start` が残す再開の記録 `plan_resumed`（#5550）: 失敗した実行の ID と `--rerun` の ID を読み、検査する。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from ndf.progress import model

KIND = "plan_resumed"


@dataclass(frozen=True)
class Resumed:
    """ある失敗した実行について、`start` が残した再開の指示。`failed` は `start` の時点で失敗していたこと、`rerun` は `--rerun` で流し直しを指したこと。"""

    failed: bool
    rerun: bool


def _listed(payload: Optional[Mapping[str, Any]], key: str) -> list[Any]:
    found = None if payload is None else payload.get(key)
    return found if isinstance(found, list) else []


def resumed_for(events: Sequence[model.Event], workflow_id: str) -> Resumed:
    """イベント `plan_resumed` の中身の `failed`・`rerun` に `workflow_id` を含むものがあるか。時刻は比べない。"""
    bodies = [e.draft.payload for e in events if e.draft.kind == KIND]
    return Resumed(
        failed=any(workflow_id in _listed(b, "failed") for b in bodies),
        rerun=any(workflow_id in _listed(b, "rerun") for b in bodies),
    )


def check_rerun(failed: Sequence[str], rerun: Sequence[str]) -> None:
    """`--rerun` の ID が、`start` の時点で失敗していた実行（`failed`）に無ければ断る。"""
    missing = [w for w in rerun if w not in failed]
    if missing:
        raise model.Refused(f"--rerun の実行 {'・'.join(missing)} は、失敗した実行の記録に無い（失敗していない実行か、別の計画の実行）")
