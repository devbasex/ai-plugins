"""承認を待つ版上げの PR の取り下げと、衝突した版上げの PR の作り直し（#7280・#7754）。承認を待つ記録は `release_held` が読む。"""

from __future__ import annotations

import sys
from http import HTTPStatus
from pathlib import Path

from ndf.adapters import github
from ndf.core import places
from ndf.domains.run import release_held, release_reask
from ndf.domains.run.release_base import ReleaseError, Run


def withdraw(hub: github.GitHub, folder: Path, pull: str) -> None:
    """承認を待つ版上げを取り下げる（#7280）。版上げの PR `pull`（URL。作らない形なら空）を閉じ、承認を待つ記録（固定したコミットも）から続けないようにし、急ぎの直しのブランチを消す。
    次の版上げは、その時の先頭から PR かコミットを選び直し、もう一度承認を求める。`folder` は `ndf run` の記録の保存先。2 度呼んでもよい。"""
    if pull:
        hub.close_pull(int(pull.rsplit("/", 1)[1]))
    held = release_held.held_record(folder / release_held.APPROVAL_FILE)
    if "branch" in held:
        try:
            hub.rest("DELETE", f"/repos/{hub.repo}/git/refs/heads/{held['branch']}")
        except github.GitHubError as exc:
            if exc.status not in (HTTPStatus.NOT_FOUND, HTTPStatus.UNPROCESSABLE_ENTITY):  # もう無いブランチは 422 で返る
                raise
    release_reask.keep_withdrawn(folder / release_held.APPROVAL_FILE, held)


class Remake(ReleaseError):
    """版上げの PR がマージ先と衝突していたので閉じた。今の先頭から作り直す。"""


def drop_conflicted(run: Run, pull: github.Pull) -> bool:
    """開いている版上げの PR がマージ先と衝突していれば閉じる。閉じたら真。承認を待つ記録には、承認を取り直す理由として衝突を残す
    （前の承認は PR の番号が違うので、作り直した PR の承認にはならない）。"""
    if pull.merged or pull.state != "open" or pull.mergeable is not False:
        return False
    run.hub.close_pull(pull.number)
    path = places.prepare("ndf-run", run.git.workdir()) / release_held.APPROVAL_FILE
    release_reask.note_conflicted(path, release_held.held_record(path), pull.number)
    print(f"版上げの PR #{pull.number} は {pull.base_ref} と衝突したので閉じて、作り直す", file=sys.stderr, flush=True)
    return True
