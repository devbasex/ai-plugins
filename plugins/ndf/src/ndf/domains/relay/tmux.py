"""リレーハブが名前つきのラッパーを起動する tmux の呼び出し。

ソケットは `ndf-lanes`（`-L`）に分け、利用者の tmux のセッションと混ぜない。セッションの名前はラッパーの名前で、
中で `bin/ndf relay run --name <名前>` を打つ。tmux の実行ファイルは `NDF_RELAY_TMUX`（無ければ PATH の tmux）。

環境の値はプロセスの引数に載せない（`ps` で読める）。`-e` で渡すのは環境変数の表で秘密でなく `tmux_arg` が偽でない
名前だけで、ほかはプロセスの環境として tmux へ渡す（初めて立てる tmux のサーバーはそれを引き継ぐ）。
"""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Sequence

from ndf.contracts import facts

SOCKET = "ndf-lanes"
# 読む画面の文字の上限
SCREEN_TAIL = 4000


def _target(name: str) -> str:
    """`-t` に渡すセッションの指定。先頭の `=` は名前の完全一致のマーカー（落とすと前方一致になり別のレーンに当たる）。"""
    return f"={name}"


def _pane(name: str) -> str:
    """`-t` に渡すペインの指定。末尾に `:` が無いと、tmux 3.3a は `=<名前>` をペインの名前と読んで「can't find pane」で断る（#7810）。"""
    return f"{_target(name)}:"


def pasted(text: str) -> str:
    """`text` を、端末の貼り付けの括り（bracketed paste）で 1 つの入力にした文字列。後ろに続く Enter を文字と分ける。"""
    return f"\x1b[200~{text}\x1b[201~"


class Done(NamedTuple):
    ok: bool
    detail: str


class Tmux:
    """`runner` は `subprocess.run` と同じ形の関数（テストで差し替える）。`socket` は `-L` のソケットの名前（`ndf run --detach` は打つごとに別の名前）。"""

    def __init__(self, environ: Mapping[str, str], timeout: float, runner: Any = subprocess.run, socket: str = SOCKET):
        self.exe = environ.get("NDF_RELAY_TMUX") or "tmux"
        self.timeout = timeout
        self.runner = runner
        self.socket = socket

    def _run(self, args: Sequence[str], env: Optional[Mapping[str, str]] = None, tail: int = 300) -> Done:
        extra = {"env": dict(env)} if env is not None else {}
        try:
            done = self.runner(
                [self.exe, "-L", self.socket, *args], capture_output=True, text=True, timeout=self.timeout, check=False, **extra
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Done(False, f"tmux を打てない: {exc}")
        detail = (done.stderr or done.stdout).strip()[-tail:]
        return Done(done.returncode == 0, detail)

    def has(self, name: str) -> bool:
        return self._run(["has-session", "-t", _target(name)]).ok

    def start(self, name: str, cwd: Path, command: Sequence[str], env: Mapping[str, str]) -> Done:
        """名前つきのセッションを切り離して作る。引数に載せてよい表の名前だけを `-e` で、残りはプロセスの環境で渡す。"""
        return self._run(new_session_args(name, cwd, command, env), env)

    def kill(self, name: str) -> Done:
        return self._run(["kill-session", "-t", _target(name)])

    def send(self, name: str, text: str) -> Done:
        """入力欄へ文字を送って Enter を押す（`-l` で文字どおりに送る）。

        文字は貼り付けの括りで送る。括らないと、受ける側が忙しくて文字と Enter を 1 回で読んだとき、Claude は全体を
        貼り付けと見なし、Enter を送信でなく改行として入力欄に残す（#7893）。"""
        sent = self._run(["send-keys", "-t", _pane(name), "-l", pasted(text)])
        return sent if not sent.ok else self._run(["send-keys", "-t", _pane(name), "Enter"])

    def press(self, name: str, key: str) -> Done:
        """キー `key`（`Escape` など tmux のキーの名前）を 1 回押す。"""
        return self._run(["send-keys", "-t", _pane(name), key])

    def screen(self, name: str) -> Done:
        """今の画面の文字（`detail`。末尾の `SCREEN_TAIL` 文字まで）。"""
        return self._run(["capture-pane", "-p", "-t", _pane(name)], tail=SCREEN_TAIL)


def new_session_args(name: str, cwd: Path, command: Sequence[str], env: Mapping[str, str]) -> list[str]:
    """`new-session` の引数。値を載せるのは環境変数の表で `secret` が偽で、`tmux_arg` が偽でない名前だけ。

    同じ呼び出しで、そのセッションのステータス行を消す（#3833）。tmux の既定は `status on` で、結び付いた利用者の
    画面の下に意味の無い行（`[t2] 0:python*`）が出て claude の画面が 1 行狭くなる。セッション単位の設定なので、
    利用者の設定とほかのセッションには響かない。`set-option` の `-t` はペインを指すため、末尾に `:` を付ける。
    """
    shown = set(facts.ids("env", secret=False)) - set(facts.ids("env", tmux_arg=False))
    pairs = [arg for key, value in env.items() if key in shown for arg in ("-e", f"{key}={value}")]
    line = " ".join(shlex.quote(c) for c in command)
    return ["new-session", "-d", "-s", name, "-c", str(cwd), *pairs, line, ";", "set-option", "-t", _pane(name), "status", "off"]
