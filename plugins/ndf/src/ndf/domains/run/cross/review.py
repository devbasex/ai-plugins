"""サブコマンド `ndf cross-review`: PR を複数の AI に読ませ、Claude Code が直し、未解決の指摘が無くなるまでラウンドを回す（#6129）。

    ndf cross-review run --pr <番号> [--reviewer <ランタイム>]... [--max-rounds <回>]

1 ラウンドは、相手役が差分を読む → 指摘を重ねずにまとめる → Claude Code が直すか理由を添えて見送る → 手元の検査を通す →
コミットして PR の head へ push する、の順に進む。終わり方は 3 つで、終われば PR へ記録のコメントを 1 件書く。

- 指摘が無くなった（ok）
- 直す AI が何も変えなかった（ok。残りはすべて理由を添えて見送った。同じ指摘の出し直しに費用を使わない）
- ラウンドの上限に当たった（stopped・fix_limit）

状態は持たない。止まったら同じコマンドをもう一度実行すると、PR の今の head から 1 回目として始め直す。
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ndf import cli, contracts
from ndf.adapters.git import Git
from ndf.contracts import limits, result
from ndf.core.converge import oscillation
from ndf.domains.run.cross import seats, work
from ndf.domains.run.spend import Spend
from ndf.domains.worktree import sweep

TOOL = cli.tool_of(__name__)
MAX_ROUNDS = "cross-review.max-rounds"
PROMPT = "workflow/cross/review.md"
SCHEMA = "workflow/cross/review.schema.json"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="PR を複数の AI にレビューさせ、指摘が無くなるまで直す")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="ラウンドを回す")
    run.add_argument("--pr", type=int, required=True, help="レビューする PR の番号（今のリポジトリの PR）")
    run.add_argument("--reviewer", action="append", default=[], help="相手役のランタイム（省けばランタイムの表の既定の席）")
    run.add_argument("--max-rounds", type=int, help="ラウンドの上限（省けば上限の設定 cross-review.max-rounds）")
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    rounds = args.max_rounds if args.max_rounds is not None else int(limits.value(MAX_ROUNDS, "count"))
    return work.emit(TOOL, lambda: run(work.main_dir(), args.pr, args.reviewer, rounds))


def merged(reads: Sequence[seats.Read], round_no: int) -> list[dict[str, Any]]:
    """席ごとの指摘を、場所と本文の先頭が同じものを 1 件にまとめ、id（`r<ラウンド>-<番号>`）と出した席を付ける。"""
    found: dict[tuple[str, Any, str], dict[str, Any]] = {}
    for seat, items in seats.answered(reads):
        for f in items:
            key = (f["path"], f["line"], oscillation.finding_key(f["body"]))
            found.setdefault(key, {**f, "seats": []})["seats"].append(seat)
    return [{**f, "id": f"r{round_no}-{i}"} for i, f in enumerate(found.values(), 1)]


def _finding_line(f: dict[str, Any]) -> str:
    place = f["path"] if f["line"] is None else f"{f['path']}:{f['line']}"
    return f"[{f['id']}] [{f['severity']}] {place}（{'・'.join(f['seats'])}）{f['body']}"


def _earlier(handled: Sequence[dict[str, Any]]) -> str:
    return work.listed([f"{_finding_line(f)} → {f['action']}: {f['reason']}" for f in handled]) if handled else "無し（1 回目）"


def _handled(findings: Sequence[dict[str, Any]], answer: dict[str, Any]) -> list[dict[str, Any]]:
    """指摘に直す AI の扱いを重ねる。扱いを返さなかった指摘は直したとみなさず見送りにする。"""
    by_id = {r["id"]: {"action": r["action"], "reason": r["reason"]} for r in answer["results"]}
    unanswered = {"action": "declined", "reason": "直す AI が扱いを返さなかった"}
    return [{**f, **(by_id[f["id"]] if f["id"] in by_id else unanswered)} for f in findings]


def run(main: Path, number: int, reviewers: Sequence[str], max_rounds: int) -> dict[str, Any]:
    """PR `number` のラウンドを回し、結果 JSON を返す。"""
    pull = work.pull(main, number)
    chosen = seats.choose(main, reviewers)
    name = sweep.review_name(number)
    logs = work.logs(main, name)
    handled: list[dict[str, Any]] = []
    rows, used, warnings = [], Spend(), []
    end = ""
    with work.worktree(main, name, pull.head) as tree:
        for round_no in range(1, max_rounds + 1):  # noqa: NDF201 上限: ラウンドの上限（cross-review.max-rounds。既定 3 回）
            diff_file = logs / f"round-{round_no}.diff"
            git = Git(tree)
            diff_file.write_text(git.run("diff", f"{git.remote()}/{pull.base}...HEAD"), encoding="utf-8")
            prompt = contracts.load_text(PROMPT).format(
                number=number,
                title=pull.title,
                base=pull.base,
                worktree=tree,
                diff_file=diff_file,
                round=round_no,
                earlier=_earlier(handled),
            )
            reads = seats.ask(chosen, seats.Question(prompt, "findings", SCHEMA), tree, logs, f"round-{round_no}")
            used = sum((r.spent for r in reads), used)
            gone = seats.missing(reads)
            warnings += [f"ラウンド {round_no} で結果を返さなかった相手役 {g}" for g in gone]
            if len(gone) == len(reads):
                raise work.Stop("precondition", "どの相手役も結果を返さなかった: " + " / ".join(gone))
            findings = merged(reads, round_no)
            if not findings:
                rows.append(f"| {round_no} | {'・'.join(seat for seat, _ in seats.answered(reads))} | 0 | — |")
                end = "指摘が無くなった"
                break
            before = git.run("rev-parse", "HEAD").strip()
            answer, spent = work.fix(tree, "PR のレビューの指摘", "\n".join(f"- {_finding_line(f)}" for f in findings))
            used += spent + work.checked(tree, before)
            now = _handled(findings, answer)
            handled += now
            fixed = sum(1 for f in now if f["action"] == "fixed")
            rows.append(
                f"| {round_no} | {'・'.join(seat for seat, _ in seats.answered(reads))} | {len(findings)} | 直した {fixed}・見送った {len(now) - fixed} |"
            )
            if not work.commit_all(tree, f"cross-review: ラウンド {round_no} の指摘を直す\n\n{answer['summary']}", before):
                end = "直す AI が何も変えなかった（残りは理由を添えて見送った）"
                break
            work.push(tree, pull.head)
    body = _comment(rows, handled, end or f"ラウンドの上限（{max_rounds} 回）に当たった", used)
    work.comment(main, number, body)
    metrics = {"rounds": len(rows), "findings": len(handled), **used.fields()}
    shown = {"items": handled, "metrics": metrics, "outputs": {"pr": number}, "warnings": warnings}
    if not end:
        return result.stopped(TOOL, "fix_limit", f"PR #{number} は {max_rounds} ラウンドで指摘が無くならなかった", **shown)
    return result.result(TOOL, result.OK, f"PR #{number}: {end}（{len(rows)} ラウンド）", **shown)


def _comment(rows: Sequence[str], handled: Sequence[dict[str, Any]], end: str, used: Spend) -> str:
    declined = [f"{_finding_line(f)} → {f['reason']}" for f in handled if f["action"] == "declined"]
    return "\n".join(
        [
            "## cross-review の記録",
            "",
            f"終わり方: {end}。読めた範囲の使用量: {used.line()}",
            "",
            "| ラウンド | 相手役 | 指摘 | 扱い |",
            "| --- | --- | --- | --- |",
            *rows,
            "",
            "見送った指摘:",
            "",
            work.listed(declined),
        ]
    )
