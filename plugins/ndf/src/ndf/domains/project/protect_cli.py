"""サブコマンド `ndf project protect`: 設定から NDF が前提にする GitHub の ruleset を作り、ずれていれば直す（#6150）。

    ndf project protect [--digest <ハッシュ>] [--root <ディレクトリ>]

`--digest` が無ければ GitHub を読んで差分とハッシュを示すだけにする（何も変えない）。差分を見て承認したら、示したハッシュを
`--digest` に渡してもう一度実行すると、差分が同じときだけ変える。組み方は `protect` が持つ。
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Callable

from ndf import cli
from ndf.adapters import git, github
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.core import branch_strategy as bs
from ndf.domains.project import check, protect
from ndf.domains.records import files, jsonfile
from ndf.values import WORKFLOWS_DIR

TOOL = cli.tool_of("ndf.domains.project.cli")


def protect_hub(repo: str) -> github.GitHub:
    """`repo` への GitHub の読み書き（テストが差し替える）。"""
    return github.GitHub(repo, github.client())


def _workflow_texts(top: Path) -> dict[str, str]:
    folder = top / WORKFLOWS_DIR
    if not folder.is_dir():
        return {}
    return {str(p.relative_to(top)): p.read_text(encoding="utf-8") for p in sorted(folder.iterdir()) if p.suffix in (".yml", ".yaml")}


def rulesets_named(hub: github.GitHub, names: set[str]) -> dict[str, dict]:
    """リポジトリの ruleset のうち、名前が `names` に入るものの中身（名前 → GET の応答）。"""
    listed = hub.pages(f"/repos/{hub.repo}/rulesets", {"includes_parents": "false"})
    return {r["name"]: hub.rest("GET", f"/repos/{hub.repo}/rulesets/{int(r['id'])}") for r in listed if r.get("name") in names}


def protection_plan(top: Path, hub: github.GitHub) -> list[protect.Step]:
    """設定・workflow・GitHub の今の設定から計画を組む。設定が無い・形に合わなければ `StrategyError`。"""
    project = check.load(top)
    if project is None:
        raise bs.StrategyError(f"{top} に {files.relpath('project')} が無い。先に `{bs.COMMAND}` で設定を作る")
    wants = protect.wanted(bs.of_project(project), project, _workflow_texts(top))
    return protect.protect_steps(wants, rulesets_named(hub, {w.name for w in wants}))


def apply_steps(hub: github.GitHub, steps: list[protect.Step]) -> None:
    """計画の手を順に実行する。"""
    send: dict[protect.Act, Callable[[protect.Step], Any]] = {
        protect.Act.CREATE: lambda s: hub.rest("POST", f"/repos/{hub.repo}/rulesets", s.body),
        protect.Act.UPDATE: lambda s: hub.rest("PUT", f"/repos/{hub.repo}/rulesets/{s.ruleset_id}", s.body),
    }
    for step in steps:
        if step.kind in send:
            send[step.kind](step)


def _print_steps(steps: list[protect.Step]) -> None:
    for s in steps:
        print(f"{s.kind}: {s.name}")
        for change in s.changes:
            print(f"  - {change}")


def run_protect(args: argparse.Namespace) -> int:
    """差分とハッシュを示す。`--digest` が合えば変える。"""
    try:
        top = check.repo_dirs(Path(args.root).resolve()).top.cwd
        hub = protect_hub(git.Git(top).remote_repo())
        steps = protection_plan(top, hub)
    except (check.CheckError, jsonfile.JsonFileError, git.GitError, GitHubError, bs.StrategyError) as exc:
        return result.emit(result.stopped(TOOL, bs.PRECONDITION, f"GitHub の保護を読めない: {exc}"))
    _print_steps(steps)
    items = [{"kind": str(s.kind), "name": s.name, **({"reason": "；".join(s.changes)} if s.changes else {})} for s in steps]
    digest = protect.steps_digest(steps)
    acts = sum(1 for s in steps if s.kind not in protect.IDLE)
    metrics: dict[str, Any] = {"digest": digest, "applied": False}
    if acts == 0:
        return result.emit(result.result(TOOL, result.OK, "設定との差が無い", items=items, metrics=metrics))
    if args.digest is None:
        summary = f"変える手が {acts} 件。差分を見て承認したら --digest {digest} を付けてもう一度実行する"
        return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics))
    if args.digest != digest:
        detail = f"示した後に差分が変わった（今のハッシュ {digest}）。差分を見直す"
        return result.emit(result.stopped(TOOL, bs.PRECONDITION, detail, items=items))
    try:
        apply_steps(hub, steps)
    except GitHubError as exc:
        detail = f"途中で止まった（もう一度実行すると残りの差分を示す）: {exc}"
        return result.emit(result.stopped(TOOL, bs.PRECONDITION, detail, items=items))
    return result.emit(result.result(TOOL, result.OK, f"{acts} 件を変えた", items=items, metrics={**metrics, "applied": True}))
