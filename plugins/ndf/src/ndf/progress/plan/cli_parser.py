"""サブコマンド `ndf lanes`: 計画のステートマシンとレーンのステートマシンを読み書きする（#3097）。

ndf lanes init <計画のファイル> [<スプリント実行計画のファイル>...]
                                                 計画の検査を通し、計画のステートマシンと各レーンのステートマシンを未着手で作る。
                                                 先頭は並列開発計画（レーンが指すスプリント実行計画を続けて渡す）か、
                                                 単独のスプリント実行計画（レーン 1 つの計画にする。続けて渡さない）
ndf lanes start <計画のファイル> [<スプリント実行計画のファイル>...]
                                                 init と同じに作り（作ってあれば、渡したファイルが作成のときと同じかを確かめて読み）、
                                                 計画を始めて耐久ワークフローを切り離して起動する。実行中か区切りで止めた計画なら、
                                                 実行中の作業へ再開の指示を書く（実行中の計画では、耐久ワークフローが動いていないときだけ起動する）
ndf lanes start --resume <計画>                   ファイルを読まずに、保存済みの計画を名前で選んで始めるか再開する（再開の指示は上と同じ）
ndf lanes start ... [--rerun <実行 ID>]...        外部への操作が完了していないと確かめ、流し直してよいと判断した失敗した実行の ID を plan_resumed の rerun に記録する（ID ごとに付ける）
ndf lanes run <計画> [--instructed]              計画を進める耐久ワークフローを前で流す。実行のキーのロックを取った後に実行中の作業へ
                                                 再開の指示を書く（start が切り離して打つ --instructed は書かない）
ndf lanes wait <計画> [--after <番号>]           計画の知らせ（リクエスト・終わり・止まり）を、渡した番号より後からすべて待って返す
ndf lanes status <計画>                          計画とレーンのステートマシンから計画の状態を出す
ndf lanes report <計画>                          状況の報告の材料（レーンのグループ・課題の題・開いた PR・空き・リリースの後のマージ）を出す
ndf lanes seats                                  実行中の行を持つレーンのラッパーの名前を出す（標準入力の登録簿の一覧と、計画の索引から。
                                                 `ndf relay spawn`・`restart` が頼む。Git と子プロセスを使わない）
ndf lanes lane add <計画> <lane.json> [<スプリント実行計画のファイル>] [--replace <レーン>/<行>] [--request <リクエスト>]
                                                 レーンを足す。スプリント実行計画を指すレーンは、そのファイルを渡す。--replace は
                                                 作業から作った行を中止し、足すレーンへ移す（同じトランザクションで書く）
ndf lanes set <計画> <レーン> [--touches <場所>...] [--after <先>...] --reason <理由> [--request <リクエスト>]
ndf lanes move <計画> <元のレーン> <行> <先のレーン> --reason <理由>
ndf lanes stop <計画> [--now] --reason <理由>       区切りで止める（--now はすぐ中止する）。再開は start --resume <計画> を打つ
ndf lanes request close <計画> <リクエスト> --reason <理由> [--level patch|minor|major] [--resume-run <実行の ID>]
                                                 回答していないリクエストを閉じる。--level は release_ready を閉じて組み直すときの桁、
                                                 --resume-run は取り消された CD の実行で止まった release_stuck を閉じて再開する指定
ndf lanes question <計画> --wrapper <ラッパーの名前> --question <question.json>
                                                 レーンの質問（AskUserQuestion）をリクエストとして載せる（中継のラッパーが打つ）
ndf lanes release <計画> <リクエスト>... --result released|rejected --reason <理由> [--version <バージョン>] [--release <PR>]
                                                 まとめたリリースの回答を記録し、まとめたリクエストを閉じる。released なら、打った
                                                 作業ディレクトリ（リリースしたリポジトリ）の設定から届け先と保存先の種類も記録する
ndf lanes answer <計画> <リクエスト> --result <回答の語> --reason <理由> --by human|organizer
                                                 開いたリクエストへの回答を 1 回で記録する。承認ゲートの質問では、利用者に示した
                                                 routes の値（--gate・--head など）を続けて渡す。レーンの環境からは打てない
ndf lanes answered <スプリントのステートマシンの ID> --answer <回答>
ndf lanes decided <スプリントのステートマシンの ID> --questions <JSON のファイル> --choice <選んだ選択肢> --reason <理由>
                                                 レーンの conductor が、区分の無い質問を推奨で自分で決めた記録を書く（オーガナイザーへのリクエストは作らない）
ndf lanes idle refresh <計画> [--milestone <番号>]...   空いた時間にやることの一覧を作り直す（計画に変化が無ければ前の一覧を使う）
ndf lanes idle set <計画> (--pin|--exclude|--clear) <課題> --reason <理由>   一覧の課題を先頭へ出す・外す・調整を消す
ndf lanes idle show <計画>                       今の一覧とマシン全体の空きを出す（GitHub を読まない）
ndf lanes row add|move|cancel|carry|start|end|resumed ...   （レーンの conductor が打つ。レーンのステートマシン）

書き手はステップごとに 1 つに寄る。計画のステートマシンのサブコマンドの書き手はオーガナイザー（作成・レーンをまたぐ変更・中止・リクエストを閉じる・
回答の記録）で、完了は耐久ワークフロー（`run`）が書く。`row` のサブコマンドはレーンのステートマシン（`ndf.progress.lane`）を書き、
書き手はレーンの conductor になる。`question` はレーンの中継のラッパーが打ち、計画のステートマシンへ質問のリクエストを書く（#3035）。結果は結果 JSON の 1 行で返す。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from enum import StrEnum
from typing import Any, NamedTuple

from ndf.core import merge_approval
from ndf.progress import lane
from ndf.progress.plan import BY_HUMAN, BY_ORGANIZER, RELEASE_LEVELS, RELEASE_RESULTS, TOOL, idle

# `start` が切り離して起動する `run` の引数（指示は `start` が書いてある）
INSTRUCTED = "--instructed"

ArgMaker = Callable[[argparse.ArgumentParser], Any]


def _replace_ref(value: str) -> tuple[str, str]:
    """`--replace` の値 `<レーン>/<行>` を（レーン, 行）に分ける（argparse の `type`）。"""
    name, _, row = value.partition("/")
    if not name or not row or "/" in row:
        raise argparse.ArgumentTypeError(f"--replace は <レーン>/<行> の形で渡す: {value}")
    return name, row


def arg_row(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("row", help="行のキー（r1 など）")


def arg_issues(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--issues", type=int, nargs="+", required=True)


def arg_index(p: argparse.ArgumentParser, required: bool) -> Any:
    return p.add_argument("--index", type=int, required=required, help="並びの位置（0 が先頭）")


def arg_args(p: argparse.ArgumentParser) -> Any:
    return p.add_argument(
        "--args",
        nargs="*",
        action="extend",
        default=[],
        help="行を始めるときに ndf progress new の後ろへ並べる値。ハイフンで始まる値は --args=<値> で 1 つずつ渡し、"
        "書いた順につなぐ（例: --args=--disable --args=<工程>=<理由> --args=--carry --args=<ID>）",
    )


def arg_reason(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--reason", required=True)


def arg_sprint(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--sprint", required=True, help="スプリントのステートマシンの ID")


def arg_sprint_id(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("sprint_id")


def arg_outcome(p: argparse.ArgumentParser) -> Any:
    return p.add_argument("--outcome", choices=lane.DONE_STATES, required=True)


def arg_resumed_by(p: argparse.ArgumentParser) -> Any:
    """`row resumed` の受領の引数（#5151 の決定 4）。待機を出る手の入力だけが渡す。`--answered` は承認ごとに 1 組ずつ繰り返し、
    1 つの `--answered` の後に値を並べる形は受けない（`nargs` を足さない）。"""
    p.add_argument("--act", help="待機を出る手のキー（standby_left の act）")
    return p.add_argument("--answered", action="append", default=[], help="受け取った承認のリクエストのキー（1 件ずつ繰り返す）")


class RowAction(StrEnum):
    """row のサブコマンドの名前（`ndf lanes row <名前>`）。`cli.ROW_COMMANDS` のキー。"""

    ADD = "add"
    MOVE = "move"
    CANCEL = "cancel"
    CARRY = "carry"
    START = "start"
    END = "end"
    # 回答の後の next を打ったマーカー（事象 `row_resumed`）。リリースの再開の項目（`lane.types.RESUMED`）とは別の語
    RESUMED = "resumed"


class RowCommand(NamedTuple):
    """row のサブコマンド 1 つの定義。パーサーの登録と実行時の振り分けが同じ定義を読む。"""

    handler: Callable[..., dict[str, Any]]
    # True なら plan と lane を先に取り、ハンドラへ計画の ID を渡す
    by_plan: bool
    # plan と lane の後に足す引数（足す順）
    makers: tuple[ArgMaker, ...]


def _row_parser(sub: Any, commands: Mapping[RowAction, RowCommand]) -> None:
    """row の引数。サブコマンドの名前・引数・ハンドラは `commands`（`cli.ROW_COMMANDS`）の 1 つの表から作る。"""
    row = sub.add_parser("row", help="レーンのステートマシンを書く（レーンの conductor）").add_subparsers(dest="row_action", required=True)
    for name, cmd in commands.items():
        p = row.add_parser(name)
        if cmd.by_plan:
            p.add_argument("plan")
            p.add_argument("lane")
        for make in cmd.makers:
            make(p)
        p.set_defaults(row_handler=cmd.handler, row_by_plan=cmd.by_plan)


def _idle_parser(sub: Any) -> None:
    idle_sub = sub.add_parser("idle", help="空いた時間にやることの一覧（オーガナイザー）").add_subparsers(dest="idle_action", required=True)
    rf = idle_sub.add_parser("refresh")
    rf.add_argument("plan")
    rf.add_argument("--milestone", type=int, action="append", default=[], help="足して読むマイルストーンの番号")
    st = idle_sub.add_parser("set")
    st.add_argument("plan")
    how = st.add_mutually_exclusive_group(required=True)
    for name in idle.HOWS:
        how.add_argument(f"--{name}", type=int, help="課題の番号")
    st.add_argument("--reason", required=True)
    idle_sub.add_parser("show").add_argument("plan")


# `ndf lanes init`・`start` の計画のファイルの引数の説明（引数のスキーマと commands.md の生成元）
_PLAN_FILE_HELP = "並列開発計画か、単独のスプリント実行計画のファイル"
_SPRINT_PLAN_FILES_HELP = (
    "先頭に並列開発計画を渡すときは、レーンが参照するスプリント実行計画のファイルをすべて続けて渡す。"
    "先頭にスプリント実行計画を渡すときは、追加のファイルを渡さない"
)


# `ndf lanes set --touches` の説明（引数のスキーマと commands.md の生成元。#5298）
_SET_TOUCHES_HELP = "レーンが触る場所。前後の順序がない 2 本のレーンで触る場所が重なると、計画の検査で変更を拒否する"


# `ndf lanes set --from` の説明（引数のスキーマと commands.md の生成元。#5299）
_SET_FROM_HELP = (
    "複数のレーンの変更を持つ JSON ファイル（形は parallel-plan.schema.json の $defs/lane_changes）。"
    '{"changes": [{"lane": "<レーン>", "after": [...], "touches": [...]}, ...]} の形で、各件は after か touches の少なくとも 1 つを持つ。'
    "すべてを当てた後の計画に検査を 1 回だけかけ、新しく当たればどのレーンも記録しない。レーンの位置引数・--touches・--after とは一緒に渡さない"
)


def _request_close_args(req: argparse.ArgumentParser) -> None:
    """request close の引数。`cli._cmd_request_close` が断る同時指定を、引数のスキーマと引数表にも載せる（r5-5）。"""
    for arg in ("plan", "request"):
        req.add_argument(arg)
    req.add_argument("--reason", required=True)
    level = req.add_argument("--level", choices=RELEASE_LEVELS, help="release_ready を閉じて組み直すときに上げる桁（省けば直前の桁を保つ）")
    resume = req.add_argument("--resume-run", type=int, help="取り消された CD の実行で止まった release_stuck を閉じて再開する実行の id")
    level.ndf_excludes, resume.ndf_excludes = ("--resume-run",), ("--level",)


def _start_args(begin: argparse.ArgumentParser) -> None:
    """start の引数。"""
    # 計画のファイルを渡して始めるか、--resume で保存済みの計画を選ぶ。引数のスキーマでもどちらか一方だけを通す（`checks.spec_args`）
    either = ("plan_file", "--resume")
    head = begin.add_argument(
        "plan_file", nargs="?", help=_PLAN_FILE_HELP + "（保存済みの計画を名前で選ぶときは、代わりに --resume を渡す）"
    )
    head.ndf_one_of = either
    rest = begin.add_argument("sprint_plan_files", nargs="*", help=_SPRINT_PLAN_FILES_HELP)
    rest.ndf_requires = ("plan_file",)
    resume = begin.add_argument(
        "--resume",
        metavar="計画",
        help="ファイルを読まずに、保存済みの計画を名前で選んで始めるか再開する。計画のファイルと一緒には渡さない",
    )
    resume.ndf_one_of = either
    begin.add_argument(
        "--rerun",
        action="append",
        default=[],
        metavar="実行 ID",
        help="保存済みの計画の開始または再開が受理されると、start は実行履歴で確認できた失敗の ID を、"
        "--rerun の指定に関係なく再開の記録 plan_resumed の failed に記録する（計画を新しく作るときは記録しない）。"
        "実行履歴を読めない場合は failed を空にする。この場合、--rerun を指定すると拒否される。"
        "外部への操作（受け取りを確かめられない配信、GitHub を変えるリリース）が完了していないことを確かめ、"
        "流し直してよいと判断した失敗した実行にだけ、ID ごとに --rerun を指定して rerun にも記録する。failed に無い ID は拒否される",
    )


def _answer_parsers(sub: Any) -> None:
    """answer と answered の引数。answer の承認ゲートの引数は `ndf answer` と同じ名前で受ける。"""
    answered = sub.add_parser("answered")
    answered.add_argument("sprint_id")
    answered.add_argument("--answer", required=True)
    decided = sub.add_parser("decided")
    decided.add_argument("sprint_id")
    decided.add_argument("--questions", required=True, help="AskUserQuestion の questions を書いた JSON のファイル")
    decided.add_argument("--choice", required=True, help="選んだ選択肢（推奨の選択肢）")
    decided.add_argument("--reason", required=True)
    ans = sub.add_parser("answer")
    ans.add_argument("plan")
    ans.add_argument("request", help="開いているリクエストのキー")
    ans.add_argument("--result", required=True, help="回答の語（利用者に問わずに戻すときは returned）")
    ans.add_argument("--reason", required=True)
    ans.add_argument("--by", required=True, choices=(BY_HUMAN, BY_ORGANIZER), help="回答した者。承認は human だけが記録できる")
    ans.add_argument("--gate", help="承認ゲートの質問の id（routes の値）")
    merge_approval.add_seen_arguments(ans)
    ans.add_argument("--notes", help="変更要求（request_changes）の指摘ファイル")
    ans.add_argument("--drop", type=int, nargs="*", default=[], help="設計承認ゲートで外す課題の番号")


def _lane_add_parser(sub: Any) -> None:
    """`lane add` の引数。"""
    add = sub.add_parser("lane").add_subparsers(dest="lane_action", required=True).add_parser("add")
    add.add_argument("plan")
    add.add_argument("lane_file")
    add.add_argument("sprint_plan_file", nargs="?", help="足すレーンが参照するスプリント実行計画のファイル")
    add.add_argument(
        "--replace",
        type=_replace_ref,
        metavar="レーン/行",
        help="作業から作った未着手の行を中止し、足すレーンへ移す（足すレーンは作業 1 つのスプリント実行計画を参照する）",
    )
    add.add_argument("--request")


def _set_parser(sub: Any) -> None:
    """`set` の引数。1 本のレーンか、複数のレーンの変更のファイルのどちらか一方。引数のスキーマでもどちらか一方だけを通し、
    `--from` と `--touches`・`--after` の併用も断る（`checks.spec_args`）。"""
    st = sub.add_parser("set")
    st.add_argument("plan")
    one = st.add_argument("lane", nargs="?", help="変えるレーン（1 本）。--from とは一緒に渡さない")
    st.add_argument("--touches", nargs="+", help=_SET_TOUCHES_HELP)
    st.add_argument("--after", nargs="*")
    many = st.add_argument("--from", dest="from_file", help=_SET_FROM_HELP)
    one.ndf_one_of = many.ndf_one_of = ("lane", "--from")
    many.ndf_excludes = ("--touches", "--after")
    st.add_argument("--request")
    st.add_argument("--reason", required=True)


def _lanes_run_args(rn: argparse.ArgumentParser) -> None:
    """`run` の引数。`--instructed` は `start` が再開の指示を書いてから切り離して打つときに付ける（#4575）。"""
    rn.add_argument("plan")
    rn.add_argument(INSTRUCTED, action="store_true", help="再開の指示を書かない（start が書いてから切り離して打つ）")


def parser(row_commands: Mapping[RowAction, RowCommand]) -> argparse.ArgumentParser:
    """`ndf lanes` の解析器。row のサブコマンドの表は、ハンドラを持つ `cli` が渡す。"""
    ap = argparse.ArgumentParser(prog=f"ndf {TOOL}", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("plan_file", help=_PLAN_FILE_HELP)
    init.add_argument("sprint_plan_files", nargs="*", help=_SPRINT_PLAN_FILES_HELP)
    init.set_defaults(resume=None)
    _start_args(sub.add_parser("start"))
    sub.add_parser("status").add_argument("plan")
    sub.add_parser("report").add_argument("plan")
    sub.add_parser("seats")
    _lanes_run_args(sub.add_parser("run"))
    kp = sub.add_parser("keep")
    kp.add_argument("plan")
    kp.add_argument("--lock-fd", type=int, default=None, help="移行で引き継いだ排他のディスクリプタ（置き換わるときだけ付く）")
    kp.add_argument(
        "--succeed",
        action="store_true",
        help="前の見守りプロセスの後を継ぐ（排他が空くのを決まった秒まで待つ。start が必要なときだけ付ける）",
    )
    wt = sub.add_parser("wait")
    wt.add_argument("plan")
    wt.add_argument("--after", type=int, default=0, help="計画のステートマシンの事象の番号（前の wait の next が渡す）")
    wt.add_argument("--known-stalls", nargs="*", default=[], help="知らせ済みの止まり（<レーン>/<行>）")
    wt.add_argument(
        "--keeper-down-known", action="store_true", help="見守りプロセスが居ないことを通知済みとする（前の wait の next が渡す）"
    )
    _lane_add_parser(sub)
    _set_parser(sub)
    mv = sub.add_parser("move")
    for arg in ("plan", "from_lane", "row", "to_lane"):
        mv.add_argument(arg)
    mv.add_argument("--reason", required=True)
    stop = sub.add_parser("stop")
    stop.add_argument("plan")
    stop.add_argument("--now", action="store_true", help="区切りを待たずに中止する（未着手の行を中止にし、実行中のスプリントを中止させる）")
    stop.add_argument("--reason", required=True)
    _request_close_args(sub.add_parser("request").add_subparsers(dest="request_action", required=True).add_parser("close"))
    qn = sub.add_parser("question")
    qn.add_argument("plan")
    qn.add_argument("--wrapper", required=True, help="質問を出したレーンのラッパーの名前（NDF_RELAY_NAME）")
    qn.add_argument("--question", required=True, help="hook が書いた質問のファイル（question.json）")
    rel = sub.add_parser("release")
    rel.add_argument("plan")
    rel.add_argument("requests", nargs="+")
    rel.add_argument("--result", required=True, choices=RELEASE_RESULTS)
    rel.add_argument("--reason", required=True)
    rel.add_argument("--version")
    rel.add_argument("--release")
    _idle_parser(sub)
    _answer_parsers(sub)
    _row_parser(sub, row_commands)
    return ap
