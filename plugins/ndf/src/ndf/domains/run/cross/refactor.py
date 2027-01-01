"""サブコマンド `ndf refactor`: 複数の AI にリファクタリングを提案させ、Claude Code が選んで適用し、検査を通して PR を出す（#6129）。

    ndf refactor run [--base <ブランチ>] [--scope <パス>]... [--reviewer <ランタイム>]...

進み方は 1 本道で、状態を持たない:

1. マージ先（`--base`。省けばリモートの既定ブランチ）の HEAD から作業場所を作り、指標を測る（`codemetrics`。言語を問わない）
2. 相手役が読むだけで提案する（`seats`）。`path`・`symbol`・`smell` が同じ提案は 1 件にまとめ、重なった数の多い順に並べる
3. Claude Code が提案から選んで適用し、項目ごとにコミットする
4. 手元の検査を通し（落ちれば決まった回数まで直させる）、指標を測り直して、新しいブランチで PR を出す

マージ先の HEAD から始めて 1 回で PR を出すので、長く持つブランチが main と衝突することが無い。CI を待ってマージするのは `ndf ci` である。
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

from ndf import cli, contracts
from ndf.adapters.git import Git, nul_paths
from ndf.contracts import limits, result
from ndf.domains.release import ndf_settings
from ndf.domains.run import debt, destination, refactoring
from ndf.domains.run.ai import Launch, call_ai
from ndf.domains.run.check_suites import check_commands
from ndf.domains.run.codemetrics import Snapshot
from ndf.domains.run.cross import seats, work
from ndf.domains.run.spend import Spend

TOOL = cli.tool_of(__name__)
PROPOSE = "workflow/cross/propose.md"
PROPOSE_SCHEMA = "workflow/cross/propose.schema.json"
IMPLEMENT = "workflow/cross/implement.md"
IMPLEMENT_SCHEMA = "workflow/cross/implement.schema.json"
# 提案の指示に載せる、複雑な関数と大きなファイルの数
SHOWN = 10


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="複数の AI の提案からリファクタリングを適用して PR を出す")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="提案から PR までを 1 回で進める")
    run.add_argument("--base", help="起点とマージ先のブランチ（省けばリモートの既定ブランチ）")
    run.add_argument("--scope", action="append", default=[], help="提案の対象のパス（省けばリポジトリ全体）")
    run.add_argument("--reviewer", action="append", default=[], help="提案する相手役のランタイム（省けばランタイムの表の既定の席）")
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    return work.emit(TOOL, lambda: run(work.main_dir(), args.base, args.scope, args.reviewer))


def merged(reads: Sequence[seats.Read]) -> list[dict[str, Any]]:
    """席ごとの提案を `path`・`symbol`・`smell` で 1 件にまとめ、挙げた席の多い順に id（`P-<番号>`）を付ける。"""
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for seat, items in seats.answered(reads):
        for item in items:
            key = (item["path"], item["symbol"], item["smell"])
            found.setdefault(key, {**item, "seats": []})["seats"].append(seat)
    ranked = sorted(found.values(), key=lambda i: -len(i["seats"]))
    return [{"id": f"P-{n}", **item} for n, item in enumerate(ranked, 1)]


def _hotspots(found: Snapshot, settings: dict[str, Any]) -> str:
    over, large = settings["max_complexity"], settings["max_file_lines"]
    functions = sorted(found.complex_functions(over), key=lambda f: -f.complexity)[:SHOWN]
    files = sorted(((n, p) for p, n in found.files.items() if n > large), reverse=True)[:SHOWN]
    return "\n".join(
        [
            f"複雑度 {over} 超の関数:",
            work.listed([f"`{f.path}:{f.line}` の `{f.name}`: 複雑度 {f.complexity}・{f.lines} 行" for f in functions]),
            f"{large} 行を超えるファイル:",
            work.listed([f"`{p}`: {n} 行" for n, p in files]),
        ]
    )


def _base(main: Path, base: Optional[str]) -> str:
    if base:
        return base
    found = Git(main).remote_default_branch()
    if found is None:
        raise work.Stop("precondition", "リモートの既定ブランチが分からない。--base で渡す")
    return found


def run(main: Path, base: Optional[str], scope: Sequence[str], reviewers: Sequence[str]) -> dict[str, Any]:
    """提案から PR までを 1 回で進め、結果 JSON を返す。"""
    base = _base(main, base)
    chosen = seats.choose(main, reviewers)
    name = "refactor"
    logs = work.logs(main, name)
    with work.worktree(main, name, base) as tree:
        git = Git(tree)
        settings = ndf_settings.load(tree).debt
        start = git.run("rev-parse", "HEAD").strip()
        before = debt.snapshot(git, start, settings)
        paths = refactoring.paths_for(tree)
        prompt = contracts.load_text(PROPOSE).format(
            worktree=tree, scope="・".join(scope) or "リポジトリ全体", metrics=_hotspots(before, settings), **paths
        )
        reads = seats.ask(chosen, seats.Question(prompt, "items", PROPOSE_SCHEMA), tree, logs, "propose")
        used = sum((r.spent for r in reads), Spend())
        warnings = [f"提案を返さなかった相手役 {g}" for g in seats.missing(reads)]
        if not seats.answered(reads):
            raise work.Stop("precondition", "どの相手役も提案を返さなかった: " + " / ".join(seats.missing(reads)))
        proposals = merged(reads)
        if not proposals:
            return result.result(TOOL, result.OK, "直す提案が無かった", metrics={"proposals": 0, **used.fields()}, warnings=warnings)
        answer, spent, _ = call_ai(
            contracts.load_text(IMPLEMENT).format(
                worktree=tree,
                checks="・".join(check_commands(destination.config_in(tree))) or "設定に無い",
                proposals=json.dumps(proposals, ensure_ascii=False, indent=2),
                **paths,
            ),
            tree,
            limits.seconds(work.FIX_LIMIT),
            IMPLEMENT_SCHEMA,
            Launch(None, work.WRITE_TOOLS),
        )
        used += spent + work.checked(tree)
        if not work.commit_all(tree, "Refactor: 検査を通す直し", start):
            metrics = {"proposals": len(proposals), **used.fields()}
            return result.result(TOOL, result.OK, "適用した提案が無かった", answer["items"], metrics, warnings=warnings)
        touched = set(nul_paths(git.run("diff", "--name-only", "-z", start, "HEAD")))
        table = refactoring.table(before, debt.snapshot(git, "HEAD", settings), settings, touched)
        branch = f"refactor/{time.strftime('%Y%m%d-%H%M%S')}"
        work.push(tree, branch)
    body = _body(answer, proposals, table, used)
    number = work.create_pr(main, branch, base, answer["title"], body)
    metrics = {"proposals": len(proposals), **used.fields()}
    outputs = {"pr": number, "branch": branch}
    return result.result(
        TOOL, result.OK, f"リファクタリングの PR #{number} を出した", answer["items"], metrics, outputs=outputs, warnings=warnings
    )


def _body(answer: dict[str, Any], proposals: Sequence[dict[str, Any]], table: str, used: Spend) -> str:
    by_id = {p["id"]: p for p in proposals}
    rows = [
        f"| {i['id']} | `{by_id[i['id']]['path']}#{by_id[i['id']]['symbol']}` | {by_id[i['id']]['smell']} | {i['status']} | {i['reason']} |"
        for i in answer["items"]
        if i["id"] in by_id
    ]
    return "\n".join(
        [
            answer["summary"],
            "",
            "## 提案と扱い",
            "",
            "| id | 場所 | 兆候 | 扱い | 理由 |",
            "| --- | --- | --- | --- | --- |",
            *rows,
            "",
            refactoring.PR_HEAD,
            "",
            table,
            "",
            f"`ndf refactor run` が作った PR。読めた範囲の使用量: {used.line()}。CI を待ってマージするのは `ndf ci watch` と `ndf ci merge`。",
        ]
    )
