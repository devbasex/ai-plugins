"""サブコマンド `cross-review` の引数の定義（`cli.py` から分けた。#4850）。命令の実行は持たない。"""

from __future__ import annotations

import argparse
from typing import Callable

from ndf.contracts import result


def review_parser(tool: str) -> argparse.ArgumentParser:
    """サブコマンド `cross-review`（`tool`）の引数の定義。"""
    p = argparse.ArgumentParser(prog=f"{result.ENTRY} {tool}")
    sub = p.add_subparsers(dest="command", required=True)
    add = sub.add_parser
    r = add("target-repo")
    r.add_argument("--repo")
    r.add_argument("--state-dir")
    r.add_argument("--pr", type=int)
    h = add("head")
    h.add_argument("--pr", type=int, required=True)
    h.add_argument("--repo")
    lk = add("lock")
    lk.add_argument("worktree")
    lk.add_argument("--pr", type=int, required=True)
    # 作業の名前（lock の理由に載せる）
    lk.add_argument("--tool", default=tool)
    add("check-worktree").add_argument("worktree")
    rl = add("release")
    rl.add_argument("worktree")
    rl.add_argument("--repo-dir", required=True)
    _with_branch(add("sync"))
    _with_branch(add("push-fix")).add_argument("--commit")
    _state_parsers(add)
    f = add("finish")
    f.add_argument("--summary", required=True)
    f.add_argument("--findings")
    _run_parser(add, tool)
    _brief_parser(add, tool)
    _with_state(add("report"))
    return p


# 出力の 2 つの引数に共通する、既存のファイルの扱い（`outputs.clear_previous`。PR 4638 の C4、利用者が選んだ判断 A）
_OUTPUT_RULE = (
    "前の起動が書いた出力は始めに空に戻す（書けなかった起動の後に前の値を残さない。ファイルと権限は残す）。空に戻すのは、"
    "出力の隣の記録（.<名前>.ndf-output.json。権限 0600）が指すのと同じファイルで、中身全体が記録と一致するものだけである。"
    "空のファイルはそのまま使う。中身が一部でも記録と違うファイル（途中まで書かれたファイルを含む）・同じ中身でも記録と別のファイル・"
    "記録の無い中身のあるファイル・シンボリックリンク・NDF の記録と読めない記録があるか、出力か記録を作れなければ、どの出力先も"
    "変えずに、レビューを始めずに precondition で停止する"
)


def _run_parser(add: Callable[..., argparse.ArgumentParser], tool: str) -> None:
    r = add("run")
    # PR の番号か、PR を選ぶマージ先のどちらか一方だけを受ける。引数のスキーマでもどちらか一方だけを通す（`checks.spec_args`。#4716）
    either = ("--pr", "--pr-base")
    target = r.add_mutually_exclusive_group(required=True)
    number = target.add_argument("--pr", type=int)
    picked = target.add_argument(
        "--pr-base",
        help="--pr の代わりに渡す。head が --branch（省くと作業場所のブランチ）でこのマージ先へ出した、対象のリポジトリの開いた PR を"
        "選ぶ。選べなければ相手役を起動せずに precondition で停止する",
    )
    for action in (number, picked):
        action.ndf_one_of = either
    r.add_argument("--state-dir", help=_STATE_DIR_HELP)
    r.add_argument("--base", required=True)
    r.add_argument("--worktree")
    r.add_argument("--branch")
    r.add_argument("--purpose", default=tool)
    r.add_argument("--reviewer", action="append")
    r.add_argument("--max-rounds", type=int)
    r.add_argument(
        "--gate-rejections", type=int, default=0, help="その PR の承認ゲートの変更要求の回数。予備延長枠（延長ラウンドの上限）に足す"
    )
    r.add_argument(
        "--round-pool",
        help="ラウンドを数える区分の名前（半角英数字・`.`・`-`・`_` の 1〜64 文字）。通常ラウンドと延長ラウンドを指定した区分で数える。"
        "省略時は区分名が記録されていないラウンドを数える。判定待ちのラウンドを再開するときは、そのラウンドに記録された区分で数える。"
        "承認ゲートの変更要求の回数（--gate-rejections）は、実際に使う区分が既定の区分である場合にだけ、その予備延長枠に足す",
    )
    r.add_argument("--findings")
    r.add_argument(
        "--reviewed-out",
        help="相手役の全員が読めた最後のラウンドの HEAD を指定ファイルに書く。" + _OUTPUT_RULE,
    )
    r.add_argument(
        "--repo",
        help="対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所のリモートより優先する。保存済みの状態の対象と違えば始めずに止まる",
    )
    r.add_argument("--stop-on-hold", action="store_true", help="人の判断を待つ指摘が残れば incomplete で終える")
    _brief_inputs(r)
    r.add_argument("--lint-log-dir", help="静的解析の合格の記録を置く保存先。worktree の中なら始めずに precondition で停止する")
    r.add_argument(
        "--reviewed-pr-out",
        help="--reviewed-out と併用する。対象 PR の HEAD（起動時の head か、同じ起動でその PR のブランチへ push した修正コミット）を"
        "レビューしたと確認できた場合、指定ファイルに <所有者>/<リポジトリ>#<番号> を書く。指定した実行は、起動時に対象 PR を確認できなければ"
        "レビューを始めずに precondition で停止し、同じ PR を読んだ記録だけを差分の起点や収束結果の再利用に使う。" + _OUTPUT_RULE,
    )
    r.add_argument(
        "--follow-base",
        action="store_true",
        help="--base でなく PR の今のマージ先を比較元にする。マージ先が前のラウンドと違えば、新しいマージ先との全差分を読ませる。"
        "すべての結果の outputs.reviewed に、相手役の全員が読んだ HEAD と比較元と PR（{repo, pr, head, base}）を載せ、決まらなければ"
        " null を載せる。--reviewed-pr-out と同じく、起動時に対象 PR の head がレビューするブランチの先頭と確認できないか、マージ先を"
        "取得するリモートが PR のベースリポジトリと一致すると確かめられなければ、レビューを始めずに precondition で停止する。",
    )


def _brief_inputs(parser: argparse.ArgumentParser) -> None:
    """修正の入力の引数（`run` と `brief` が同じ形で受ける。#5304）。"""
    parser.add_argument("--issue", type=int, action="append", help="PR に対応する Issue の番号（繰り返し可）。issues/ の設計文書を渡す")
    parser.add_argument("--design-doc", action="append", help="issues/ の外の承認済みの設計の文書の、作業場所からの相対パス（繰り返し可）")
    parser.add_argument(
        "--scope-file", help="この PR の範囲の文のファイル（UTF-8）。worktree の外に置いた、自分だけが書き換えられる通常のファイル"
    )


def _brief_parser(add: Callable[..., argparse.ArgumentParser], tool: str) -> None:
    b = add("brief", help="修正の入力（修正担当への指示と同じ行）をファイルへ書く。worker へ指摘の直しを頼むときに渡す")
    b.add_argument("--pr", type=int, required=True)
    b.add_argument(
        "--out",
        required=True,
        help="書き先。ほかの利用者が差し替えられる場所には書かない。既にあるファイルは上書きしない。中身がこれから書く内容と同じならそのまま使い、違えば止まる（別のパスを渡す）",
    )
    b.add_argument("--base", help="run へ渡したのと同じ値。省くと PR のマージ先")
    b.add_argument("--follow-base", action="store_true", help="run と同じ。--base を使わず PR の今のマージ先を使う")
    b.add_argument(
        "--from-run",
        action="store_true",
        help="HEAD やマージ先が進んでいても、担当（レビューか修正）を最後に起動した run が選んだ設計文書を使う。PR の範囲（--scope-file）と"
        "脅威の範囲（review.json の threat_scope）には、brief を実行した時点のファイルと設定を使う。"
        "--base は使わず、--issue・--design-doc・--purpose は run と同じ値を渡す",
    )
    b.add_argument("--state-dir", help="--from-run が読む状態。" + _STATE_DIR_HELP)
    b.add_argument("--repo")
    b.add_argument("--worktree")
    b.add_argument("--purpose", default=tool)
    _brief_inputs(b)


def _with_branch(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """worktree と PR のブランチを受けるサブコマンドの共通の引数を足す。"""
    parser.add_argument("worktree")
    parser.add_argument("--branch", required=True)
    return parser


# --state-dir の説明（省いたときの保存先。#4850）
_STATE_DIR_HELP = (
    "状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、"
    "対象のリポジトリは --repo か作業場所の origin から決める"
)


def _with_state(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """状態ファイルを読むサブコマンドの共通の引数（--state-dir・--pr・--repo）を足す。"""
    parser.add_argument("--state-dir", help=_STATE_DIR_HELP)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument(
        "--repo", help="--state-dir を省いたときの対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所の origin より優先する"
    )
    return parser


def _state_parsers(add: Callable[..., argparse.ArgumentParser]) -> None:
    _with_state(add("state-file")).add_argument("--current", type=int)
    # --findings は run へ渡した足すべき内容。merge-fix がその id の決定もジャーナルの行にする
    _with_state(add("fix-gate")).add_argument("--findings")
    merge = _with_state(add("merge-fix"))
    merge.add_argument("--file", required=True)
    merge.add_argument("--findings")
    # 範囲は起動の前に分かる席（名指しと allowed）で決め、始める前の確かめやラウンドの中で埋める席は含まない（#3955）
    scope = add("review-scope", help="次のラウンドの範囲。起動の前に分かる席で決め、始める前の確かめやラウンドの中で埋める席は含まない")
    scope.add_argument("worktree")
    scope.add_argument("--purpose", required=True)
    scope.add_argument("--base", required=True)
    scope.add_argument("--reviewer", action="append")
    _with_state(scope)
