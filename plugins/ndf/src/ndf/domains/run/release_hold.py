"""版上げの承認を受けてから、そのマージが終わるか止まるまで、版上げの PR と衝突する PR のマージを止める（#7754）。

止める求め（記録の保存先の `RECORD`）は、版上げの PR と承認した先頭を持つ。承認を受けた `ndf supervisor` が書き、続きを進める
`ndf run --release` が自分のものに書き直して、マージした後か止まったときに外す。書いたプロセスが生きている間だけ効くので、
落ちた版上げは止めを残さない。

`ndf run` は、順番を待つ間（`order.wait_base`）・マージを送る直前・merge queue で待つ間に読む。止めるのは、版上げの PR と同じブランチへ
入り、版上げの PR の先頭と実際に衝突する PR だけである（`git merge-tree` で試す。試せなければ止める）。デフォルトブランチの CI を直す
Issue は止めない（直らないと版上げも始まらない）。
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git_merge
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_pulls import Pull
from ndf.core.json_files import read_json, write_json
from ndf.domains.run import merge_hold
from ndf.domains.run.ai import Failed

RECORD = "release-hold.json"


class Held(Failed):
    """承認済みの版上げの PR と衝突するので、まだマージしない。版上げが終わるのを待ってからやり直す。"""


def hold_conflicts(folder: Path, pull: int, head: str, base: str) -> None:
    """`base` へ入る版上げの PR `pull` の先頭 `head` と衝突する PR のマージを止める。"""
    write_json(folder / RECORD, {**merge_hold.hold_owner(), "pr": pull, "head": head, "base": base})


def hold_approved(folder: Path, record: Mapping[str, Any]) -> None:
    """承認を待っていた版上げの記録 `record`（`release_held.APPROVAL_FILE`）の PR のために止める。PR を作らない版上げは衝突しないので止めない。"""
    if "pr" in record and "base" in record:  # 前のバージョンの記録はマージ先を持たない
        hold_conflicts(folder, record["pr"], record["head"], record["base"])


def lift(folder: Path) -> None:
    """このプロセスが書いた止めを外す。続きを進めるプロセスが書き直したものは残す。"""
    held = read_json(folder / RECORD)
    if held is not None and held["pid"] == os.getpid():
        (folder / RECORD).unlink(missing_ok=True)


@contextmanager
def lifted_after(folder: Path) -> Iterator[None]:
    """版上げがどう終わっても、この間に書いた止めを外す。"""
    try:
        yield
    finally:
        lift(folder)


def _conflicted_files(git: Git, ours: str, theirs: str) -> str:
    """`ours` と `theirs` をマージすると衝突するファイル。無ければ空。試せなければ、その理由。"""
    try:
        missing = sorted(git.missing_objects([ours, theirs]))
        if missing:
            git.fetch_commits(git.main_and_remote()[1], missing)
        return "・".join(git_merge.merged_tree(git, ours, theirs)[1])
    except GitError as exc:
        return f"（衝突するかを試せない: {exc}）"


def waits_for_release(folder: Path, number: int, git: Git, head: str, base: str) -> Optional[str]:
    """Issue `number` の PR（先頭 `head`・マージ先 `base`）のマージを止める理由。止めなければ None。"""
    held: Optional[dict[str, Any]] = merge_hold.live_hold(folder / RECORD)
    if held is None or held["base"] != base or merge_hold.fixes_base(folder, number):
        return None
    files = _conflicted_files(git, head, held["head"])
    return f"承認済みの版上げの PR #{held['pr']} と {files} で衝突するので、版上げのマージが終わるのを待つ" if files else None


def pull_wait(folder: Path, number: int, git: Git, pull: Pull) -> Optional[str]:
    """`waits_for_release` を、GitHub から読んだ PR `pull` で確かめる。"""
    if merge_hold.live_hold(folder / RECORD) is None:
        return None
    return waits_for_release(folder, number, git, pull.head_sha, pull.base_ref)


def refuse_held(folder: Path, number: int, git: Git, pull: Pull) -> None:
    """マージを止める理由があれば `Held`。"""
    reason = pull_wait(folder, number, git, pull)
    if reason is not None:
        raise Held(reason)
