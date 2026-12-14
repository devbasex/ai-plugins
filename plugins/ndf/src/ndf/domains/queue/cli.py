"""サブコマンド `ndf queue`: マシンに 1 本の終わらない並行開発計画を保ち、状況を測って判断し、`ndf run` を流し続ける（#5880）。

    ndf queue [--concurrency <数>] [--account <名前>] [--detach]   # 打った所のリポジトリを計画に加え、計画を回し続ける
    ndf queue --priority <数>                                     # 打った所のリポジトリのこのマシンでの優先（小さいほど先）を決めて加える
    ndf queue --status                                            # 計画の状態を結果 JSON で出す（何も進めない）
    ndf queue --ask "<要望>"                                       # 人の要望を送る（例「#123 を先に」「#45 はやらない」「#67 を承認する」）
    ndf queue --pause [--within <秒>]                              # 中断する。流している ndf run は工程の境目で止まる
    ndf queue --resume [--detach]                                 # 中断した所から続ける（マシンの再起動の後も同じ）
    ndf queue --leave                                             # 打った所のリポジトリを計画から外す

計画の SSOT は耐久ワークフロー（DBOS）の記録で、状態の保存先の `queue/` に 1 つ置く（マシンごとに 1 本。`plan`）。
計画を回すプロセスはマシンに 1 つで、番号を `runner.json` に残す。別のプロセスが回していれば始めず、打った所のリポジトリを
回っている周へメッセージで足す（`--resume` なら再開も伝える）。`--leave` は同じくメッセージで外す（#5917）。
`--priority` はリポジトリの優先を `priority.json` に書く。別の値を渡せば変わり、流している Issue を止めずに次の起動から効く（#5947）。
起点（`.ndf/release.json` の `queue`。`trigger`）に当たったときだけ AI に判断させ、Issue を閉じる・まとめる・追記する・
待ち行列を並べ替える・バージョンを出すをスクリプトが行い、スロットが空くたびに待ち行列の先頭から `ndf run` を流す。
`--detach` は `ndf run --detach` と同じく、専用の tmux のサーバーの中で動かしてすぐに戻る。
要望・中断・再開は回っている周へ DBOS のメッセージで届け、休んでいる計画を進める。
`--pause` の間は新しい判断と新しい `ndf run` を始めず、流している `ndf run` には工程の境目で止まる求めを書く。
`--within` の秒を過ぎたら、今の工程を捨てて止める（再開でその工程からやり直す）。状態の `metrics.state` は
`running`・`pausing`（止まるのを待つ Issue の数は `metrics.stopping`）・`paused` のどれか。
認証（gh・`claude auth status`・クラウド）が切れたリポジトリは、種類ごとに `kind` が `auth` の項目（`result` は `auth_stopped`）を出し、
理由と、計画を回している tmux の画面へ入る `attach` のコマンドを添える（#5895。`--detach` で回していなければ null）。
`metrics.repos` の `next_release` は次のバージョンを出す見込み（`plan.release_outlook`。判断の結果と理由）で、利用先の会話が読む（#5938）。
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
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.contracts import limits, result
from ndf.core import places
from ndf.core.plan.files import write_json
from ndf.domains.queue import account_usage, plan, priority
from ndf.domains.relay import account_registry
from ndf.domains.run import detach, flow, record, report

TOOL = cli.tool_of(__name__)
RUNNER = "runner.json"
# 起動中の計画の最初の周を待つ上限
START_LIMIT = "queue.start"
# 認証が切れて判断と新しい ndf run を止めている項目の result
AUTH_STOPPED = "auth_stopped"
# 状態の形のバージョン。項目を消すか意味を変えるときに上げ、足すだけなら上げない
STATE_FORMAT = 1


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="マシンに 1 本の並行開発計画を保ち、判断して ndf run を流し続ける")
    p.add_argument("--concurrency", type=int, help="マシン全体で同時に流す ndf run の数。省けば ndf run の工程の定義の concurrency")
    p.add_argument(
        "--priority",
        type=int,
        metavar="数",
        help="打った所のリポジトリの、このマシンでの優先（1 以上。小さいほど先に流す）。別の値を渡すと変わる",
    )
    p.add_argument("--account", metavar="名前", help="判断の AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ")
    p.add_argument("--detach", action="store_true", help="会話と分離した tmux のセッションの中で動かし、すぐに戻る")
    p.add_argument("--detached", metavar="マーカー", help=argparse.SUPPRESS)
    one = p.add_mutually_exclusive_group()
    one.add_argument("--status", action="store_true", help="何も進めず、計画の状態を出す")
    one.add_argument("--ask", metavar="要望", help="人の要望を送る。次の判断で反映する")
    one.add_argument("--pause", action="store_true", help="中断する。流している ndf run は工程の境目で止まる")
    one.add_argument("--resume", action="store_true", help="中断した所から続ける")
    one.add_argument("--leave", action="store_true", help="打った所のリポジトリを計画から外す。流している ndf run は終わるまで流す")
    p.add_argument("--within", type=float, metavar="秒", help="--pause の時間の上限。過ぎたら今の工程を捨てて止める")
    return p


def _check_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """一緒に渡せない引数を断る。"""
    if args.within is not None and not args.pause:
        parser.error("--within は --pause と一緒に渡す")
    if args.priority is not None:
        if args.priority < 1:
            parser.error("--priority は 1 以上の整数を渡す")
        if args.status or args.ask is not None or args.pause or args.leave:
            parser.error("--priority はリポジトリを計画へ加えるとき（--resume・--detach を含む）に渡す")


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
    return got if account_registry.proc_start(got["pid"]) == got.get("pid_start") else None


def _repo_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """1 つのリポジトリの計画の Issue と、人に問うているバージョンを出す判断の項目。"""
    items: list[dict[str, Any]] = []
    rows = [("running", n, None) for n in entry["running"]] + [("queued", n, None) for n in entry["queue"]]
    rows += (
        [("stuck", s["issue"], s["reason"]) for s in entry["stuck"]]
        + [("asking", a["issue"], a["question"]) for a in entry["asks"]]
        + [("verifying", v["issue"], v["reason"]) for v in entry["verifying"]]
    )  # 確かめ待ち: reason は残りの条件
    rows += [("locked", lk["issue"], f"他のマシン {lk['machine']} が流している") for lk in entry["locked"]]
    rows += [("repeated", r["cause"], f"同じ失敗（{r['kind']}）: {' '.join(f'#{n}' for n in r['issues'])}") for r in entry["repeated"]]
    rows += [("answered", a["issue"], "承認した" if a["approved"] else f"却下した: {a['reason']}") for a in entry[plan.ANSWERS]]
    items += [{"kind": "issue", "name": f"#{n}", "repo": main, "result": kind, "reason": why} for kind, n, why in rows]
    items += [  # 承認待ち: 承認の材料（`ndf run` の記録の approval）を添えて問う（#5918）
        {
            "kind": "issue",
            "name": f"#{a['issue']}",
            "repo": main,
            "result": "asking",
            "reason": a["question"],
            "approval": a["approval"],
        }
        for a in entry[plan.APPROVALS]
    ]
    if (ask := entry.get("release_ask")) is not None:
        scope = {k: ask[k] for k in ("since", "lines", "pulls")}
        items.append({"kind": "release", "name": ask["level"], "repo": main, "result": "asking", "reason": ask["question"], **scope})
    return items


def _show_state(folder: Path) -> int:
    found = plan.last_cycle(folder)
    state = found.data if found is not None and found.data else plan.initial()
    items: list[dict[str, Any]] = []
    repos: list[dict[str, Any]] = []
    stopping = 0
    ranks = priority.priorities(folder)
    for main, stored in state["repos"].items():
        entry = {**plan.new_entry(), **stored}  # 前の形の計画に、後から足した項目を補う
        repos.append({
            "repo": main, priority.RANK: ranks.get(main), "queue": entry["queue"], "running": entry["running"], "leaving": entry["leaving"],
            "next_release": plan.release_outlook(state, main),
        })  # fmt: skip
        records = {d["issue"]: d for d in report.issue_records(places.resolve("ndf-run", Path(main)), entry["running"])}
        stopping += sum(1 for n in entry["running"] if n in records and report.busy_elsewhere(records[n]))
        items += _repo_items(main, entry)
    runner = _live_runner(folder)
    attach = runner.get("attach") if runner is not None else None
    for main, stored in state["repos"].items():
        for kind, why in {**plan.new_entry(), **stored}["auth"].items():
            items.append({"kind": "auth", "name": kind, "repo": main, "result": AUTH_STOPPED, "reason": why, "attach": attach})
    pause = plan.paused(folder)
    phase = "running" if pause is None else "pausing" if stopping else "paused"
    metrics = {
        "status_version": STATE_FORMAT,
        "state": phase,
        "stopping": stopping if pause is not None else 0,
        "cycle": state["cycle"],
        "repos": repos,
        "runner": runner,
        "usd": state["usd"],
        "wishes": state["wishes"],
        "judgments": state["judgments"],
        "usage": state.get("usage"),
    }
    summary = f"計画の状態は {phase}。{len(items)} 件の Issue が計画にある"
    if (usage := state.get("usage")) is not None and usage["state"] == account_usage.LIMITED:
        summary += (
            f"。すべてのアカウントが上限なので、リセット（{usage[account_usage.RESETS] or '分からない時刻'}）まで新しい ndf run を始めない"
        )
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics))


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
    write_json(folder / plan.PAUSE, {"at": time.time(), "until": None if within is None else time.time() + within})
    sent = plan.send_message(folder, {"kind": "pause"}, tries=1)
    note = ""
    if sent is None:  # 求めはファイルに残るので、起動中でも待たない
        starting = _starting(folder)
        note = "（計画はまだ起動中なので、最初の周から効く）" if starting else "（回っている計画が無いので、次に回したときから効く）"
    return result.emit(result.result(TOOL, result.OK, f"中断を求めた{note}。止まりは ndf queue --status の metrics.state で読める"))


def _leave(folder: Path, main: Path) -> int:
    sent = _send_or_wait(folder, {"kind": plan.LEAVE, "repo": str(main)})
    if sent is None:
        return _report_unsent(folder, "外す")
    return result.emit(
        result.result(TOOL, result.OK, f"{main} を計画から外した。流している ndf run は終わるまで流す", metrics={"sent_to": sent})
    )


def _join(folder: Path, main: Path, other: dict[str, Any], resume: bool) -> int:
    """回っている計画へ、打った所のリポジトリを足す（再開なら再開も伝える）。"""
    if resume:
        plan.send_message(folder, {"kind": "resume"}, tries=1)
    sent = _send_or_wait(folder, {"kind": plan.JOIN, "repo": str(main)})
    if sent is None:
        return result.emit(
            result.stopped(
                TOOL, "precondition", f"別のプロセス（pid {other['pid']}・{other.get('host')}）は計画をまだ起動中で、周へ届かない"
            )
        )
    done = "再開し、" if resume else ""
    summary = f"{done}{main} を計画へ足した（計画は pid {other['pid']} が回している）"
    return result.emit(result.result(TOOL, result.OK, summary, metrics={"sent_to": sent}))


def _serve(args: argparse.Namespace, folder: Path, main: Path) -> int:
    """計画を回し続ける。別のプロセスが回していれば、打った所のリポジトリを足して（再開なら再開も伝えて）戻る。"""
    other = _live_runner(folder)
    if other is not None:
        return _join(folder, main, other, args.resume)
    pid = os.getpid()
    runner = {"pid": pid, "pid_start": account_registry.proc_start(pid), "host": socket.gethostname(), "attach": _attach_command(args)}
    write_json(folder / RUNNER, runner)
    # 外の口（GitHub・AI の依存）は、状態を読むだけの口では読まない
    world = importlib.import_module("ndf.domains.queue.world").World(
        args.concurrency or flow.load("prototype")["concurrency"], args.account
    )
    try:
        while True:
            plan.turn(folder, world, [str(main)])
    finally:
        (folder / RUNNER).unlink(missing_ok=True)


def _attach_command(args: argparse.Namespace) -> Optional[str]:
    """計画を回している tmux の画面へ入るコマンド（`--detach` のセッション）。`--detach` で回していなければ None。"""
    return detach.Session(Path(args.detached).stem, []).attach if args.detached else None


def _start_in_tmux(args: argparse.Namespace, argv: list[str], folder: Path, main: Path) -> int:
    missing = detach.tmux_missing(os.environ)
    if missing is not None:
        return result.emit(result.deps_missing(TOOL, missing))
    if _live_runner(folder) is not None:
        return _serve(args, folder, main)  # 回っている計画へリポジトリを足す（再開なら再開も伝える）
    rest = [a for a in argv if a not in ("--detach", "--resume")]
    got = detach.start_detached(rest, [], main, folder, os.environ, sub=TOOL)
    if got.session is None:
        return result.emit(result.stopped(TOOL, "precondition", got.detail))
    items = [{"kind": "session", "name": got.session.name, "result": "started", **got.session.fields()}]
    return result.emit(result.result(TOOL, result.OK, got.detail, items=items))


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
        return _show_state(folder)
    if args.ask is not None:
        return _send_wish(folder, main_dir, args.ask)
    if args.pause:
        return _request_pause(folder, args.within)
    if args.leave:
        return _leave(folder, main_dir)
    if args.priority is not None and args.detached is None:  # tmux の中の起動し直しで、後から変えた優先を戻さない
        priority.set_priority(folder, str(main_dir), args.priority)
    if args.resume:
        (folder / plan.PAUSE).unlink(missing_ok=True)
    return _start_in_tmux(args, argv, folder, main_dir) if args.detach else _serve(args, folder, main_dir)
