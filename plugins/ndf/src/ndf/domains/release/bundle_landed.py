"""本番へ入ったまとめの PR（上げるユニットが無いまとめ。#5119）の、入ったコミットのバージョン。

まとめの PR はバージョンを上げないので、リリース記録を持たない。まとめたリリースの結果（レーンの文脈の `product_version`）には、
入ったコミットで保存先から読んだ代表のユニットのバージョンを返す（代表のユニットは、版上げの PR のブランチ名のバージョンを決めるのと同じ規則）。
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
from ndf.domains.release import assemble, gather, record
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.release import version_store as store_mod


class BundleVersionError(record.RecordError):
    """入ったコミットを取得できないか、バージョンを読めない。"""


def result_of(tool: str, root: Path, strategy: Strategy, hub: GitHub, pull: Pull) -> dict[str, Any]:
    """まとめの PR `pull` が入ったコミットの代表のユニットのバージョンの結果（`records --landed` の結果の形。`bundle` を足す）。

    入ったコミットは、マージ済みならマージのコミット、`strict` の squash で閉じたなら正規の squash のコミット（`record.closed_squash`。
    squash は PR をマージ済みにしない）。本番へ入っていなければ、停止理由 `not_applicable`（呼び手が入るまで待つ）の停止の結果を返す。
    届け先 `delivery` は、入ったコミットの設定の本番の自動の行が 1 つに決まるときだけ足す（`_read_landed`）。
    コミットを取得できないか、バージョンを読めなければ `BundleVersionError`。"""
    landed = pull if pull.merged else record.closed_squash(hub, strategy.production, pull)
    if landed is None or landed.base_ref != strategy.production or not landed.merge_sha:
        return result.stopped(tool, "not_applicable", f"#{pull.number} は {strategy.production} へ入ったまとめの PR でない")
    name, version, delivery = _read_landed(root, strategy, hub.repo, landed)
    outputs: dict[str, Any] = dict(version=version, included=[], holders=[], bundle=True)
    if delivery is not None:
        outputs[DELIVERY] = delivery
    return result.result(tool, result.OK, f"まとめの PR #{pull.number} が入ったコミットの {name} は v{version}", outputs=outputs)


def _text(got: Optional[tuple[str, Any]]) -> Optional[bytes]:
    """`object_reader` の 1 件の結果のうち blob の中身。無いか blob でなければ None。"""
    return got[1] if got is not None and got[0] == "blob" else None


def _read_landed(root: Path, strategy: Strategy, repo: str, pull: Pull) -> tuple[str, str, Optional[dict[str, Any]]]:
    """本番へ入ったまとめの PR `pull` が入ったコミット（`merge_sha`）の、代表のユニットの（名前, バージョン）と、本番ブランチ（`pull` の
    マージ先）へのマージで自動で届く 1 行（設定を読めないか、1 つに決まらなければ None）。

    バージョンの保存先の設定と届け先は、どちらも入ったコミットの設定から読む（その間に設定が変わると、入れていない届け先を記録する）。
    設定・登録・保存先のファイルは 1 つの `cat-file --batch` で読み、git の起動は取得と合わせて 2 回にする。入ったコミットの設定を
    読めなければ、保存先は今の設定 `strategy` で読み、届け先は決めない（呼び手は手で終える案内で止まる）。"""
    repo_git = git_mod.Git(root)
    sha = pull.merge_sha
    fetched = repo_git.fetch_commits(repo_git.remote(), [sha])
    if fetched.returncode != 0:
        raise BundleVersionError(f"#{pull.number} が入ったコミット {sha} を取得できない")
    paths = branch_strategy.config_paths(sha)
    try:
        with repo_git.object_reader() as read:
            got = [_text(g) for g in read(*paths, f"{sha}:{plugins_mod.MARKETPLACE.as_posix()}")]
            landed = _landed_strategy(got[: len(paths)], sha, repo_git)
            declared = landed if landed is not None else strategy
            store = _published_only(repo_git, store_mod.load(root, declared, repo))
            registry = got[-1]
            text = registry.decode("utf-8") if registry is not None else None
            units = store.units_of(sha, text) if isinstance(store, store_mod.PluginStore) else store.units_at(repo_git, sha)
            name = assemble.branch_unit_name([u.name for u in units], declared.release_plugin)
            unit = next(u for u in units if u.name == name)
            where = store_mod.version_file(store, unit)
            if where is None:
                version = store.read(repo_git, sha, unit)
            else:
                blob = _text(read(f"{sha}:{where}")[0])
                version = store_mod.version_in(store, blob.decode("utf-8") if blob is not None else None)
    except (store_mod.StoreError, assemble.AssembleError, git_mod.GitError, UnicodeDecodeError) as exc:
        raise BundleVersionError(f"#{pull.number} が入ったコミットのバージョンを読めない: {exc}") from None
    if version is None:
        raise BundleVersionError(f"#{pull.number} が入ったコミットに {name} のバージョンが無い")
    delivery = production_delivery.automatic_delivery(landed.section, pull.base_ref) if landed is not None else None
    return name, version, delivery


def _published_only(repo_git: git_mod.Git, store: store_mod.VersionStore) -> store_mod.VersionStore:
    """タグだけの保存先なら、設定のリモートの公開済みのタグを手元へ取得し、そのタグだけから版数を読む保存先（組み立てと同じ読み方）。

    反映のコミットは `--no-tags` で取得するので、手元のタグだけで読むと、公開済みのタグが手元に無ければ版数を読めず、手元だけにある
    未公開のタグがあればその版数をデプロイ済みとして記録する（PR 5319 の r1-6）。ほかの種類はファイルから読むので、リモートを読まない。"""
    if not isinstance(store, store_mod.TagStore):
        return store
    remote = repo_git.remote()
    gather.fetch_tags(repo_git, remote)
    return store_mod.only_published(store, gather.RemoteTags(repo_git, remote).names)


def _landed_strategy(blobs: list[Optional[bytes]], commit: str, repo_git: git_mod.Git) -> Optional[Strategy]:
    """入ったコミット `commit` の設定（`config_paths` の順に読んだ blob から）。読めなければ None。"""
    try:
        return branch_strategy.load_from_blobs(blobs, commit, repo_git.cwd)
    except branch_strategy.StrategyError:  # noqa: NDF401 ファイル: 読めない設定は届け先が決まらないとし、デプロイの工程が手で終える案内で止まる
        return None
