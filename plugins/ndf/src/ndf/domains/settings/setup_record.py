"""「NDF の設定を行うか」への回答を、既定のブランチの `.ndf/upgrades.json` へ直接入れる（#7944）。

ほかの PC と clone にすぐ伝え、同じことを人に二度聞かないためである。変えるのは記録のファイルだけで、作業場所の書きかけは入れない。
ブランチの保護で断られたら PR にする。リモートか、その既定のブランチが無ければ、作業場所のファイルに書く。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ndf import identity
from ndf.adapters.git import HEADS, Git, GitError
from ndf.adapters.git_remote import fetch_ref, served_default_branch
from ndf.adapters.github import GitHub, client
from ndf.adapters.github_create import ME, create_pull
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import limits
from ndf.core import settings, upgrades
from ndf.domains.settings import default_branch as target
from ndf.domains.settings.upgrades import change_record

PATH = f"{settings.SETTINGS_DIR}/{upgrades.RECORD}"
# 保護で断られたときに PR を作るブランチの始まり。回答ごとに分け、前の回答のブランチを書き換えない
BRANCH = f"{identity.FIXED_WORDS['workflow_namespace']}/settings-setup-"
TITLE = "「NDF の設定を行うか」の回答を記録する"
LIMIT = "settings.setup-push"

# リモートの GitHub への口を返す: git とリモートの名前
HubOf = Callable[[Git, str], GitHub]


def github_of(git: Git, remote: str) -> GitHub:
    """リモートの GitHub への口。GitHub のリポジトリでなければ `GitError`。"""
    return GitHub(git.remote_repo(remote), client())


def put_setup(top: Path, main: Path, row: Mapping[str, Any], said: str, hub_of: HubOf) -> str:
    """回答の行 `row` を入れ、入れた所を返す。`said` は回答の文。入れられなければ `GitError`。"""

    def answered(before: upgrades.Record) -> upgrades.Record:
        return before._replace(setup=dict(row))

    git = Git(top, env={"LC_ALL": "C"}, deadline=time.monotonic() + limits.seconds(LIMIT))
    remote = git.remote() if git.run("remote").split() else None
    name = served_default_branch(git, remote) if remote is not None else None
    if remote is None or name is None:
        change_record(top, main, answered)
        return f"リモートの既定のブランチがまだ無いので、作業場所の {PATH} に書いた"
    story = f"{TITLE}\n\n{said}。変えたのは {PATH} の setup だけで、設定の値は変わらない。"

    def make() -> target.Made:
        base = fetch_ref(git, remote, f"{HEADS}{name}", probe=True)
        data = answered(upgrades.whole_record(target.committed_repo(git, base))).written()
        return target.Made(target.commit_settings(git, base, PATH, data, story), name, data)

    got = target.put_on_default(make, lambda made: target.push_commit(git, remote, made.commit, made.name))
    if got.protected:
        url = _pull_answer(git, remote, got.made, story.partition("\n\n")[2], hub_of)
        return f"ブランチの保護で直接は入れられず、PR {url} を作った。マージすると {name} に入る"
    where = f"{name} のコミット {got.made.commit[:7]} で {PATH} に入れた"
    if target.branch_here(git) == name and target.forward_here(git, got.made.commit):
        return where
    return f"{where}。手元のファイルは変えていないので、{name} を pull するまで手元には無い"


def _pull_answer(git: Git, remote: str, made: target.Made, body: str, hub_of: HubOf) -> str:
    """同じコミットを PR にして URL を返す。GitHub のリモートでなければ、ブランチを push する前に止まる。"""
    hub, branch = hub_of(git, remote), f"{BRANCH}{made.commit[:12]}"
    target.check_pull_pushed(target.push_commit(git, remote, made.commit, branch))
    try:
        return str(create_pull(hub, branch, made.name, TITLE, body, lambda: [ME])["html_url"])
    except GitHubError as exc:
        raise GitError(f"ブランチ {branch} は push したが、PR を作れなかった: {exc}") from exc
