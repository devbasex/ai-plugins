"""本番へ入ったまとめの PR（上げる単位が無いまとめ。#5119）の、入ったコミットのバージョン。

まとめの PR はバージョンを上げないので、リリース記録を持たない。まとめたリリースの結果（レーンの文脈の `product_version`）には、
入ったコミットで保存先から読んだ代表の単位のバージョンを返す（代表の単位は、版上げの PR のブランチ名のバージョンを決めるのと同じ規則）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.adapters import git as git_mod
from ndf.adapters.github_pulls import Pull
from ndf.contracts import result
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, record
from ndf.domains.release import version_store as store_mod


class BundleVersionError(record.RecordError):
    """入ったコミットを取得できないか、バージョンを読めない。"""


def result_of(tool: str, root: Path, strategy: Strategy, repo: str, pull: Pull, unmerged: str) -> dict[str, Any]:
    """まとめの PR `pull` が入ったコミットの代表の単位のバージョンの結果（`records --landed` の結果の形。`bundle` を足す）。
    本番ブランチへマージしていなければ、停止理由 `unmerged` の停止の結果。コミットを取得できないか、バージョンを読めなければ `BundleVersionError`。"""
    if not (pull.merged and pull.base_ref == strategy.production and pull.merge_sha):
        return result.stopped(tool, unmerged, f"#{pull.number} は {strategy.production} へマージしたまとめの PR でない")
    name, version = _version_at(root, strategy, repo, pull)
    outputs = dict(version=version, included=[], holders=[], bundle=True)
    return result.result(tool, result.OK, f"まとめの PR #{pull.number} が入ったコミットの {name} は v{version}", outputs=outputs)


def _version_at(root: Path, strategy: Strategy, repo: str, pull: Pull) -> tuple[str, str]:
    """マージ済みのまとめの PR `pull` が入ったコミットの、代表の単位の（名前, バージョン）。"""
    repo_git = git_mod.Git(root)
    fetched = repo_git.fetch_commits(repo_git.remote(), [pull.merge_sha])
    if fetched.returncode != 0:
        raise BundleVersionError(f"#{pull.number} が入ったコミット {pull.merge_sha} を取得できない")
    store = store_mod.load(root, strategy, repo)
    try:
        units = store.units_at(repo_git, pull.merge_sha)
        name = assemble.branch_unit_name([u.name for u in units], strategy.release_plugin)
        version = store.read(repo_git, pull.merge_sha, next(u for u in units if u.name == name))
    except (store_mod.StoreError, assemble.AssembleError) as exc:
        raise BundleVersionError(f"#{pull.number} が入ったコミットのバージョンを読めない: {exc}") from None
    if version is None:
        raise BundleVersionError(f"#{pull.number} が入ったコミットに {name} のバージョンが無い")
    return name, version
