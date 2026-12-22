"""マージで、衝突を解いている先の PR をまた衝突させるかを、`git merge-tree` で試す（#6969）。

ファイルの重なりでなく、実際に衝突するかで決める。マージで作り直すファイル（`regenerate`）は、AI を呼ばずに解けるので数えない。
先の PR の先頭と、解き始めたときのマージ先は、押さえ（`order.RESOLVING_HEAD`・`order.RESOLVING_BASE`）から読む。手元に無いコミットは取ってくる。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.adapters import git_merge
from ndf.adapters.git import Git, GitError
from ndf.domains.run import destination, order, regenerate
from ndf.domains.run.flow import Job


def conflicted(job: Job, git: Git, ours: str, theirs: str) -> set[str]:
    """`ours` と `theirs` をマージすると衝突するファイル。作り直すファイルは除く。"""
    return set(regenerate.without_generated(job, git_merge.merged_tree(git, ours, theirs)[1]))


def new_conflicts(job: Job, git: Git, head: str, since: str, ref: str) -> set[str]:
    """先頭 `head` の PR が、マージ先 `since` とすでに衝突しているほかに、`ref` をマージすると新しく衝突するファイル。"""
    return conflicted(job, git, head, ref) - conflicted(job, git, head, since)


def checker(job: Job) -> order.Collides:
    """`order.wait_turn` に渡す、衝突を解いている先の押さえ `hold` を、自分の先頭（`mine` が真）か、いまのマージ先（偽）のマージが
    また衝突させるかを返す関数。先の PR の先頭を押さえから読めないか、試せなければ偽（今までどおり追い越す）。同じコミットの組は試し直さない。"""
    git, remote = Git(job.tree), job.data["remote"]
    base = f"{remote}/{job.data['base']}"
    seen: dict[tuple[str, str, str], bool] = {}

    def collides(hold: Mapping[str, Any], mine: bool) -> bool:
        head, since = hold.get(order.RESOLVING_HEAD), hold.get(order.RESOLVING_BASE)
        if not head or not since:  # 前のバージョンの押さえ
            return False
        try:
            if not mine:
                with destination.SHARED:
                    git.fetch_branch_or_raise(remote, job.data["base"])
            missing = sorted(git.missing_objects([head, since]))
            if missing:
                with destination.SHARED:
                    git.fetch_commits(remote, missing)
            key = (head, since, git.rev_parse("HEAD" if mine else base))
            if key not in seen:
                seen[key] = bool(new_conflicts(job, git, *key))
            return seen[key]
        except GitError as exc:
            job.say(f"衝突を解いている PR をまた衝突させるかを試せない（今までどおり追い越す）: {exc}")
            return False

    return collides
