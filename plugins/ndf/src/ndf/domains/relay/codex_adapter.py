"""Codex の対話 CLI を relay の起動・端末・停止の契約につなぐ。"""

from __future__ import annotations

import os
import select
import signal
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import BinaryIO

from ptyprocess import PtyProcess

from ndf.adapters import cli_floor
from ndf.contracts import facts, limits
from ndf.domains.relay import registry, session_env, stop_signal, wrapper, wrapper_winsize
from ndf.domains.relay.wrapper_admit import open_wrapper
from ndf.domains.relay.wrapper_launch import STOP_REASON, Ended

RUNTIME = "codex"
EXECUTABLE = str(facts.value("runtimes", RUNTIME, "executable"))


def environment(environ: Mapping[str, str], _state_dir: Path) -> dict[str, str]:
    """外側のセッションが持つ Claude 用の中継シグナルと会話 ID を外す。"""
    env = session_env.tool_env(environ)
    for key in ("NDF_RELAY_DIR", "NDF_RELAY_LAUNCH", "NDF_RELAY_SESSION", "NDF_RELAY_REWAKE", "CODEX_THREAD_ID"):
        env.pop(key, None)
    return env


def preflight(env: Mapping[str, str], cwd: Path) -> str | None:
    """利用者が選んだ作業ディレクトリと PATH で Codex CLI が起動できることを確かめる。"""
    if cli_floor.locate(EXECUTABLE, env, cwd) is None:
        return f"Codex CLI（{EXECUTABLE}）が PATH に無い"
    try:
        cli_floor.require(RUNTIME, EXECUTABLE, env, cwd)
    except cli_floor.TooOld as exc:
        return str(exc)
    return None


def argv(args: Sequence[str], prompt: str | None) -> list[str]:
    """Codex 自身にサブコマンドと引数を渡す。--prompt の値はオプションとして解釈させない。"""
    return [EXECUTABLE, *args, *(("--", prompt) if prompt else ())]


def run(
    state_dir: Path,
    name: str,
    version: str,
    cwd: Path,
    environ: Mapping[str, str],
    command: list[str],
    stdin_fd: int,
    out: BinaryIO,
) -> Ended:
    directory = registry.wrapper_dir(state_dir, name)

    def write_state(state: str, reason: str) -> None:
        registry.write_state(
            directory,
            {"name": name, "version": version, "runtime": RUNTIME, "pid": os.getpid(), "cwd": str(cwd), "state": state, "reason": reason},
        )

    with open_wrapper(state_dir, name, version, environ, write_state) as refused:
        if refused is not None:
            return refused
        env = environment(environ, state_dir)
        why = preflight(env, cwd)
        if why is not None:
            ended = Ended("precondition", why)
        else:
            ended = _session(command, env, cwd, directory, stdin_fd, out, write_state)
        write_state("stopped", ended.reason)
        return ended


def _session(
    command: list[str],
    env: Mapping[str, str],
    cwd: Path,
    directory: Path,
    stdin_fd: int,
    out: BinaryIO,
    write_state: Callable[[str, str], None],
) -> Ended:
    interrupted: int | None = None

    def interrupt(signum: int, _frame: object) -> None:
        nonlocal interrupted
        interrupted = signum

    handlers = {signum: signal.signal(signum, interrupt) for signum in (signal.SIGHUP, signal.SIGTERM)}
    child = None
    try:
        if stop_signal.has_stop(directory):
            stop_signal.drop_stop(directory)
            return Ended("", STOP_REASON)
        child = wrapper.spawn_pty(command, env, cwd)
        wrapper_winsize.fit(child)
        write_state("running", "Codex のセッションを起動した")
        tick = limits.value("relay.tick", "interval")
        with wrapper_winsize.following(lambda: child):
            while interrupted is None and not stop_signal.has_stop(directory):
                if not _forward(child, stdin_fd, out, tick):
                    break
        child.close(force=True)
    except OSError as exc:
        return Ended("precondition", f"Codex の端末を開くか閉じるときに失敗した（{exc}）")
    finally:
        try:
            if child is not None and not child.closed:
                child.close(force=True)
        finally:
            for signum, handler in handlers.items():
                signal.signal(signum, handler)
    if stop_signal.has_stop(directory):
        stop_signal.drop_stop(directory)
        return Ended("", STOP_REASON)
    if interrupted is not None:
        return Ended("", f"Codex の端末をシグナル {interrupted} で閉じた", 128 + interrupted)
    code = wrapper.exit_code(child)
    if code == 0:
        return Ended("", "Codex のセッションを終了した")
    return Ended("precondition", f"Codex が終了コード {code} で終了した", code)


def _forward(child: PtyProcess, stdin_fd: int, out: BinaryIO, tick: float) -> bool:
    """端末の入出力を 1 回同期する。子の擬似端末が閉じていれば偽。"""
    ready, _, _ = select.select([child.fd, stdin_fd], [], [], tick)
    if child.fd in ready:
        try:
            data = child.read(wrapper.READ_SIZE)
        except EOFError:
            return False
        out.write(data)
        out.flush()
    if stdin_fd in ready:
        data = os.read(stdin_fd, wrapper.READ_SIZE)
        if not data:
            return False
        child.write(data)
    return True
