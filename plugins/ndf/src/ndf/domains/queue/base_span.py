"""デフォルトブランチの今の先頭と、前のバージョンからの範囲を読む（GitHub の写しは持たず、そのつど取得する）。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, github
from ndf.domains.queue import judge_materials
from ndf.domains.queue.ndf_bug import filed_from
from ndf.domains.release import gather
from ndf.domains.run.issues import GitHubIssues, issue_repo
from ndf.domains.run.outside import Failed


class Base(NamedTuple):
    """取得し直したデフォルトブランチ。`head` は先頭のコミット。"""

    git: git.Git
    branch: str
    head: str


def refresh_base(repo_git: git.Git, branch: Optional[str] = None) -> Base:
    """デフォルトブランチ（`branch` を渡せばそのブランチ）を取得して読む。"""
    remote = repo_git.remote()
    branch = branch if branch is not None else repo_git.remote_default_branch(remote)
    if branch is None:
        raise Failed(f"{remote} の既定ブランチが分からない")
    repo_git.fetch_branch_or_raise(remote, branch)
    return Base(repo_git, branch, repo_git.run("rev-parse", f"{remote}/{branch}").strip())


def latest_version(base: Base) -> str:
    """リモートのタグを取得してから読む、デフォルトブランチの今のバージョン（`previous_version` の値）。

    CD はマージの後にタグを付け、`refresh_base` はタグを取得しない。取得に失敗しても手元のタグで読む。"""
    try:
        gather.fetch_tags(base.git, base.git.remote())
    except git.GitError as exc:
        print(f"リモートのタグを取得できない: {exc}", file=sys.stderr, flush=True)
    return previous_version(base)[0]


def previous_version(base: Base) -> tuple[str, str]:
    """前のバージョン（デフォルトブランチから届く最も新しいタグ。無ければ最初のコミット）と、その時刻。"""
    tagged = base.git.attempt("describe", "--tags", "--abbrev=0", base.head)
    since = tagged.stdout.strip() if tagged.returncode == 0 else base.git.run("rev-list", "--max-parents=0", base.head).split()[-1]
    return since, base.git.run("log", "-1", "--format=%cI", since).strip()


def version_time(base: Base) -> Optional[str]:
    """最新のバージョンの時刻。リモートのタグを取得してから読む。バージョンのタグが 1 つも無ければ None。"""
    if not base.git.run("tag", "--list", latest_version(base)).strip():  # タグが無ければ、最初のコミットが返る
        return None
    return previous_version(base)[1]


def _search(hub: github.GitHub, terms: str, event: str, at: str) -> list[dict[str, Any]]:
    """`event`（`merged`・`closed`）が `at` より後の、`terms` に合う Issue か PR（GitHub の検索の先頭の 100 件）。"""
    after = datetime.fromisoformat(at).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    query = f"repo:{hub.repo} {terms} {event}:>{after}"
    return GitHubIssues.of(hub).search(query)


def pulls_merged_after(hub: github.GitHub, branch: str, at: str) -> list[dict[str, Any]]:
    """`at` より後に `branch` へマージした PR（先頭の 100 件。起点の値はそれより小さい）。"""
    return _search(hub, f"is:pr is:merged base:{branch}", "merged", at)


def merged_material(hub: github.GitHub, branch: str, at: str) -> list[dict[str, Any]]:
    """`pulls_merged_after` の PR を、判断の材料に載せる形（番号・題・本文の先頭）にしたもの。"""
    found = pulls_merged_after(hub, branch, at)
    return [{"number": p["number"], "title": p["title"], "body": judge_materials.head(p["body"])} for p in found]


def downstream(hub: github.GitHub, since: str, at: str) -> list[dict[str, Any]]:
    """利用先のリポジトリの開いた Issue が blocked by に持つ、前のバージョン `since`（時刻 `at`）の後に閉じた Issue（#5938）。

    閉じたのにリリース済みのバージョンに入っていない直しで、利用先が待っている。バージョンを出す理由として判断の材料に載せる。"""
    out: list[dict[str, Any]] = []
    for i in _search(hub, "is:issue is:closed", "closed", at):
        if not judge_materials.blocking_count(i):
            continue
        waiting = [
            {"repo": issue_repo(w), "number": w["number"], "title": w["title"]}
            for w in GitHubIssues.of(hub).blocking_rows(int(i["number"]))
            if w["state"] == "open" and issue_repo(w) != hub.repo
        ]
        if waiting:
            out.append({"issue": i["number"], "title": i["title"], "since": since, "waiting": waiting})
    return out


def consumers_waiting(hub: github.GitHub, since: str, at: str) -> bool:
    """利用先が待っている直しが、前のバージョン `since`（時刻 `at`）の後に入ったか（#6076）。

    利用先の開いた Issue が blocked by に持つもの（`downstream`）か、ほかのリポジトリの起票元のラベルがあり、完了として閉じたもの。"""
    own = {None, hub.repo}
    closed = _search(hub, "is:issue is:closed reason:completed", "closed", at)
    return any(filed_from([label["name"] for label in i["labels"]]) not in own for i in closed) or bool(downstream(hub, since, at))
