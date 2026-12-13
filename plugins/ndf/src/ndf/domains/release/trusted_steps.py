"""版上げのバージョンの書き込みと設定の手順（`assemble` が使う）。PR を入れて組むときは、手順を本番側の信頼済みの作業場所で流す。

PR を入れて組むとき（`--prs`。#5119）は、入れた PR のファイルをデータとしてだけ扱い、承認の前に実行しない（PR 5177 の r1-1・
r2-1）。設定は固定した本番ブランチの先頭のコミットから読み、手順はそのコミットを取り出した別の作業場所で流して、手順が書いた
差分だけを PR を入れた作業場所へ当てる（`write_pulled`）。PR を入れた作業場所では Git フック・外部の監視・外部のフィルターと
マージの駆動も起動しない（呼び手が `workspace.workspace(..., hookless=True)` で作る。r7-5・r8-1・r8-2・#5187）。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from ndf.adapters import git as git_mod
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import materials_decide, version_decide, workspace
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.workspace import AssembleError


class Trusted(NamedTuple):
    """手順を流す本番側: 固定した本番ブランチの先頭のコミット・そのコミットの設定・保存先を決める設定・リポジトリの名前。"""

    commit: str
    decl: decl_mod.NdfSettings
    strategy: Strategy
    repo: str


def write_versions(store: store_mod.VersionStore, planned: Sequence[version_decide.Planned]) -> set[str]:
    """保存先で `planned` のユニットのバージョンを書く。書き換えてよいパス（保存先の `paths()` と書いたファイル）を返す。"""
    by_name = {u.name: u for u in store.units()}
    allowed = set(store.paths())
    for p in planned:
        allowed.update(store.write(by_name[p.plugin], p.next))
    return allowed


def run_steps(root: Path, decl: decl_mod.NdfSettings, facts: materials_decide.Facts) -> set[str]:
    """`root` で設定の手順を流し、手順の `writes` を返す。"""
    writes: set[str] = set()
    for step in decl.for_stage(facts.channel):
        decl_mod.run_step(root, step, facts.planned[0].next)
        writes.update(step.writes)
    return writes


def require_declared(changed: Sequence[str], allowed: Sequence[str]) -> None:
    """変わったパス `changed` に書き換えてよいパス（そのパスか、その下のパス）の外があれば `AssembleError`（設定の手順が申告せずに
    書いたファイルを送らない）。"""
    stray = [c for c in changed if not any(c == a or c.startswith(f"{a.rstrip('/')}/") for a in allowed)]
    if stray:
        raise AssembleError(
            f"書き換えてよいパス（保存先・手順の writes）の外が変わった: {', '.join(stray)}"
            "（リリースの設定の手順の writes に申告するか、手順が書かないようにする）"
        )


def write_pulled(
    trusted: Trusted,
    repo_git: git_mod.Git,
    work: workspace.Work,
    branch: str,
    read: tuple[materials_decide.Facts, store_mod.VersionStore],
) -> list[str]:
    """PR を入れて組むときに、リリースブランチ `branch` を作ってバージョンと手順の差分を書く。書き換えてよいパスの前置きを返す。

    設定の手順が今の段階にあれば、先に `_pulled_steps` で本番のコードの上で流し、手順が書いた差分だけを受け取る。その後に
    `work`（PR を入れた作業場所）でリリースブランチを作り、NDF の保存先のアダプターでバージョンを書く。差分は、バージョンの
    書き込みをインデックスへ載せてから 3-way で当て、PR の変更とバージョンの変更の両方と合わせる（PR 5177 の r7-3）。
    合わせられなければ `AssembleError`。"""
    facts, store = read
    patch, writes = _pulled_steps(trusted, repo_git, branch, facts) if trusted.decl.for_stage(facts.channel) else (b"", set())
    workspace.create_branch(work, branch)
    allowed = write_versions(store, facts.planned)
    if patch:
        work.git.run("add", "--all")  # `--3way` はインデックスと worktree がそろったパスにしか当てられない
        try:
            work.git.run_bytes("apply", "--3way", "--whitespace=nowarn", stdin=patch)
        except git_mod.GitError as exc:
            raise AssembleError(
                f"設定の手順が書いたファイルを、入れたスプリントの PR の変更と合わせられない（PR を先にマージしてから組む）: {exc}"
            ) from None
    return sorted(allowed | writes)


def _pulled_steps(trusted: Trusted, repo_git: git_mod.Git, branch: str, facts: materials_decide.Facts) -> tuple[bytes, set[str]]:
    """固定した本番ブランチの先頭（`trusted.commit`）を取り出した一時の作業場所で設定の手順を流し、手順が書いた差分（バイナリの
    パッチ）と `writes` を返す。

    - 手順は、その作業場所に作ったリリースブランチ `branch` の上で流す。PR を入れないときと同じく、今のブランチ名を読める（r7-4）。
      ブランチは作業場所を片付けるときに消えるので、呼び手は抜けた後に PR を入れた作業場所で同じ名前のブランチを作れる
    - 手順の前に、同じバージョンを本番の保存先へ書き（PR で増えたユニットは本番に無いので書かない）、手順は次のバージョンを読める。
      差分の起点はその書き込みの直後のツリーで、パッチは手順が `writes` と組み立てが書いたファイル（`wrote`）へ書いた変化だけを
      持つ（r7-3）。手順が `wrote`（バージョン番号を持つマニフェストの説明文など）を書き換えても、パッチから落とさない（#5386）
    - 手順が `writes` の外を変えれば、`assemble._commit` と同じく `AssembleError`"""
    with workspace.workspace(repo_git, trusted.commit) as place:
        workspace.create_branch(place, branch)
        store = store_mod.load(place.path, trusted.strategy, trusted.repo)
        names = {u.name for u in store.units()}
        wrote = write_versions(store, [p for p in facts.planned if p.plugin in names])
        place.git.run("add", "--all")
        base = place.git.run("write-tree").strip()
        writes = run_steps(place.path, trusted.decl, facts)
        allowed = sorted(wrote | writes)
        require_declared(place.git.status_paths(), allowed)
        if not allowed:
            return b"", writes
        place.git.run("add", "--all")
        return place.git.run_bytes("diff", "--cached", "--binary", "--no-renames", base, "--", *allowed), writes
