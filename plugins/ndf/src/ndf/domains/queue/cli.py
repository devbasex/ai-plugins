"""サブコマンド `ndf queue`: マシンに 1 本の終わらない並行開発計画を保ち、状況を測って判断し、`ndf run` を流し続ける（#5880）。

    ndf queue [--concurrency <数>] [--account <名前>] [--detach]   # 打った所のリポジトリを計画に加え、計画を回し続ける
    ndf queue --priority <数>                                     # 打った所のリポジトリのこのマシンでの優先（小さいほど先）を決めて加える
    ndf queue --scope milestone:<題>|label:<名前>|all               # 打った所のリポジトリの流してよい範囲を決めて（all は外して）加える
    ndf queue --status                                            # 計画の状態を結果 JSON で出す（何も進めない）
    ndf queue --wait [--after <番号>]                              # 知らせる事象が出るか約 30 分で戻り、前の待ちからの変化を返す（背景で打つ）
    ndf queue --ask "<要望>"                                       # 人の要望を送る（例「#123 を先に」「#45 はやらない」「#67 を承認する」）
    ndf queue --pause [--within <秒>]                              # 中断する。流している ndf run は工程の境目で止まる
    ndf queue --resume [--detach]                                 # 中断した所から続ける（マシンの再起動の後も同じ）
    ndf queue --leave                                             # 打った所のリポジトリを計画から外す

計画の SSOT は耐久ワークフロー（DBOS）の記録で、状態の保存先の `queue/` に 1 つ置く（マシンごとに 1 本。`plan`）。
計画を回すプロセスはマシンに 1 つで、番号を `runner.json` に残す。別のプロセスが回していれば始めず、打った所のリポジトリを
回っている周へメッセージで足す（`--resume` なら再開も伝える）。`--leave` は同じくメッセージで外す（#5917）。
`--priority` はリポジトリの優先を `priority.json` に書く。別の値を渡せば変わり、流している Issue を止めずに次の起動から効く（#5947）。
`--concurrency` は同時に流す数の上限を `concurrency.json` に書く。別の値を渡せば変わり、次の起動から効く。下げても流している
`ndf run` は止めず、上限を下回るまで新しく始めない（#5997）。
`--scope` は流してよい範囲を `scope.json` に書く。範囲の外の Issue は、判断の AI が選んでもスクリプトが流さず、閉じない。別の値を渡せば
変わり、流している Issue を止めずに次の判断から効く（#5958）。
起点（`.ndf/release.json` の `queue`。`trigger`）に当たったときだけ AI に判断させ、Issue を閉じる・まとめる・追記する・
待ち行列を並べ替える・バージョンを出すをスクリプトが行い、スロットが空くたびに待ち行列の先頭から `ndf run` を流す。
流した `ndf run` が NDF の新しいバージョンのために止まったら、終了コードの表の `relaunch` で終わる。`--detach` なら新しいバージョンで
起動し直し、止まった工程から続ける。起動し直せなければ理由を返し、同じバージョンのまま流し直さない（#5966）。
`--wait` は、計画を見守る会話（オーガナイザー）が背景で打つ（`wait`。#5980）。戻るたびに結果の要約を利用者へ短く報告し、結果の `next`
（次の `--wait`）を背景で実行する。`next` が無ければ計画を回すプロセスが居ないので、利用者へ伝える。最初の `--wait` は `--detach` の結果の `next` にある。
`--detach` は `ndf run --detach` と同じく、専用の tmux のサーバーの中で動かしてすぐに戻る。
要望・中断・再開は回っている周へ DBOS のメッセージで届け、休んでいる計画を進める。
`--pause` の間は新しい判断と新しい `ndf run` を始めず、流している `ndf run` には工程の境目で止まる求めを書く。
`--within` の秒を過ぎたら、今の工程を捨てて止める（再開でその工程からやり直す）。状態の `metrics.state` は
`running`・`pausing`（止まるのを待つ Issue の数は `metrics.stopping`）・`paused` のどれか。
認証（gh・`claude auth status`・クラウド）が切れたリポジトリは、種類ごとに `kind` が `auth` の項目（`result` は `auth_stopped`）を出し、
理由と、計画を回している tmux の画面へ入る `attach` のコマンドを添える（#5895。`--detach` で回していなければ null）。
待機中の Issue（待ち行列の `queued` と、開いた blocked by が残って待ち行列に入らない `blocked`）の項目は、待っている理由を種類の値で
`waits` に並べる（`status`）。題と blocked by の相手は周が読んで計画に残した値で、読んだ時刻は `metrics.repos` の `facts_at`（#5998）。
`metrics.repos` の `next_release` は次のバージョンを出す見込み（`status.release_outlook`。判断の結果と理由）で、利用先の会話が読む（#5938）。
アカウントの使用率で同時に流す数を絞っている間は `metrics.usage` に絞り方（`limited`・`near`）・同時に流す数・いちばん早いリセットの
時刻を出す（#5891。絞っていなければ null）。
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import socket
import time
from pathlib import Path
from typing import Any, Optional

from ndf import cli, process_start
from ndf.contracts import limits, result
from ndf.core import places
from ndf.core.plan.files import write_json
from ndf.domains.queue import concurrency, plan, priority, scope, status, wait
from ndf.domains.queue.pause import PAUSE
from ndf.domains.queue.shape import NEWER_VERSION
from ndf.domains.run import detach, flow, record

TOOL = cli.tool_of(__name__)
RUNNER = "runner.json"
# 起動中の計画の最初の周を待つ上限
START_LIMIT = "queue.start"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="マシンに 1 本の並行開発計画を保ち、判断して ndf run を流し続ける")
    p.add_argument(
        "--concurrency",
        type=int,
        metavar="数",
        help="マシン全体で同時に流す ndf run の数の上限（1 以上）。回っている計画にも別の値を渡すと、流しているものを止めずに変わる。"
        "省けば前に決めた値、無ければ ndf run の工程の定義の concurrency",
    )
    p.add_argument(
        "--priority",
        type=int,
        metavar="数",
        help="打った所のリポジトリの、このマシンでの優先（1 以上。小さいほど先に流す）。別の値を渡すと変わる",
    )
    p.add_argument(
        "--scope",
        type=scope.parse_scope,
        default=argparse.SUPPRESS,  # all（None）と、渡さないことを分ける
        metavar="範囲",
        help="打った所のリポジトリの、流してよい Issue の範囲（milestone:<題>・label:<名前>）。all で外す。別の値を渡すと変わる",
    )
    p.add_argument("--account", metavar="名前", help="判断の AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ")
    p.add_argument("--detach", action="store_true", help="会話と分離した tmux のセッションの中で動かし、すぐに戻る")
    p.add_argument("--detached", metavar="マーカー", help=argparse.SUPPRESS)
    one = p.add_mutually_exclusive_group()
    one.add_argument("--status", action="store_true", help="何も進めず、計画の状態を出す")
    one.add_argument(
        "--wait",
        action="store_true",
        help="人に問う・止まった・バージョンを出したなどの事象が出るか上限の秒（約 30 分）で戻り、前の待ちからの変化と次の待ち（next）を返す。"
        "背景で打ち、戻るたびに利用者へ短く報告して next を実行する",
    )
    one.add_argument("--ask", metavar="要望", help="人の要望を送る。次の判断で反映する")
    one.add_argument("--pause", action="store_true", help="中断する。流している ndf run は工程の境目で止まる")
    one.add_argument("--resume", action="store_true", help="中断した所から続ける")
    one.add_argument("--leave", action="store_true", help="打った所のリポジトリを計画から外す。流している ndf run は終わるまで流す")
    p.add_argument("--within", type=float, metavar="秒", help="--pause の時間の上限。過ぎたら今の工程を捨てて止める")
    p.add_argument("--after", type=int, metavar="番号", help="--wait の、前の待ちが返した最後の事象の番号。省けば今の最後の番号")
    return p


def _check_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """一緒に渡せない引数を断る。"""
    if args.within is not None and not args.pause:
        parser.error("--within は --pause と一緒に渡す")
    if args.after is not None and not args.wait:
        parser.error("--after は --wait と一緒に渡す")
    if args.priority is not None and args.priority < 1:
        parser.error("--priority は 1 以上の整数を渡す")
    if args.concurrency is not None and args.concurrency < 1:
        parser.error("--concurrency は 1 以上の整数を渡す")
    if args.concurrency is not None or args.priority is not None or "scope" in args:
        if args.status or args.wait or args.ask is not None or args.pause or args.leave:
            parser.error("--concurrency・--priority・--scope はリポジトリを計画へ加えるとき（--resume・--detach を含む）に渡す")


def _live_runner(folder: Path) -> Optional[dict[str, Any]]:
    """計画を回している、このプロセスでない動いているプロセスの記録。無ければ None。"""
    try:
        got = json.loads((folder / RUNNER).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・書きかけの記録は、回しているプロセスが無いとみなす
        return None
    if not isinstance(got, dict) or got.get("pid") == os.getpid():
        return None
    if got.get("host") != socket.gethostname():
        return got
    return None if process_start.still_running(got["pid"], got.get("pid_start")) is False else got


def _starting(folder: Path) -> bool:
    """計画を回すプロセスか、それを起動する tmux のセッションが動いているか。周へ届かないときに、起動中かを見分ける。"""
    return _live_runner(folder) is not None or detach.any_alive(folder, os.environ)


def _send_or_wait(folder: Path, message: dict[str, Any]) -> Optional[str]:
    """回っている周へメッセージを送り、送った周の ID を返す。計画が起動中なら、最初の周ができるまで上限の秒だけ待つ（#5961）。"""
    end = time.monotonic() + limits.seconds(START_LIMIT)
    while (sent := plan.send_message(folder, message)) is None and _starting(folder) and time.monotonic() < end:
        pass  # 待つ間隔は send_message が持つ
    return sent


def _report_unsent(folder: Path, then: str) -> int:
    """メッセージが周へ届かなかった止まり。起動中なら少し待つ案内、計画が無ければ回してから `then` する案内を返す。"""
    if _starting(folder):
        why = f"計画はまだ起動中で、{limits.seconds(START_LIMIT):g} 秒待っても周が始まらない。少し待ってもう一度打つ"
    else:
        why = f"回っている計画が無い。ndf queue で計画を回してから{then}"
    return result.emit(result.stopped(TOOL, "precondition", why))


def _send_wish(folder: Path, main: Path, text: str) -> int:
    sent = _send_or_wait(folder, {"kind": "request", "repo": str(main), "text": text, "at": record.now()})
    if sent is None:
        return _report_unsent(folder, "送る")
    return result.emit(result.result(TOOL, result.OK, f"要望を {sent} へ送った。次の判断で反映する", metrics={"sent_to": sent}))


def _request_pause(folder: Path, within: Optional[float]) -> int:
    write_json(folder / PAUSE, {"at": time.time(), "until": None if within is None else time.time() + within})
    sent = plan.send_message(folder, {"kind": "pause"}, tries=1)
    note = ""
    if sent is None:  # 求めはファイルに残るので、起動中でも待たない
        starting = _starting(folder)
        note = "（計画はまだ起動中なので、最初の周から効く）" if starting else "（回っている計画が無いので、次に回したときから効く）"
    return result.emit(result.result(TOOL, result.OK, f"中断を求めた{note}。止まりは ndf queue --status の metrics.state で読める"))


def _end_pause(folder: Path) -> None:
    """中断の求めを消し、最後の周の休みを終わらせる。回すプロセスが無くても記録に残り、起動し直した周がすぐに読む（#5974）。"""
    (folder / PAUSE).unlink(missing_ok=True)
    plan.send_message(folder, {"kind": "resume"}, tries=1)


def _leave(folder: Path, main: Path) -> int:
    sent = _send_or_wait(folder, {"kind": plan.LEAVE, "repo": str(main)})
    if sent is None:
        return _report_unsent(folder, "外す")
    return result.emit(
        result.result(TOOL, result.OK, f"{main} を計画から外した。流している ndf run は終わるまで流す", metrics={"sent_to": sent})
    )


def _join(folder: Path, main: Path, other: dict[str, Any], resume: bool) -> int:
    """回っている計画へ、打った所のリポジトリを足す（再開は `_end_pause` が伝えてある）。"""
    following = wait.first_wait(folder)
    sent = _send_or_wait(folder, {"kind": plan.JOIN, "repo": str(main)})
    if sent is None:
        return result.emit(
            result.stopped(
                TOOL, "precondition", f"別のプロセス（pid {other['pid']}・{other.get('host')}）は計画をまだ起動中で、周へ届かない"
            )
        )
    done = "再開し、" if resume else ""
    summary = f"{done}{main} を計画へ足した（計画は pid {other['pid']} が回している）"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"sent_to": sent}, next=following))


def _serve(args: argparse.Namespace, folder: Path, main: Path) -> int:
    """計画を回し続ける。別のプロセスが回していれば、打った所のリポジトリを足して戻る。"""
    other = _live_runner(folder)
    if other is not None:
        return _join(folder, main, other, args.resume)
    pid = os.getpid()
    runner = {"pid": pid, "pid_start": process_start.recorded_start(pid), "host": socket.gethostname(), "attach": _attach_command(args)}
    write_json(folder / RUNNER, runner)
    # 外の口（GitHub・AI の依存）は、状態を読むだけの口では読まない
    world = importlib.import_module("ndf.domains.queue.world").World(
        args.concurrency or flow.load("prototype")["concurrency"], args.account
    )
    try:
        while (moved := plan.turn(folder, world, [str(main)]).get(NEWER_VERSION)) is None:
            pass
    finally:
        (folder / RUNNER).unlink(missing_ok=True)
    return _hand_over(moved, args.detached)


def _hand_over(moved: dict[str, Any], mark: Optional[str]) -> int:
    """NDF の新しいバージョン `moved` で起動し直すために計画を終える。`--detached` のマーカー `mark` があれば、繰り返しが次に打つ
    `bin/ndf` をその隣へ書く。新しい `bin/ndf` を実行できなければ起動し直さず、理由を返す（#5966）。"""
    why, entry = f"NDF の新しいバージョン {moved['to']} がある（動いているのは {moved['from']}）。", moved["entrypoint"]
    if not os.access(entry, os.X_OK):
        why += f"{entry} を実行できないので起動し直せない。NDF を入れ直してから ndf queue をもう一度打つ"
        return result.emit(result.stopped(TOOL, "precondition", why, metrics={NEWER_VERSION: moved}))
    if mark is None:
        why += f"--detach で動かしていないので自分では起動し直さない。{entry} で同じ引数で実行すると、止まった工程から続く"
    else:
        why += f"{entry} で起動し直して続ける"
    return result.emit(detach.relaunch_result(TOOL, why, entry, mark, metrics={NEWER_VERSION: moved}))


def _attach_command(args: argparse.Namespace) -> Optional[str]:
    """計画を回している tmux の画面へ入るコマンド（`--detach` のセッション）。`--detach` で回していなければ None。"""
    return detach.Session(Path(args.detached).stem, []).attach if args.detached else None


def _start_in_tmux(args: argparse.Namespace, argv: list[str], folder: Path, main: Path) -> int:
    missing = detach.tmux_missing(os.environ)
    if missing is not None:
        return result.emit(result.deps_missing(TOOL, missing))
    if _live_runner(folder) is not None:
        return _serve(args, folder, main)  # 回っている計画へリポジトリを足す
    rest = [a for a in argv if a not in ("--detach", "--resume")]
    following = wait.first_wait(folder)  # 起動の後の事象を読み落とさないよう、起動の前の番号から待つ
    got = detach.start_detached(rest, [], main, folder, os.environ, sub=TOOL)
    if got.session is None:
        return result.emit(result.stopped(TOOL, "precondition", got.detail))
    items = [{"kind": "session", "name": got.session.name, "result": "started", **got.session.fields()}]
    return result.emit(result.result(TOOL, result.OK, got.detail, items=items, next=following))


def main(argv: list[str]) -> int:
    try:
        return _dispatch(argv)
    finally:
        record.stop_dbos()


def _dispatch(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    _check_args(parser, args)
    main_dir = places.main_dir(Path.cwd())
    folder = places.prepare("ndf-queue", main_dir)
    if args.status:
        return result.emit(status.state_result(TOOL, folder, _live_runner(folder)))
    if args.wait:
        return result.emit(wait.wait_result(TOOL, wait.wait_events(folder, args.after, lambda: _starting(folder))))
    if args.ask is not None:
        return _send_wish(folder, main_dir, args.ask)
    if args.pause:
        return _request_pause(folder, args.within)
    if args.leave:
        return _leave(folder, main_dir)
    if args.concurrency is not None and args.detached is None:  # 優先と同じく、起動し直しで戻さない
        concurrency.set_limit(folder, args.concurrency)
    if args.priority is not None and args.detached is None:  # tmux の中の起動し直しで、後から変えた優先を戻さない
        priority.set_priority(folder, str(main_dir), args.priority)
    if "scope" in args and args.detached is None:  # 優先と同じく、起動し直しで戻さない
        scope.set_scope(folder, str(main_dir), args.scope)
    if args.resume:
        _end_pause(folder)
    return _start_in_tmux(args, argv, folder, main_dir) if args.detach else _serve(args, folder, main_dir)
