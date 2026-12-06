"""`release-steps` の引数の定義（`cli.py` が使う）。`--prs` は `assemble` だけが受ける。"""

from __future__ import annotations

import argparse
import re

from ndf.domains.release import pull_pins, version_decide


def branches(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base", required=True, help="ベースブランチ（設定 project.json の branch_strategy.branches.base）")
    p.add_argument("--production", required=True, help="本番ブランチ（設定 project.json の branch_strategy.branches.production）")


_PIN = re.compile(r"^(?P<number>[1-9][0-9]*)@(?P<head>[0-9a-f]{40})$")


def pin_arg(value: str) -> pull_pins.PullPin:
    """`--prs` の 1 つの値（`<番号>@<40 桁の SHA>`）。形が違えば `argparse.ArgumentTypeError`。"""
    found = _PIN.match(value)
    if found is None:
        raise argparse.ArgumentTypeError(f"{value!r} は <番号>@<40 桁の小文字の SHA> の形でない")
    return pull_pins.PullPin(int(found.group("number")), found.group("head"))


def target_args(p: argparse.ArgumentParser) -> None:
    branches(p)
    p.add_argument("--channel", choices=version_decide.CHANNELS, required=True)
    p.add_argument("--level", choices=version_decide.LEVELS, default="patch")
    p.add_argument("--plugin", help="ブランチの名前にバージョンを使うユニット（省けばユニットの順の先頭）")
    p.add_argument("--units", nargs="+", default=(), help="集めるスプリントブランチ（release_branch の設定で必須）")
    p.add_argument(
        "--pr",
        dest="target_pr",
        type=int,
        help="既にある PR の番号（承認の対象が production_pr の設定で必須。materials では、版上げの PR の今の HEAD とマージ先で資料を作り直す）",
    )


def prs_arg(p: argparse.ArgumentParser) -> None:
    """`assemble` だけが受ける `--prs`（承認資料だけを作る `materials` は PR をマージしないので受けない）。"""
    p.add_argument(
        "--prs",
        nargs="+",
        type=pin_arg,
        default=[],
        metavar="番号@SHA",
        help=(
            "スプリントの PR を <番号>@<HEAD の SHA> で指定する（範囲の種類が trunk の設定だけ）。本番ブランチの最新コミットを起点に、"
            "一時的な作業場所で指定順にマージし、承認用の版上げ PR を作る（本番ブランチは変えない）"
        ),
    )


def main_dir_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--main-dir", required=True)


def base_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base", required=True)


def notes_file(p: argparse.ArgumentParser) -> None:
    p.add_argument("--file", required=True, help="調べる文のファイル")


def snapshot_out(p: argparse.ArgumentParser) -> None:
    p.add_argument("--out", required=True)


def before(p: argparse.ArgumentParser) -> None:
    p.add_argument("--before", required=True)


def branch_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--branch", action="append", required=True)


def guide_clean_args(p: argparse.ArgumentParser) -> None:
    """`guide-clean` の引数（組み立てのプランの手順 `guide-clean` が、テンプレートの差し込みで渡す）。"""
    p.add_argument("--remote", required=True, help="版上げのブランチを取得するリモートの名前")
    p.add_argument("--branch", required=True, help="版上げのブランチ")
    p.add_argument("--worktree", required=True, help="書き足しの作業場所")
