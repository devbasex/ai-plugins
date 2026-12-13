"""サブコマンド `ndf run`: Issue の番号を渡すと、実装からマージ・Issue のクローズまでを進める。

    ndf run <Issue の番号>... [--lanes <数>] [--release <patch|minor|major>]
    ndf run --report [<Issue の番号>...]

始めに Issue ごとにモードを決め、その工程の定義で進める（初期開発のフェーズなら prototype、ほかは AI が hotfix・light・standard・strict から選ぶ）。
途中で止まっても、同じコマンドをもう一度実行すれば続きから進む。途中の進みは標準エラーに 1 行ずつ、結果は最後に結果 JSON で出す。
始めに毎回、マージ・クローズの後に残ったブランチ・worktree・退避先を片付ける（`ndf worktree sweep` と同じ。残して知らせるものは `warnings`）。
`--report` は何も進めず、記録から Issue ごとの着手からマージまでの時間・工程ごとの時間・費用・直した回数と、手戻り率（マージした PR のうち原因の PR を書いたものの割合）を集計して出す（端末なら表）。
"""

from __future__ import annotations

import argparse
import importlib
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.adapters import git, github
from ndf.contracts import result
from ndf.core import places
from ndf.domains.run import flow, report, steps
from ndf.domains.run.outside import Outside
from ndf.domains.worktree import sweep

TOOL = cli.tool_of(__name__)
# 同時に進める数・AI に許す Tool・集計の最終工程を読む定義（どのモードの定義も同じ値を持つ）
WORKFLOW = "prototype"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="Issue の番号を渡すと、実装からマージまでを進める。もう一度実行すると続きから進む"
    )
    p.add_argument("issues", type=int, nargs="*", help="Issue の番号")
    p.add_argument("--lanes", type=int, help="同時に進める Issue の数。省けば工程の定義の lanes")
    p.add_argument(
        "--release",
        choices=["patch", "minor", "major"],
        help="すべての Issue が終わったら、この幅でバージョンを上げて出す。Issue を省けばリリースだけを行う",
    )
    p.add_argument("--report", action="store_true", help="何も進めず、記録から Issue ごとの時間と費用を集計して出す。Issue を省けば全件")
    return p


def _run_all(numbers: list[int], lanes: Optional[int], main: Path) -> list[flow.Job]:
    workflow, folder = flow.load(WORKFLOW), places.prepare("ndf-run", main)
    outside = Outside(main, git.Git(main).remote_repo(), workflow["tools"])
    jobs = [flow.Job.open(n, folder, main, outside) for n in dict.fromkeys(numbers)]
    pool = ThreadPoolExecutor(max_workers=lanes or workflow["lanes"])
    try:
        futures = [pool.submit(flow.run, job, steps.choose_mode, steps.ACTIONS) for job in jobs]
        for future in futures:
            future.result()
    finally:
        pool.shutdown(cancel_futures=True)  # Ctrl+C なら、始めていない Issue へ進まない
    return jobs


def _sweep(main: Path) -> list[str]:
    """マージ・クローズの後に残ったものを片付け、消さずに残したものを知らせる文を返す。片付けに失敗しても Issue は進める。"""
    try:
        rec = sweep.sweep(main, github.GitHub(git.Git(main).remote_repo(), github.client()), Path.cwd())
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、Issue の作業は止めずに知らせる
        print(f"片付けに失敗した: {exc}", file=sys.stderr, flush=True)
        return [f"片付けに失敗した: {exc}"]
    print(f"片付け: {len(rec.items)} 件（消さずに知らせるものは結果の warnings）", file=sys.stderr, flush=True)
    return sweep.kept_notes(rec)


def _item(job: flow.Job) -> dict[str, Any]:
    data = job.data
    done = data["status"] == flow.DONE
    row = {"kind": "issue", "name": f"#{job.number}", "result": data["status"], "pr": data.get("pr"), "usd": data["usd"]}
    row["docs"], row["mode"] = data.get("docs"), data.get("mode")
    if done:
        return row
    stopped = {**row, "step": data["step"], "reason": data["reason"], "worktree": data.get("worktree")}
    return {**stopped, "disk": data["disk"]} if "disk" in data else stopped


def _release(level: str, main: Path, jobs: list[flow.Job]) -> dict[str, Any]:
    """バージョンを上げて出す。出した後は記録に残し、同じ Issue でもう一度実行しても 2 度出さない。"""
    rows = report.rows(places.prepare("ndf-run", main), flow.load(WORKFLOW)["lead_until"])
    out = importlib.import_module("ndf.domains.run.release").release(level, main, rows)
    for job in jobs:
        job.save(released=True)
    return out


def _report(numbers: list[int], main: Path) -> int:
    items = report.rows(places.prepare("ndf-run", main), flow.load(WORKFLOW)["lead_until"], numbers)
    metrics = {**report.medians(items), "issues": len(items), "usd": round(sum(i["usd"] for i in items), 4)}
    summary = f"{len(items)} 件の Issue の時間と費用と手戻り率を集計した"
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics), columns=report.COLUMNS)


def main(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.report:
        return _report(args.issues, places.main_dir(Path.cwd()))
    if not args.issues and args.release is None:
        parser.error("Issue の番号か --release を渡す")
    main_dir = places.main_dir(Path.cwd())
    notes = _sweep(main_dir)
    jobs = _run_all(args.issues, args.lanes, main_dir) if args.issues else []
    items = [_item(j) for j in jobs]
    left = [i for i in items if i["result"] != flow.DONE]
    metrics: dict[str, Any] = {"done": len(items) - len(left), "stopped": len(left), "usd": round(sum(i["usd"] for i in items), 4)}
    if left:
        gaps = [{"kind": i["step"], "name": i["name"], "reason": i["reason"]} for i in left]
        detail = f"{len(items)} 件のうち {len(left)} 件が止まった。理由を直して同じコマンドをもう一度実行すると続きから進む"
        return result.emit(result.stopped(TOOL, "incomplete", detail, items=items, metrics=metrics, gaps=gaps, warnings=notes))
    summary = f"{len(items)} 件の Issue をマージした" if items else "リリースした"
    if args.release is not None and (not jobs or not all(j.data.get("released") for j in jobs)):
        try:
            metrics["release"] = _release(args.release, main_dir, jobs)
        except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、マージした Issue の結果を添えて止まる
            detail = f"{summary}が、リリースに失敗した: {exc}" if items else f"リリースに失敗した: {exc}"
            return result.emit(result.stopped(TOOL, "unknown", detail, items=items, metrics=metrics, warnings=notes))
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=notes))
