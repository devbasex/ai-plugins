"""リレーハブが名前つきのラッパーを起動する tmux の呼び出し。

ソケットは `ndf-lanes`（`-L`）に分け、利用者の tmux のセッションと混ぜない。セッションの名前はラッパーの名前で、
中で `bin/ndf relay run --name <名前>` を打つ。tmux の実行ファイルは `NDF_RELAY_TMUX`（無ければ PATH の tmux）。

環境の値はプロセスの引数に載せない（`ps` で読める）。`-e` で渡すのは環境変数の表で秘密でない名前だけで、
ほかはプロセスの環境として tmux へ渡す（初めて立てる tmux のサーバーはそれを引き継ぐ）。
"""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Sequence

from ndf.contracts import facts

SOCKET = "ndf-lanes"


def _target(name: str) -> str:
    """`-t` に渡すセッションの指定。先頭の `=` は名前の完全一致のマーカー（落とすと前方一致になり別のレーンに当たる）。"""
    return f"={name}"


class Done(NamedTuple):
    ok: bool
    detail: str


class Session(NamedTuple):
    """`Tmux.session` の結果。`known` が偽なら tmux の実行が失敗し、セッションの有無を確かめられなかった（`ident` は None）。
    `known` が真で `ident` が None なら、セッションが無いと確かめた。"""

    known: bool
    ident: Optional[str]


# セッションが無いと確かめられる tmux の失敗の文（名前のセッションが無い・ソケットのサーバーが無い）。ほかの失敗は確かめられなかったとする
ABSENT_MARKS = ("can't find session", "no server running", "error connecting to")


class Tmux:
    """`runner` は `subprocess.run` と同じ形の関数（テストで差し替える）。"""

    def __init__(self, environ: Mapping[str, str], timeout: float, runner: Any = subprocess.run):
        self.exe = environ.get("NDF_RELAY_TMUX") or "tmux"
        self.timeout = timeout
        self.runner = runner

    def _run(self, args: Sequence[str], env: Optional[Mapping[str, str]] = None) -> Done:
        extra = {"env": dict(env)} if env is not None else {}
        try:
            done = self.runner([self.exe, "-L", SOCKET, *args], capture_output=True, text=True, timeout=self.timeout, check=False, **extra)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Done(False, f"tmux を打てない: {exc}")
        detail = (done.stderr or done.stdout).strip()[-300:]
        return Done(done.returncode == 0, detail)

    def has(self, name: str) -> bool:
        return self._run(["has-session", "-t", _target(name)]).ok

    def start(self, name: str, cwd: Path, command: Sequence[str], env: Mapping[str, str]) -> Done:
        """名前つきのセッションを切り離して作る。秘密でない表の名前だけを `-e` で、残りはプロセスの環境で渡す。"""
        return self._run(new_session_args(name, cwd, command, env), env)

    def session(self, name: str) -> Session:
        """セッションの識別（tmux のセッション ID と作った時刻）。

        セッションを作り直すたびに変わるので、どのバージョンのハブが起動し直したかによらず、起動の入れ替わりを見分けられる（#4575 の決定 6）。
        セッションが無いと確かめた場合（`ABSENT_MARKS`）と、tmux を打てない・知らない失敗で確かめられなかった場合を分けて返す。
        両方を「無い」にすると、照会が続けて失敗したときに、再起動の前と後の識別子が同じになるためである。
        """
        done = self._run(["display-message", "-p", "-t", f"{_target(name)}:", "#{session_id} #{session_created}"])
        if done.ok and done.detail:
            return Session(True, done.detail)
        if not done.ok and any(mark in done.detail for mark in ABSENT_MARKS):
            return Session(True, None)
        return Session(False, None)

    def kill(self, name: str) -> Done:
        return self._run(["kill-session", "-t", _target(name)])

    def send(self, name: str, text: str) -> Done:
        """入力欄へ文字を送って Enter を押す（`-l` で文字どおりに送る）。"""
        sent = self._run(["send-keys", "-t", _target(name), "-l", text])
        return sent if not sent.ok else self._run(["send-keys", "-t", _target(name), "Enter"])


def new_session_args(name: str, cwd: Path, command: Sequence[str], env: Mapping[str, str]) -> list[str]:
    """`new-session` の引数。値を載せるのは環境変数の表で `secret` が偽の名前だけ。

    同じ呼び出しで、そのセッションのステータス行を消す（#3833）。tmux の既定は `status on` で、結び付いた利用者の
    画面の下に意味の無い行（`[t2] 0:python*`）が出て claude の画面が 1 行狭くなる。セッション単位の設定なので、
    利用者の設定とほかのセッションには響かない。`set-option` の `-t` はペインを指すため、末尾に `:` を付ける。
    """
    shown = set(facts.ids("env", secret=False))
    pairs = [arg for key, value in env.items() if key in shown for arg in ("-e", f"{key}={value}")]
    line = " ".join(shlex.quote(c) for c in command)
    return ["new-session", "-d", "-s", name, "-c", str(cwd), *pairs, line, ";", "set-option", "-t", f"{_target(name)}:", "status", "off"]
