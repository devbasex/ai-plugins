"""送信待ち（docs/ndf/detail/hooks.md の「決めたことと理由」）。

hook のエントリポイントは通信しない。通知は 1 件を 1 ファイルとして `<状態の保存先>/hooks/outbox/<送信先>/` へ一時の名前で書いて
名前を変え（`enqueue`）、NDF 自身の送り手（`ndf.domains.hooks.sender`）を切り離して起動する（`kick`）。
送り手が走っていれば起動しない。どちらも待たない。投稿キュー（Pull Request へのコメントの投稿）とは別である。

- 送信待ちは送信先（Slack の接続とチャンネル）ごとの保存先に分ける。保存先の名前は送信先の sha256 の先頭で、
  秘密そのものは書かない。別のプロジェクトの接続で起動した送り手は、ほかの送信先の通知を読まない
- 送り手は保存先の錠（`lock_path`）の排他を取ってから送り、取れなければ送らずに終わる。`kick` は錠が
  持たれていれば起動しない。送り手は錠を離した後に一覧を読み直し、残りがあれば取り直して送る
- 通知は質問の本文と作業のパスを持つので、保存先は所有者だけが開ける権限（0700）、ファイルは作る時から
  所有者だけが読める権限（0600）にする
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional

from filelock import lock_descriptor, unlock_descriptor

from ndf.core import settings
from ndf.domains.hooks import tables

SENDER_MODULE = "ndf.domains.hooks.sender"


def lenient_notify_env(env: Mapping[str, str], cwd: Optional[str]) -> Mapping[str, str]:
    """`env` に、`cwd` から見た設定の宛て先とメンション（`notify.*`。#6247）を環境変数の名前で重ねた写し。

    送り手は、`kick` が渡すこの写しから宛て先を読む。hook は設定が読めなくても止めない決まりなので、読めなければ `env` のまま返す。"""
    try:
        return settings.notify_env(Path(cwd) if cwd else None, env)
    except settings.SettingsError:
        return env


def notify_configured(env: Mapping[str, str]) -> bool:
    """通知先がそろっているか（`SLACK_BOT_TOKEN` と `SLACK_CHANNEL_ID`）。"""
    return bool(env.get("SLACK_BOT_TOKEN") and env.get("SLACK_CHANNEL_ID"))


def outbox_dir(state_dir: Path, env: Mapping[str, str]) -> Path:
    """送信先（`SLACK_BOT_TOKEN` と `SLACK_CHANNEL_ID`）ごとの送信待ちの保存先。"""
    dest = f"{env.get('SLACK_BOT_TOKEN', '')}\n{env.get('SLACK_CHANNEL_ID', '')}"  # noqa: NDF502 利用者の入力: 未設定の送信先は空として名前を作る
    return tables.hooks_dir(state_dir) / "outbox" / hashlib.sha256(dest.encode("utf-8")).hexdigest()[:16]


def enqueue(state_dir: Path, kind: str, payload: dict[str, Any], env: Mapping[str, str]) -> Path:
    """通知を 1 件、送信先の保存先へ書き、置いたパスを返す。"""
    box = outbox_dir(state_dir, env)
    _private_dir(box)
    name = f"{time.time_ns()}-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
    tmp = box / f".{name}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": kind, "payload": payload}, ensure_ascii=False))
    final = box / name
    os.replace(tmp, final)
    return final


def notify(state_dir: Path, kind: str, payload: dict[str, Any], env: Mapping[str, str]) -> bool:
    """知らせの送り先があれば、通知を送信待ちへ書いて送り手を起動する。書いたら真。送り先は `payload` の `cwd` から見た設定も読む。"""
    env = lenient_notify_env(env, payload.get("cwd"))
    if not notify_configured(env):
        return False
    enqueue(state_dir, kind, payload, env)
    kick(state_dir, env)
    return True


def _private_dir(box: Path) -> None:
    """送信先の保存先を所有者だけが開ける権限（0700）で用意する（umask によらず、前からあった保存先も直す）。"""
    box.parent.mkdir(parents=True, exist_ok=True)
    box.mkdir(mode=0o700, exist_ok=True)
    os.chmod(box, 0o700)


def lock_path(box: Path) -> Path:
    """送信先の保存先の送り手の錠のファイル。"""
    return box / ".sender.lock"


def try_lock(box: Path) -> Optional[int]:
    """送り手の錠を待たずに取る。取れたら fd、持たれていれば None。"""
    _private_dir(box)
    fd = os.open(lock_path(box), os.O_RDWR | os.O_CREAT, 0o600)
    if not lock_descriptor(fd, blocking=False):
        os.close(fd)
        return None
    return fd


def release(fd: int) -> None:
    unlock_descriptor(fd)
    os.close(fd)


def sender_alive(box: Path) -> bool:
    """送り手が保存先の錠を持っているか。"""
    fd = try_lock(box)
    if fd is None:
        return True
    release(fd)
    return False


def kick(state_dir: Path, env: Mapping[str, str]) -> bool:
    """送信先の送り手を切り離して起動する。走っていれば起動しない。起動したら真。"""
    if sender_alive(outbox_dir(state_dir, env)):
        return False
    start_module(SENDER_MODULE, str(state_dir), env, tables.PLUGIN_ROOT)
    return True


def start_module(module: str, arg: str, env: Mapping[str, str], cwd: Optional[Path] = None) -> None:
    """NDF のモジュール `module` の `main([arg])` を切り離して起動する（待たない）。`cwd` を省けば今の作業ディレクトリのまま。"""
    subprocess.Popen(
        [sys.executable, "-P", "-c", f"import sys; from {module} import main; sys.exit(main(sys.argv[1:]))", arg],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env={**env, "PYTHONPATH": str(tables.PLUGIN_ROOT / "src")},
        cwd=cwd,
    )
