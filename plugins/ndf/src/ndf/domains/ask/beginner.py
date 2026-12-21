"""サブコマンド `ndf beginner`: ビギナーモードの段階で使ってよい漢字を返し、文の中の表の外の漢字を挙げる（#6699）。

    ndf beginner kanji --stage <段階>                  # 使ってよい漢字の全部と、表の出典
    ndf beginner check --stage <段階> [--file <文>]    # 表の外の漢字と場所。文は変えない。--file を省けば標準入力

段階の決まりは `contracts/beginner/stages.json`、漢字の表は `contracts/beginner/kanji.json` が持ち、段階の名前で分岐しない。

終了コード: 0 = 返した・表の外の漢字が無い / 1 = 表の外の漢字がある（種類 `check_failed`）/ 2 = 文を読めない・引数の誤り（種類 `invalid`）。
"""

from __future__ import annotations

import argparse
import sys
import unicodedata
from pathlib import Path
from typing import Any

from ndf import cli, contracts
from ndf.contracts import result

TOOL = cli.tool_of(__name__)
# 漢字の文字の、Unicode の名前の始まり
HAN = ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH")


def _table_of(stage: str) -> str:
    """段階が使う漢字の表の id。"""
    return next(row["kanji"] for row in contracts.load_json("beginner/stages.json")["stages"] if row["stage"] == stage)


def usable_kanji(stage: str) -> str:
    """段階で使ってよい漢字の全部（表の先頭の行から、段階の表の行まで）。"""
    rows, last = contracts.load_json("beginner/kanji.json")["rows"], _table_of(stage)
    end = next(i for i, row in enumerate(rows) if row["id"] == last)
    return "".join(row["chars"] for row in rows[: end + 1])


def kanji_outside(text: str, stage: str) -> list[dict[str, Any]]:
    """`text` の中の、段階の表の外の漢字と場所（行と、行の中の文字の位置。どちらも 1 から）。"""
    usable = set(usable_kanji(stage))
    usable |= {form for form, char in contracts.load_json("beginner/kanji.json")["variants"].items() if char in usable}
    return [
        {"kind": "outside-kanji", "char": char, "line": line, "column": column}
        for line, words in enumerate(text.splitlines(), 1)
        for column, char in enumerate(words, 1)
        if char not in usable and unicodedata.name(char, "").startswith(HAN)
    ]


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


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="ビギナーモードの段階で使ってよい漢字を返し、文を調べる")
    sub = p.add_subparsers(dest="action", required=True)
    listed = sub.add_parser("kanji", help="段階で使ってよい漢字の全部と、表の出典を返す")
    checked = sub.add_parser("check", help="文の中の、段階の表の外の漢字と場所を返す。文は変えない")
    stages = [row["stage"] for row in contracts.load_json("beginner/stages.json")["stages"]]
    for one in (listed, checked):
        one.add_argument("--stage", required=True, choices=stages, help="段階（設定 beginner.stage の値）")
    checked.add_argument("--file", metavar="文", help="調べる文のファイル（UTF-8）。省けば標準入力")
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
    return result.emit(check(args.stage, text))
