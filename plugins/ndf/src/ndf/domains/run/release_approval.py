"""版上げ（`release`）が承認を待つ記録と、承認を待つ版上げの PR の取り下げ・作り直し（#7280・#7754）。"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import github
from ndf.core import places
from ndf.domains.run.release_base import ReleaseError, Run

# 版上げの PR の承認の記録（`ndf run` の記録の保存先に置く）
APPROVAL_FILE = "release-approval.json"


def held_record(path: Path) -> dict[str, Any]:
    """承認を待つ記録（`APPROVAL_FILE`）の中身。無ければ空。"""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def asked_commit(held: Mapping[str, Any]) -> Optional[str]:
    """承認を待つ記録 `held` の先頭のコミット。版上げの PR を作らない形は、固定したコミット。"""
    return held.get("head") or held.get("commit")


def asked_head(folder: Path) -> Optional[str]:
    """承認を待つ記録の先頭のコミット（`folder` は `ndf run` の記録の保存先）。記録が無ければ None（#7740）。"""
    return asked_commit(held_record(folder / APPROVAL_FILE))


def asked_for(held: Mapping[str, Any], pull: github.Pull) -> bool:
    """承認を待つ記録 `held` が、PR `pull` の今の先頭のものか。"""
    return (held.get("pr"), held.get("head")) == (pull.number, pull.head_sha)


def withdraw(hub: github.GitHub, folder: Path, pull: str) -> None:
    """承認を待つ版上げを取り下げる（#7280）。版上げの PR `pull`（URL。作らない形なら空）を閉じ、承認を待つ記録（固定したコミットも）と、急ぎの直しのブランチを消す。
    次の版上げは、その時の先頭から PR かコミットを選び直し、もう一度承認を求める。`folder` は `ndf run` の記録の保存先。2 度呼んでもよい。"""
    if pull:
        hub.close_pull(int(pull.rsplit("/", 1)[1]))
    held = held_record(folder / APPROVAL_FILE)
    if "branch" in held:
        try:
            hub.rest("DELETE", f"/repos/{hub.repo}/git/refs/heads/{held['branch']}")
        except github.GitHubError as exc:
            if exc.status not in (HTTPStatus.NOT_FOUND, HTTPStatus.UNPROCESSABLE_ENTITY):  # もう無いブランチは 422 で返る
                raise
    (folder / APPROVAL_FILE).unlink(missing_ok=True)


class Remake(ReleaseError):
    """版上げの PR がマージ先と衝突していたので閉じた。今の先頭から作り直す。"""


def drop_conflicted(run: Run, pull: github.Pull) -> bool:
    """開いている版上げの PR がマージ先と衝突していれば閉じる。閉じたら真。前の承認を使わないよう、承認を待つ記録も置き換える。"""
    if pull.merged or pull.state != "open" or pull.mergeable is not False:
        return False
    run.hub.close_pull(pull.number)
    path = places.prepare("ndf-run", run.git.workdir()) / APPROVAL_FILE
    path.write_text(json.dumps({"remade_from": pull.number}) + "\n", encoding="utf-8")
    print(f"版上げの PR #{pull.number} は {pull.base_ref} と衝突したので閉じて、作り直す", file=sys.stderr, flush=True)
    return True
