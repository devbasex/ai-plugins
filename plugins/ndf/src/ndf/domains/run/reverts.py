"""マージした PR を取り消した（revert した）PR かコミットを、既定ブランチの履歴から見つけ、Issue の集計の行に結ぶ（#6824）。

取り消しは、コミットの本文の `This reverts commit <sha>.`（`git revert` が書く）か `Reverts <owner/repo>#<番号>`（GitHub の revert の PR が書く）で見る。
取り消しをさらに取り消した（出し直した）コミットは、元の PR の取り消しとして数えない。取り消しの連なりをたどり、元の PR から奇数段目だけを取り消しにする。
コミットの PR の番号は、件名の末尾の `(#<番号>)`（squash でマージした PR の件名）から読む。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git

_SHA = re.compile(r"^This reverts commit ([0-9a-f]{7,40})", re.MULTILINE)
_PULL = re.compile(r"^Reverts (?:[\w.-]+/[\w.-]+)?#(\d+)\s*$", re.MULTILINE)
_OWN = re.compile(r"\(#(\d+)\)\s*$")
# `git log` の 1 件の区切り（コミットの本文に出てこない制御文字）
_END = "\x1e"


def subject_pull(message: str) -> Optional[int]:
    """コミットの件名の末尾の `(#<番号>)` の PR の番号。無ければ None。"""
    found = _OWN.search(message.split("\n", 1)[0])
    return int(found[1]) if found else None


def reverted(commits: Sequence[tuple[str, str]]) -> dict[int, list[str]]:
    """コミット（sha と本文）から、取り消された PR の番号 → 取り消した PR（`#<番号>`）かコミット（sha の先頭 12 文字）。
    取り消しの取り消し（出し直し）は数えない。履歴に無いコミットを取り消したものは、元の PR が分からないので数えない。"""
    by_pull = {p: sha for sha, m in commits if (p := subject_pull(m)) is not None}
    messages = dict(commits)

    def target(message: str) -> Optional[str]:
        if (found := _SHA.search(message)) is not None:
            return next((sha for sha in messages if sha.startswith(found[1])), None)
        found = _PULL.search(message)
        return by_pull.get(int(found[1])) if found else None

    out: dict[int, list[str]] = {}
    for sha, message in commits:
        depth, now, seen = 0, target(message), {sha}
        root = None
        while now is not None and now not in seen:  # 同じコミットは 2 度たどらない
            seen.add(now)
            depth, root, now = depth + 1, now, target(messages[now])
        if root is None or depth % 2 == 0 or (pull := subject_pull(messages[root])) is None:
            continue
        own = subject_pull(message)
        out.setdefault(pull, []).append(f"#{own}" if own is not None else sha[:12])
    return out


def with_reverts(items: Sequence[Mapping[str, Any]], found: Optional[Mapping[int, Sequence[str]]]) -> list[dict[str, Any]]:
    """集計の行に、その Issue の PR を取り消したもの（`reverted_by`。無ければ空）を添える。履歴を読めなかった（`found` が None）なら None のまま。"""
    if found is None:
        return [dict(i) for i in items]
    return [{**i, "reverted_by": list(found[i["pr"]]) if i["pr"] in found else []} for i in items]


def read_reverted(main: Path) -> dict[int, list[str]]:
    """`main` の作業場所の、リモートの既定ブランチ（分からなければ HEAD）の履歴から取り消しを見つける。git が失敗すれば `GitError`。"""
    repo = git.Git(main)
    branch = repo.remote_default_branch()
    log = repo.log_of(f"{repo.remote()}/{branch}" if branch else "HEAD", f"--format=%H%n%B{_END}")
    commits = [tuple(part.strip().split("\n", 1)) for part in log.split(_END) if part.strip()]
    return reverted([(c[0], c[1] if len(c) > 1 else "") for c in commits])


def marked(items: Sequence[Mapping[str, Any]], main: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """集計の行に取り消しを添えたものと警告。履歴を読めなければ、取り消しを分からないまま（None）にして理由を警告に返す（集計は止めない）。"""
    try:
        return with_reverts(items, read_reverted(main)), []
    except git.GitError as exc:  # 外部コマンド: 読めない履歴は取り消しを空にせず分からないとして出し、集計は続ける
        return with_reverts(items, None), [f"既定ブランチの履歴を読めず、取り消した PR を数えなかった（{exc}）"]
