"""サブコマンド `ndf ci` の引数の定義（`ci_cli` から分けた）。各サブコマンドの実行の関数は `Runs` で受け、`ci_cli` を import しない。"""

from __future__ import annotations

import argparse
from typing import Any, Callable, NamedTuple

from ndf import ci_plan, ci_queue_check, ci_setup, ci_setup_apply
from ndf.core import production_merge
from ndf.values import REQUIRE_METHOD_FLAG

# 承認の証跡が無いときの終え方（`--production-gate`）。stop は承認待ち、defer はマージせずに ok、stale は approval_stale
PRODUCTION_GATES = production_merge.GATES


class Runs(NamedTuple):
    """サブコマンドごとの実行の関数（`ci_cli` が渡す）。"""

    watch: Callable[..., dict]
    merge: Callable[..., dict]
    ask: Callable[..., dict]
    answer: Callable[..., dict]
    hub: Callable[..., Any]


def watch_parser(sub: Any, run: Callable[..., dict]) -> None:
    w = sub.add_parser("watch", help="PR の HEAD の必須のチェックの結論が出るまで待つ")
    w.add_argument("--pr", type=int, required=True)
    w.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    w.add_argument("--required", action="append", required=True, help="待つ必須のチェック（PR の HEAD の設定から渡す）")
    w.add_argument("--test", action="append", default=[], help="テストのチェックの名前（分割ジョブも数える）")
    w.add_argument("--budget", type=float, required=True, help="待ちの合計の秒（ランナーの割り当ての待ちは数えない）")
    ci_plan.add_no_checks_argument(w)
    w.add_argument("--after-merge", action="store_true", help="マージの段階が落ちた後の判定")
    w.add_argument("--merge-failed", action="append", default=[], help="マージの段階が落ちたと読んだチェックの名前")
    w.add_argument(
        "--head",
        help="待つ PR の HEAD の SHA。チェック結果はこの SHA のものだけを読み、作業場所の HEAD は追わない。"
        "待ちの開始時と、必須チェックが通った時点に PR の HEAD を読み、この SHA と違えば approval_stale を返す。"
        "必須チェックが通った起動は、approval_stale を返す場合も含めて PR の取得が 1 回増える"
        "（REST の上限に当たって GraphQL で読み替えるときは、API の要求がさらに 1 回増える）",
    )
    base = w.add_argument(
        "--base",
        help="PR の期待するマージ先。--head と組で渡す（無ければ invalid）。--head と同じ PR の取得で確かめ、マージ先が違えば "
        "approval_stale、このマージ先と衝突していれば（REST の mergeable が false。GraphQL では CONFLICTING）base_conflict を返す。"
        "HEAD とマージ先の違いは衝突より先に返す。マージされずに閉じた PR は precondition を返し、マージ済みの PR は衝突の有無を読まず待たない。必須チェックが通った時点で GitHub が衝突の有無を計算中（REST の mergeable が null。"
        "GraphQL では UNKNOWN）なら、決まるまで --budget の残りで PR を読み直し（読み直すたびに取得が 1 回増える。読み直す前に、"
        "待っている対象と残りの秒を標準エラーへ出す）、決まらなければ infra_wait を返す",
    )
    # --base は --head と組でだけ受ける。引数のスキーマの dependentRequired へ写る（`checks.spec_args`）
    base.ndf_requires = ("--head",)
    w.set_defaults(run=run)



def parser(runs: Runs) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ndf ci", description="CI の結果を読み、停止理由の種類で返す")
    sub = p.add_subparsers(dest="command", required=True)
    watch_parser(sub, runs.watch)
    add_merge(sub, runs.merge)
    a = sub.add_parser("ask", help="ブランチの PR の承認の対象を承認資料に載せ、承認の回答を待つ（終了コード 10）")
    a.add_argument("--branch", required=True, help="PR の head のブランチ")
    a.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    a.add_argument("--presented-out", required=True, help="承認の対象を書くファイル（ndf ci answer が読む）")
    a.set_defaults(run=runs.ask)
    w2 = sub.add_parser("answer", help="プランの実行の回答の記録を、提示した承認の対象と照らしてマージの承認の証跡に書く")
    w2.add_argument("--branch", required=True, help="PR の head のブランチ")
    w2.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    w2.add_argument("--answer-record", required=True, help="ndf plan next --answer が書いた回答の記録")
    w2.add_argument("--presented", required=True, help="承認待ちのステップが書いた承認の対象のファイル")
    w2.set_defaults(run=runs.answer)
    ci_queue_check.add_queue_check(sub, runs.hub)
    ci_setup.add_queue_setup(sub, runs.hub, ci_setup_apply.apply)
    return p



def add_merge(sub: argparse._SubParsersAction, run: Callable[..., dict]) -> None:
    """サブコマンド `merge` の引数。"""
    m = sub.add_parser(
        "merge",
        help="PR を、前段の確かめ（決めていない残リスク・HEAD の食い違い・本番チャネルへの承認の証跡）を通してマージする",
    )
    m.add_argument(
        "--branch",
        help="PR の head のブランチ（作業場所の HEAD を添える）。PR は --branch・--pr・--pr-head のどれかで指定する。"
        "--branch は --pr と組で渡せる（番号の PR がこのブランチのものかを確かめる）。--pr-head とは同時に使えない",
    )
    m.add_argument(
        "--pr",
        type=int,
        help="PR の番号。--branch か --base を添えると、まず PR がその指定に合うかを確かめる。"
        "head のブランチ名かマージ先が指定と違う PR、フォークからの PR、マージされずに閉じた PR は refused で止まる。"
        "--branch と --base を両方省くと、この確かめを省く。確かめを通った後も、省いた後も、次に PR がマージ済みかを調べる。マージ済みの場合はマージ操作を省く。--verify-merged の指定がなければ ok を返す。指定があれば、承認した HEAD とマージ先に PR が合うかを確かめ、違えば refused を返す。"
        "作業場所が無いときは、--branch を省き、--pr と --repo を渡す",
    )
    m.add_argument(
        "--pr-head",
        help="PR の head のブランチ名（作業場所の HEAD は添えない）。フォークの同名ブランチの PR も候補に数え、同じリポジトリの開いた PR が"
        "ちょうど 1 件のときだけ選ぶ。決められなければ `--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す。--branch・--pr と同時に使えない",
    )
    m.add_argument(
        "--match-head-commit", help="PR の head がこの SHA（7〜40 桁の 16 進）で始まるときだけマージする。--pr か --pr-head と組で渡す"
    )
    add_merge_options(m)
    m.set_defaults(run=run)


def add_merge_options(m: argparse.ArgumentParser) -> None:
    """サブコマンド `merge` の、対象の指定より後の引数（マージ先・方式・承認と待ちの値）。"""
    m.add_argument("--base", help="期待するマージ先。対象の PR のマージ先が違えばマージしない")
    m.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    m.add_argument(
        "--method",
        help="マージの方式（squash・merge・rebase）。ほかの値は invalid で止まる。指定した方式は、マージ先で許可されている必要がある。"
        f"merge queue では、キューに設定済みの方式でマージする。{REQUIRE_METHOD_FLAG} を併用すると、その方式が --method と一致する場合に限って"
        "キューへ入れる。省けば基底のブランチで許された方式の先頭",
    )
    m.add_argument(
        REQUIRE_METHOD_FLAG,
        action="store_true",
        help="merge queue に入れる場合も --method の方式でのマージを求める。キューに設定された方式が違う（読めない）ときは、"
        "キューへ入れずに止める。規則の無い strict の早送りでは、--method が設定の merge.commit と同じことも求める。--method と組で渡す",
    )
    m.add_argument(
        "--reviewed",
        help="レビューを経たコミットの SHA。違えばマージしない。--branch を指定したときは作業場所の HEAD と比べる。開いている PR を --pr か --pr-head で"
        "選んだときは PR の HEAD と比べる。マージ済みの PR はこの確かめをせずに ok を返すので、承認時の HEAD とマージ先を確かめるには --verify-merged を使う",
    )
    m.add_argument(
        "--production-gate",
        choices=PRODUCTION_GATES,
        default=production_merge.STOP,
        help="ndf ci merge が承認を求める PR に、有効な承認の証跡が無いときの終え方。stop は承認待ちで止まる、defer はマージせずに ok を返す、stale は "
        "approval_stale で止まる。承認の証跡を探さない PR（工程の外の PR、本番へ自動で届かないマージ先、設定を読めないマージ先）は、証跡が無いことを"
        "理由に止まらない。stale を指定すると、CD が扱う PR は、古い MVV の判定が残っていないかも確かめる",
    )
    m.add_argument("--approved-head", help="工程の承認ゲートで承認した HEAD（--approved-base と組で渡す）")
    m.add_argument("--approved-base", help="工程の承認ゲートで承認したマージ先")
    m.add_argument("--presented-out", help="stop で止まるときに承認の対象を書くファイル（ndf ci answer が読む）")
    m.add_argument(
        "--verify-merged",
        action="store_true",
        help="--pr・--approved-head・--approved-base と組で渡す。指定した PR がマージ済みの場合も、HEAD とマージ先が承認時の値と"
        "同じかを確かめる。値が違えば refused で止まる",
    )
    m.add_argument(
        "--required",
        action="append",
        default=[],
        help="マージの前に、マージする HEAD の結論を待つ必須のチェック。渡さなければ待たない",
    )
    m.add_argument("--test", action="append", default=[], help="--required で待つときのテストのチェックの名前")
    m.add_argument("--budget", type=float, help="--required で待つ合計の秒")
    ci_plan.add_no_checks_argument(m)
    ci_plan.add_bound_arguments(m)
