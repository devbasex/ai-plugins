"""サブコマンド `ndf local-env`: 所有PC の中のローカル検証環境（#7356）。

    ndf local-env up       # 環境定義とコードを今の作業場所のものにして立ち上げる
    ndf local-env status   # 状態・URL・メモリ・ストレージを読む
    ndf local-env open     # 開く URL を出す
    ndf local-env stop     # 止める（データは残る）
    ndf local-env remove   # データまで消す（元に戻せない）

`nd-app`（nd-factory）があれば同じ操作をそちらへ渡し、無ければ本人の Docker で動かす。metrics は `nd-app status --json` と
同じ形で、形は contracts/schemas/io/local-env.result.schema.json にある。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.adapters.git import GitError
from ndf.contracts import result
from ndf.domains.local_env import LocalEnvError, engine, nd_app, state
from ndf.domains.worktree import container

TOOL = cli.tool_of(__name__)
Change = Callable[[engine.Env], None]
_SAID = {
    state.RUNNING: "動作中",
    state.PREPARING: "準備中",
    state.STOPPED: "停止中",
    state.FAILED: "起動できない（docker logs で出力を見る）",
}


def _parser() -> argparse.ArgumentParser:
    """操作の名前は `nd-app` と同じにする。`change` は本人の Docker で環境を変える関数で、読むだけの操作には無い。"""
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="所有PC の中のローカル検証環境")
    p.set_defaults(change=None, gone=False)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("up", help="環境定義とコードを今の作業場所のものにして立ち上げる").set_defaults(change=engine.bring_up)
    sub.add_parser("status", help="状態・URL・メモリ・ストレージを読む")
    sub.add_parser("open", help="開く URL を出す（動いていなければ止まる）")
    sub.add_parser("stop", help="止める（データは残る）").set_defaults(change=engine.stop_env)
    sub.add_parser("remove", help="データまで消す（元に戻せない）").set_defaults(change=engine.remove_env, gone=True)
    return p


def _operate(operation: str, change: Optional[Change], cwd: Path) -> Callable[[], dict[str, Any]]:
    """操作を行い、終わった後の状態を読む関数を返す。"""
    if nd_app.has_nd_app():
        if operation != "status":
            nd_app.run(operation, cwd)
        return lambda: nd_app.nd_status(cwd)
    env = engine.find_env(cwd, container.Shell.from_env())
    if change is not None:
        change(env)
    return lambda: engine.env_status(env)


def _state_line(got: Mapping[str, Any]) -> str:
    url = got["urls"]["local"]
    return f"ローカル検証環境 {got['name']}: {_SAID[got['state']]}" + (f"。{url} を開く" if url else "")


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        read = _operate(args.command, args.change, Path.cwd())
        if args.gone:
            return result.emit(result.result(TOOL, result.OK, "ローカル検証環境を、データまで消した"))
        got = read()
        if args.command == "open" and got["state"] != state.RUNNING:
            raise LocalEnvError("precondition", f"動いていない（{got['state']}）。先に ndf {TOOL} up を打つ")
    except LocalEnvError as exc:
        return result.emit(result.stopped(TOOL, exc.kind, exc.detail))
    except GitError as exc:
        return result.emit(result.stopped(TOOL, "precondition", f"git のリポジトリの中で打つ: {exc}"))
    return result.emit(result.result(TOOL, result.OK, _state_line(got), metrics=got))
