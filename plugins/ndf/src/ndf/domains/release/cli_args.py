"""`release-steps assemble`・`materials` が受ける、組み立ての対象の引数の定義（`cli.py` が使う）。"""

from __future__ import annotations

import argparse
import re

from ndf.domains.release import assemble, version_decide


def branches(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base", required=True, help="ベースブランチ（設定 project.json の branch_strategy.branches.base）")
    p.add_argument("--production", required=True, help="本番ブランチ（設定 project.json の branch_strategy.branches.production）")


_PIN = re.compile(r"^(?P<number>[1-9][0-9]*)@(?P<head>[0-9a-f]{40})$")


def pin_arg(value: str) -> assemble.PullPin:
    """`--prs` の 1 つの値（`<番号>@<40 桁の SHA>`）。形が違えば `argparse.ArgumentTypeError`。"""
    found = _PIN.match(value)
    if found is None:
        raise argparse.ArgumentTypeError(f"{value!r} は <番号>@<40 桁の小文字の SHA> の形でない")
    return assemble.PullPin(int(found.group("number")), found.group("head"))


def target_args(p: argparse.ArgumentParser) -> None:
    branches(p)
    p.add_argument("--channel", choices=version_decide.CHANNELS, required=True)
    p.add_argument("--level", choices=version_decide.LEVELS, default="patch")
    p.add_argument("--plugin", help="ブランチの名前にバージョンを使う単位（省けば単位の順の先頭）")
    p.add_argument("--units", nargs="+", default=(), help="集めるスプリントブランチ（release_branch の設定で必須）")
    p.add_argument(
        "--pr",
        dest="target_pr",
        type=int,
        help="既にある PR の番号（承認の対象が production_pr の設定で必須。materials では、版上げの PR の今の HEAD とマージ先で資料を作り直す）",
    )
    p.add_argument(
        "--prs",
        nargs="+",
        type=pin_arg,
        default=[],
        metavar="番号@SHA",
        help="本番ブランチへまだ入っていないスプリントの PR（trunk の設定だけ）。<番号>@<HEAD の SHA> を並べ、本番ブランチの先頭へ入れてから組む",
    )
