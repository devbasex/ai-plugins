"""サブコマンド `ndf safety`: 作るものの宛て先・量・費用・禁じた手口を調べる守りの検査（#6737）。

    ndf safety check request --file <リクエストの文>                          # 禁じた手口の語を探す
    ndf safety check design --plan <設計の表の JSON>                    # 宛て先・量・費用を上限と比べる
    ndf safety check build --plan <設計の表の JSON> --source <コード>   # 設計の表に加え、コードを表と比べる

1 行の結果 JSON を出す（形は contracts/schemas/io/safety.result.schema.json）。結果は `metrics.verdict` の `pass`（通す）・
`care`（気をつける）・`stop`（止める）で、どれも調べ終えたので終了コードは 0 である。`items` は当たった決まりごとの 4 つの欄を持つ。
設計の表の欄が空なら、調べずに `stopped`（種類 `invalid`・終了コード 2）で止まる。

フラグ `features.safety_check` が Off なら調べず、`metrics.enabled` を偽にして `verdict` を返さない。ビギナーモードの設定は読まない
（どのモードでも同じ線で調べる）。
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from ndf import cli, contracts
from ndf.contracts import result
from ndf.core import settings
from ndf.domains.safety import code_scan, judge

TOOL = cli.tool_of(__name__)
FINDING_SCHEMA = f"{contracts.schema_path(f'io/{TOOL}.result')}#/$defs/finding"
FEATURE = "safety_check"
REQUEST, DESIGN, BUILD = "request", "design", "build"
_WORDS = {judge.PASS: "通す", judge.CARE: "気をつける", judge.STOP: "止める"}

Outcome = tuple[list[judge.Found], dict[str, Any]]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}",
        description="作るものの宛て先・量・費用・禁じた手口を調べる（守りの検査）",
    )
    check = p.add_subparsers(dest="command", required=True).add_parser("check", help="場面ごとに調べる")
    phase = check.add_subparsers(dest="phase", required=True)
    request = phase.add_parser(REQUEST, help="リクエストの文から、禁じた手口の語を探す")
    request.add_argument("--file", type=Path, required=True, help="リクエストの文のファイル")
    design = phase.add_parser(DESIGN, help="設計の表を上限と比べ、月の費用を見積もる")
    build = phase.add_parser(BUILD, help="設計の表に加え、コードの宛て先と繰り返しを表と比べる")
    for one in (design, build):
        one.add_argument(
            "--plan",
            type=Path,
            required=True,
            help="設計の表の JSON（形は contracts/schemas/safety-plan.schema.json）",
        )
    build.add_argument(
        "--source",
        type=Path,
        required=True,
        help="調べるコードのファイルかディレクトリ",
    )
    for one in (request, design, build):
        one.add_argument(
            "--root",
            type=Path,
            default=Path("."),
            help="フラグを読むリポジトリの中の位置（既定は今の位置）",
        )
    return p


def _checked_plan(table: judge.Row, path: Path) -> judge.Row:
    text = path.read_text(encoding="utf-8")
    try:
        plan = contracts.parse_json(text)
    except (ValueError, contracts.ContractError) as exc:
        raise judge.PlanError(f"設計の表 {path} の JSON の誤り: {exc}") from exc
    judge.require_plan(table, plan)
    return plan


def _examine(args: argparse.Namespace) -> Outcome:
    table = judge.rules()
    if args.phase == REQUEST:
        return judge.check_request(table, args.file.read_text(encoding="utf-8")), {}
    plan = _checked_plan(table, args.plan)
    found, metrics = (
        judge.check_plan(table, plan),
        {"monthly_cost_usd": judge.monthly_cost(table, plan)},
    )
    if args.phase == DESIGN:
        return found, metrics
    sources = code_scan.read_sources(table, args.source)
    if not sources:
        raise judge.PlanError(f"{args.source} に調べるコードが無い（見る拡張子: {' '.join(table['code']['suffixes'])}）")
    return found + code_scan.check_code(table, plan, sources), {
        **metrics,
        "files": len(sources),
    }


def outcome(phase: str, found: list[judge.Found], metrics: dict[str, Any]) -> dict[str, Any]:
    """結果 JSON を組む。4 つの欄の欠けた項目があれば `ContractError`（出させない）。"""
    verdict = judge.strictest(found)
    items = sorted(found, key=lambda one: judge.LEVELS.index(one["level"]), reverse=True)
    summary = f"守りの検査: {_WORDS[verdict]}" + (f"（{len(items)} 件）" if items else "")
    for one in items:
        contracts.require_schema(
            one,
            FINDING_SCHEMA,
            contracts.ContractError,
            f"守りの検査の結果 {one['rule']}",
        )
    return result.result(
        TOOL,
        result.OK,
        summary,
        items=items,
        metrics={"enabled": True, "phase": phase, "verdict": verdict, **metrics},
    )


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        if not settings.opened_from(args.root, os.environ).feature(FEATURE):
            off = f"フラグ {settings.FEATURES}.{FEATURE} が Off なので、守りの検査をしていない"
            return result.emit(
                result.result(
                    TOOL,
                    result.OK,
                    off,
                    metrics={"enabled": False, "phase": args.phase},
                )
            )
        found, metrics = _examine(args)
    except settings.SettingsError as exc:
        return result.emit(result.stopped(TOOL, "config_broken", str(exc)))
    except (judge.PlanError, OSError, UnicodeDecodeError) as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
    return result.emit(outcome(args.phase, found, metrics))
