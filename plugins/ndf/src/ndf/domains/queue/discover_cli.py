"""`ndf discover` のエントリポイント: 引数を読み、課題発見（`discover_run`）か、Vision への提案の回（`proposal_run`。#7960）へ渡す。

`--aspect vision` は 4 つの観点を調べず、提案の回だけを流す。トグル `features.vision_proposals` が On のときだけ使える。
人が打ったときは、別のマシンに残った回答待ちの提案を「後で」に移してから流す（#7961）。ほかの引数は、トグルによらず課題発見へ渡す。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from ndf import cli
from ndf.contracts import result
from ndf.core import places
from ndf.domains.queue import discover_run, proposal_asks, proposal_run
from ndf.domains.queue.proposal_run import FEATURE, VISION
from ndf.domains.run import step_settings

TOOL = cli.tool_of(__name__)


def _arguments() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="開発中のシステムを MVV に照らして 4 つの観点で調べ、根拠のそろった問題だけを起票する"
    )
    p.add_argument(
        "--aspect",
        choices=[*discover_run.ASPECTS, VISION],
        help=f"調べる観点を 1 つに絞る（既定は 4 つ全部）。{VISION} は Vision に近づく提案を作る（features.{FEATURE} が On のときだけ）",
    )
    p.add_argument("--place", help="調べる場所（詳細設計書の名前かディレクトリ）を絞る（既定は観点ごとに前回からの差分の最も大きい場所）")
    p.add_argument(discover_run.PLAN, action="store_true", help="ndf supervisor が呼ぶ（順に回す観点を 1 つだけ調べる）")
    return p


def main(argv: list[str]) -> int:
    parser = _arguments()
    args = parser.parse_args(argv)
    main_dir, by = places.main_dir(Path.cwd()), "plan" if args.plan else "human"
    if args.aspect == VISION:
        if not step_settings.opened(main_dir).feature(FEATURE):  # 知らない観点と同じく、引数の誤りにする
            parser.error(f"--aspect {VISION} は、設定 features.{FEATURE} が On のときだけ使える")
        if args.place is not None:
            parser.error(f"--place は --aspect {VISION} と一緒に使えない")
        if not args.plan:
            proposal_asks.free_elsewhere(main_dir)
        return result.emit(proposal_run.propose(proposal_run.RealOutside(main_dir), by, proposal_run.proposal_budget()))
    folder = discover_run.discover_folder(main_dir)
    if args.plan:
        aspects = [discover_run.plan_aspect(discover_run.read_discover_record(folder))]
    else:
        aspects = [args.aspect] if args.aspect else list(discover_run.ASPECTS)
    outside = discover_run.RealOutside(main_dir)
    return result.emit(discover_run.discover(folder, outside, aspects, args.place, by, discover_run.discover_budget()))
