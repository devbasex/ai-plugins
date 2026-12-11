"""`release-steps` の引数の定義（`cli.py` が使う）。`--prs` は `assemble` だけが受ける。"""

from __future__ import annotations

import argparse
import re

from ndf.core import merge_approval
from ndf.domains.release import approval_decide, pull_pins, record_read, version_decide

APPROVAL_FLAG, BUDGET_FLAG = "--approval", "--budget"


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


def guide_head_args(p: argparse.ArgumentParser) -> None:
    """`guide-head` の引数（組み立てのプランの手順 `guide-head` が、テンプレートの差し込みで渡す）。"""
    p.add_argument("--remote", required=True, help="版上げのブランチを取得するリモートの名前")
    p.add_argument("--branch", required=True, help="版上げのブランチ")
    p.add_argument("--worktree", required=True, help="書き足しの作業場所")


def common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--root", default=".", help="リポジトリの根")
    p.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば origin")


def pr(p: argparse.ArgumentParser) -> None:
    p.add_argument("--pr", type=int, required=True)


def material_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--material", help="承認資料のファイル（省けば PR の本文）")


def reask(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--reask",
        action="store_true",
        help="回答済みでも新しく提示せず、最新の提示への回答を質問し直す（利用者が会話で回答を改めたとき。#4795）",
    )


def answer_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--answer", choices=approval_decide.ANSWERS, help="回答（--resume が無いときは必須）")
    p.add_argument(merge_approval.PRESENTED_FLAG, help="提示した HEAD の SHA（present の outputs.head。--resume が無いときは必須）")
    p.add_argument(
        "--resume",
        type=int,
        help="写しだけを補う元の回答のコメントの ID（answer か present の next が返す。SSOT は書かない。#4795）",
    )
    p.add_argument(
        merge_approval.MATERIAL_FLAG,
        help="回答した承認資料のファイル全体の SHA-256（--by user で必須。present の routes が固定する。#4446）",
    )
    p.add_argument("--presentation", type=int, help="回答する提示のコメントの ID（--by user で必須。present の routes が固定する。#4795）")
    p.add_argument(
        "--after", help="回答を問うた時点の有効な最新の回答のコメントの ID か none（--by user で必須。present の routes が固定する。#4795）"
    )
    p.add_argument("--judged-base", help="MVV 判定が読んだ資料の「マージ先:」の値（--by mvv。--judged-config と一緒に。#4795）")
    p.add_argument("--judged-config", help="MVV 判定が読んだ資料の「設定のバージョン:」の値（--by mvv。--judged-base と一緒に。#4795）")
    p.add_argument(
        "--by",
        required=True,
        choices=merge_approval.BY_CHOICES,
        help="回答した担い手（利用者 user / MVV 判定 mvv。迂回は user だけを数える）",
    )


def materials_out(p: argparse.ArgumentParser) -> None:
    p.add_argument("--out", help="承認資料を書くファイル（省けば標準出力）")


def production(p: argparse.ArgumentParser) -> None:
    p.add_argument("--production", required=True)


def production_sha(p: argparse.ArgumentParser) -> None:
    p.add_argument("--production-sha", help="本番へ入れたコミット（strict の squash で閉じた PR の記録に要る）")


def budget_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument(BUDGET_FLAG, type=float, required=True, help="必須のチェックを待つ秒")


def approval_id_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        APPROVAL_FLAG, help="承認の SSOT のコメントの ID（数字だけ）。この承認でだけマージし、後処理を終えたら完了の記録を書く（#4795）"
    )


def dispatch_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(APPROVAL_FLAG, type=int, required=True, help="承認の SSOT のコメントの ID（present・answer の next が渡す）")
    p.add_argument("--deadline", help="待ちの期限（ISO 8601。前の dispatch-merge の next が渡す。受けたら決め直さない）")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--wait-run", type=int, help="この ID の実行の完了を待つ（起動の要求を送らない）")
    group.add_argument("--wait-listed", action="store_true", help="最新の起動の要求の実行が一覧に載るまで待つ（起動の要求を送らない）")
    group.add_argument("--wait-queue", action="store_true", help="PR がマージキューを出るまで待つ（起動の要求を送らない）")
    group.add_argument("--recheck", action="store_true", help="今の状態を確かめ直す（起動の要求を送らない）")
    group.add_argument(
        "--redispatch", action="store_true", help="実行が一覧に載らなかった起動の要求を、受け付けられなかったとして起動し直す"
    )
    group.add_argument("--reopen", action="store_true", help="起動の上限で止まった後に、同じ承認のまま上限を 1 回だけ数え直す")
    group.add_argument("--after-cancel", type=int, help="利用者が続けると指示した、取り消された実行の ID（その後に 1 回だけ起動する）")


def revision(p: argparse.ArgumentParser) -> None:
    p.add_argument("--revision", required=True)
    p.add_argument("--since", help="前の push の先頭。祖先なら --revision までの first-parent のコミットを古い順にすべて公開する")


def unversioned(p: argparse.ArgumentParser) -> None:
    p.add_argument("--version", help="出したものを指す値（例 'main abc1234'。バージョンの保存先が none のリポジトリだけ）")
    p.add_argument("--environment", action="append", default=[], help="反映を確かめた届け先（繰り返せる。--version と一緒に）")
    p.add_argument(
        "--target", action="append", default=[], help="今回の対象の届け先（push の時点に届け先の設定が無いときだけ。繰り返せる）"
    )
    p.add_argument(
        "--observed", action="append", default=[], help="CD が未完了なら実環境の確認（設定の observe）で確かめる届け先（繰り返せる）"
    )
    p.add_argument("--correct-targets", action="store_true", help="値の対象の一覧を --target の集合へ訂正する（--reason が要る）")
    p.add_argument("--reason", help="対象の一覧を訂正する理由（--correct-targets と一緒に）")


def verification(p: argparse.ArgumentParser) -> None:
    p.add_argument("--record", required=True, help="リリース後テストの記録の JSON（スキーマ release-verification）")
    p.add_argument(
        "--records",
        help="直前に保存した release-steps records の出力のファイル。行の target に確認対象のハッシュ値を書く（対応の記録がある値で必須）",
    )


def records_selection(p: argparse.ArgumentParser) -> None:
    record_read.add_selection(p)
    p.add_argument("--bodies", action="store_true", help="代表のリリース記録の含めた PR の本文と、書き手を信用するかも返す")
    p.add_argument("--issues", type=int, nargs="+", help="テストする組（to_test）を作る課題の番号。渡すと含めた PR の本文を読まない")
    p.add_argument(
        "--pr-body-only", action="store_true", help="リリース記録を選ばず、--pr の PR の本文だけを返す（デプロイを飛ばした経路）"
    )
    p.add_argument("--merged-commit", action="store_true", help="--pr-body-only で本文を PR として読み、マージのコミットも返す")
    p.add_argument(
        "--landed",
        action="store_true",
        help="--pr を本番へマージした版上げの PR として読み、バージョン・含めた PR・そのバージョンのリリース記録を持つ PR を返す",
    )
