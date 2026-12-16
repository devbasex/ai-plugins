"""本物の tmux の中で中継のラッパー（`ndf relay run`）を動かすテストの世界（#6329）。

子の claude は既定で偽物（`fake_claude.py`）で、CI で毎回流す。環境変数 `NDF_RELAY_TEST_CLAUDE=real` を付けて流すと、
PATH の本物の claude を、テストを流す人の設定（`HOME`・`CLAUDE_CONFIG_DIR`・アカウントの登録）のまま動かす（手元だけで流す。
本物の claude は応答ごとに費用がかかり、ログインが必要）。本物では、作業ディレクトリをテストを流したディレクトリにする
（信頼していない新しいディレクトリでは claude がフォルダーの信頼を尋ねて止まりうる）。

テストが見るのは、ラッパーの状態（`wrapper.json`）・記録（`log.jsonl`）と、会話の記録の利用者の入力だけで、偽物と本物で同じ
ものを読む。tmux のサーバーはテストごとに `/tmp` の一時のディレクトリ（`TMUX_TMPDIR`）に立て、利用者の tmux と混ぜない。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf import identity
from ndf.domains.relay import registry, tmux

REAL_ENV = "NDF_RELAY_TEST_CLAUDE"
PLUGIN_ROOT = Path(__file__).resolve().parents[2]
FAKE = Path(__file__).with_name("fake_claude.py")
SOCKET = "ndf-relay-test"
# 本物で使う、テストを流す人の設定（conftest の隔離の前に読む）
_ORIGINAL = dict(os.environ)
_DROPPED = ("TMUX", "NDF_", "CLAUDECODE", "CLAUDE_CODE_")
_REAL_KEYS = ("HOME", "CLAUDE_CONFIG_DIR", "NDF_ACCOUNTS_DIR", "NDF_SHARED_CONFIG_DIR", "XDG_CONFIG_HOME")
# 待ちの上限の秒。静かな時間（`relay.quiet`）と見回りの間隔を含めて足りる長さ
WAIT = 90.0


def real() -> bool:
    return _ORIGINAL.get(REAL_ENV) == "real"


def wait_for(check: Callable[[], Any], seconds: float = WAIT) -> Any:
    """`check` が真の値を返すまで待ってその値を返す。上限を過ぎたら落とす。"""
    end = time.monotonic() + seconds
    while True:
        got = check()
        if got:
            return got
        assert time.monotonic() < end, "待ちの上限を超えた"
        time.sleep(0.2)


class RelayWorld:
    """一時のディレクトリの中の tmux のサーバー 1 つと、その中のラッパー。"""

    def __init__(self, root: Path):
        self.root = root
        # tmux のソケットのパスは 108 バイトまでなので、短いディレクトリに置く
        self.sockets = Path(tempfile.mkdtemp(prefix="ndf-tmux-", dir="/tmp"))
        self.state_dir = identity.state_dir_in(os.environ)
        self.cwd = Path.cwd() if real() else root / "work"
        self.cwd.mkdir(parents=True, exist_ok=True)
        self.env = self._env()
        self.tmux = tmux.Tmux(self.env, 30.0, runner=self._run, socket=SOCKET)

    def _run(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        """tmux の呼び出しのどれにも、このサーバーのソケットの保存先（`TMUX_TMPDIR`）を持つ環境を渡す。"""
        kwargs.setdefault("env", self.env)
        return subprocess.run(argv, **kwargs)

    def _env(self) -> dict[str, str]:
        # テストを流した会話（中継の子かもしれない）の値を子へ持ち込まない
        env = {k: v for k, v in os.environ.items() if not k.startswith(_DROPPED)}
        env.update({"TMUX_TMPDIR": str(self.sockets), "PYTHONPATH": str(PLUGIN_ROOT / "src")})
        if real():
            for key in _REAL_KEYS:
                env.pop(key, None)
                if key in _ORIGINAL:
                    env[key] = _ORIGINAL[key]
            return env
        bin_dir = self.root / "fake-bin"
        bin_dir.mkdir()
        exe = bin_dir / "claude"
        exe.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(FAKE))} "$@"\n')
        exe.chmod(0o755)
        env.update({"PATH": f"{bin_dir}{os.pathsep}{env.get('PATH', '')}", "HOME": str(self.root / "home")})
        env["NDF_ACCOUNTS_DIR"] = str(self.root / "accounts")
        return env

    def start(self, session: str, args: list[str], extra: Optional[Mapping[str, str]] = None) -> None:
        """tmux のセッション `session` の中で `ndf relay run <args>` を打つ。`extra` はそのコマンドだけに付ける環境変数。"""
        pairs = [f"{k}={v}" for k, v in (extra or {}).items()]
        command = ["env", *pairs, sys.executable, "-m", "ndf", "relay", "run", *args]
        done = self.tmux.start(session, self.cwd, command, self.env)
        assert done.ok, done.detail

    def kill_session(self, session: str) -> None:
        """tmux のセッションを閉じる（ラッパーを端末ごと落とす）。"""
        done = self.tmux.kill(session)
        assert done.ok, done.detail
        wait_for(lambda: not self.tmux.has(session))

    def close(self) -> None:
        self.tmux._run(["kill-server"])
        shutil.rmtree(self.sockets, ignore_errors=True)

    def names(self) -> list[str]:
        """状態ディレクトリのあるラッパーの名前。"""
        found = registry.wrapper_dir(self.state_dir, "x").parent
        return sorted(p.name for p in found.iterdir()) if found.is_dir() else []

    def state(self, name: str) -> dict[str, Any]:
        return registry.read_state(registry.wrapper_dir(self.state_dir, name)) or {}

    def running(self, name: str, **expected: Any) -> dict[str, Any]:
        """子が動いている状態（`expected` の値も合う）になるまで待って、その状態を返す。"""

        def ready() -> Optional[dict[str, Any]]:
            got = self.state(name)
            match = got.get("child_pid") and all(got.get(k) == v for k, v in expected.items())
            return got if match and _alive(got["child_pid"]) else None

        return wait_for(ready)

    def sections(self, name: str, count: int) -> list[tuple[str, bool]]:
        """起動した子ごとの（会話の ID, `--resume` で続けたか）。`count` 件以上になるまで待つ。

        ラッパーは状態（`wrapper.json`）を書いた後に記録（`log.jsonl`）を足すので、`running` が返った時点では行がまだ無いことがある。
        """
        path = registry.wrapper_dir(self.state_dir, name) / registry.LOG_FILE

        def enough() -> Optional[list[tuple[str, bool]]]:
            # 書きかけの行は改行がまだ無いので、改行で終わる行だけを読む
            lines = path.read_text(encoding="utf-8").split("\n")[:-1] if path.exists() else []
            got = [(r["session_id"], r["resume"]) for r in map(json.loads, lines) if r.get("kind") == "section"]
            return got if len(got) >= count else None

        return wait_for(enough)

    def prompts(self, state: Mapping[str, Any]) -> list[str]:
        """状態が指す会話の記録の、利用者の入力の本文。"""
        path = Path(state["transcript"])
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [_text(r["message"]["content"]) for r in rows if r.get("type") == "user" and isinstance(r.get("message"), dict)]


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content if isinstance(part, dict)) if isinstance(content, list) else ""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
