"""`ndf supervisor --stop`: 計画を止め、スーパーバイザーと `--detach` の繰り返しを終わらせる（#6254）。

記録の DB を開いたままのプロセスを残さずに計画を止める口（DB の圧縮の前など。#6234）。人が `runner.json` の `attach` から
tmux のサーバーの名前を読んで閉じ、プロセスが終わったかを見る手順の代わりである。

1. `--pause` と同じ中断を求め、流している `ndf run` に工程の境目で止まる求めを書く（スーパーバイザーが居なくても届くよう、ここでも書く）
2. 止まるのを待つ。`--within` の秒を過ぎたら工程の境目を待たずに `ndf run` のプロセスと子を止め（緊急停止。#6425）、止まりを `run.stop` の秒まで待つ
3. `--detach` の tmux のセッション（繰り返し）を閉じ、スーパーバイザーが残れば SIGTERM を送って、終わるのを `run.stop` の秒まで待つ。
   繰り返しを先に閉じるのは、プロセスだけを止めると繰り返しが起動し直すためである（#5966）
4. 終わったら `runner.json` を消し、`--resume` と同じく中断の求めを消して再開のメッセージを最後の周へ残す。中断で止めた `ndf run` は
   記録の停止理由で見分けられるので、次の `ndf supervisor`（`--detach`）が `--resume` 無しで、休みの間隔を待たずに続きから流す
"""

from __future__ import annotations

import math
import os
import signal
import socket
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import result
from ndf.core import places
from ndf.core.durable_locks import RebuildNeeded
from ndf.domains.queue import pause, plan, runner, status
from ndf.domains.run import detach, halt


def end_pause(folder: Path) -> None:
    """中断の求めを消し、最後の周の休みを終わらせる。回すプロセスが無くても記録に残り、起動し直した周がすぐに読む（#5974）。"""
    (folder / pause.PAUSE).unlink(missing_ok=True)
    try:
        plan.send_message(folder, {"kind": "resume"}, tries=1)
    except RebuildNeeded:  # noqa: NDF401 ファイル: 休んでいる周が無い。次に回したときに、作り直し方を出して止まる（#8065）
        return


def _running_issues(folder: Path) -> dict[str, list[int]]:
    """最後の周の計画で、リポジトリごとに流している Issue の番号。計画の記録が壊れていれば読めないので、空とみなす。"""
    try:
        found = plan.last_cycle(folder)
    except RebuildNeeded as exc:  # 作り直す前に止められるよう、スーパーバイザーは止める（#8065）
        print(f"流している ndf run を止める求めを書けない: {exc}", file=sys.stderr, flush=True)
        return {}
    repos = found.data["repos"] if found is not None and found.data else {}
    return {main: list(entry["running"]) for main, entry in repos.items()}


def _busy(running: Mapping[str, list[int]]) -> int:
    """まだ動いている `ndf run` の数。"""
    return sum(status.stopping_runs(main, {"running": numbers}) for main, numbers in running.items())


def _hold_all(running: Mapping[str, list[int]], overdue: bool) -> None:
    for main, numbers in running.items():
        try:
            pause.hold_runs(places.resolve("ndf-run", Path(main)), numbers, overdue)
        except RebuildNeeded as exc:  # どのプロセスが流しているかを読めない。計画は止め、残った ndf run は --rebuild が知らせる（#8064）
            print(f"{main} の ndf run を緊急停止できない: {exc}", file=sys.stderr, flush=True)


def stop_runs(folder: Path, within: Optional[float]) -> bool:
    """中断を求めて、流している `ndf run` が止まるのを待つ。`within` の秒を過ぎて、止まっていないものの今の工程を捨てたか。"""
    pause.write_request(folder, within)
    running = _running_issues(folder)
    _hold_all(running, overdue=False)
    deadline = math.inf if within is None else time.monotonic() + within
    if halt.wait_until(lambda: _busy(running) == 0, deadline):
        return False
    _hold_all(running, overdue=True)
    halt.wait_until(lambda: _busy(running) == 0, halt.wait_end())
    return True


def _alive_sessions(folder: Path, environ: Mapping[str, str]) -> list[str]:
    """記録の保存先に残した、サーバーが動いている `--detach` のセッションの名前。"""
    marks = sorted((folder / detach.FOLDER).glob(f"{detach.PREFIX}*.json"))
    return [path.stem for path in marks if detach.server(environ, path.stem).has(path.stem)]


def end_runner(folder: Path, environ: Mapping[str, str]) -> tuple[Optional[dict[str, Any]], list[str]]:
    """`--detach` の繰り返しを閉じ、スーパーバイザーを終わらせる。残ったプロセスの記録（無ければ None）と、残ったセッションの名前を返す。"""
    for name in _alive_sessions(folder, environ):
        detach.server(environ, name).kill(name)
    left = runner.live_runner(folder)
    if left is not None and left.get("host") == socket.gethostname():  # --detach で回していないか、繰り返しを閉じても残った
        try:
            os.kill(int(left["pid"]), signal.SIGTERM)
        except ProcessLookupError:  # noqa: S110 外部コマンド: 読んだ後に終わった
            pass
        halt.wait_until(lambda: runner.live_runner(folder) is None, halt.wait_end())
        left = runner.live_runner(folder)
    sessions = _alive_sessions(folder, environ)
    for path in (folder / detach.FOLDER).glob(f"{detach.PREFIX}*.json"):
        if path.stem not in sessions:
            path.unlink(missing_ok=True)
    if left is None:
        (folder / runner.RUNNER).unlink(missing_ok=True)
    return left, sessions


def stop_result(tool: str, folder: Path, within: Optional[float], environ: Mapping[str, str]) -> dict[str, Any]:
    """計画を止めた結果 JSON。`metrics` の `runner`（残ったプロセス）と `loops`（残った繰り返し）が空なら止まった。"""
    forced = stop_runs(folder, within)
    left, sessions = end_runner(folder, environ)
    metrics = {"runner": left, "loops": sessions, "forced": forced}
    if left is not None or sessions:
        where = f"pid {left['pid']}・{left.get('host')}" if left is not None else "、".join(sessions)
        why = f"スーパーバイザーか繰り返し（{where}）が終わらない。中断の求めは残したので、新しい判断と ndf run は始めない"
        return result.stopped(tool, "precondition", why, metrics=metrics)
    end_pause(folder)  # 次の ndf supervisor が --resume 無しで続きから回す
    said = "計画を止めた。スーパーバイザーと --detach の繰り返しは残っていない。ndf supervisor（--detach）で続きから回る"
    if forced:
        said += "。--within の秒を過ぎたので、止まっていなかった ndf run は工程の境目を待たずに止めた（緊急停止）"
    return result.result(tool, result.OK, said, metrics=metrics)
