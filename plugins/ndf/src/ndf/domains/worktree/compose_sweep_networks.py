"""ネットワークだけが残った compose の環境の片付け（#7678）。

`docker compose run --rm` のコンテナは終わると消えるので、コンテナの一覧を読む見回り（`compose_sweep`）からは、ネットワークだけが残った
環境が見えない。残り続けると Docker のネットワークのアドレスの空きが尽き、どの作業場所でも compose の環境を立てられなくなる。

compose はネットワークに作業ディレクトリのラベルを付けないので、オーナーは `ndf run` が渡すプロジェクト名（`run.compose.project_name`）と、
このリポジトリの `ndf run` の記録の両方で見分ける。名前だけでは、所有者の違う同じ名前のリポジトリのものと見分けられない。
どちらかが欠けるものは消さず、`unidentified` として結果で知らせる。

消すのはネットワークだけで、`docker network rm` のほかは何も変えない。
"""

from __future__ import annotations

import importlib
import os
import re
from collections.abc import Collection
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git, GitError
from ndf.core import places
from ndf.domains.worktree import container, outcomes
from ndf.domains.worktree.compose_sweep_decide import ABSENT, KEEP, REASONS, UNIDENTIFIED

_RUN_NUMBER = re.compile(r"run-(\d+)$")


def repo_or_none(main: Git) -> Optional[str]:
    """リモートの `<所有者>/<リポジトリ>`。GitHub のリポジトリでなければ `None`（どのネットワークもオーナーを見分けられない）。"""
    try:
        return main.remote_repo()
    except GitError:  # noqa: NDF401 外部コマンド: リモートの無いリポジトリでも、見回りのほかの判定は進める
        return None


def _project_networks(shell: container.Shell) -> Optional[dict[str, list[str]]]:
    """compose のプロジェクトの名前 → ネットワークの ID。調べられなければ `None`。"""
    rows = shell.network_rows(container.label_column(container.PROJECT_LABEL), "{{.ID}}")
    if rows is None:
        return None
    found: dict[str, list[str]] = {}
    for project, network in rows:
        found.setdefault(project, []).append(network)
    return found


def _run_record(main_dir: Path, repo: Optional[str], project: str) -> Optional[tuple[int, dict[str, Any]]]:
    """`project` がこのリポジトリの `ndf run` の作業場所のものなら、Issue の番号と記録。見分けられなければ `None`。"""
    named = _RUN_NUMBER.search(project)
    if repo is None or named is None:
        return None
    number = int(named[1])
    # `ndf run` がこの領域を import するので、逆向きは必要なときにだけ読み込む
    if importlib.import_module("ndf.domains.run.compose").project_name(repo, number) != project:
        return None
    data = importlib.import_module("ndf.domains.run.record").read(places.resolve("ndf-run", main_dir), number)
    return (number, data) if data is not None else None


def _has_tree(main: Git, main_dir: Path, number: int, data: dict[str, Any]) -> bool:
    """Issue の作業場所が残っているか。記録の作業場所（ほかの会話が開いたもの・`redmine` の名前のもの）と、既定の保存先の両方を見る。"""
    trees = {os.path.realpath(places.resolve("worktrees", main_dir) / "run" / str(number))}
    if data.get("worktree"):
        trees.add(os.path.realpath(data["worktree"]))
    if any(os.path.lexists(os.path.join(t, ".git")) for t in trees):
        return True
    return any(w.locked and os.path.realpath(w.path) in trees for w in main.worktrees())  # 保存先が見えないだけのことがある


def _network_verdict(main: Git, main_dir: Path, repo: Optional[str], project: str) -> str:
    found = _run_record(main_dir, repo, project)
    if found is None:
        return UNIDENTIFIED
    return KEEP if _has_tree(main, main_dir, *found) else ABSENT


def _remove_unattached(shell: container.Shell, networks: list[str], verdict: str, apply: bool) -> Optional[tuple[str, str]]:
    """(結果, 理由)。つながるコンテナ（止まったものと、compose のラベルの無いものを含む）があれば `None`。

    `docker network inspect` は止まったコンテナを数えないので、`docker ps -a` で確かめる。"""
    if verdict == KEEP:
        return outcomes.KEPT, REASONS[verdict]
    attached = shell.docker_run("ps", "-aq", *(x for n in networks for x in ("--filter", f"network={n}")))
    if attached.returncode != 0:
        return outcomes.KEPT, f"{REASONS[verdict]}。つながるコンテナを調べられない"
    if attached.stdout.strip():
        return None
    if verdict != ABSENT or not apply:
        return outcomes.KEPT, REASONS[verdict]
    removed = shell.docker_run("network", "rm", *networks)
    if removed.returncode != 0:
        return outcomes.KEPT, f"{REASONS[verdict]}が、ネットワークの削除に失敗した: {removed.stderr.strip()}"
    return outcomes.RECLAIMED, REASONS[verdict]


def sweep_networks(shell: container.Shell, main_dir: Path, busy: Collection[str], apply: bool) -> list[dict[str, Any]]:
    """ネットワークだけが残った環境 1 つごとの判定と結果。`busy` はコンテナか有効な割り当てのあるプロジェクトで、見ない。"""
    found = _project_networks(shell)
    if found is None:
        reason = "compose のネットワークを調べられない（docker network ls が失敗した）"
        return [{"kind": "testenv", "name": "networks", "result": outcomes.KEPT, "reason": reason}]
    main = Git(main_dir)
    repo = repo_or_none(main)
    items = []
    for project in sorted(set(found) - set(busy) - {container.compose_project(main_dir.name)}):
        verdict = _network_verdict(main, main_dir, repo, project)
        settled = _remove_unattached(shell, found[project], verdict, apply)
        if settled is not None:
            items.append({"kind": "testenv", "name": project, "verdict": verdict, "result": settled[0], "reason": settled[1]})
    return items
