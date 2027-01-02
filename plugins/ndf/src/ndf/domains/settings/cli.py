"""サブコマンド `ndf settings`: 設定の定義と今効いている値を返し（`schema`・`list`・`get`。`scopes` が受け持つ。#6247）、
1 つのスコープへ値を書き（`set`・`unset`・`receive`。`write` が受け持つ）、
利用者の設定（`.ndf/`）を改名表に従って書き換える（キーの改名 #3613・項目の削除 #4882）。

    ndf settings schema [<キーか区分>]                              キーの定義の一覧（省けば全部のキー）
    ndf settings list [--scope <スコープ>] [--root <リポジトリ>]    効いている値・決めたスコープ・使わなかった値
    ndf settings get <キー> [--root <リポジトリ>]                   1 つのキーの同じもの
    ndf settings set <キー> <値> [<キー> <値> ...] --scope <スコープ> [--if-revision <ハッシュ>] [--by <人>] [--reason <理由> | --choice <質問の ID>] [--root <リポジトリ>]
    ndf settings unset <キー> --scope <スコープ> [--if-revision <ハッシュ>] [--by <人>] [--reason <理由> | --choice <質問の ID>] [--root <リポジトリ>]
    ndf settings receive --scope user|pc [--by <人>] < コピーの全体

    ndf settings move-sub-repository --main <メインリポジトリ> [--by <人>] [--root <サブリポジトリ>]
                                                                   個人設定 queue.sub_repository を、メインの共有の設定
                                                                   queue.sub_patrols へ移す（`sub_move`。#7305）

    ndf settings upgrades [--apply <ハッシュ> | --done <ID> | --decline <ID> --reason <理由>] [--root <リポジトリ>]
                                                                   新しいバージョンへの対応の項目を示し、記録する（`upgrades`。#6855）

    ndf settings decisions [<キーか区分>] [--state <状態>] [--scope repo|pc] [--root <リポジトリ>]
                                                                   キーごとの、決めた・まだ決めていない・決めなくてよいと数（`decisions`。#7718）と、
                                                                   食い違い・値の誤り・古いキーなどの見つけたこと（`findings`。#7911）
    ndf settings decide <キー> --reason <理由> [--facts <JSON>] | --file <JSON> [--choice <質問の ID>] [--by <名前>] [--root <リポジトリ>]
                                                                   今の値を、決めた者と根拠とともに記録する（`decide`。#7718）

    ndf settings setup yes|no [--reason <理由>] [--choice <質問の ID>] [--root <リポジトリ>]
                                                                   「NDF の設定を行うか」への人の回答を、既定のブランチへ直接記録する（`decide`。#7944）

    ndf settings migrate --root <リポジトリ>                       差分と差分のハッシュを示す（書かない）
    ndf settings migrate --root <リポジトリ> --apply <差分のハッシュ>  示した差分を承認した後に書く

承認は対話の確認で受けない。差分を示す実行と書く実行に分け、書く実行は今の差分を作り直して、渡したハッシュと一致し、
変換した中身が新しいスキーマに通るときだけ書く（利用者が見ていない差分を書かない）。差分は設定ファイルごとの
JSON Patch（RFC 6902）の操作の列で、`move`・`replace`・`remove` の直前に元の位置の今の値を持つ `test` を置く。

終了コード: 0 = 書き換えるものが無い・書いた / 10 = 差分を示した（gate。exit-codes.json の承認ゲートの区分）/ 1 = ハッシュが一致しない・スキーマに通らない
（種類 `refused`）/ 2 = 設定を読めない・書けない・引数の誤り（種類 `invalid`）/
6 = 書き終えたが、変更の記録が残っていない（種類 `incomplete`）。
"""

from __future__ import annotations

import argparse
import sys
import time
from functools import partial
from pathlib import Path
from typing import Any

from ndf import cli
from ndf.contracts import limits, result
from ndf.core import setting_decisions
from ndf.core import settings as core
from ndf.domains.ask import setting_choice
from ndf.domains.project import phase_facts
from ndf.domains.settings import decide, decisions, findings, gate, migration, scopes, sub_move, upgrades, write
from ndf.testing import capacity  # noqa: F401 マシンから決まる既定（`resources.test_slots.*`）を設定の部品へ登録する
from ndf.values import SHA256_HEX

TOOL = cli.tool_of(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="設定の定義と今効いている値を返し、値を書き、旧いキーを書き換える（改名と削除）"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate", help="改名表に従い、旧いキーを持つ設定の差分を示す（--apply で承認した差分を書く）")
    m.add_argument("--root", required=True, help="リポジトリの根")
    m.add_argument("--apply", help="承認した差分のハッシュ（migrate が示した 64 桁の 16 進）")
    up = sub.add_parser(upgrades.NAME, help="新しいバージョンへの対応の項目と手順を示し、済んだ対応をリポジトリに記録する")
    up.add_argument("--root", default=".", help="リポジトリの根。省けば今の場所")
    one_of = up.add_mutually_exclusive_group()
    one_of.add_argument("--apply", help="示された内容のハッシュ。旧いキーを書き換え、済みと当てはまらない項目をまとめて記録する")
    one_of.add_argument("--done", help="手順で対応した項目の ID。済んだかを確かめてから記録する")
    one_of.add_argument("--decline", help="行わないと決めた項目の ID。--reason の理由とともに記録する")
    up.add_argument("--reason", help="--decline の理由")
    _add_decision_commands(sub)
    sc = sub.add_parser("schema", help="この NDF が知るキーの定義（型・既定・説明・置けるスコープ・重ね方・効く時点）を返す")
    sc.add_argument(
        "name", nargs="?", help="キーの名前（例: queue.concurrency）か、区分（最初の . の前。例: queue）。省けば全部のキーを返す"
    )
    here = "リポジトリの根。省けば今の場所。リポジトリの外なら、リポジトリと個人設定の無い結果を返す"
    ls = sub.add_parser("list", help="今効いている値と、決めたスコープ・使わなかった値を返す")
    ls.add_argument("--scope", choices=core.SCOPES, help="このスコープに書いてある値だけを返す")
    ls.add_argument("--root", default=".", help=here)
    g = sub.add_parser("get", help="1 つのキーの値と、決めたスコープ・使わなかった値を返す")
    g.add_argument("key", help="キーの名前（例: worktree.disk.free_floor_gib）")
    g.add_argument("--root", default=".", help=here)
    # 廃止したコンテナのスコープも受け、移す先を案内して断る（#6435）
    writable = [s for s in core.SCOPES if s not in (core.DEFAULT, core.LAUNCH, core.USER)] + [core.CONTAINER]
    revision = "list が返したファイルの中身のハッシュ（SHA-256）。読んだ後にファイルが変わっていれば書かずに断る"
    by = "書いた人として記録に残す名前。省けば OS の利用者の名前"
    chosen = "人が値を選んだ質問（区分 ndf-ask:setting）か、書く値を載せた設計の承認の質問の ID。AI の会話の中から、人が決めるキーと、変えるには人に聞く値を書くか消すときに必要。決定も残る"
    why = "その値にした理由。渡すと、値の変更と、その理由を根拠にした決定を一度に残す"
    st = sub.add_parser("set", help="キーの値を、1 つのスコープのファイルへ確かめてから書く。同じファイルのキーは、まとめて渡せる")
    st.add_argument("key", help="キーの名前（例: worktree.follow_branch）")
    st.add_argument("value", help="値。文字列のキーならそのまま、ほかは JSON として読む")
    st.add_argument(
        "more", nargs="*", help="続けて書く、同じファイルのキーと値の組（<キー> <値> ...）。1 つでも書けなければ、どれも書かない"
    )
    un = sub.add_parser("unset", help="1 つのキーの値を、1 つのスコープのファイルから消す")
    un.add_argument("key", help="キーの名前（例: worktree.follow_branch）")
    for one in (st, un):
        # ユーザーの設定は、公開の設定から外したキーを消すときだけ書ける（#7719）
        scopes_of = [core.USER, *writable] if one is un else writable
        one.add_argument("--scope", required=True, choices=scopes_of, help="書くスコープ")
        one.add_argument("--if-revision", help=revision)
        one.add_argument("--by", help=by)
        one.add_argument("--reason", help=why)
        one.add_argument(setting_choice.CHOICE_OPTION, metavar="質問の ID", help=chosen)
        one.add_argument("--root", default=".", help=here)
    rc = sub.add_parser("receive", help="ユーザーか所有PC の設定のコピーの全体を標準入力から受け取って置き換える")
    rc.add_argument("--scope", required=True, choices=[core.USER, core.PC], help="置き換えるコピーのスコープ")
    rc.add_argument("--by", help=by)
    mv = sub.add_parser(sub_move.NAME, help="個人設定 queue.sub_repository を、メインリポジトリの共有の設定 queue.sub_patrols へ移す")
    mv.add_argument("--main", required=True, help="メインリポジトリの場所")
    mv.add_argument("--by", help=by)
    mv.add_argument("--root", default=".", help="サブリポジトリの根。省けば今の場所")
    return p


def _add_decision_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """設定の決定のサブコマンド（`decisions`・`decide`・`setup`）の引数。"""
    dl = sub.add_parser(
        decisions.NAME,
        help="設定のキーごとに、だれがなぜ決めたかと、見つけた食い違い・値の誤り・古いキーと、まだ決めていない数を返す（書かない）",
    )
    dl.add_argument(
        "name",
        nargs="?",
        help="キーの名前（例: queue.concurrency）か、区分（最初の . の前。例: queue）。このキーだけを返す。数は絞る前のもの",
    )
    dl.add_argument("--state", choices=setting_decisions.STATES, help="この状態のキーだけを返す。数は絞る前のもの")
    dl.add_argument("--scope", choices=[core.REPO, core.PC], default=core.REPO, help="repo はリポジトリの設定、pc は PC と個人の設定")
    dl.add_argument("--root", default=".", help="リポジトリの根。省けば今の場所")
    dc = sub.add_parser("decide", help="設定の今の値（既定のままも）を、決めた者と根拠とともに記録する。設定の値は書かない")
    dc.add_argument("key", nargs="?", help="決めたキーの名前。--reason と一緒に渡す")
    dc.add_argument("--reason", help="その値にした根拠")
    dc.add_argument(
        "--file",
        help="決定をまとめて渡す JSON のファイル（decisions に key・reason・premises・facts）。1 つでも記録できなければ、どれも書かない",
    )
    dc.add_argument(
        setting_choice.CHOICE_OPTION,
        metavar="質問の ID",
        help="人が今の値を選んだ質問の ID。AI の会話の中から、人が決めるキーと、変えるには人に聞く値を記録するときに必要。使用済みでもよい",
    )
    dc.add_argument(
        decide.FACTS_OPTION,
        metavar="JSON",
        help='決めるときに見たリポジトリの事実の JSON（例: {"release": "some"}）。decisions の食い違いの facts を写す。前提に残り、事実が変わるまで同じ食い違いを出さない。今の事実と違えば断る',
    )
    dc.add_argument("--by", help="決めた者として記録に残す名前。省けば、人なら OS の利用者の名前、AI の会話の中なら AI")
    dc.add_argument("--root", default=".", help="リポジトリの根。省けば今の場所")
    su = sub.add_parser(
        setting_choice.SETUP, help="「NDF の設定を行うか」への人の回答と理由を、まだ決めていない数とともに記録する。設定の値は書かない"
    )
    su.add_argument("answer", choices=list(setting_choice.SETUP_WORDS), help="yes は行う、no は行わない")
    su.add_argument("--reason", help="そう決めた理由。質問への回答に人の文があれば、その文を残す")
    su.add_argument(
        setting_choice.CHOICE_OPTION, metavar="質問の ID", help="人が回答した質問（区分 ndf-ask:setting）の ID。AI の会話の中では必ず渡す"
    )
    su.add_argument("--root", default=".", help="リポジトリの根。省けば今の場所")


def main(argv: list[str]) -> int:
    try:
        return _run_subcommand(argv)
    except write.Unrecorded as exc:
        return result.emit(write.unrecorded_result(TOOL, exc, exc.items))


def _run_subcommand(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.cmd == "schema":
        return result.emit(scopes.schema(args.name))
    if args.cmd == "receive":
        return result.emit(write.receive_copy(args.scope, sys.stdin.buffer.read(), args.by))
    root = Path(args.root)
    if args.cmd == "list":
        return result.emit(scopes.value_list(root, args.scope))
    if args.cmd == "get":
        return result.emit(scopes.got(root, args.key))
    if args.cmd == "set":
        return result.emit(gate.set_checked(root, args.key, args.value, args.scope, _write_terms(args), args.more))
    if args.cmd == "unset":
        return result.emit(gate.unset_checked(root, args.key, args.scope, _write_terms(args)))
    if args.cmd in (decisions.NAME, "decide", setting_choice.SETUP):
        return result.emit(_on_decisions(root, args))
    if args.cmd == sub_move.NAME:
        return result.emit(sub_move.move_setting(root, Path(args.main), args.by))
    return result.emit(_by_digest(root, args))


def _write_terms(args: argparse.Namespace) -> gate.Asked:
    return gate.Asked(args.if_revision, args.by, args.reason, args.choice)


def _on_decisions(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """設定の決定のサブコマンド（`decisions`・`decide`・`setup`）。"""
    deadline = time.monotonic() + limits.seconds(phase_facts.PHASE_LIMIT)
    if args.cmd == decisions.NAME:
        look = partial(findings.found_by_key, deadline=deadline)
        return decisions.decision_list(root, args.scope, args.state, look, args.name)
    if args.cmd == "decide":
        order = decide.Order(args.key, args.reason, args.file, args.facts)
        return decide.decide_keys(root, order, args.by, args.choice, partial(findings.read_repo_facts, deadline=deadline))
    return decide.record_setup(root, args.answer, args.reason, args.choice)


def _by_digest(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """差分を示してから、そのハッシュを受けて書くサブコマンド（`upgrades`・`migrate`）。"""
    if args.apply is not None and not SHA256_HEX.fullmatch(args.apply):
        return result.stopped(TOOL, "invalid", f"--apply の値は 64 桁の小文字の 16 進: {args.apply[:16]}")
    if args.cmd == upgrades.NAME:
        return upgrades.run(root, args.apply, args.done, args.decline, args.reason)
    if args.apply is None:
        return migration.plan(root)
    return migration.apply(root, args.apply)
