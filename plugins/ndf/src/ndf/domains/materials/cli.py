"""サブコマンド `ndf materials`: 課題の本文・要求仕様書・設計文書から、モードの判定の材料を集める（#3569・#4735 の決定 7）。

    ndf materials --issue <番号>... [--root <リポジトリ>] [--out <判定の根拠のファイル>]

課題ごとに、種類・公開インタフェースの変更の有無・触るファイルの候補・候補ごとのテストのファイルを出す。種類と公開
インタフェースは要求仕様書から読み、要求仕様書の無い課題（要求の工程の前）は `記載なし` にする。判定表の行は
選ばない。`--out` を渡すと、判定の根拠のファイルの下書き（row・mode・condition が空）を書く。conductor が埋めて
`ndf loop sprint` に渡す。結果は 1 行の結果 JSON（形は contracts/schemas/io/materials.result.schema.json）。

`--root` は作業場所の中ならどこでもよく、設定・追跡されたファイル・要求仕様書は Git の worktree の根から読む。

終了コード: 0 = 集めた / 6 = 本文を読めない課題がある（種類 `incomplete`。`gaps` に課題と理由）/ 3 = worktree の根・追跡されたファイルの
一覧・リモート・ベースブランチ（設定のスプリントの PR のマージ先）を読めない、要求仕様書を安全に読めない / 要求仕様書の
元の Issue の URL が欠ける・検査に通らない（要求仕様書の読み出しと同じ種類）/ 1 = 下書きを書けない。使い方の誤りはサブコマンドの表が `invalid`（2）で返す。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from ndf import cli
from ndf.adapters import git, github
from ndf.contracts import result
from ndf.core import branch_strategy, issue_body, requirements_docs, tracker
from ndf.core.requirements_decide import Doc, RequirementsError
from ndf.domains import tickets
from ndf.domains.materials import collect

TOOL = cli.tool_of(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="課題の本文と設計文書から、モードの判定の材料を集める")
    p.add_argument("--issue", type=int, nargs="+", required=True, help="課題の番号（1 つ以上）")
    p.add_argument("--root", default=".", help="リポジトリの作業場所（中のディレクトリでもよい）")
    p.add_argument("--out", help="判定の根拠のファイルの下書きを書く先")
    return p


def _body_reader(name: str) -> Callable[[int], str]:
    """`name`（`<所有者>/<リポジトリ>`。要求仕様書の読み出しで解いたもの）の Issue の本文を返す関数。"""
    hub: list[github.GitHub] = []

    def body_of(number: int) -> str:
        try:
            if not hub:
                hub.append(github.GitHub(name, github.client()))
            return hub[0].issue_body(number).body
        except github.GitHubError as exc:
            raise ValueError(str(exc)) from exc

    return body_of


def _ticket_reader(main: Path) -> Callable[[int], str]:
    """管理先が Redmine のメインディレクトリ `main` の、チケットの本文を返す関数。読めなければ `ValueError`。"""

    def body_of(number: int) -> str:
        try:
            return issue_body.body_store(main, tickets.ticket_io).read(number)
        except tickets.FAILURES as exc:
            raise ValueError(str(exc)) from exc

    return body_of


def _requirements_by_issue(root: Path, repo: git.Git, numbers: list[int]) -> tuple[str, dict[int, Doc]]:
    """リモートの `<所有者>/<リポジトリ>` と、番号ごとの要求仕様書を 1 回の読み出しで引く。見つからない番号は返さない（要求仕様書なしとして扱う）。"""
    try:
        base = branch_strategy.load(root).pr_target("sprint")
    except branch_strategy.StrategyError as exc:
        raise RequirementsError("precondition", f"ベースブランチを決められない: {exc.reason}") from None
    try:
        _, remote = repo.main_and_remote()
        name = repo.remote_repo(remote)
    except git.GitError as exc:
        raise RequirementsError("precondition", f"リモートを読めない: {exc}") from None
    return name, requirements_docs.lookup(numbers, root=root, git=repo, repo=name, base=base, remote=remote).docs


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        root = git.Git(Path(args.root).resolve()).toplevel()
    except git.GitError as exc:
        return result.emit(result.stopped(TOOL, "precondition", f"worktree の根を求められない: {exc}"))
    repo = git.Git(root)
    try:
        # 日本語や空白を含むパスを引用符で囲ませないため、NUL 区切りのバイト列で受け取る
        files = collect.tracked_names(repo.run_bytes("ls-files", "-z"))
    except git.GitError as exc:
        return result.emit(result.stopped(TOOL, "precondition", f"追跡されたファイルの一覧を読めない: {exc}"))
    try:
        name, docs = _requirements_by_issue(root, repo, args.issue)
    except RequirementsError as exc:
        return result.emit(result.stopped(TOOL, exc.cause, exc.detail))
    main_dir = tracker.redmine_main(root)
    body_of = _body_reader(name) if main_dir is None else _ticket_reader(main_dir)
    found = collect.gather(root, args.issue, files, body_of, docs)
    metrics: dict[str, object] = {"issues": len(found.items), "gaps": len(found.gaps)}
    if found.gaps:
        detail = f"{len(found.gaps)} 件の課題の本文を読めない"
        return result.emit(result.stopped(TOOL, "incomplete", detail, items=found.items, metrics=metrics, gaps=found.gaps))
    if args.out:
        try:
            collect.write_draft(Path(args.out), collect.draft(found.items))
        except OSError as exc:
            return result.emit(result.stopped(TOOL, "unknown", f"下書きを書けない: {exc}", items=found.items, metrics=metrics))
        metrics["out"] = args.out
    empty = [i["number"] for i in found.items if not i["files_found"]]
    note = f"。触るファイルの候補が 0 件: {' '.join(f'#{n}' for n in empty)}" if empty else ""
    return result.emit(
        result.result(TOOL, result.OK, f"{len(found.items)} 件の課題の判定の材料を集めた{note}", items=found.items, metrics=metrics)
    )
