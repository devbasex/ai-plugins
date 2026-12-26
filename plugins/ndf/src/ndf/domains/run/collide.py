"""マージで、衝突を解いている先の PR をまた衝突させるか（#6969）と、順番を待つ先の PR と実際に衝突するか（#6980）を、`git merge-tree` で試す。

ファイルの重なりでなく、実際に衝突するかで決める。マージで作り直すファイル（`regenerate`）は、AI を呼ばずに解けるので数えない。
先の PR の先頭と、解き始めたときのマージ先は、押さえ（`order.RESOLVING_HEAD`・`order.RESOLVING_BASE`）から読む。手元に無いコミットは取ってくる。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.adapters import git_merge
from ndf.adapters.git import Git, GitError
from ndf.domains.run import destination, order, record, regenerate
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


def apart(job: Job) -> order.Apart:
    """`order.wait_turn` に渡す、先の相手の押さえ（Issue の番号 → 押さえ）のうち、自分の先頭とマージしても衝突しない相手の番号を返す関数（#6980）。

    先の PR の先頭（`order.HEAD`）を、いまのマージ先とすでに衝突しているほかに、自分の先頭と新しく衝突させるかで試す。自分の先頭・相手の先頭・
    マージ先の組ごとに結果を使い回し、どれかが動けば試し直す。先頭を押さえから読めないか、試せなければ衝突しないとはみなさない（ファイルの重なりで待つ）。"""
    git, remote = Git(job.tree), job.data["remote"]
    seen: dict[tuple[str, str, str], bool] = {}

    def clear(claims: Mapping[int, Mapping[str, Any]]) -> set[int]:
        heads = {n: h[order.HEAD] for n, h in claims.items() if h.get(order.HEAD)}
        if not heads:
            return set()
        try:
            with destination.SHARED:
                git.fetch_branch_or_raise(remote, job.data["base"])
            mine, since = git.rev_parse("HEAD"), git.rev_parse(f"{remote}/{job.data['base']}")
        except GitError as exc:
            job.say(f"先の PR と衝突するかを試せない（ファイルの重なりで待つ）: {exc}")
            return set()
        return {n for n, head in heads.items() if _clean(n, (mine, since, head))}

    def _clean(number: int, key: tuple[str, str, str]) -> bool:
        if key not in seen:
            seen[key] = _clean_now(number, key)
        return seen[key]

    def _clean_now(number: int, key: tuple[str, str, str]) -> bool:
        try:
            if git.missing_objects([key[2]]):
                with destination.SHARED:
                    git.fetch_commits(remote, [key[2]])
            return not new_conflicts(job, git, *key)
        except GitError as exc:
            job.say(f"{record.shown_number(job.folder, number)} と衝突するかを試せない（ファイルの重なりで待つ）: {exc}")
            return False

    return clear
