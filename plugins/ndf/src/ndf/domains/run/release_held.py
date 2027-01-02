"""版上げ（`ndf run --release`）の承認を待つ記録（`release-approval.json`）の読み取りと、渡された承認を受けるかの判定。

承認を求めた対象（版上げの PR の先頭か、固定したコミット）と材料を持つ。承認を求める所と、記録を書く所は `release` にある。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import github
from ndf.core import places
from ndf.domains.ask import approval_proof, kids
from ndf.domains.run import release_reask, release_route
from ndf.domains.run.release_base import Run

# 版上げの PR の承認の記録（`ndf run` の記録の保存先に置く）
APPROVAL_FILE = "release-approval.json"


def held_record(path: Path) -> dict[str, Any]:
    """承認を待つ記録（`APPROVAL_FILE`）の中身。無ければ空。"""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _asked_commit(held: Mapping[str, Any]) -> Optional[str]:
    """承認を待つ記録 `held` の先頭のコミット。版上げの PR を作らない形は、固定したコミット。"""
    return held.get("head") or held.get("commit")


def asked_head(folder: Path) -> Optional[str]:
    """承認を待つ記録の先頭のコミット（`folder` は `ndf run` の記録の保存先）。記録が無ければ None（#7740）。"""
    return _asked_commit(held_record(folder / APPROVAL_FILE))


def asked_for(held: Mapping[str, Any], pull: github.Pull) -> bool:
    """承認を待つ記録 `held` が、PR `pull` の今の先頭のものか。"""
    return (held.get("pr"), held.get("head")) == (pull.number, pull.head_sha)


def accepted(run: Run, held: Mapping[str, Any], same: bool, approve: bool) -> tuple[bool, Optional[str]]:
    """承認を待つ記録 `held` を承認済みとするかと、渡された承認 `approve` を受けない理由（本人の回答の証拠が無い。#7162）。
    `same` は、記録の対象が今の対象と同じか。"""
    if not same or held.get("approved") or not approve:
        return same and bool(held.get("approved")), None
    refused = _approval_refusal(run, held)
    return refused is None, refused


def _approval_refusal(run: Run, held: Mapping[str, Any]) -> Optional[str]:
    """承認を待つ記録 `held` に渡された承認を受けない理由。受けるなら None。"""
    refused = approval_proof.approval_refusal(run.hub.repo, None, _asked_commit(held), approval_proof.RELEASE_NAME)
    if refused is None and not held.get(kids.GUARDIAN) and release_route.needs_guardian(run):
        return f"リリースは{kids.GUARDIAN_ONLY}。`ndf supervisor --approve release --head <先頭> --guardian` で承認する"
    return refused


def keep_arrived_approval(run: Run) -> None:
    """渡された承認を、CI の待ちなどで止まる前に、承認を待つ記録へ残す。取り直すときに、承認済みだったと分かるようにするだけで、承認とは数えない（#7774）。"""
    path = places.prepare("ndf-run", run.git.workdir()) / APPROVAL_FILE
    held = held_record(path)
    if _approval_refusal(run, held) is None:
        release_reask.note_answered(path, held)


def keep_answerer(main: Path, by: Optional[str]) -> None:
    """承認を待つ記録に、承認した人の名前 `by` を残す。承認を受けるかは、後の版上げが決める（#8248）。"""
    path = places.resolve("ndf-run", main) / APPROVAL_FILE
    release_reask.note_answerer(path, held_record(path), by)


def keep_guardian_approval(main: Path, head: str) -> bool:
    """承認を待つ記録に、見守る人が先頭 `head`（前方一致）を承認したことを残す。記録が別の先頭のものなら、残さずに偽。
    先頭が変われば記録ごと作り直すので、この承認は新しい先頭には効かない。"""
    path = places.resolve("ndf-run", main) / APPROVAL_FILE
    held = held_record(path)
    if not str(_asked_commit(held)).startswith(head):
        return False
    path.write_text(json.dumps({**held, kids.GUARDIAN: True}, ensure_ascii=False) + "\n", encoding="utf-8")
    return True
