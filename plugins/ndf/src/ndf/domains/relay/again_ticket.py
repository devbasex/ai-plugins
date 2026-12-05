"""次の会話への切り替えで止まった打ち直し（`NDF_RELAY_AGAIN=new:<ID>`）の引継ぎ文の預かり（#5250）。

なぜ預けるか: 切り替えの途中で大きな版上げに止まると、利用者は端末や会話の記録から `ndf-next` のブロックを探して貼るまで続けられない
（MVV の Value 1）。止まるラッパーはブロックを預け、預かりの ID（UUID）を打ち直しの値に入れる。打ち直した `ndf relay run` は
ID で預かりを受け取り、止まる前と同じ送り先（登録の名前と世代が同じ）で起動できたときだけ、ブロックを最初の入力として送る。

保存先は `<状態の保存先>/relay/again/<ID>/` で、ID から直接引く（ほかの預かりを読まない）。中身は寿命の違う 2 つのファイルに分ける。

- `block.json`（0600）: 本文と止まる前の送り先（`target`: 登録の名前と世代。既定のログインなど確かめられない送り先は null）。
  送れたら消す。送らなかった本文は利用者が貼るために残す
- `claim.json`（0600）: 受け取りの記録（`taken_by`・`pid`・`started`）。同じ値を打ち直しても会話を 2 つ開かない（Value 3）。
  受け取った起動が子を起動しないまま終わっていれば（`started` が偽で `pid` が居ない）取り直せる。役目を終えた記録
  （起動済みで本文が無い）は、`relay.again-keep` を過ぎたら次に預けるときに消す（Value 6）

形はメジャーバージョンをまたいで読む（環境変数 `NDF_RELAY_AGAIN` と同じ約束。コントラクト `ndf-files.json` の列 `across_major`）。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, NamedTuple, Optional, Union

import psutil

from ndf.contracts import limits
from ndf.core import places
from ndf.domains.relay import signals

BLOCK_FILE = "block.json"
CLAIM_FILE = "claim.json"
_LOCK = "claim.lock"
_MODE = 0o600


class Deposit(NamedTuple):
    """受け取った預かり。`target` は止まる前の送り先（登録の名前と世代。確かめられない送り先は None）。"""

    ticket: str
    directory: Path
    block: str
    target: Optional[tuple[str, str]]

    @property
    def path(self) -> Path:
        return self.directory / BLOCK_FILE


class Taken(NamedTuple):
    """受け取り済みか受け取り中の預かり。`by` は受け取った起動のラッパーの名前。"""

    by: str


MISSING, BUSY = "missing", "busy"  # `take` の返り: 預かりが無い・錠を取れない


def root(state_dir: Path) -> Path:
    return state_dir / places.relpath("relay-again")


def _dir(state_dir: Path, ticket: str) -> Path:
    return root(state_dir) / ticket


def _write(path: Path, data: dict[str, Any]) -> None:
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    signals.replace_text(path, json.dumps(data, ensure_ascii=False), _MODE)


def _read(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 無い・読めない記録は無いとして扱い、取り直す
        return None
    return data if isinstance(data, dict) else None


def deposit(state_dir: Path, ticket: str, block: str, target: Optional[tuple[str, str]]) -> Path:
    """ID `ticket` で本文を預け、本文のファイルを返す。書けなければ `OSError`。先に役目を終えた預かりを片付ける。"""
    prune(state_dir, time.time())
    path = _dir(state_dir, ticket) / BLOCK_FILE
    _write(path, {"ticket": ticket, "block": block, "target": list(target) if target else None})
    return path


def _alive(pid: Any) -> bool:
    """受け取った起動のプロセスが居るか（psutil で確かめる）。"""
    return isinstance(pid, int) and pid > 0 and psutil.pid_exists(pid)


def _target(data: dict[str, Any]) -> Optional[tuple[str, str]]:
    got = data.get("target")
    ok = isinstance(got, list) and len(got) == 2 and all(isinstance(v, str) and v for v in got)
    return (got[0], got[1]) if ok else None


def claim(state_dir: Path, ticket: str, name: str) -> Union[Deposit, Taken, str]:
    """ID の預かりを起動のラッパーの名前 `name` で受け取る。

    返りは、受け取った `Deposit`、受け取り済みか受け取り中の `Taken`、本文が無い `MISSING`、錠を取れない `BUSY`。
    `MISSING` でも受け取りを書くので、同じ値の打ち直しは `Taken` になる（会話を 2 つ開かない）。
    """
    d = _dir(state_dir, ticket)
    os.makedirs(d, mode=0o700, exist_ok=True)
    with signals.held(d / _LOCK, limits.seconds("relay.signal-lock")) as got:
        if not got:
            return BUSY
        held = _read(d / CLAIM_FILE)
        if held is not None and held.get("taken_by") and (held.get("started") or _alive(held.get("pid"))):
            return Taken(str(held["taken_by"]))
        _write(d / CLAIM_FILE, {"ticket": ticket, "taken_by": name, "pid": os.getpid(), "started": False})
        data = _read(d / BLOCK_FILE)
    if data is None or not isinstance(data.get("block"), str):
        return MISSING
    return Deposit(ticket, d, data["block"], _target(data))


def mark_started(state_dir: Path, ticket: str, sent: bool) -> None:
    """受け取った起動が子を起動した。受け取りを起動済みにし、本文を送れたら本文を消す（送らなかった本文は貼るために残す）。"""
    d = _dir(state_dir, ticket)
    held = _read(d / CLAIM_FILE)
    _write(d / CLAIM_FILE, {**(held if held is not None else {}), "ticket": ticket, "started": True})
    if sent:
        (d / BLOCK_FILE).unlink(missing_ok=True)


def release(state_dir: Path, ticket: str) -> None:
    """子を起動できずに終わった起動の受け取りを外す（同じ値で打ち直せるように）。起動済みなら外さない。"""
    d = _dir(state_dir, ticket)
    with signals.held(d / _LOCK, limits.seconds("relay.signal-lock")) as got:
        held = _read(d / CLAIM_FILE)
        if got and held is not None and not held.get("started") and held.get("pid") == os.getpid():
            (d / CLAIM_FILE).unlink(missing_ok=True)


def prune(state_dir: Path, now: float) -> None:
    """役目を終えた預かり（起動済みで本文が無い）のうち、受け取りから `relay.again-keep` を過ぎたものを消す。"""
    base = root(state_dir)
    if not base.is_dir():
        return
    keep = limits.seconds("relay.again-keep")
    for d in base.iterdir():
        held = _read(d / CLAIM_FILE)  # 受け取りの無い預かり（本文を貼るために残したもの）は片付けない
        done = held is not None and held.get("started") is True and not (d / BLOCK_FILE).exists()
        if done and now - (d / CLAIM_FILE).stat().st_mtime > keep:
            shutil.rmtree(d, ignore_errors=True)
