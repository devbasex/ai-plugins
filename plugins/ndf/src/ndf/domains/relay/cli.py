"""`ndf relay` のサブコマンド。

    ndf relay account use <名前> | show | clear               # 子の claude を起動するアカウントの指定（#2464）
    ndf relay account add | add-bedrock | add-api-key | api-key-monthly | api-key-use | list | capacity | remove | check
                                                              # アカウントと従量の接続の登録（旧い保存先と同じ。#3569）
    ndf relay run --name <名前> [--prompt <1 行>] [-- <claude の引数>]   # ラッパーを今の端末で動かす
    ndf relay spawn [--name <名前>] [--replace --seat <席> [--seated] [--held <名前>]...] [--cwd <dir>] [--role <役割>] [--plan <計画>] [-- <claude の引数>]
    ndf relay cap [--named <数> | --clear]                    # 同時に動かす数の上限（マシンの設定。#3989）
    ndf relay restart <名前> | stop <名前> | stop --all | ls   # リレーハブへのリクエストと一覧
                                                              # （spawn は --replace なしのとき、restart は常に、実行中の行を
                                                              # 持つレーンの名前を ndf lanes seats で読んで held に載せる。#4044）
    ndf relay notice                                          # カットポイントのアナウンス（ラッパーの直接の子か）
    ndf relay context resolve | record | calibrate | report   # 文脈の切り替えの 2 つの値・判定の記録・見込み・作業ごとの集計
    ndf relay cache report [--since <日時>]                   # 起床の記録の集計（#4068）
    ndf relay pending                                         # 再起動の前に載せる、待ちを抱えた実行の一覧
                                                              # （docs/specifications/ndf-rebuild.md の決定 86）
    ndf relay mark <session_id>                               # 子へ入力を送る前に中継のマーカーを立てる
                                                              # （docs/specifications/ndf-rebuild.md の決定 92）
    ndf relay decide < セグメントの状態の JSON                       # セグメントを切り替えるかの判断（#2962）
    ndf relay answer <名前> --tool-use-id <ID> --line <1 行>   # 開いている質問へ回答の 1 行を渡す（#4304）
    ndf relay denials-reset <名前>                            # レーンの区分の無い質問の拒否の通算を 0 に戻す（#4304）

サブコマンドの説明は `COMMANDS` と `cli_account` の `ACCOUNT_COMMANDS`・`ACCOUNT_REGISTRY`、`cli_context` の `CONTEXT_COMMANDS`・`cli_cache` の `CACHE_COMMANDS` の表から作り、`--help` の一覧と実装が食い違わない（#2898）。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import termios
import time
import tty
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Union

from ndf import cli, identity
from ndf.adapters import cli_floor
from ndf.adapters.claude import CLAUDE
from ndf.contracts import causes, limits, named_cap, result
from ndf.core import actors, places
from ndf.domains.relay import (
    account_decide,
    account_files,
    account_fresh,
    accounts,
    again,
    again_ticket,
    claude_args,
    context_thresholds,
    hub,
    lane_question,
    markers,
    notice,
    pending,
    plugin_update,
    registry,
    seats,
    session_env,
    signals,
    stop_signal,
    switch_decide,
    wrapper,
    wrapper_ask,
)
from ndf.domains.relay import account_registry, cli_account, cli_cache, cli_context
from ndf.domains.relay.tmux import Tmux

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(__name__)
# 消えた作業ディレクトリの表示に使う（読めた値の末尾は ` (deleted)`）。読めず `PWD` も無ければ `UNKNOWN_CWD`
PROC_CWD = "/proc/self/cwd"
DELETED_SUFFIX = " (deleted)"
UNKNOWN_CWD = "（不明）"
COMMANDS = {
    "account": "子の claude を起動するアカウントの指定と、アカウント・従量の接続の登録",
    "run": "ラッパーを今の端末で動かす",
    "spawn": "名前つきのラッパーを tmux で起動する",
    "restart": "名前つきのラッパーを再起動する（止める前に上限を判定する）",
    "stop": "名前つきのラッパーを止める（--all ですべて）",
    "ls": "名前つきのラッパーの一覧と状態",
    "cap": "同時に動かすラッパーとレーンの数の上限（マシンの設定）を出す・書く（--named）・消す（--clear）",
    "pending": "再起動の前に、待ちを抱えた実行の一覧を出す",
    "answer": "名前つきのラッパーで開いている質問へ回答の 1 行を渡し、ラッパーが会話へ入力するのを待つ",
    "denials-reset": "名前つきのラッパーで、レーンが自分で決めた区分の無い質問の拒否の通算を 0 に戻す",
    "mark": "子へ入力を送る前に中継のマーカーを立てる",
    "decide": "セグメントの状態の JSON（標準入力）から次の手を出す",
    "notice": "カットポイントのアナウンスの 1 文を出す（呼び手がラッパーの直接の子か）",
    "context": "文脈の切り替えの 2 つの値・判定の記録・費用の見込み・作業ごとの集計",
    "cache": "起床の記録（待ち・起床・当たり・費用・避けた書き直しの推定・取り合い）の集計",
}
# 打ち直しの環境変数の値が形のどれでもないか、元のコマンドと合わないときの文（値そのものは写さない。#5250）
AGAIN_INVALID = (
    f"{again.NAME} の値の形が違うか、元のコマンドと合わない。起動しない。止まったときの案内の 1 行に出た {again.NAME}=<値> を、"
    "その案内を出した端末の履歴のコマンドに付ける"
)
# `new:<ID>` の預かりが無いときと、同じ値で既に起動したときの文（同じ止まりから会話を 2 つ開かない。#5250）
# 預かりの本文が無いとき（状態の保存先が消えた・別の保存先の値）は、作り直した引数（元の権限の設定を残す）で本文を送らずに起動する。
# 送り先の 1 行を確かめてから利用者が貼る（#5250）
AGAIN_NO_DEPOSIT = (
    "ndf-relay: 打ち直しの値が指す ndf-next のブロックの預かりが見つからないので、ブロックを送らずに新しい会話を起動する。"
    "起動した後に出る送り先の 1 行を確かめ、続けると決めたら、ブロックを起動した claude に貼る。止まったときの 1 行に next.json の"
    "パスが出ていれば、そのファイルの block の中身を貼る。出ていなければ、止まった会話の最後の ndf-next のブロックを会話の記録から貼る"
)
AGAIN_TAKEN = "この打ち直しの値では、ラッパー {by} が既に起動したか起動している途中である。新しく起動しない。その端末で続ける"
# 受け取った起動が claude を起動している途中で終わり、会話が始まったかを確かめられないとき（PR 5269 の r4-4）。
# 起動の記録が無いことを「始まっていない」と取り違えると、同じ引継ぎで会話を 2 つ開く
AGAIN_UNSURE = (
    "この打ち直しの値では、ラッパー {by} が claude を起動している途中で終わったので、会話が始まったかを確かめられない。"
    "会話を 2 つ開かないよう、起動しない。claude の会話の一覧（claude --resume）で、引継ぎを受け取った会話が始まっていればそれを続ける。"
    "始まっていなければ、元の作業ディレクトリで、起動したときと同じ権限の設定を付けて新しい会話を開き、送り先（アカウント）を"
    "確かめてから {path} の block の中身を貼る。貼り終えたら {path} を消す"
)
AGAIN_BUSY = "打ち直しの値の預かりを、ほかの起動が受け取っている途中で読めなかった。起動しない。少し待ってから同じ値で打ち直す"
# 預けたときと違う作業ディレクトリで打ち直したとき（別の作業の会話へ引継ぎを渡さない。受け取りも書かない。PR 5269 の r3-2）
AGAIN_ELSEWHERE = (
    "打ち直しの値の預かりは、別の作業ディレクトリ（{cwd}）で止まったラッパーのものである。起動しない。"
    "止まったときの案内に従い、元の作業ディレクトリに戻ってから同じ値で打ち直す"
)
AGAIN_ELSEWHERE_UNKNOWN = "預けたときの作業ディレクトリ"
# 片付けた後の値（ID の時刻から relay.again-keep を過ぎた）を、預けられなかった値と取り違えないとき（PR 5269 の r3-3）
AGAIN_EXPIRED = (
    "打ち直しの値は期限を過ぎていて、預かりの記録が片付いている。既に起動した会話を 2 つ目として開かないよう、起動しない。"
    "その会話を続けるときは、その会話を開いた端末か claude の会話の一覧から開く"
)
# 受け取りの記録か本文を読めないとき（読めない記録を無いとして上書きしない。PR 5269 の r3-6）
AGAIN_UNREADABLE = "打ち直しの値の預かりを読めない（{why}）。起動しない。{path} の中身を確かめてから同じ値で打ち直す"


def plugin_version(root: Path) -> str:
    return str(identity.read_manifest(root)["version"])


def _pending_read(root: Path) -> pending.Pending:
    return pending.read(root, limits.seconds("relay.pending"))


def _pending() -> int:
    got = _pending_read(identity.load().root)
    summary = f"待ちを抱えた実行: {len(got.runs)} 件" if got.runs is not None else got.note
    warnings = [got.note] if got.note else None
    return result.emit(result.result(TOOL, result.OK, summary, items=got.runs or [], warnings=warnings))  # noqa: NDF501 外部コマンド: 読めなかった一覧は空


def _mark(session_id: str) -> int:
    path = markers.mark(identity.load().state_dir, session_id)
    return result.emit(result.result(TOOL, result.OK, f"セッション {session_id} に中継のマーカーを立てた", items=[{"path": str(path)}]))


def _decide() -> int:
    try:
        data = json.loads(sys.stdin.read())
        pick, found = data.pop("limit_pick", None), data.pop("background", None)
        state = switch_decide.SectionState(
            **data,
            limit_pick=account_decide.Pick(**pick) if pick else None,
            background=switch_decide.Background(**found) if found else None,
        )
    except (ValueError, TypeError) as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"セグメントの状態の JSON の形が違う: {exc}"))
    step = switch_decide.decide(state)._asdict()
    for internal in switch_decide.INTERNAL_FIELDS:  # ラッパーの中だけの値（子を止める直前の読み直しの条件・検出に当たる前の手）
        del step[internal]
    return result.emit(result.result(TOOL, result.OK, step["reason"], items=[step]))


def _answer(args: argparse.Namespace) -> int:
    """`ndf relay answer`: 開いている質問へ回答の 1 行を渡し、ラッパーが同じ会話へ入力した結果を待つ（#4304）。

    レーンの環境（`NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある）からは何も書かずに断る。この拒否は、レーンの AI が回答のつもりで
    打ってしまう取り違えを防ぐものである。わざと変数を外して打つ（`env -u`）のは防がない。利用者のアカウントで動く AI による
    偽装は脅威の対象に入れない、という前提（設計の決定 5 の「残る危険」）による。`-` で始まる行は、claude がオプションとして
    読むので断る（`signals.dashed_line`）。同じ ID を入力済みなら打ち直しは成功で返す。
    結果は `relay.lanes-ask` の `answer_seconds` まで待ち、`entered` なら成功、`failed` と時間切れは `not_entered` で断る。
    """
    if actors.relay_plan(os.environ) or os.environ.get("NDF_ORGANIZER_DIR"):
        return result.emit(
            result.stopped(TOOL, "refused", "レーンからは回答を渡せない（環境変数 NDF_RELAY_PLAN か NDF_ORGANIZER_DIR がある）")
        )
    if signals.dashed_line(args.line):
        return result.emit(result.stopped(TOOL, "invalid", "回答の 1 行が - で始まる（claude の起動の引数でオプションとして読まれる）"))
    directory = registry.wrapper_dir(identity.load().state_dir, args.name)
    tid = args.tool_use_id
    if _already_entered(directory, tid):
        return result.emit(result.result(TOOL, result.OK, f"質問 {tid} への回答は入力済み"))
    if not identity.lock_held(directory / registry.LOCK_FILE):
        return result.emit(result.stopped(TOOL, "no_question", f"ラッパー {args.name} が動いていない"))
    deadline = time.monotonic() + limits.value("relay.lanes-ask", "answer_seconds")
    written = signals.write_answer(directory, tid, args.line, max(0.0, deadline - time.monotonic()))
    if written == "no_question":
        return result.emit(result.stopped(TOOL, "no_question", f"ラッパー {args.name} で質問 {tid} が開いていない"))
    got = _wait_result(directory, tid, deadline) if written == "written" else None
    if got is not None and got["result"] == "entered":
        return result.emit(result.result(TOOL, result.OK, f"質問 {tid} への回答の 1 行を会話へ入力した"))
    detail = got["detail"] if got is not None and got.get("detail") else "上限までに入力の結果が無い"
    return result.emit(result.stopped(TOOL, "not_entered", f"質問 {tid} への回答を入力できなかった: {detail}"))


def _denials_reset(args: argparse.Namespace) -> int:
    """`ndf relay denials-reset`: レーンが区分の無い質問を自分で決めて報告に書いた後、拒否の通算を 0 に戻す（#4304）。

    ラッパーが動いていなければ戻す記録も無いので、何もせずに成功で返す。
    """
    directory = registry.wrapper_dir(identity.load().state_dir, args.name)
    if not identity.lock_held(directory / registry.LOCK_FILE):
        return result.emit(result.result(TOOL, result.OK, f"ラッパー {args.name} が動いていないので、戻す記録は無い"))
    if not signals.reset_denials(directory, float(limits.value("hook.ask-forward", "seconds")), total_only=True):
        return result.emit(result.stopped(TOOL, "transient", f"ラッパー {args.name} の質問のファイルの排他を取れなかった。打ち直す"))
    return result.emit(result.result(TOOL, result.OK, f"ラッパー {args.name} の区分の無い質問の拒否の通算を 0 に戻した"))


def _already_entered(directory: Path, tool_use_id: str) -> bool:
    got = signals.read_answer_result(directory)
    return got is not None and got["tool_use_id"] == tool_use_id and got["result"] == "entered"


def _wait_result(directory: Path, tool_use_id: str, deadline: float) -> Optional[dict[str, Any]]:
    """同じ ID の回答の結果を `deadline`（`time.monotonic`）まで待つ。来なければ None。"""
    tick = limits.value("relay.tick", "interval")
    while True:
        got = signals.read_answer_result(directory)
        if got is not None and got["tool_use_id"] == tool_use_id:
            return got
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        time.sleep(min(tick, left))


def hub_context(environ: Mapping[str, str]) -> hub.Context:
    ident = identity.load()
    return hub.Context(
        state_dir=ident.state_dir,
        plugin_root=ident.root,
        version=plugin_version(ident.root),
        environ=environ,
        tmux=Tmux(environ, limits.seconds("relay.tmux")),
        started=hub.Wait(limits.seconds("relay.started"), limits.value("relay.started", "interval")),
        stop_wait=hub.Wait(
            limits.from_env(environ, "NDF_RELAY_STOP_WAIT", "relay.stop-wait", "seconds"), limits.value("relay.stop-wait", "interval")
        ),
        hub_wait=hub.Wait(
            limits.from_env(environ, "NDF_RELAY_HUB_WAIT", "relay.hub-wait", "seconds"), limits.value("relay.hub-poll", "interval")
        ),
        save_wait=account_files.refresh_hold(),
        pending=lambda: _pending_read(ident.root)._asdict(),
    )


def _outcome(got: hub.Outcome, warnings: Sequence[str] = ()) -> int:
    if got.ok:
        return result.emit(result.result(TOOL, result.OK, got.summary, items=got.items, warnings=list(warnings)))
    return result.emit(result.stopped(TOOL, got.cause, got.summary, items=got.items, warnings=list(warnings)))


def _lane_seats(ctx: hub.Context) -> tuple[Optional[list[str]], bool, list[str]]:
    """通常の起動と再起動の要求に載せる `held`（実行中の行を持つレーンのラッパーの名前）・`held_unknown`・結果に載せる警告を返す（#4044）。

    登録簿の一覧を `ndf lanes seats` へ渡して名前を読む。登録簿か名前を読めなければ `held` は None で、`held_unknown` は真。
    名前を読めても、読めない計画（`metrics.unreadable`。PostgreSQL の接続先を確かめられず開かなかった計画とバージョン 1 の索引の
    計画を含む）が残るか、その有無を読めなければ、読めた名前を `held` にし、`held_unknown` も真にする（PR 5137 の r5-1）。ハブは `held` を
    本数に数え、`held_unknown` なら登録簿にある名前への通常の起動を断る。読めなかった理由と読めない計画は警告にする。
    """
    try:
        listed = hub.listing(ctx)
    except (registry.RegistryError, OSError) as exc:  # 停止済みのラッパーの状態ファイルが読めなくても、起動の要求は送る
        return None, True, [f"登録簿を読めないので、実行中の行を持つレーンを数えずに判定する: {exc}"]
    got = seats.read(limits.seconds("relay.seats"), listed)
    if got.names is None:
        return None, True, [got.note]
    warnings = []
    if got.legacy is None:
        warnings.append("サブコマンド lanes seats の metrics.legacy を読めない（バージョン 1 の索引の計画を数えたか分からない）")
    elif got.legacy:
        warnings.append(f"バージョン 1 の索引の計画 {got.legacy} 件を数えていない（その計画の次の起動の許可で書き直される）")
    if got.unreadable is None:
        warnings.append(
            "サブコマンド lanes seats の metrics.unreadable を読めない（読めない計画があるか分からないので、登録簿にある名前の spawn を断る）"
        )
    elif got.unreadable:
        warnings.append(
            f"読めない計画の実行中の行を持つレーンを数えていない（登録簿にある名前の spawn を断る）: {'・'.join(got.unreadable)}"
        )
    return list(got.names), got.unreadable != (), warnings


def _hub(args: argparse.Namespace) -> int:
    ctx = hub_context(os.environ)
    if args.action == "ls":
        rows = hub.listing(ctx, activity=args.activity)
        return result.emit(result.result(TOOL, result.OK, f"名前つきのラッパー: {len(rows)} 本", items=rows))
    if args.action == "spawn":
        cwd = str(Path(args.cwd).resolve()) if args.cwd else os.getcwd()
        # 置き換えと通常の起動は、旧版のハブが処理できない種別で頼む（旧版は断り、頼む側が対応版のハブへ送り直す。hub.submit）。
        # 通常の起動の `held`・`held_unknown` を読まない旧版が、登録簿にある席と起動引数を上書きしないためである（PR 5137 の r5-2）
        kind = hub.REPLACE if args.replace else hub.HELD_SPAWN
        req = {"kind": kind, "name": args.name, "cwd": cwd, "role": args.role, "plan": args.plan}
        req["args"] = args.rest
        if args.replace:
            req.update({"seat": args.seat, "seated": args.seated, "held": args.held})
    elif args.action == "stop" and args.all:
        return _stop_all(ctx)
    else:
        req = {"kind": args.action, "name": args.name}
    warnings: list[str] = []
    # 通常の起動と再起動も、ラッパーの落ちたレーンを本数に数える（置き換え・続きの起動は今のまま。#4044）
    if args.action == "restart" or args.action == "spawn" and not args.replace:
        held, unknown, warnings = _lane_seats(ctx)
        if held is not None:
            req["held"] = held
        if unknown:
            # 読めない計画が残ることを伝え、ハブに登録簿にある名前への通常の起動を断らせる（席を置き換えない。PR 5137 の r1-1・r5-1）
            req["held_unknown"] = True
    return _outcome(hub.submit(ctx, req), warnings)


def _cap(args: argparse.Namespace) -> int:
    """`ndf relay cap [--named <数> | --clear]`: マシンの設定の上限を書く・消す。引数なしなら今の値と出所を出す（#3989 の決定 4）。"""
    state_dir = identity.load().state_dir
    if args.named is not None:
        if args.named < 1:
            return result.emit(result.stopped(TOOL, "invalid", f"上限は 1 以上の整数にする: {args.named}"))
        named_cap.write(state_dir, args.named)
    elif args.clear:
        named_cap.write(state_dir, None)
    got = named_cap.read(os.environ, state_dir)
    verb = "書いた" if args.named is not None else "消した" if args.clear else "読んだ"
    summary = f"同時に動かす数の上限 {got.value}（出所 {got.source}）を{verb}"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"value": got.value, "source": got.source}))


def _stop_all(ctx: hub.Context) -> int:
    """動いているラッパーのすべてへ停止シグナルファイルを置き、tmux のセッションで動くものは名前つきの停止もリクエストする。

    端末から直接起動したラッパー（`ndf relay run`）は tmux のセッションを持たないため、シグナルファイルだけで止める（今の
    セッションが終わると次のセグメントを始めずに終わる）。シグナルファイルを置けない・止められないものがあれば止まった結果。
    """
    names = [r.name for r in registry.running(ctx.state_dir)]
    items: list[dict[str, Any]] = []
    refused: list[str] = []
    for name in names:
        got = _stop_one(ctx, name)
        items.append({"name": name, "ok": got.ok, "summary": got.summary})
        if not got.ok:
            refused.append(name)
    metrics = {"stopped": len(names) - len(refused)}
    if refused:
        return result.emit(
            result.stopped(TOOL, "refused", f"止められないラッパーがある: {'・'.join(refused)}", items=items, metrics=metrics)
        )
    return result.emit(result.result(TOOL, result.OK, f"ラッパーを {len(names)} 本止めた", items=items, metrics=metrics))


def _stop_one(ctx: hub.Context, name: str) -> hub.Outcome:
    try:
        stop_signal.location_stop(registry.wrapper_dir(ctx.state_dir, name))
    except (OSError, registry.RegistryError) as exc:
        return hub.Outcome(False, f"停止シグナルファイルを置けない: {exc}", "refused")
    if ctx.tmux.has(name):
        return hub.submit(ctx, {"kind": "stop", "name": name})
    return hub.Outcome(True, f"{name} へ停止シグナルファイルを置いた（tmux の外。今のセッションが終わると止まる）")


def _notice() -> int:
    pos = notice.position(os.environ, os.getppid())
    got = notice.lines(pos, limits.seconds("relay.quiet"))
    return result.emit(
        result.result(TOOL, result.OK, got.text, items=[{"text": got.text, "position": pos.kind}], metrics={"inside": got.inside})
    )


def _cwd(environ: Mapping[str, str]) -> tuple[Path, Optional[str]]:
    """作業ディレクトリを例外なしで読む。読めれば `(Path.cwd(), None)`、消えていれば `(Path(表示), 表示)` を返す（#3842）。

    表示の文字列は停止理由に出すだけで、起動できるかは `Path.cwd()` が失敗したことだけで決める（同じ名前で作り直した
    ディレクトリや `PWD` が指す別のディレクトリで子を起動しない）。
    """
    try:
        return Path.cwd(), None
    except OSError:
        try:
            label = os.readlink(PROC_CWD).removesuffix(DELETED_SUFFIX)
        except OSError:  # 表示だけ: /proc が無ければ PWD か（不明）で表す
            label = environ.get("PWD") or UNKNOWN_CWD
        return Path(label), label


def _session_args(rest: list[str], parsed: Optional[claude_args.Parsed]) -> dict[str, Any]:
    """`wrapper.Settings` のうちセッションごとの引数の 4 項目。`parsed` が無ければ `rest` をすべてのセッションに付ける。"""
    if not parsed:
        return {"args": tuple(rest), "first_args": (), "first_session": None, "first_resume": False}
    return {
        "args": parsed.carried,
        "first_args": parsed.first,
        "first_session": parsed.resume or parsed.session_id,
        "first_resume": bool(parsed.resume),
    }


def wrapper_settings(
    name: str,
    rest: list[str],
    parsed: Optional[claude_args.Parsed] = None,
    got: Optional[again.Again] = None,
    deposit: Optional[again_ticket.Deposit] = None,
) -> wrapper.Settings:
    """`parsed` があれば引数をセッションごとに分けて渡す（無ければ `rest` をすべてのセッションに付ける）。

    `got` は打ち直しの環境変数の値（種類を `Settings.again`、値を `again_value`、引継ぎのアカウントの名前を `Settings.handover` に
    置く）。`deposit` は `new:<ID>` で受け取った預かり（#5250）。
    """
    ident = identity.load()
    environ = dict(os.environ)
    cwd, cwd_lost = _cwd(environ)
    raw = ident.manifest["version"]  # identity.load() が name と同じ読み取りで得たバージョン。読み直さない（#3909）
    updater = plugin_update.Updater(
        root=ident.root,
        cwd=cwd,
        env=session_env.tool_env(environ),
        timeout=limits.seconds("relay.plugin-update"),
        lock=places.resolve("relay-plugin-update", Path("."), environ),
        version=raw if isinstance(raw, str) else None,
    )
    return wrapper.Settings(
        state_dir=ident.state_dir,
        version=str(raw),
        name=name,
        cwd=cwd,
        cwd_lost=cwd_lost,
        environ=environ,
        **_session_args(rest, parsed),
        tick=limits.value("relay.tick", "interval"),
        quiet=limits.seconds("relay.quiet"),
        stall=limits.seconds("relay.stall"),
        spin=hub.spin_of(environ),
        context_limit=context_thresholds.thresholds(environ, limits.value).limit,
        guards=account_decide.Guards(limits.value("relay.five-hour-guard", "count"), limits.value("relay.weekly-guard", "count")),
        transcript_bytes=int(limits.value("relay.transcript-tail", "count")),
        ask_plan=lane_question.plan_asker(environ, name, cwd, ident.root, limits.seconds("relay.lanes-ask")),
        ask_retry=_ask_retry(),
        update=updater,
        confirm=updater.confirm,
        fetch=accounts.fetch_usage,
        fresh=account_fresh.fetch_fresh_all,
        again=got.kind if got is not None else None,
        handover=got.handover if got is not None else None,
        again_value=again.format(*got) if got is not None else None,
        deposit=deposit,
    )


def _ask_retry() -> wrapper_ask.AskRetry:
    """載せられない質問の打ち直しの値（`relay.lanes-ask`。#4304 の I4）。"""
    attempts, first, cap = (limits.value("relay.lanes-ask", key) for key in ("attempts", "retry_seconds", "retry_max_seconds"))
    return wrapper_ask.AskRetry(int(attempts), first, cap)


def _passthrough(rest: list[str], parsed: claude_args.Parsed) -> int:
    """ラッパーを挟まず、本物の claude を同じ引数で exec する（戻らない。exec できなければ理由を出して 127）。"""
    if parsed.notice:
        print(f"ndf-relay: ラッパーを始めない（{parsed.passthrough}）。claude をそのまま起動する", file=sys.stderr)
    try:
        cli_floor.require("claude", CLAUDE)
        os.execvp(CLAUDE, [CLAUDE, *rest])
    except (cli_floor.TooOld, OSError) as exc:
        print(f"ndf-relay: claude を起動できない（{exc}）", file=sys.stderr)
        return 127


def _again_args(rest: list[str], got: again.Again) -> list[str]:
    """打ち直しの値に従って、元の引数から起動の引数の列を作り直す（#5250 の決定 5）。合わなければ `again.AgainError`。

    `start` は元のまま。ほかは最初の入力を外し、権限の設定などの引数（`carried`）を元の順のまま残す。元の引数は `NDF_RELAY` を
    見ずに端末の起動として分ける（`NDF_RELAY=0` は作り直した列の起動のしかたを決めるだけ）。
    """
    if got.kind == "start":
        return list(rest)
    parsed = claude_args.parse(rest, {}, True)
    if parsed.passthrough:
        raise again.AgainError("元のコマンドが対話の起動でない")
    carried, first = list(parsed.carried), list(parsed.first)
    if got.kind == "new":
        return carried
    if got.kind == "resume" and got.session is not None:
        return ["--resume", got.session, *carried]
    session = got.session if got.kind == "first:" else parsed.resume or parsed.session_id
    if session is None:
        raise again.AgainError("元のコマンドに会話の指定が無い")
    return ["--resume", session, *carried, *first]


def _default_name(state_dir: Path) -> str:
    """まだ使われていない状態ディレクトリを排他的に作り、その名前を返す（`w<pid>`、あれば `w<pid>-2`・`w<pid>-3` …。#5250）。"""
    number = 1
    while True:
        name = f"w{os.getpid()}" + ("" if number == 1 else f"-{number}")
        try:
            registry.wrapper_dir(state_dir, name).mkdir(mode=0o700, parents=True, exist_ok=False)
        except FileExistsError:
            number += 1
            continue
        return name


def _take_deposit(state_dir: Path, got: Optional[again.Again], name: str, cwd: Path) -> Union[again_ticket.Deposit, int, None]:
    """`new:<ID>` の打ち直しなら預かりを `name` で受け取る（#5250）。受け取れなければ作った状態ディレクトリを消し、止まった終了コード。

    `new:<ID>` でなければ None。同じ値で既に起動していれば起動せずに止まる（同じ止まりから会話を 2 つ開かない）。
    子を起動している途中で終わった受け取り・錠を取れない・預けたときと作業ディレクトリ `cwd` が違う・期限を過ぎた・記録を読めない
    ときも止まる。本文が無ければ本文の無い預かりとして起動を続ける（`AGAIN_NO_DEPOSIT` を出す）。
    """
    if got is None or got.kind != "new" or got.session is None:
        return None
    took = again_ticket.claim(state_dir, got.session, name, str(cwd), time.time())
    if isinstance(took, again_ticket.Deposit):
        return took
    if took == again_ticket.MISSING:
        print(AGAIN_NO_DEPOSIT, file=sys.stderr)
        return again_ticket.Deposit(got.session, again_ticket.root(state_dir) / got.session, "", None)
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 作ったばかりの空の状態ディレクトリを残さない
        registry.wrapper_dir(state_dir, name).rmdir()
    if took == again_ticket.BUSY:
        return result.emit(result.stopped(TOOL, "transient", AGAIN_BUSY))
    if took == again_ticket.EXPIRED:
        return result.emit(result.stopped(TOOL, "refused", AGAIN_EXPIRED))
    if isinstance(took, again_ticket.Elsewhere):
        return result.emit(result.stopped(TOOL, "refused", AGAIN_ELSEWHERE.format(cwd=took.cwd or AGAIN_ELSEWHERE_UNKNOWN)))
    if isinstance(took, again_ticket.Unsure):
        path = again_ticket.root(state_dir) / got.session / again_ticket.BLOCK_FILE
        return result.emit(result.stopped(TOOL, "refused", AGAIN_UNSURE.format(by=took.by, path=path)))
    if isinstance(took, again_ticket.Unreadable):
        detail = AGAIN_UNREADABLE.format(why=took.why, path=again_ticket.root(state_dir) / got.session)
        return result.emit(result.stopped(TOOL, "config_broken", detail))
    return result.emit(result.stopped(TOOL, "refused", AGAIN_TAKEN.format(by=took.by)))


def _run(args: argparse.Namespace) -> int:
    rest, got, raw = args.rest, None, os.environ.pop(again.NAME, None)  # 読んだら消す（子とほかの起動に渡さない）
    if raw is not None:
        try:
            got = again.parse(raw)
            rest = _again_args(args.rest, got)
        except again.AgainError:
            return result.emit(result.stopped(TOOL, "invalid", AGAIN_INVALID))
    parsed = claude_args.parse(rest, os.environ, sys.stdin.isatty() and sys.stdout.isatty())
    if parsed.passthrough:
        return _passthrough(rest, parsed)
    try:  # 起動の副作用（`launch.json`・子の起動）の前に、子へ渡す名前をコントラクトから引けることを確かめる（#4126 の決定 3）
        signals.require_keys()
    except identity.EnvNameError as exc:
        return result.emit(result.stopped(TOOL, "config_broken", str(exc)))
    # 打ち直しではラッパーの名前を使わず、まだ使われていない状態ディレクトリを使う（停止済みの別の起動を上書きしない。#5250）
    named = None if got is not None else args.name or os.environ.get("NDF_RELAY_NAME")
    state_dir = identity.load().state_dir
    name = named or _default_name(state_dir)
    prompt = (args.prompt or parsed.prompt) if got is None or got.kind == "start" else None
    deposit = _take_deposit(state_dir, got, name, _cwd(os.environ)[0])
    if isinstance(deposit, int):
        return deposit
    settings = wrapper_settings(name, rest, parsed, got, deposit)
    return _ended(_wrap(settings, deposit.block if deposit is not None else prompt, deposit))


def _wrap(settings: wrapper.Settings, prompt: Optional[str], deposit: Optional[again_ticket.Deposit] = None) -> wrapper.Ended:
    """端末を生の入力にしてラッパーを動かし、終わりを返す（端末の属性は元へ戻す）。

    受け取った預かり（`deposit`）は、子を起動できずに終わったら戻す（同じ値で打ち直せるように。#5250）。
    """
    tty_in = sys.stdin.isatty()
    saved = termios.tcgetattr(sys.stdin.fileno()) if tty_in else None
    if tty_in:
        tty.setraw(sys.stdin.fileno())
        _isig(sys.stdin.fileno(), True)  # 最初のセグメントの使用率の取得が返るまで Ctrl+C で中断できる（#5215）
    w = None
    try:
        try:
            w = wrapper.Wrapper(settings, out=sys.stdout.buffer, stdin_fd=sys.stdin.fileno() if tty_in else None)
            if tty_in:  # 使用率の取得が返った後に生の入力へ戻す（`LaunchSteps.raw_done`）
                w.raw_done = lambda: _isig(sys.stdin.fileno(), False)
            return w.run(prompt or "")  # noqa: NDF501 利用者の入力: 最初の 1 行が無ければ空の入力欄で始める
        finally:
            if deposit is not None and (w is None or w.section is None):
                _return_claim(settings.state_dir, deposit.ticket)
    finally:  # 受け取りを戻せなくても、端末の属性は必ず戻す
        if saved is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, saved)


def _return_claim(state_dir: Path, ticket: str) -> None:
    """子を起動できずに終わった起動の受け取りを外す。外せなくても起動の結果は変えず、理由だけを出す（PR 5269 の r3-5）。"""
    try:
        again_ticket.release(state_dir, ticket)
    except OSError as exc:
        print(f"ndf-relay: 打ち直しの受け取りの記録を外せなかった（{exc}）。このラッパーが終われば、同じ値で打ち直せる", file=sys.stderr)


def _isig(fd: int, on: bool) -> None:
    """端末 `fd` の `ISIG`（Ctrl+C などを信号にする）を入れるか外す。

    入れるときは Ctrl+C（`VINTR`）だけを信号にし、Ctrl+\\（`VQUIT` の SIGQUIT）と Ctrl+Z（`VSUSP`）の文字を無効にする。
    既定の SIGQUIT は取得の中断の処理も端末の属性を戻す `finally` も通らずに終わり、始めたトークンの更新の保存を失うため（#5215）。
    外すときは信号にしないので文字は戻さない（`_run` の終わりに元の属性へ戻す）。ほかの属性は変えない。
    """
    attrs = termios.tcgetattr(fd)
    attrs[3] = attrs[3] | termios.ISIG if on else attrs[3] & ~termios.ISIG
    if on:
        off = bytes([_vdisable(fd)])
        for key in (termios.VQUIT, termios.VSUSP):
            attrs[6][key] = off
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def _vdisable(fd: int) -> int:
    """端末の制御文字を無効にする値（`_POSIX_VDISABLE`。Linux は 0）。"""
    try:
        value = os.fpathconf(fd, "PC_VDISABLE")
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 端末から値を読めなければ Linux の値（0）で無効にする
        return 0
    return value if 0 <= value < 256 else 0


def _ended(ended: wrapper.Ended) -> int:
    """ラッパーの終わりを伝える。人が端末で打った claude の終わりなので、結果 JSON は出さない。

    普通に終わったとき（子が次のセグメントを頼まずに終わった）は何も出さず 0 を返す（claude を直接打ったときと同じ）。
    止まったときは `ndf-relay:` の 1 行で理由を標準エラーへ出し、終了コード（`code`。再起動ループの検出で子が終わった後に
    止まったときの子の終了コード）か、無ければ停止理由の種類の終了コードを返す。
    """
    if not ended.cause:
        return 0
    print(f"ndf-relay: {ended.reason}", file=sys.stderr)
    return ended.code if ended.code is not None else causes.exit_code(ended.cause)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="中継（セグメントの切り替え・レーンの起動）")
    sub = parser.add_subparsers(dest="action", required=True)
    p = {
        name: sub.add_parser(name, help=text, description=text)
        for name, text in COMMANDS.items()
        if name not in ("account", "context", "cache")
    }
    cli_context.parser(sub, COMMANDS["context"])
    cli_cache.parser(sub, COMMANDS["cache"])
    cli_account.parser(sub, COMMANDS["account"])
    for name in ("run", "spawn"):
        p[name].add_argument("--name")
        p[name].add_argument("rest", nargs=argparse.REMAINDER)
    p["run"].add_argument("--prompt")
    for opt in ("--cwd", "--role", "--plan", "--seat"):
        p["spawn"].add_argument(opt)
    p["spawn"].add_argument(
        "--held",
        action="append",
        default=[],
        help="起動の許可が数えた、実行中の行を持つレーンの名前（ラッパーの生死を問わない。ハブも数える）",
    )
    p["spawn"].add_argument("--replace", action="store_true", help="同じ名前のラッパーを、上限を判定してから止めて置き換える")
    p["spawn"].add_argument("--seated", action="store_true", help="行を始めた起動の席を使う続きの起動（本数を判定しない）")
    cap = p["cap"].add_mutually_exclusive_group()
    cap.add_argument("--named", type=int, help="マシンの設定の上限を書く（1 以上の整数）")
    cap.add_argument("--clear", action="store_true", help="マシンの設定を消す（環境変数 → 上限の設定に戻る）")
    p["ls"].add_argument("--activity", action="store_true", help="動いている行に conductor の活動（turn_done・moved・background）も載せる")
    p["restart"].add_argument("name")
    stop = p["stop"].add_mutually_exclusive_group(required=True)
    stop.add_argument("name", nargs="?", help="止めるラッパーの名前")
    stop.add_argument("--all", action="store_true", help="動いている名前つきのラッパーをすべて止める")
    p["mark"].add_argument("session_id")
    p["answer"].add_argument("name", help="回答を渡す名前つきのラッパー")
    p["answer"].add_argument("--tool-use-id", required=True, help="開いている質問の ID（AskUserQuestion の tool_use_id）")
    p["answer"].add_argument("--line", required=True, help="会話へ入力する回答の 1 行（- で始まる行は断る）")
    p["denials-reset"].add_argument("name", help='拒否の通算を戻す名前つきのラッパー（レーンでは "$NDF_RELAY_NAME"）')
    return parser


OWN_OPTIONS = {"run": ("--name", "--prompt"), "spawn": ("--name", "--cwd", "--role", "--plan", "--seat", "--held")}
# 値を取らない spawn のオプション（claude の引数との区切りを読むときに 1 語として飛ばす）
OWN_FLAGS = {"run": (), "spawn": ("--replace", "--seated")}


def _split_claude_args(argv: list[str]) -> list[str]:
    """run・spawn は先頭の ndf のオプションだけを読み、残りの前に -- を差して claude へ渡す。

    argparse の REMAINDER は、先頭が - の知らない語を拾わない（`run --resume x` が止まる）。
    """
    if not argv or argv[0] not in OWN_OPTIONS:
        return argv
    own, i = OWN_OPTIONS[argv[0]], 1
    while i < len(argv):
        word = argv[i]
        if word in ("-h", "--help", "--"):
            return argv
        if word in OWN_FLAGS[argv[0]]:
            i += 1
        elif word in own:
            i += 2
        elif word.split("=", 1)[0] in own:
            i += 1
        else:
            break
    return argv[:i] + ["--"] + argv[i:] if i < len(argv) else argv


def _spawn_flags_error(args: argparse.Namespace) -> str | None:
    """spawn の --seat・--seated・--replace の組み合わせが足りなければ理由の文を返す（足りていれば None）。"""
    if args.seat and not args.replace or args.seated and not (args.replace and args.seat and args.name):
        return "--seat は --replace を、--seated は --replace・--seat・--name をすべて要する"
    if args.replace and not args.seat:
        return "--replace は --seat を要する"
    if args.held and not args.replace:
        return "--held は --replace を要する"
    return None


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = _parser()
    args = parser.parse_args(_split_claude_args(argv))
    if args.action == "context" and args.context_action == "record" and (args.verdict is not None) != (args.reason is not None):
        parser.error("--verdict 再起動 には --reason を、--event には --reason を付けない")
    if args.action == "spawn" and (reason := _spawn_flags_error(args)):
        parser.error(reason)
    if getattr(args, "rest", None) and args.rest[0] == "--":
        args.rest = args.rest[1:]
    return args


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "account": cli_account.run,
    "run": _run,
    "spawn": _hub,
    "restart": _hub,
    "stop": _hub,
    "ls": _hub,
    "cap": _cap,
    "pending": lambda a: _pending(),
    "mark": lambda a: _mark(a.session_id),
    "decide": lambda a: _decide(),
    "answer": _answer,
    "denials-reset": _denials_reset,
    "notice": lambda a: _notice(),
    "context": lambda a: cli_context.CONTEXT_HANDLERS[a.context_action](a),
    "cache": lambda a: cli_cache.CACHE_HANDLERS[a.cache_action](a),
}


def main(argv: list[str]) -> int:
    secret_args = argv[:2] == ["account", "add-api-key"]
    try:
        with contextlib.redirect_stderr(io.StringIO()) if secret_args else contextlib.nullcontext():
            args = _parse(argv)
    except SystemExit as exc:
        if exc.code and secret_args:  # 余った引数はキーの値でありうるので、引数を写さない
            print("引数を読めない（引数は表示しない）。キーの値は標準入力か --key-file で渡す", file=sys.stderr)
        return causes.exit_code("invalid") if exc.code else 0
    try:
        return HANDLERS[args.action](args)
    except (
        accounts.AccountError,
        account_registry.AccountError,
        markers.MarkerError,
        registry.RegistryError,
        limits.EnvError,
        named_cap.NamedCapError,
    ) as exc:
        return result.emit(result.stopped(TOOL, "invalid", str(exc)))
