"""サブコマンド `ndf beginner`: ビギナーモードの段階で使ってよい漢字を返し、文の中の表の外の漢字を挙げ（#6699）、文を段階に合わせて直す（#6700）。

    ndf beginner kanji --stage <段階>                  # 使ってよい漢字の全部と、表の出典
    ndf beginner check --stage <段階> [--file <文>]    # 表の外の漢字と場所。文は変えない。--file を省けば標準入力
    ndf beginner render --stage <段階> [--file <文>]   # 段階に合わせて直した文（metrics.text）と、直した数。--file を省けば標準入力

文の調べ方と直し方は `beginner_text` が持つ。

終了コード: 0 = 返した・直した・表の外の漢字が無い / 1 = 表の外の漢字がある（種類 `check_failed`）/ 2 = 文を読めない・引数の誤り（種類 `invalid`）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from ndf import cli, contracts
from ndf.contracts import result
from ndf.domains.ask.beginner_text import Fixer, kanji_outside, stage_named, usable_kanji

TOOL = cli.tool_of(__name__)


def kanji(stage: str) -> dict[str, Any]:
    chars, data = usable_kanji(stage), contracts.load_json("beginner/kanji.json")
    metrics = {"stage": stage, "count": len(chars), "chars": chars, "variants": data["variants"], "sources": data["sources"]}
    return result.result(TOOL, result.OK, f"{stage} で使ってよい漢字は {len(chars)} 字", metrics=metrics)


def check(stage: str, text: str) -> dict[str, Any]:
    items = kanji_outside(text, stage)
    metrics = {"outside": len(items)}
    if not items:
        return result.result(TOOL, result.OK, f"{stage} の表の外の漢字は無い", metrics=metrics)
    found = "".join(dict.fromkeys(item["char"] for item in items))
    detail = f"{stage} の表の外の漢字が {len(items)} か所ある: {found}"
    return result.stopped(TOOL, "check_failed", detail, items=items, metrics=metrics)


def render(stage: str, text: str) -> dict[str, Any]:
    fixer = Fixer(stage_named(stage))
    fixed = fixer.fix(text)
    counts = fixer.counts
    summary = f"{stage} に合わせて直した: 言い換え {counts['words']}・ふりがな {counts['ruby']}・かな {counts['kana']}"
    return result.result(TOOL, result.OK, summary, metrics={"stage": stage, "text": fixed, **counts})


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="ビギナーモードの段階で使ってよい漢字を返し、文を調べて直す")
    sub = p.add_subparsers(dest="action", required=True)
    listed = sub.add_parser("kanji", help="段階で使ってよい漢字の全部と、表の出典を返す")
    checked = sub.add_parser("check", help="文の中の、段階の表の外の漢字と場所を返す。文は変えない")
    rendered = sub.add_parser("render", help="文を段階に合わせて直し、直した文と数を返す。ふりがなは ｜漢字《かんじ》 で付ける")
    stages = [row["stage"] for row in contracts.load_json("beginner/stages.json")["stages"]]
    for one in (listed, checked, rendered):
        one.add_argument("--stage", required=True, choices=stages, help="段階（設定 beginner.stage の値）")
    checked.add_argument("--file", metavar="文", help="調べる文のファイル（UTF-8）。省けば標準入力")
    rendered.add_argument("--file", metavar="文", help="直す文のファイル（UTF-8）。省けば標準入力")
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.action == "kanji":
        return result.emit(kanji(args.stage))
    try:
        raw = sys.stdin.buffer.read() if args.file is None else Path(args.file).read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"文を読めない: {exc}"))
    return result.emit((check if args.action == "check" else render)(args.stage, text))
