"""本番へ入ったまとめの PR（上げる単位が無いまとめ。#5119）の、入ったコミットのバージョン。

まとめの PR はバージョンを上げないので、リリース記録を持たない。まとめたリリースの結果（レーンの文脈の `product_version`）には、
入ったコミットで保存先から読んだ代表の単位のバージョンを返す（代表の単位は、版上げの PR のブランチ名のバージョンを決めるのと同じ規則）。
届け先（`delivery`）も、記録の時点のメインディレクトリの設定でなく入ったコミットの設定から決める（その間に設定が変わると、入れていない
届け先を記録する）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git as git_mod
from ndf.adapters.github import GitHub
from ndf.adapters.github_pulls import Pull
from ndf.contracts import result
from ndf.contracts.worker_kinds import DELIVERY
from ndf.core import branch_strategy, production_delivery
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, record
from ndf.domains.release import version_store as store_mod


class BundleVersionError(record.RecordError):
    """入ったコミットを取得できないか、バージョンを読めない。"""


def result_of(tool: str, root: Path, strategy: Strategy, hub: GitHub, pull: Pull) -> dict[str, Any]:
    """まとめの PR `pull` が入ったコミットの代表の単位のバージョンの結果（`records --landed` の結果の形。`bundle` を足す）。

    入ったコミットは、マージ済みならマージのコミット、`strict` の squash で閉じたなら正規の squash のコミット（`record.closed_squash`。
    squash は PR をマージ済みにしない）。本番へ入っていなければ、停止理由 `not_applicable`（呼び手が入るまで待つ）の停止の結果を返す。
    届け先 `delivery` は、入ったコミットの設定の本番の自動の行が 1 つに決まるときだけ足す（`_delivery_at`）。
    コミットを取得できないか、バージョンを読めなければ `BundleVersionError`。"""
    landed = pull if pull.merged else record.closed_squash(hub, strategy.production, pull)
    if landed is None or landed.base_ref != strategy.production or not landed.merge_sha:
        return result.stopped(tool, "not_applicable", f"#{pull.number} は {strategy.production} へ入ったまとめの PR でない")
    name, version = _version_at(root, strategy, hub.repo, landed)
    outputs: dict[str, Any] = dict(version=version, included=[], holders=[], bundle=True)
    if (delivery := _delivery_at(root, landed.merge_sha, landed.base_ref)) is not None:
        outputs[DELIVERY] = delivery
    return result.result(tool, result.OK, f"まとめの PR #{pull.number} が入ったコミットの {name} は v{version}", outputs=outputs)


def _version_at(root: Path, strategy: Strategy, repo: str, pull: Pull) -> tuple[str, str]:
    """本番へ入ったまとめの PR `pull` が入ったコミット（`merge_sha`）の、代表の単位の（名前, バージョン）。"""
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


def _delivery_at(root: Path, commit: str, branch: str) -> Optional[dict[str, Any]]:
    """入ったコミット `commit`（`_version_at` が取得済み）の設定の、本番ブランチ `branch` へのマージで自動で届く 1 行。設定を読めないか、
    1 つに決まらなければ None（呼び手は届け先が無いものとして、手で終える案内で止まる）。"""
    try:
        landed = branch_strategy.load_at_commit(git_mod.Git(root), commit)
    except branch_strategy.StrategyError:  # noqa: NDF401 ファイル: 読めない設定は届け先が決まらないとし、デプロイの工程が手で終える案内で止まる
        return None
    return production_delivery.automatic_delivery(landed.section, branch)
