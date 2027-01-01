"""本番ブランチを開発のブランチへ戻す工程の部品: 戻す必要の判断・戻す PR の用意（#6008）と、戻す所で止まった版上げの記録（#6822）。

戻す PR がマージされた後は、止まった版上げの実行し直しと、新しい版上げの指示が、GitHub の上では同じ状態に見える。そこで、出した後に
戻し始めたら、記録の保存先の `RECORD` に出したバージョンと戻す PR の番号を残し、リリースを終えたら消す。次の実行は、記録があれば
そのリリースの残りだけを行い、無ければ新しい版上げとして扱う。書くのは版上げのロックを持つプロセスだけである。
"""

from __future__ import annotations

from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import github, github_create
from ndf.core import branch_strategy, pull_setting
from ndf.core.json_files import read_json, write_json
from ndf.domains.release import gather, included_decide
from ndf.domains.run import destination
from ndf.domains.run.release_base import Run

RECORD = "release-unsynced.json"
# 続きだけを行って終えたときに、結果の文に足す知らせ
NEXT = "新しい版上げは、もう一度打つと始まる"


def keep_unsynced(folder: Path, version: Optional[str], pull: Optional[int]) -> None:
    """`version` を出した後の戻しを始めたことを残す。`pull` は戻す PR の番号（まだ作っていなければ None）。
    `version` が None（出す前の戻し）なら、終えていないリリースが無いので残さない。"""
    if version is not None:
        write_json(folder / RECORD, {"version": version, "pr": pull})


def unsynced(folder: Path) -> Optional[dict[str, Any]]:
    """戻す所で止まった版上げの `version` と `pr`。無ければ None。"""
    return read_json(folder / RECORD)


def forget_unsynced(folder: Path) -> None:
    """記録を消す。次の実行は新しい版上げになる。"""
    (folder / RECORD).unlink(missing_ok=True)


def sync_due(run: Run) -> bool:
    """本番ブランチを開発のブランチへ戻す必要があるか（戻すリリース方式で、本番ブランチの先頭が開発のブランチに入っていない）。"""
    base = run.strategy.base
    if not branch_strategy.route_of(run.strategy).sync or base == run.target:
        return False
    for name in (run.target, base):
        gather.fetch(run.git, run.remote, name)
    return not run.git.is_ancestor(f"{run.remote}/{run.target}", f"{run.remote}/{base}")


def sync_pull(run: Run, base: str) -> github.Pull:
    """本番ブランチを `base` へ戻す開いた PR。無ければ作り、並んだ別の実行が先に作っていればそれを使う。"""
    found = run.hub.open_pulls_of_head(run.target, 1, base)
    if found:
        return found[0]
    title = included_decide.SYNC_TITLE.format(production=run.target, base=base)
    settings = partial(destination.project_at, run.git.workdir(), f"{run.remote}/{base}")
    try:
        made = github_create.create_pull(run.hub, run.target, base, title, "", pull_setting.assignees(settings))
        return run.hub.pull(int(made["number"]))
    except github.GitHubError as exc:
        found = run.hub.open_pulls_of_head(run.target, 1, base) if exc.status == HTTPStatus.UNPROCESSABLE_ENTITY else []
        if not found:
            raise
        return found[0]
