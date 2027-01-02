"""サブコマンド `ndf supervisor`: マシンに 1 本の終わらない並行開発計画を保ち、状況を測って判断し、`ndf run` を流し続ける（#5880）。

    ndf supervisor [--concurrency <数>] [--account <名前>] [--detach]   # 打った所のリポジトリを計画に加え、計画を回し続ける
    ndf supervisor --priority <数>                                     # 打った所のリポジトリの優先（小さいほど先）を決めて加える
    ndf supervisor --scope milestone:<題>|label:<名前>|all               # 打った所のリポジトリの流してよい範囲を決めて（all は外して）加える
    ndf supervisor --status                                            # 計画の状態を結果 JSON で出す（何も進めない）
    ndf supervisor --wait [--after <番号>]                              # 急ぐ事象が出るか、急がない事象を約 30 分ためると戻り、前の待ちからの変化を返す（背景で打つ）
    ndf supervisor --ask "<要望>"                                       # 人の要望を送る（例「#123 を先に」「#45 はやらない」）
    ndf supervisor --ask "<要望>" --source person|organizer              # 人の指示を伝えた要望か、オーガナイザー自身の判断かのフラグを付ける（--order にも付ける）
    ndf supervisor --order "<番号の並び>"                               # 打った所のリポジトリの待機中の並び順を決める（判断の AI を通さない）
    ndf supervisor --hold <番号…|all> [--except merge]                 # 打った所のリポジトリの Issue を保留する（判断の AI を通さない。続きは残す）
    ndf supervisor --unhold <番号…|all>                                # 保留を外す。止まった工程の続きから進む
    ndf supervisor --transfer <番号…> [--note "<伝えること>"]             # 打った所のリポジトリの Issue を、別のセッションの計画へ渡す（計画は止めない）
    ndf supervisor --receive <番号>                                    # 渡された Issue を受け取る（番号は渡した先頭の Issue）
    ndf supervisor --take-back <番号…> [--receiver-gone]               # 渡した Issue を取り戻す
    ndf supervisor --clear-queue [--out-of-scope]                      # 打った所のリポジトリの待ちを空にする（判断の AI を通さない）
    ndf supervisor --rebuild                                           # 壊れて退避した計画の記録を、人が決めたことを引き継いで作り直せるようにする（#8065）
    ndf supervisor --approve <番号|release> --head <コミット> [--by <名前>]  # 承認を待つ Issue か版上げの PR を承認する（判断の AI を通さない）
    ndf supervisor --reject <番号|release> --head <コミット> --reason <理由> [--by <名前>]  # 却下する
    ndf supervisor --pause [--within <秒>]                              # 中断する。流している ndf run は工程の境目で止まる
    ndf supervisor --resume [--detach]                                 # 中断した所から続ける（マシンの再起動の後も同じ）
    ndf supervisor --stop [--within <秒>]                               # 止める。ndf run を工程の境目で止め、スーパーバイザーと繰り返しを終わらせる
    ndf supervisor --report [--days <日数>]                              # 処理の種類ごとの回数・失敗・所要・使用量をバージョンごとに出す
    ndf supervisor --judge-export                                      # 判断の比べ方で回答が違う判断を、形の名前を伏せて書き出す（採点用）
    ndf supervisor --judge-grade <JSON>                                # 採点の結果を受け、比べた形ごとの集計を出す
    ndf supervisor --take-ready [--skip <番号の並び>]                    # 担当者のいない Issue のうち、今流せるものを本人に付ける
    ndf supervisor --pulls [--all-assignees]                            # 対応する Issue の無い開いている PR を、扱いを決める材料と一緒に出す
    ndf supervisor --settle-pulls <JSON> [--all-assignees]              # 決めた PR の扱いを反映し、進める PR を計画へ渡す（マージしない）
    ndf supervisor --step-done <番号> --steps "<手順の番号>" --result <結果>  # 運用の Issue の手順に、済みと結果を付ける
    ndf supervisor --later <番号>                                       # 渡された運用の Issue を後回しにし、キューへ戻す
    ndf supervisor --done <番号>                                        # 運用の Issue を閉じる（受け入れ条件か手順が残れば閉じない）
    ndf supervisor --leave                                             # 打った所のリポジトリを計画から外す
    ndf supervisor --export <ファイル> [--repo <ディレクトリ>]...           # 続きのある実行の記録を 1 ファイルへ書き出す（別の PC で続ける）
    ndf supervisor --import <ファイル>                                   # 書き出した記録を、同じパスのリポジトリへ読み戻す

計画の SSOT は耐久ワークフロー（DBOS）の記録で、状態の保存先の `queue/` に 1 つ置く（マシンごとに 1 本。`plan`）。
スーパーバイザーはマシンに 1 つで、番号を `runner.json` に残す。別のプロセスが回していれば始めず、打った所のリポジトリを
回っている周へメッセージで足す（`--resume` なら再開も伝える）。`--leave` は同じくメッセージで外す（#5917）。
`--priority` はリポジトリの優先を、その clone の個人設定の `queue.priority` に書く。別の値を渡せば変わり、流している Issue を止めずに
次の起動から効く（#5947・#6247）。
`--concurrency` は同時に流す数の上限を、所有PC の設定の `queue.concurrency` に書く。別の値を渡せば変わり、
次の起動から効く。下げても流している `ndf run` は止めず、上限を下回るまで新しく始めない（#5997）。
`--scope` は流してよい範囲を、その clone の個人設定の `queue.scope` に書く（`all` は消す）。どれも `ndf settings` で読み書きでき、
前のバージョンが状態の保存先に覚えた値（`concurrency.json`・`priority.json`・`scope.json`）は初めて打ったときに設定へ移す。範囲の外の Issue は、`--ask` で名指しして流すと求めたもの（#6134）のほかは、
判断の AI が選んでもスクリプトが流さず、閉じない。別の値を渡せば
変わり、流している Issue を止めずに次の判断から効く（#5958）。
起点（`contracts/domains/release-bounds.json`。`trigger`）に当たったときだけ AI に判断させ、Issue を閉じる・まとめる・追記する・
キューを並べ替える・バージョンを出すをスクリプトが行い、スロットが空くたびにキューの先頭から `ndf run` を流す。
流した `ndf run` が NDF の新しいバージョンのために止まったら、終了コードの表の `relaunch` で終わる。`--detach` なら新しいバージョンで
起動し直し、止まった工程から続ける。起動し直せなければ理由を返し、同じバージョンのまま流し直さない（#5966）。
`ndf supervisor` を打った会話は計画の窓口になり（`relay.queue_window`。#6162）、中継の下では会話が止まるたびに Stop の起床の hook が `--wait` を張る。
中継の外では、`--wait` は計画を見守る会話（オーガナイザー）が背景で打つ（`wait`。#5980）。戻るたびに結果の要約を利用者へ短く報告し、結果の `next`
（次の `--wait`）を背景で実行する。`next` が無ければスーパーバイザーが居ないので、利用者へ伝える。最初の `--wait` は `--detach` の結果の `next` にある。
`--approve`・`--reject` は承認の回答を、対象と問うた材料の先頭（`approval.head`）と一緒に受け、判断の AI を通さずに計画へ書く（`answers`。#6399）。
先頭が今の待ちの先頭と違う・承認を待っていない・まだ問うていなければ、送らずに理由を返す。窓口がフロントのとき、フロントの会話の AI
（オーガナイザー）からの `--approve` は受けない（承認はフロントの人が打つ。#6518）。承認した Issue は、周がその場で `ndf run --approve` を起動してマージへ進める。
`--order` は打った所のリポジトリの待機中の並び順を番号の並び（例 `"1576 1542 1601"`）で受け、判断の AI を通さずに計画へ書く（`queue_order`。#6624）。
渡した Issue が今のキューで占める位置に渡した順で入れ直し、渡した後に始まった・外れた Issue は無視し、足された Issue は位置を保って残す。
結果の `metrics.queue` は当てはめた後の今の並び。人が並べた Issue どうしの前後は、次の判断で AI が崩さない。後から `--ask` で順を頼めば、新しい方に従う。
`--hold` は打った所のリポジトリの Issue を、AI の判断を通さずに保留する（`person_holds`。#6986）。コマンドが戻った後に新しい実行は始まらず、流している
`ndf run` は工程の境目で止まる。作業場所・ブランチ・PR・記録は残り、`--unhold` で続きから進む。`--clear-queue` は待っている Issue をキューから外す
（流している Issue には触れない）。外した Issue は次の判断でまた入り得る（`person_hold_commands`）。

`--transfer`・`--receive`・`--take-back` は、計画を止めずに Issue の一部を別のマシンの計画へ渡す・受け取る・取り戻す（`transfer_commands`。#7593）。
渡した Issue は、取り戻すまで計画も `ndf run <番号>` も流さない。
`--ask` の要望が、流す・待機中の順を変えるだけの決まった形の文（例「#1 を流す」「#1 を #2 より先に」。最後に「理由: …」を添えてよい）なら、
AI を呼ばずにすぐ反映する（`plain_wishes`。#7197）。ほかの要望は、急ぎの語（急ぎ・至急・今すぐなど）が無ければ、続けて届く要望を約 2 分待って 1 回で判断する。
`--ask` で `#番号` を挙げて流すと頼んだ Issue は、判断の AI が入れなくてもキューへ足す。閉じている・無い番号なら送らずに理由を返す。
担当者に関わらず流し、ほかの人の担当なら送った結果の `warnings` で知らせる。担当者がいなければ、流し始めるときに本人を付ける（#7115）。
`#番号` は、Redmine のチケットの `#R番号`・`redmine#番号`・`R#番号` でもよい。`--approve`・`--reject`・`--order` の番号も同じである（#7152）。
`owner/repo#番号` は計画にあるそのリポジトリで引いて、そのリポジトリの計画へ送る。計画に無いリポジトリなら断る（#6715）。
判断の後、要望ごとの反映・断りと理由を `--wait` の事象（`kind` が `wish`）と `--status` の `judgments` の `wishes` に出す（`wish_runs`。#6486）。
`--detach` は `ndf run --detach` と同じく、専用の tmux のサーバーの中で動かしてすぐに戻る。
要望・中断・再開は回っている周へ DBOS のメッセージで届け、休んでいる計画を進める。
`--pause` の間は新しい判断と新しい `ndf run` を始めず、流している `ndf run` には工程の境目で止まる求めを書く。
`--within` の秒を過ぎたら、工程の境目を待たずに `ndf run` のプロセスと子を止める（緊急停止。再開でその工程の頭からやり直す。#6425）。状態の `metrics.state` は
`running`・`pausing`（止まるのを待つ Issue の数は `metrics.stopping`）・`paused` のどれか。
`--stop` は中断で `ndf run` が止まってから、スーパーバイザーと `--detach` の繰り返しを終わらせ、`runner.json` と中断の求めを消す（`stop`。#6254）。
認証（gh・`claude auth status`・クラウド）が切れたリポジトリは、種類ごとに `kind` が `auth` の項目（`result` は `auth_stopped`）を出し、
理由と、計画を回している tmux の画面へ入る `attach` のコマンドを添える（#5895。`--detach` で回していなければ null）。
まだ流していない Issue（キューで待機する `queued` と、開いた blocked by が残ってキューに入らない前工程待ちの `blocked`）の項目は、待っている理由を種類の値で
`waits` に並べる（`status`）。題と blocked by の相手は周が読んで計画に残した値で、読んだ時刻は `metrics.repos` の `facts_at`（#5998）。
`metrics.repos` の `next_release` は次のバージョンを出す見込み（`status.release_outlook`。判断の結果と理由）で、利用先の会話が読む（#5938）。
アカウントの使用率で同時に流す数を絞っている間は `metrics.usage` に絞り方（`limited`・`near`）・同時に流す数・いちばん早いリセットの
時刻を出す（#5891。絞っていなければ null）。
`--report` は何も進めず、計画の履歴（`history`）と、計画のリポジトリの `ndf run` の記録から、直近の日数の処理を数える（`history_report`。#6642）。
`--export` は計画と、計画のリポジトリ・打った所・`--repo` の `ndf run` の記録を写して絞り、1 ファイルにする。元の記録は変えない。
`--import` はそれを置く。既にある記録は上書きせずに断る（`carry`。#7123）。
"""

from __future__ import annotations

import argparse
import functools
import importlib
import os
import re
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ndf import cli
from ndf.adapters import run_log
from ndf.contracts import limits, result
from ndf.core import durable_locks, places, settings
from ndf.core import tracker as issue_tracker
from ndf.domains.ask import intake, kids, window, window_kind
from ndf.domains.backlog import actions, charge, cli_input
from ndf.domains.project import phase_start
from ndf.domains.queue import (
    answers,
    ask_draft,
    asked_places,
    carry,
    concurrency,
    debt_run,
    dependency_run,
    doc_patrol_run,
    health,
    health_advice,
    history,
    history_report,
    instructions,
    judge_compare,
    open_pulls,
    operation_commands,
    person_hold_commands,
    operations,
    pause,
    plan,
    plan_signal,
    priority,
    queue_order,
    rebuild,
    received_answers,
    reflect_answers,
    runner,
    scope,
    setting_patrol_round,
    status,
    stocktake_pulls,
    stocktake_run,
    stop,
    transfer_commands,
    take_ready,
    wait,
    wish_runs,
)
from ndf.domains.queue.shape import APPROVE_OPTION, NEWER_VERSION, REJECT_OPTION, issue_name
from ndf.domains.relay import queue_window, signals
from ndf.domains.run import answered, detach, flow, record, release_held, spend, status_signal
from ndf.domains.settings import write

if TYPE_CHECKING:
    from ndf.domains.run import trackers

TOOL = cli.tool_of(__name__)
# 要望が、人の指示を伝えたものか、オーガナイザー自身の判断かを示すオプション（#7241）
SOURCE_OPTION = "--source"
# 要望が人の指示を伝えたものか → 送った結果に添える、Issue のテーマの扱い
_THEME_NOTES = {
    True: "。人の指示なので、挙げた Issue のテーマの残りをまとめて前へ上げる",
    False: f"。人の指示のフラグ（{SOURCE_OPTION} {instructions.PERSON}）が無いので、Issue のテーマは前へ上げない",
}


def _add_answer_options(p: argparse.ArgumentParser, one: Any) -> None:
    """人が判断の AI を通さずに計画へ書く引数（承認の回答。#6399・待機中の並び順。#6624）。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--order",
        metavar="番号の並び",
        help='打った所のリポジトリの待機中の並び順を、Issue の番号の並び（例 "1576 1542 1601"）で決める。判断の AI を通さずに計画へ書き、'
        "結果に当てはめた後の並びを返す。今のキューに無い番号は無視する",
    )
    one.add_argument(
        APPROVE_OPTION,
        type=_answer_target,
        metavar="対象",
        help="承認を待つ Issue の番号か release（版上げの PR）を承認する。--head と一緒に渡す。判断の AI を通さずに記録し、すぐにマージへ進める",
    )
    one.add_argument(
        REJECT_OPTION,
        type=_answer_target,
        metavar="対象",
        help="承認を待つ Issue の番号か release を却下する。--head・--reason と一緒に渡す",
    )
    p.add_argument(
        "--head",
        metavar="コミット",
        help="--approve・--reject の、回答する承認の材料の先頭のコミット（approval.head。7 文字以上の前方一致）",
    )
    p.add_argument(answered.BY_OPTION, metavar="名前", help="--approve・--reject に回答した人の名前。計画と実行の記録と報告に出す")
    p.add_argument(
        "--guardian",
        action="store_true",
        help="--approve を見守る人の承認として渡す。子どものセッションのリリースは、これが無い承認を受けない（#7510）",
    )
    p.add_argument(
        "--reason",
        metavar="理由",
        help="--reject の理由。release で一部の Issue だけ直すなら「#<番号>: <直す所>」を 1 件ずつ改行で並べる（直しの Issue を起票し、閉じるまで出さない）",
    )


def _add_report_options(p: argparse.ArgumentParser, one: Any) -> None:
    """処理を数える引数（#6642）。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--report",
        action="store_true",
        help="何も進めず、計画の履歴と ndf run の記録から、バージョンと処理の種類ごとの回数・失敗・所要・使用量を集計して出す",
    )
    p.add_argument("--days", type=int, metavar="日数", help="--report の、今から遡って数える日数（1 以上）。省けば履歴を残す日数")
    one.add_argument(
        judge_compare.EXPORT_OPTION,
        action="store_true",
        help="判断の比べ方（設定 queue.judge_talk の compare）で回答が違う判断を、形の名前を伏せて採点のために書き出す",
    )
    one.add_argument(
        judge_compare.GRADE_OPTION,
        metavar="JSON",
        help="書き出した回答に付けた記号ごとの点（contracts/workflow/queue/judge-grades.schema.json の形）を受け、形ごとの集計を出す",
    )
    one.add_argument(judge_compare.RUN_OPTION, metavar="判断の ID", help=argparse.SUPPRESS)  # 計画が起動する。人は打たない


def _add_repo_options(p: argparse.ArgumentParser, one: Any) -> None:
    """打った所のリポジトリへの操作（計画から外す・担当者のいない Issue を本人に付ける `take_ready`。#7118）のオプション。"""
    one.add_argument("--leave", action="store_true", help="打った所のリポジトリを計画から外す。流している ndf run は終わるまで流す")
    one.add_argument(
        take_ready.OPTION, action="store_true", help="担当者のいない Issue のうち、着手の条件が揃っていて流せるものを本人に付ける"
    )
    p.add_argument(
        "--skip", metavar="番号の並び", help='--take-ready で付けない Issue の番号（棚卸しで人の判断待ちにしたもの。例 "12 34"）'
    )


def _add_triage_options(p: argparse.ArgumentParser, one: Any) -> None:
    """対応する Issue の無い PR を棚卸しする引数（`stocktake_pulls`。#7121）。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        stocktake_pulls.LIST_OPTION,
        action="store_true",
        help="対応する Issue の無い開いている PR（本人の担当と担当者のいないもの）を、扱いを決める材料と一緒に出す。何も変えない",
    )
    one.add_argument(
        stocktake_pulls.SETTLE_OPTION,
        metavar="JSON",
        help="決めた PR の扱いのファイル（contracts/workflow/queue/stocktake-pulls.schema.json の形）を反映する。"
        "進める PR は本人に付けて計画へ渡し、ここではマージしない",
    )
    p.add_argument(
        charge.OPTION,
        action="store_true",
        help="--pulls・--settle-pulls で、ほかの人の担当の PR と、書き込み権限の無い人の PR も扱う",
    )


def _add_carry_options(p: argparse.ArgumentParser, one: Any) -> None:
    """計画の記録を作り直す引数（#8065）と、記録を別の PC へ運ぶ引数（`carry`。#7123）。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--rebuild",
        action="store_true",
        help="壊れて退避した計画の記録を、人が決めたことだけを引き継いで、次の ndf supervisor が作り直せるようにする。"
        "ndf run と ndf supervisor をすべて止めてから打つ",
    )
    one.add_argument(
        "--export",
        metavar="ファイル",
        help="ndf run と計画の記録のうち、続きのある実行と済んだ Issue の最後の記録だけを 1 ファイル（SQLite）へ書き出す。元の記録は変えない。"
        "対象は打った所と計画のリポジトリ。スーパーバイザーと ndf run を止めてから打つ",
    )
    one.add_argument(
        "--import",
        dest="import_file",
        metavar="ファイル",
        help="--export で書いたファイルの記録を、書き出したときと同じパスのリポジトリと状態の保存先へ置く。既に記録があれば上書きせずに断る",
    )
    p.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="ディレクトリ",
        help="--export で、計画に無いリポジトリの記録も書き出す（繰り返して渡せる）",
    )


def _add_wait_options(p: argparse.ArgumentParser, one: Any) -> None:
    """事象を待つ引数。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--wait",
        action="store_true",
        help="急ぐ事象（人に問う・止まった・バージョンを出したなど）が出るか、急がない事象をためたまま、まとめる間隔（約 30 分）を過ぎると戻り、"
        "前の待ちからの変化と次の待ち（next）を返す。知らせるものが無い間は戻らない。"
        "背景で打ち、戻るたびに利用者へ短く報告して next を実行する",
    )
    p.add_argument("--after", type=int, metavar="番号", help="--wait の、前の待ちが返した最後の事象の番号。省けば今の最後の番号")


def _add_draft_options(p: argparse.ArgumentParser, one: Any) -> None:
    """人だけが回答する承認の資料を書かせる引数（#7658）。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        intake.DRAFT_OPTION,
        metavar="ID",
        help="受け付けにある、人だけが回答する承認の質問の資料を、材料を集めて 1 回の AI の呼び出しに書かせ、検査して人へ出す。承認はしない。"
        "もう必要でない質問なら、AI を呼ばずに取り下げる",
    )
    p.add_argument(intake.LANGUAGE_OPTION, metavar="言語", help="--draft-ask の、人へ出す文の言語（利用者の言語。ja など）")


def _add_child_options(one: Any) -> None:
    """計画が子プロセスで起動する棚卸し（`stocktake_run`。#6439）と負債の巡回の測り（`debt_run`。#6685）と健全さの測り（`health`。#7198）と減らし方を AI に聞く 1 回（`health_advice`。#7275）と文書の巡回（`doc_patrol_run`。#7224）と設定の調べ（`setting_patrol_round`。#7953）と、`ndf ask answer` が起動する回答の反映（`reflect_answers`。#7247）のオプション。人は打たない。"""
    for child in (
        stocktake_run.OPTION,
        debt_run.OPTION,
        health.OPTION,
        health_advice.OPTION,
        doc_patrol_run.OPTION,
        dependency_run.OPTION,
        setting_patrol_round.OPTION,
        reflect_answers.OPTION,
    ):
        one.add_argument(child, action="store_true", help=argparse.SUPPRESS)


def _add_ask_options(p: argparse.ArgumentParser, one: Any) -> None:
    """要望を送る引数。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--ask",
        metavar="要望",
        help="人の要望を送る。流す・順を変えるだけの決まった形の文（例「#1 を #2 より先に流す。理由: …」）は AI を呼ばずにすぐ、ほかは次の判断で反映する。#番号 を挙げて流すと頼んだ開いた Issue はキューに入れる。閉じた・無い番号なら送らずに断る。"
        "計画にあるほかのリポジトリの Issue は owner/repo#番号 で挙げる",
    )
    p.add_argument(
        SOURCE_OPTION,
        choices=(instructions.PERSON, instructions.ORGANIZER),
        help="--ask の要望が、人の指示を伝えたもの（person）か、オーガナイザー自身の判断（organizer）か。person のときだけ、挙げた Issue の"
        "テーマの残りをまとめて前へ上げる。省けば organizer と同じに扱う（承認の質問への回答は、AI の会話の外で打てば person と同じ）。どちらでも要望の中身は反映する。organizer の順の頼みは、人が決めた順を"
        "崩すなら断る。--order に付けると、その並び順をだれが決めたかを示す（省けば、AI の会話の中なら organizer、ほかは person）",
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="マシンに 1 本の並行開発計画を保ち、判断して ndf run を流し続ける")
    p.add_argument(
        "--concurrency",
        type=int,
        metavar="数",
        help="この環境で同時に流す ndf run の数の上限（1 以上）。所有PC の設定の queue.concurrency に書く。"
        "回っている計画にも別の値を渡すと、流しているものを止めずに変わる。省けば設定の値、無ければ ndf run の工程の定義の concurrency",
    )
    p.add_argument(
        "--priority",
        type=int,
        metavar="数",
        help="打った所のリポジトリの優先（1 以上。小さいほど先に流す）。その clone の個人設定の queue.priority に書く。別の値を渡すと変わる",
    )
    p.add_argument(
        "--scope",
        type=scope.parse_scope,
        default=argparse.SUPPRESS,  # all（None）と、渡さないことを分ける
        metavar="範囲",
        help="打った所のリポジトリの、流してよい Issue の範囲（milestone:<題>・label:<名前>）。その clone の個人設定の queue.scope に書く。"
        "all で外す。別の値を渡すと変わる。AI の会話の中で値を変えるときは、人に選んでもらってから ndf settings set で書く",
    )
    p.add_argument("--account", metavar="名前", help="判断の AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ")
    p.add_argument("--detach", action="store_true", help="会話と分離した tmux のセッションの中で動かし、すぐに戻る")
    p.add_argument("--detached", metavar="マーカー", help=argparse.SUPPRESS)
    one = p.add_mutually_exclusive_group()
    one.add_argument("--status", action="store_true", help="何も進めず、計画の状態を出す")
    _add_wait_options(p, one)
    _add_ask_options(p, one)
    _add_report_options(p, one)
    _add_answer_options(p, one)
    one.add_argument("--pause", action="store_true", help="中断する。流している ndf run は工程の境目で止まる")
    one.add_argument("--resume", action="store_true", help="中断した所から続ける")
    one.add_argument(
        "--stop",
        action="store_true",
        help="止める。流している ndf run を工程の境目で止めてから、スーパーバイザーと --detach の繰り返しを終わらせる。"
        "次の ndf supervisor（--detach）で続きから回る",
    )
    _add_repo_options(p, one)
    _add_triage_options(p, one)
    _add_carry_options(p, one)
    operation_commands.add_options(p, one)
    person_hold_commands.add_hold_options(p, one)
    transfer_commands.add_transfer_options(p, one)
    _add_draft_options(p, one)
    _add_child_options(one)
    p.add_argument(
        "--within",
        type=float,
        metavar="秒",
        help="--pause・--stop の時間の上限。過ぎたら工程の境目を待たずに ndf run のプロセスと子を止める（緊急停止）",
    )
    return p


def _answer_target(text: str) -> answers.Target:
    """回答の対象: Issue の番号（`#`・`#R`・`redmine#`・`R#` を付けてもよい）か `release`。"""
    if text == answers.RELEASE:
        return text
    try:
        return issue_tracker.issue_number(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Issue の番号か {answers.RELEASE} を渡す: {text}") from None


def _check_answer_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """承認の回答と、運用の Issue の操作（#7175）の引数の組を確かめる。"""
    problems = (operation_commands.arg_problem, person_hold_commands.hold_arg_problem, transfer_commands.transfer_arg_problem)
    if (wrong := next((why for problem in problems if (why := problem(args)) is not None), None)) is not None:
        parser.error(wrong)
    answering = args.approve is not None or args.reject is not None
    if answering != (args.head is not None):
        parser.error("--head は --approve か --reject と一緒に渡す（どちらにも必要）")
    if args.guardian and args.approve is None:
        parser.error("--guardian は --approve と一緒に渡す")
    if (args.reject is not None) != (args.reason is not None):
        parser.error("--reason は --reject と一緒に渡す（--reject には必要）")
    if (args.draft_ask is None) != (args.language is None):
        parser.error(f"{intake.DRAFT_OPTION} は --language と一緒に渡す（どちらにも必要）")
    if args.source is not None and args.ask is None and args.order is None:
        parser.error(f"{SOURCE_OPTION} は --ask か --order と一緒に渡す")


def _check_companions(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """ほかの引数と一緒でなければ意味の無い引数を、単独で渡していたら断る。"""
    for option, given, beside, wanted in (
        ("--within", args.within is not None, (args.pause, args.stop), "--pause か --stop"),
        ("--after", args.after is not None, (args.wait,), "--wait"),
        ("--days", args.days is not None, (args.report,), "--report"),
        ("--skip", args.skip is not None, (args.take_ready,), take_ready.OPTION),
        (
            charge.OPTION,
            args.all_assignees,
            (args.pulls, args.settle_pulls is not None),
            f"{stocktake_pulls.LIST_OPTION} か {stocktake_pulls.SETTLE_OPTION}",
        ),
        (
            answered.BY_OPTION,
            args.by is not None,
            (args.approve is not None, args.reject is not None),
            f"{APPROVE_OPTION} か {REJECT_OPTION}",
        ),
        ("--repo", args.repo, (args.export is not None,), "--export"),
    ):
        if given and not any(beside):
            parser.error(f"{option} は {wanted} と一緒に渡す")


def _doing_other(args: argparse.Namespace) -> bool:
    """リポジトリを計画へ加えるのではない操作を頼んでいるか。"""
    valued = (args.ask, args.order, args.approve, args.reject, args.settle_pulls, args.export, args.import_file, args.judge_grade)
    flags = (
        args.status,
        args.report,
        args.wait,
        args.pause,
        args.stop,
        args.rebuild,
        args.leave,
        args.take_ready,
        args.pulls,
        args.judge_export,
    )
    named = any(v is not None for v in (*valued, operation_commands.named_number(args)))
    return any(flags) or named or person_hold_commands.hold_asked(args) or transfer_commands.transfer_asked(args)


def _check_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """一緒に渡せない引数を断る。"""
    _check_answer_args(parser, args)
    _check_companions(parser, args)
    for option, value in (("--priority", args.priority), ("--concurrency", args.concurrency), ("--days", args.days)):
        if value is not None and value < 1:
            parser.error(f"{option} は 1 以上の整数を渡す")
    adding = args.concurrency is not None or args.priority is not None or "scope" in args
    if adding and _doing_other(args):
        parser.error("--concurrency・--priority・--scope はリポジトリを計画へ加えるとき（--resume・--detach を含む）に渡す")


def _save_settings(args: argparse.Namespace, main: Path) -> None:
    """渡された同時に流す数の上限・優先・流してよい範囲を設定に残す。渡されない値は変えない。"""
    if args.concurrency is not None:
        concurrency.set_limit(os.environ, args.concurrency)
    if args.priority is not None:
        priority.set_priority(str(main), args.priority, os.environ)
    if "scope" in args:
        scope.set_scope(str(main), args.scope, os.environ)


def _adopt_old(folder: Path) -> None:
    """前のバージョンが状態の保存先に覚えた上限・優先・範囲を設定へ移す（#6247）。"""
    concurrency.adopt_old_limit(folder, os.environ)
    priority.adopt_old_ranks(folder, os.environ)
    scope.adopt_old_scopes(folder, os.environ)


def _report_unsent(folder: Path, then: str) -> int:
    """メッセージが周へ届かなかった止まり。起動中なら少し待つ案内、計画が無ければ回してから `then` する案内を返す。"""
    if runner.starting(folder):
        why = f"計画はまだ起動中で、{limits.seconds(runner.START_LIMIT):g} 秒待っても周が始まらない。少し待ってもう一度打つ"
    else:
        why = f"回っている計画が無い。ndf supervisor で計画を回してから{then}"
    return result.emit(result.stopped(TOOL, "precondition", why))


def _tracker_at(main: Path) -> trackers.Tracker:
    """`main` の Issue の管理先のアダプター（外の口は、要望を送るときだけ読む）。"""
    hub = importlib.import_module("ndf.adapters.github")
    git = importlib.import_module("ndf.adapters.git")
    found: trackers.Tracker = importlib.import_module("ndf.domains.run.trackers").open_tracker(
        main, lambda: hub.GitHub(git.Git(main).remote_repo(), hub.client())
    )
    return found


def _run_refusal(main: Path, numbers: list[int]) -> Optional[str]:
    """`main` の Issue の管理先で `numbers` を引き、流せないものがあれば断る理由。"""
    tracker = _tracker_at(main)
    return wish_runs.send_refusal(tracker.repo, numbers, tracker.issue_facts(numbers), issue_tracker.kind_of(main))


def _repo_name(main: str) -> str:
    """`main` のリモートの `owner/repo`。GitHub のリモートを読めなければ `main` のまま。"""
    git = importlib.import_module("ndf.adapters.git")
    try:
        return str(git.Git(Path(main)).remote_repo())
    except (git.GitError, OSError):  # 名前の無いリポジトリは `owner/repo#番号` の宛て先にならない
        return main


def _planned_names(folder: Path, main: Path) -> dict[str, str]:
    """打った所のリポジトリ `main` と、計画にある（外している途中でない）リポジトリの `owner/repo`。"""
    found = plan.last_cycle(folder)
    repos = found.data["repos"] if found is not None and found.data else {}
    planned = {key: entry["name"] or _repo_name(key) for key, entry in repos.items() if not entry["leaving"]}
    home = str(main)
    return {home: planned[home] if home in planned else _repo_name(home), **planned}


def _typed_in() -> dict[str, Any]:
    """メッセージに添える、コマンドを打った会話。計画は、窓口の会話が自分で打った回答を、その会話へ知らせ直さない（#7633）。"""
    session = queue_window.session_of(os.environ)
    return {} if session is None else {"session": session}


def _tell_refused(folder: Path, message: Mapping[str, Any], why: str) -> None:
    """受けなかった人の回答を、理由と一緒に回っている計画へ渡し、窓口へ知らせさせる（#7633）。AI が打ったなら、その会話が結果を読む。"""
    if not window_kind.ai_session(os.environ):
        plan.send_message(folder, {**message, answers.REFUSED: why}, tries=1)


def _unread_order(text: str, source: Optional[str]) -> list[str]:
    """オーガナイザーの要望の文のうち、順の頼みとして読めない文ごとの、順は変えない知らせ（#7696）。人の指示は、判断の AI が読んで並べる。"""
    return [] if source == instructions.PERSON else [asked_places.unread_note(s) for s in asked_places.unread_places(text)]


def _send_wish(folder: Path, main: Path, text: str, source: Optional[str]) -> int:
    """要望を回っている周へ送る。流すと頼んだ Issue が閉じている・無い番号なら、送らずに理由を返す（#6486）。
    `owner/repo#番号` で挙げた Issue は、計画にあるそのリポジトリで引いて、そのリポジトリの計画へ送る（#6715）。
    `source` は人の指示を伝えたものか、オーガナイザー自身の判断か（`instructions`。#7241）。"""
    warnings: list[str] = []
    texts = {str(main): text}
    if wish_runs.names_repo(text):
        names = _planned_names(folder, main)
        why = wish_runs.unplanned_refusal(text, names)
        if why is not None:
            return result.emit(result.stopped(TOOL, "precondition", f"要望を送らない: {why}"))
        texts = wish_runs.texts_by_repo(text, str(main), names)
    for target, said in texts.items():
        warnings += _unread_order(said, source)
        numbers = wish_runs.run_numbers(said)
        if not numbers:
            continue
        try:
            why = _run_refusal(Path(target), numbers)
        except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、要望は送り、確かめられなかったことを知らせる
            why = None
            warnings.append(f"流すと頼んだ Issue が開いているかを読めず、確かめずに送った: {type(exc).__name__}: {exc}")
        if why is not None:
            return result.emit(result.stopped(TOOL, "precondition", f"要望を送らない: {why}"))
    notes = importlib.import_module("ndf.domains.run.assignees").notes_before_run
    for target, said in texts.items():  # 名指しした Issue は担当者に関わらず流すので、ほかの人の担当なら流す前に知らせる（#7115）
        warnings += notes(functools.partial(_tracker_at, Path(target)), wish_runs.run_numbers(said))
    teller = {instructions.SAID_BY: source, instructions.TYPED_BY: _source_or_typist(source)}
    for target, said in texts.items():
        sent = runner.send_or_wait(folder, {"kind": "request", "repo": target, "text": said, "at": record.now(), **teller, **_typed_in()})
        if sent is None:
            return _report_unsent(folder, "送る")
    summary = f"要望を {sent} へ送った。流す・順を変えるだけの要望はすぐに、ほかは次の判断で反映し、反映したか断ったかは ndf supervisor --wait と --status で読める{_THEME_NOTES[source == instructions.PERSON]}"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"sent_to": sent}, warnings=warnings))


def _planned_entry(folder: Path, main: Path) -> Optional[dict[str, Any]]:
    """今の計画の、打った所のリポジトリの項目。計画が無いか、計画に無ければ None。"""
    found = plan.last_cycle(folder)
    return found.data["repos"].get(str(main)) if found is not None and found.data else None


def _reflect_answers(main_dir: Path, entry: Optional[dict[str, Any]]) -> dict[str, Any]:
    """計画が動いていなければ、検証リクエストの回答で Issue を変える（`reflect_answers`。#7247）。"""
    return reflect_answers.main(main_dir, entry, runner.live_runner(places.resolve("ndf-queue", main_dir)) is not None)


def _source_or_typist(given: Optional[str]) -> str:
    """待機中の並び順か、承認の質問への回答を、だれが決めたか。`--source` が無ければ、AI の会話の中で打ったものはオーガナイザー、ほかは人とみなす（#7696）。"""
    return given or (instructions.ORGANIZER if window_kind.ai_session(os.environ) else instructions.PERSON)


def _send_order(folder: Path, main: Path, text: str, source: str) -> int:
    """待機中の並び順を回っている周へ送り、当てはめた後の今の並びを返す（#6624）。オーガナイザーの並び順が、人が決めた順を崩すなら断る（#7696）。"""
    given = [int(n) for n in re.findall(r"\d+", text)]
    if not given:
        return result.emit(result.stopped(TOOL, "invalid", f"並び順に Issue の番号が無い: {text}"))
    entry = _planned_entry(folder, main)
    if entry is None:
        return result.emit(result.stopped(TOOL, "precondition", f"計画に {main} が無い。ndf supervisor で加えてから並べる"))
    queue = queue_order.apply_order(entry["queue"], given)
    broken = [] if source == instructions.PERSON else asked_places.broken_by(entry, entry["queue"], queue)
    if broken:
        names = " ".join(issue_name(entry, n) for n in broken)
        why = f"人が決めた {names} の順を崩すので、並べない。人が決め直した順なら {SOURCE_OPTION} {instructions.PERSON} を付けて送る"
        return result.emit(result.stopped(TOOL, "refused", why))
    message = {"kind": plan.ORDER, "repo": str(main), "issues": given, "at": record.now(), instructions.SAID_BY: source}
    sent = runner.send_or_wait(folder, message)
    if sent is None:
        return _report_unsent(folder, "並べる")
    ignored = [n for n in dict.fromkeys(given) if n not in queue]
    summary = (
        f"待機中の並び順を {sent} へ送った。判断を待たずに当てはめる。今の並び: {' '.join(issue_name(entry, n) for n in queue) or '（空）'}"
    )
    if ignored:
        summary += f"。今のキューに無いので無視した: {' '.join(issue_name(entry, n) for n in ignored)}"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"sent_to": sent, "queue": queue, "ignored": ignored}))


def _refused_approval(main: Path, entry: dict[str, Any], args: argparse.Namespace, name: str) -> Optional[dict[str, Any]]:
    """計画で確かめた承認を、本人の回答の証拠か見守る人の承認が無くて断る結果。受けるなら、見守る人の承認を記録に残して None。"""
    if (why := answers.proof_refusal(main, entry, args.approve)) is not None:
        return result.stopped(TOOL, "refused", why)
    if window.gate_audience(args.approve, main) != kids.GUARDIAN:
        return None
    if not args.guardian or window_kind.ai_session(os.environ):
        return result.stopped(TOOL, "refused", f"{name} の承認を記録しない: {kids.GUARDIAN_ONLY}")
    if not release_held.keep_guardian_approval(main, args.head):
        return result.stopped(TOOL, "precondition", f"{name} への回答を記録しない: 承認を待つ記録の先頭が {args.head} と違う")
    return None


def _send_answer(folder: Path, main: Path, args: argparse.Namespace) -> int:
    """承認の回答を、今の計画で確かめてから回っている周へ送る。受けなければ送らずに理由を返す（#6399）。"""
    approved = args.approve is not None
    target = args.approve if approved else args.reject
    entry = _planned_entry(folder, main)
    name = answers.shown_target_in(str(main), entry, target)
    if approved and intake.organizer_session(os.environ):
        why = "フロントの会話の AI（オーガナイザー）は代わりに承認しない。承認はフロントの人が打つ（形を確かめて人へ出すまで）"
        return result.emit(result.stopped(TOOL, "refused", f"{name} の承認を記録しない: {why}"))
    why = f"計画に {main} が無い" if entry is None else answers.answer_refusal(entry, target, args.head)
    message = {"kind": answers.ANSWER, "repo": str(main), "target": target, "head": args.head, "approved": approved}
    message |= {"reason": args.reason, "by": args.by, "at": record.now(), **_typed_in()}
    if why is not None:
        _tell_refused(folder, message, why)
        return result.emit(result.stopped(TOOL, "precondition", f"{name} への回答を記録しない: {why}"))
    if approved and entry is not None and (refused := _refused_approval(main, entry, args, name)) is not None:
        _tell_refused(folder, message, refused["summary"])
        return result.emit(refused)
    sent = runner.send_or_wait(folder, message)
    if sent is None:
        return _report_unsent(folder, "回答する")
    what = "承認" if approved else "却下"
    summary = f"{name} の{what}を {sent} へ送った。判断を待たずに ndf run へ渡す。{answered.answerer(args.by)}"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"sent_to": sent}))


def _pull_desk(folder: Path, main: Path, everyone: bool) -> stocktake_pulls.Desk:
    """対応する Issue の無い PR を読み書きする口。計画がもう持つ PR は扱わない。"""
    entry = _planned_entry(folder, main)
    skip = open_pulls.planned(entry) if entry is not None else ()
    return stocktake_pulls.Desk(stocktake_run.hub_of(main), _tracker_at(main), main, os.environ, skip, everyone)


def _list_pulls(folder: Path, main: Path, everyone: bool) -> dict[str, Any]:
    """`--pulls`: 対応する Issue の無い PR と、扱いを決める材料（#7121）。"""
    desk = _pull_desk(folder, main, everyone)
    board = stocktake_pulls.read_board(desk)
    summary = f"対応する Issue の無い開いている PR {len(board.pulls)} 件" + "".join(f" #{n}" for n in board.pulls)
    found = stocktake_pulls.material(board, desk.hub.repo)
    return result.result(TOOL, result.OK, summary, metrics=found, warnings=[board.note] if board.note else [])


def _settle_pulls(folder: Path, main: Path, path: str, everyone: bool) -> int:
    """`--settle-pulls`: 決めた扱いを反映し、進める PR と作った Issue を回っている計画へ渡す（#7121）。計画へ渡すものがあるのに
    計画が回っていなければ、何も変えずに止まる。"""
    answer = cli_input.read_json(path)
    wrong = stocktake_pulls.decision_errors(answer)
    if wrong:
        return result.emit(result.stopped(TOOL, "invalid", f"PR の扱いの誤り（1 件も変えていない）: {' / '.join(wrong)}"))
    if stocktake_pulls.needs_plan(answer) and (_planned_entry(folder, main) is None or runner.live_runner(folder) is None):
        why = (
            f"回っている計画に {main} が無いので、進める PR と作る Issue を渡せない（1 件も変えていない）。ndf supervisor で加えてから打つ"
        )
        return result.emit(result.stopped(TOOL, "precondition", why))
    got = stocktake_pulls.settle(_pull_desk(folder, main, everyone), answer)
    rows = stocktake_pulls.handed(got.rows)
    message = {"kind": stocktake_pulls.MESSAGE, "repo": str(main), "rows": rows}
    if rows and runner.send_or_wait(folder, message) is None:
        return _report_unsent(folder, "もう一度打つ")
    summary = stocktake_pulls.rows_text(got.rows, functools.partial(issue_tracker.shown_ref, main)) or "扱いを決めた PR は無い"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"pulls": got.rows}, warnings=[got.note] if got.note else []))


def _triage_pulls(args: argparse.Namespace, folder: Path, main: Path) -> int:
    """`--pulls`・`--settle-pulls`。GitHub か Issue の管理先を読めなければ、理由を返して止まる。"""
    try:
        if args.pulls:
            return result.emit(_list_pulls(folder, main, args.all_assignees))
        return _settle_pulls(folder, main, args.settle_pulls, args.all_assignees)
    except cli_input.Stop as exc:
        return result.emit(result.stopped(TOOL, exc.kind, str(exc)))
    except actions.ERRORS as exc:
        return result.emit(result.stopped(TOOL, "precondition", f"対応する Issue の無い PR を読めない: {exc}"))


def _request_pause(folder: Path, within: Optional[float]) -> int:
    pause.write_request(folder, within)
    sent = plan.send_message(folder, {"kind": "pause"}, tries=1)
    note = ""
    if sent is None:  # 求めはファイルに残るので、起動中でも待たない
        starting = runner.starting(folder)
        note = "（計画はまだ起動中なので、最初の周から効く）" if starting else "（回っている計画が無いので、次に回したときから効く）"
    return result.emit(result.result(TOOL, result.OK, f"中断を求めた{note}。止まりは ndf supervisor --status の metrics.state で読める"))


# 窓口にした会話に起床の hook の登録が無い（中継の外か、利用者の --settings などで登録を渡せなかった。#6180・#6506）
NO_WATCH = (
    "この会話には起床の hook の登録が無い（中継の外か、中継が登録を渡せなかった）ので、"
    "会話が止まっても計画の見張りは付かない。next の ndf supervisor --wait を自分で背景で打つ"
)


def _report(folder: Path, main: Path, days: Optional[int]) -> int:
    """直近の日数の処理を、バージョンと処理の種類ごとに集計して出す（#6642）。"""
    days = history.keep_days() if days is None else days
    found = plan.last_cycle(folder)
    repos = {str(main), *(found.data["repos"] if found is not None and found.data else ())}
    parts = history_report.collect(folder, repos, datetime.now(timezone.utc) - timedelta(days=days))
    items, kinds = history_report.rows_by_version(parts), history_report.rows_by_kind(parts)
    metrics = {"days": days, "by_kind": kinds, "judge_compare": judge_compare.compare_summary(folder, main), **spend.total(kinds)}
    summary = f"直近 {days} 日の処理を、バージョンと種類ごとに集計した（{len(items)} 行）"
    got = result.result(TOOL, result.OK, summary, items=items, metrics=metrics)
    return result.emit(got, columns=history_report.COLUMNS)


def _wait_and_report(folder: Path, after: Optional[int]) -> int:
    """急ぐ事象が出るか、ためた急がない事象をまとめる間隔まで待って返す。スーパーバイザーが居なければ、窓口を外す（見張りを付けない。#6162）。

    打った会話が窓口なら、窓口の見張りが次に待つ番号を返す結果の最後の番号へ進める（手で打った待ちの分を読み直さない。#6535）。"""
    session = queue_window.session_of(os.environ)
    window = queue_window.read_window(folder)
    if after is None and window is not None and window["session"] == session:  # 渡していない分から待つ（#7633）
        after = window["after"]
    seen = wait.wait_events(folder, after, lambda: runner.starting(folder))
    if seen.why == wait.GONE:
        queue_window.close_window(folder, seen.after, seen.last)
    elif session is not None:
        queue_window.move_after(folder, session, seen.last, wait.told_of(seen.state))
    return result.emit(wait.wait_result(TOOL, seen))


def _claim_window(folder: Path, main: Path) -> list[str]:
    """打った会話を計画の窓口にする（#6162）。会話の外で打ったなら窓口を変えない。

    窓口にした会話に起床の hook の登録が無ければ、見張りが付かないことを、渡したままの運用の Issue があれば次の手順を、
    結果の `warnings` に載せる文で返す（#6180）。"""
    session = queue_window.session_of(os.environ)
    if session is None:
        return []
    watched = signals.watch_registered(os.environ)
    queue_window.claim(folder, session, main, wait.first_unread(folder), watched)
    found = plan.last_cycle(folder)  # 前の会話が受け取った運用の Issue は、新しい窓口が続きから進める（#7175）
    handed = operations.handed_notes(found.data) if found is not None and found.data else []
    return [*handed, *([] if watched else [NO_WATCH])]


def _leave(folder: Path, main: Path) -> int:
    queue_window.leave_window(folder, queue_window.session_of(os.environ))
    sent = runner.send_or_wait(folder, {"kind": plan.LEAVE, "repo": str(main)})
    if sent is None:
        return _report_unsent(folder, "外す")
    return result.emit(
        result.result(TOOL, result.OK, f"{main} を計画から外した。流している ndf run は終わるまで流す", metrics={"sent_to": sent})
    )


def _join(folder: Path, main: Path, other: dict[str, Any], resume: bool, warnings: list[str]) -> int:
    """回っている計画へ、打った所のリポジトリを足す（再開は `stop.end_pause` が伝えてある）。"""
    following = wait.first_wait(folder)
    sent = runner.send_or_wait(folder, {"kind": plan.JOIN, "repo": str(main)})
    if sent is None:
        return result.emit(
            result.stopped(
                TOOL, "precondition", f"別のプロセス（pid {other['pid']}・{other.get('host')}）は計画をまだ起動中で、周へ届かない"
            )
        )
    done = "再開し、" if resume else ""
    summary = f"{done}{main} を計画へ足した（計画は pid {other['pid']} が回している）"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"sent_to": sent}, next=following, warnings=warnings))


def _serve(args: argparse.Namespace, folder: Path, main: Path, warnings: list[str]) -> int:
    """計画を回し続ける。別のプロセスが回していれば、打った所のリポジトリを足して戻る（結果に `warnings` を載せる）。"""
    other = runner.live_runner(folder)
    if other is not None:
        return _join(folder, main, other, args.resume, warnings)
    run_log.leave_relay(os.environ)  # 計画が起動するすべての子へ、始めた会話の中継の記録の保存先を渡さない（#7709）
    runner.write(folder, _attach_command(args))
    # 外の口（GitHub・AI の依存）は、状態を読むだけの口では読まない
    world = importlib.import_module("ndf.domains.queue.world").World(
        args.concurrency or flow.load("prototype")["concurrency"], args.account
    )
    try:
        with received_answers.telling(folder):  # 周の中で AI の処理が長引く間も、届いた承認の回答を知らせる（#7772）
            while (moved := plan.turn(folder, world, [str(main)]).get(NEWER_VERSION)) is None:
                pass
    finally:
        (folder / runner.RUNNER).unlink(missing_ok=True)
    return _hand_over(moved, args.detached)


def _hand_over(moved: dict[str, Any], mark: Optional[str]) -> int:
    """NDF の新しいバージョン `moved` で起動し直すために計画を終える。`--detached` のマーカー `mark` があれば、繰り返しが次に打つ
    `bin/ndf` をその隣へ書く。新しい `bin/ndf` を実行できなければ起動し直さず、理由を返す（#5966）。"""
    why, entry = f"NDF の新しいバージョン {moved['to']} がある（動いているのは {moved['from']}）。", moved["entrypoint"]
    if not os.access(entry, os.X_OK):
        why += f"{entry} を実行できないので起動し直せない。NDF を入れ直してから ndf supervisor をもう一度打つ"
        return result.emit(result.stopped(TOOL, "precondition", why, metrics={NEWER_VERSION: moved}))
    if mark is None:
        why += f"--detach で動かしていないので自分では起動し直さない。{entry} で同じ引数で実行すると、止まった工程から続く"
    else:
        why += f"{entry} で起動し直して続ける"
    return result.emit(detach.relaunch_result(TOOL, why, entry, mark, metrics={NEWER_VERSION: moved}))


def _attach_command(args: argparse.Namespace) -> Optional[str]:
    """計画を回している tmux の画面へ入るコマンド（`--detach` のセッション）。`--detach` で回していなければ None。"""
    return detach.attach_of(args.detached)


def _start_in_tmux(args: argparse.Namespace, argv: list[str], folder: Path, main: Path, warnings: list[str]) -> int:
    missing = detach.tmux_missing(os.environ)
    if missing is not None:
        return result.emit(result.deps_missing(TOOL, missing))
    if runner.live_runner(folder) is not None:
        return _serve(args, folder, main, warnings)  # 回っている計画へリポジトリを足す
    rest = [a for a in argv if a not in ("--detach", "--resume")]
    following = wait.first_wait(folder)  # 起動の後の事象を読み落とさないよう、起動の前の番号から待つ
    got = detach.start_detached(rest, [], main, folder, os.environ, sub=TOOL)
    return result.emit(detach.launched_result(TOOL, got, next=following, warnings=warnings))


def main(argv: list[str]) -> int:
    status_signal.register_reader(status_signal.PLAN, plan_signal.read_plan_signal)
    try:
        return _dispatch(argv)
    except (settings.SettingsError, write.Refused) as exc:
        kind = exc.kind if isinstance(exc, write.Refused) else "invalid"
        return result.emit(result.stopped(TOOL, kind, f"設定を読めない・書けない: {exc}"))
    except write.Unrecorded as exc:
        return result.emit(write.unrecorded_result(TOOL, exc))
    except durable_locks.RebuildNeeded as exc:  # 計画かリポジトリの実行の記録が壊れていれば、作り直し方を出して止まる（#8064・#8065）
        return result.emit(result.stopped(TOOL, exc.kind, str(exc)))
    finally:
        record.stop_dbos()


def _send_to_plan(args: argparse.Namespace, folder: Path, main_dir: Path) -> Optional[int]:
    """人かオーガナイザーが決めたこと（要望・並び順・保留・引き渡し・承認の回答・運用の Issue の操作）を計画へ送り、終了コードを返す。ほかの操作なら None。"""
    if args.ask is not None:
        return _send_wish(folder, main_dir, args.ask, args.source)
    if args.order is not None:
        return _send_order(folder, main_dir, args.order, _source_or_typist(args.source))
    if args.approve is not None or args.reject is not None:
        return _send_answer(folder, main_dir, args)
    if (holding := person_hold_commands.hold_asked(args)) or transfer_commands.transfer_asked(args):
        desk = person_hold_commands.Desk(TOOL, folder, main_dir, _planned_entry(folder, main_dir), functools.partial(_tracker_at, main_dir))
        operate = person_hold_commands.operate_holds if holding else transfer_commands.operate_transfer
        return result.emit(operate(args, desk))
    if operation_commands.named_number(args) is not None:
        entry = _planned_entry(folder, main_dir)
        return result.emit(operation_commands.operate(args, operation_commands.Desk(TOOL, folder, main_dir, entry, _tracker_at(main_dir))))
    return None


def _answer_once(args: argparse.Namespace, folder: Path, main_dir: Path) -> Optional[int]:
    """計画を回さずに 1 回で終わる操作（状態・待ち・要望・回答・中断・止める・外す）を行い、終了コードを返す。ほかの操作なら None。"""
    if args.status:
        found = status.state_result(TOOL, folder, runner.live_runner(folder))
        return result.emit(transfer_commands.add_receipts(found, _tracker_at))
    if args.report:
        return _report(folder, main_dir, args.days)
    if args.wait:
        return _wait_and_report(folder, args.after)
    if args.pause:
        return _request_pause(folder, args.within)
    if args.stop:
        return result.emit(stop.stop_result(TOOL, folder, args.within, os.environ))
    if args.leave:
        return _leave(folder, main_dir)
    return _send_to_plan(args, folder, main_dir)


def _export(args: argparse.Namespace, main_dir: Path) -> dict[str, Any]:
    """`--export`: 計画・打った所・`--repo` の記録を書き出す（`carry`。#7123）。"""
    repos = [main_dir, *(places.main_dir(Path(r)) for r in args.repo)]
    return carry.export(TOOL, Path(args.export), places.resolve("ndf-queue", main_dir), repos)


def _run_alone(args: argparse.Namespace, main_dir: Path) -> Optional[dict[str, Any]]:
    """計画の保存先を用意せずに終わる操作（棚卸し・測り・起票の取り出し・書き出し）を行い、結果を返す。ほかの操作なら None。"""
    # 計画の項目も読むもの
    planned = ((args.stocktake, stocktake_run.main), (args.health, health.measure_all), (args.reflect_answers, _reflect_answers))
    with_entry = next((run for on, run in planned if on), None)
    if with_entry is not None:
        return with_entry(main_dir, _planned_entry(places.resolve("ndf-queue", main_dir), main_dir))
    children = (
        (args.debt, debt_run.main),
        (args.rebuild, lambda main: rebuild.allow_plan_rebuild(TOOL, places.resolve("ndf-queue", main))),
        (args.doc_patrol, doc_patrol_run.main),
        (args.health_advice, health_advice.main),
        (args.dependencies, dependency_run.main),
        (args.setting_patrol, setting_patrol_round.main),
    )
    child = next((run for on, run in children if on), None)
    if child is not None:
        return child(main_dir)
    if args.draft_ask is not None:
        return ask_draft.draft(main_dir, args.draft_ask, args.language, _tracker_at)
    if args.judge_compare_run is not None:
        return judge_compare.solve_others(main_dir, args.judge_compare_run)
    if args.take_ready:
        skip = [int(n) for n in re.findall(r"\d+", args.skip)] if args.skip is not None else []
        return take_ready.take_result(TOOL, _tracker_at(main_dir), main_dir, os.environ, skip)
    if args.export is not None:  # 読むだけでマウントした所でも打てるよう、保存先を用意する前に行う
        return _export(args, main_dir)
    return None


def _dispatch(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    _check_args(parser, args)
    main_dir = places.main_dir(Path.cwd())
    alone = _run_alone(args, main_dir)
    if alone is not None:
        return result.emit(alone)
    folder = places.prepare("ndf-queue", main_dir)
    if args.import_file is not None:
        return result.emit(carry.import_(TOOL, Path(args.import_file), folder))
    if args.judge_export:
        return result.emit(judge_compare.export_blind(folder, main_dir))
    if args.judge_grade is not None:
        return result.emit(judge_compare.grade(folder, main_dir, Path(args.judge_grade)))
    if args.pulls or args.settle_pulls is not None:
        return _triage_pulls(args, folder, main_dir)
    _adopt_old(folder)
    done = _answer_once(args, folder, main_dir)
    if done is not None:
        return done
    warnings: list[str] = []
    if args.detached is None:  # tmux の中の起動し直しで、後から変えた値を戻さない
        if "scope" in args:
            scope.refuse_ai_change(str(main_dir), args.scope, os.environ)  # 断るときに、窓口もほかの設定も変えない
        warnings = [*_claim_window(folder, main_dir), *phase_start.settle_for_plan(main_dir)]
        _save_settings(args, main_dir)
    if args.resume:
        stop.end_pause(folder)
    return _start_in_tmux(args, argv, folder, main_dir, warnings) if args.detach else _serve(args, folder, main_dir, warnings)
