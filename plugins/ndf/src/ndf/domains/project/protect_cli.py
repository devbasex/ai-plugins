"""サブコマンド `ndf project protect`: 設定から NDF が前提にする GitHub の ruleset を作り、ずれていれば直す（#6150）。

    ndf project protect [--digest <ハッシュ>] [--root <ディレクトリ>]

`--digest` が無ければ GitHub を読んで差分とハッシュを示すだけにする（何も変えない）。差分を見て承認したら、示したハッシュを
`--digest` に渡してもう一度実行すると、差分が同じときだけ変える。組み方は `protect` が持つ。
秘密キーは一時ディレクトリで作って読んだら消し、`gh secret set` の標準入力へ渡すだけにする（リポジトリにも記録にも残さない）。
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional

from ndf import cli
from ndf.adapters import cli_floor, git, github
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.core import branch_strategy as bs
from ndf.domains.project import check, protect
from ndf.domains.project.items import obj
from ndf.domains.records import files, jsonfile
from ndf.values import WORKFLOWS_DIR

TOOL = cli.tool_of("ndf.domains.project.cli")


class ProtectError(Exception):
    """GitHub の設定を変えられない（キーを作れない・secret を置けない）。"""


def protect_hub(repo: str) -> github.GitHub:
    """`repo` への GitHub の読み書き（テストが差し替える）。"""
    return github.GitHub(repo, github.client())


def key_pair(title: str) -> tuple[str, str]:
    """ed25519 のキーの組（公開キー, 秘密キー）。一時ディレクトリで作り、読んだらディレクトリごと消す（テストが差し替える）。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "key"
        try:
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", title, "-f", str(path)], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ProtectError(f"ssh-keygen でキーを作れない: {exc}") from None
        return path.with_suffix(".pub").read_text(encoding="utf-8").strip(), path.read_text(encoding="utf-8")


def put_secret(repo: str, name: str, value: str) -> None:
    """Actions の secret を置く（暗号化は gh が行う。値は標準入力で渡し、引数に載せない。テストが差し替える）。"""
    cli_floor.refuse_old("gh", "gh", ProtectError)
    try:
        done = subprocess.run(["gh", "secret", "set", name, "--repo", repo], input=value, text=True, capture_output=True)
    except OSError as exc:
        raise ProtectError(f"gh secret set を起動できない: {exc}") from None
    if done.returncode != 0:
        raise ProtectError(f"secret {name} を置けない: {done.stderr.strip()[-200:]}")


def _workflow_texts(top: Path) -> dict[str, str]:
    folder = top / WORKFLOWS_DIR
    if not folder.is_dir():
        return {}
    return {str(p.relative_to(top)): p.read_text(encoding="utf-8") for p in sorted(folder.iterdir()) if p.suffix in (".yml", ".yaml")}


def rulesets_named(hub: github.GitHub, names: set[str]) -> dict[str, dict]:
    """リポジトリの ruleset のうち、名前が `names` に入るものの中身（名前 → GET の応答）。"""
    listed = hub.pages(f"/repos/{hub.repo}/rulesets", {"includes_parents": "false"})
    return {r["name"]: hub.rest("GET", f"/repos/{hub.repo}/rulesets/{int(r['id'])}") for r in listed if r.get("name") in names}


def _secret_present(hub: github.GitHub, name: str) -> bool:
    try:
        hub.rest("GET", f"/repos/{hub.repo}/actions/secrets/{name}")
    except GitHubError as exc:
        if exc.status == 404:
            return False
        raise
    return True


def docs_state(hub: github.GitHub, workflow: Optional[str]) -> protect.DocsState:
    keys = [k for k in hub.pages(f"/repos/{hub.repo}/keys") if k.get("title") == protect.DOCS_KEY_TITLE]
    writable = any(k.get("read_only") is False for k in keys)
    return protect.DocsState(workflow, tuple(int(k["id"]) for k in keys), writable, _secret_present(hub, protect.DOCS_SECRET))


def protection_plan(top: Path, hub: github.GitHub) -> list[protect.Step]:
    """設定・workflow・GitHub の今の設定から計画を組む。設定が無い・形に合わなければ `StrategyError`。"""
    project = check.load(top)
    if project is None:
        raise bs.StrategyError(f"{top} に {files.relpath('project')} が無い。先に `{bs.COMMAND}` で設定を作る")
    workflows = _workflow_texts(top)
    docs_workflow = workflows.get(protect.DOCS_WORKFLOW)
    wants = protect.wanted(bs.of_project(project), project, workflows, docs_workflow is not None)
    existing = rulesets_named(hub, {w.name for w in wants})
    docs = docs_state(hub, docs_workflow) if docs_workflow is not None else None
    return protect.protect_steps(wants, existing, docs)


def _deploy_key(hub: github.GitHub, step: protect.Step) -> None:
    """キーを作り、公開キーを書き込み権限のデプロイキーに足し、秘密キーを secret へ置き、同じ題の古いキーを消す。"""
    public, private = key_pair(protect.DOCS_KEY_TITLE)
    made = hub.rest("POST", f"/repos/{hub.repo}/keys", {"title": protect.DOCS_KEY_TITLE, "key": public, "read_only": False})
    try:
        put_secret(hub.repo, protect.DOCS_SECRET, private)
    except ProtectError:
        hub.rest("DELETE", f"/repos/{hub.repo}/keys/{int(obj(made)['id'])}")  # secret の無いキーを残さない
        raise
    for old in obj(step.body)["drop"]:
        hub.rest("DELETE", f"/repos/{hub.repo}/keys/{int(old)}")


def apply_steps(hub: github.GitHub, steps: list[protect.Step]) -> None:
    """計画の手を順に実行する（docs のキーは ruleset より先に並ぶ）。"""
    send: dict[protect.Act, Callable[[protect.Step], Any]] = {
        protect.Act.CREATE: lambda s: hub.rest("POST", f"/repos/{hub.repo}/rulesets", s.body),
        protect.Act.UPDATE: lambda s: hub.rest("PUT", f"/repos/{hub.repo}/rulesets/{s.ruleset_id}", s.body),
        protect.Act.DEPLOY_KEY: lambda s: _deploy_key(hub, s),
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
    except (GitHubError, ProtectError) as exc:
        detail = f"途中で止まった（もう一度実行すると残りの差分を示す）: {exc}"
        return result.emit(result.stopped(TOOL, bs.PRECONDITION, detail, items=items))
    return result.emit(result.result(TOOL, result.OK, f"{acts} 件を変えた", items=items, metrics={**metrics, "applied": True}))
