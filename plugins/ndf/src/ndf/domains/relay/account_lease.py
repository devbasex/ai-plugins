"""登録済みアカウントの使用の届けの読み書き（`account_dir` の部品。I10、#3604 #3864）。

- 届けは登録の保存先の `.leases/<名前>/`（`account_registry.lease_dir`）に 1 件 1 ファイル（`<ID>.json`）で置く
- 用意（`account_dir.prepare`）が `starting` で書き、関所で止めた子の pid を `attach` で書いて `running` にする
- 生きている届けのある間、登録・削除は止まる。オーナーと子が死んだ届けは残骸として消される（`account_registry.live_leases`）
- 届けはホスト名を持ち、書いたプロセスが動いている間、更新の時刻（ファイルの mtime）を進める。ほかのホストは PID でなく更新の時刻と
  期限（`relay.lease`）で生死を決める（#6029）
- 書き換えは登録の排他（`account_registry.locked`）の中で行う。書き戻し・子の終了・登録の削除が読む

`account_dir` の行数の上限（1,000 行）のため分けた。`account_dir` が同じ名前で引く。
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional

from ndf import process_start
from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg


def _who(pid: int) -> dict[str, Any]:
    return {"pid": pid, "start": process_start.recorded_start(pid)}


def _lease_path(store: Path, name: str, lease: str) -> Path:
    return reg.lease_dir(store, name) / f"{lease}.json"


# 届けの起動の種類（`relay.launch-need` の見込みの量の名前。#5933）。`ndf run` の呼び出しと、直接対話の会話
CALL, TALK = "call", "talk"


def _renew(path: Path, interval: float) -> None:
    """届けが消えるまで `interval` 秒ごとに更新の時刻を進める。中身は書き換えない（登録の排他を待たず、消えた届けを作り直さない）。"""
    pause = threading.Event()
    while not pause.wait(interval) and path.exists():
        with suppress(OSError):  # noqa: NDF402 ファイル: 一時の失敗は次の間隔で進める
            os.utime(path)


def new_lease(store: Path, name: str, generation: str, need: str = TALK) -> str:
    """`starting` の届けを書き、更新の時刻を進め始めて ID を返す。`need` は起動の種類。呼ぶ側が登録の排他を持つ。"""
    lease = secrets.token_hex(8)
    d = reg.lease_dir(store, name)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    row = {
        "generation": generation,
        "state": "starting",
        "host": socket.gethostname(),
        "owner": _who(os.getpid()),
        "child": None,
        "need": need,
    }
    path = _lease_path(store, name, lease)
    reg.write(path, row)
    threading.Thread(target=_renew, args=(path, limits.value("relay.lease", "interval")), name="ndf-relay-lease", daemon=True).start()
    return lease


def kinds(store: Path, name: str) -> list[str]:
    """その名前で同時に動いている起動の種類（生きている届けごとに 1 つ。種類の無い届けは会話）。"""
    return [row.get("need") if row.get("need") in (CALL, TALK) else TALK for row in reg.alive_leases(store, name)]


def drop_lease(store: Path, name: str, lease: Optional[str]) -> None:
    if lease:
        with suppress(OSError):  # noqa: NDF402 ファイル: 消せない届けはオーナーが死んだ後に残骸として消される
            _lease_path(store, name, lease).unlink(missing_ok=True)


def in_use(store: Path, name: str) -> bool:
    """その名前に生きている使用の届けがあるか（残骸は消す）。呼ぶ側が登録の排他を持つ。"""
    return bool(reg.live_leases(store, name))


def attach(store: Path, name: str, lease: str, child_pid: int) -> Optional[str]:
    """関所で止めた子の pid を届けに書き、`running` にする。書けなければ理由の符号（`child_unknown`・`lease_lost`・
    `lock_timeout`・`write_failed`）。子の開始時刻を取れなければ `child_unknown`（起動の失敗として呼び手が子を止めて回収する）。"""
    path = _lease_path(store, name, lease)
    child = _who(child_pid)
    if child["start"] is None:
        return "child_unknown"
    try:
        with reg.locked(store, name):
            try:
                row = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・読めない届けは消されたものとする
                return "lease_lost"
            if not isinstance(row, dict):
                return "lease_lost"
            reg.write(path, {**row, "state": "running", "child": child})
    except reg.AccountLockTimeout:  # noqa: NDF401 ファイル: 排他を取れなければ呼び手が子を止めて回収する
        return "lock_timeout"
    except OSError:  # noqa: NDF401 ファイル: 書けない届けは呼び手が子を止めて回収する
        return "write_failed"
    return None


def release(store: Path, name: str, lease: str) -> None:
    """同期をせずに届けを消す（子の起動の失敗・`attach` の失敗・`acquire` で取った届けの子が終わった後）。

    登録の排他を待ちきれなくても届けは消す（自分の届けを消すだけで、使用中を空きへ変える向きにしか動かない）。"""
    try:
        with reg.locked(store, name):
            drop_lease(store, name, lease)
    except reg.AccountLockTimeout:  # 待ちきれなくても、子を回収した後の届けは残さない
        drop_lease(store, name, lease)


def acquire(store: Path, name: str, config_dir: Path, generation: str) -> str:
    """用意をせずに届けを取る（`ndf plan` の `claude -p`）。設定ディレクトリと世代が今の登録と同じときだけ書く。

    名前が無い・パスが違う（`config_mismatch`）・世代が違う（`reregistered`）・排他の待ち切れ・書けないときは `AccountError`。"""
    try:
        with reg.locked(store, name):
            registered = reg.load(store, name)
            if registered is None:
                raise reg.NotRegistered(f"not_registered: アカウント {name} は登録されていない")
            if os.path.realpath(config_dir) != os.path.realpath(reg.account_dir(store, name)):
                raise reg.AccountError(f"config_mismatch: CLAUDE_CONFIG_DIR がアカウント {name} の設定ディレクトリでない")
            if registered.generation != generation:
                raise reg.AccountError(f"reregistered: アカウント {name} は起動した後に登録し直された")
            if registered.needs_relogin:  # 認証ファイルを置き換えた直後に止まった登録し直しは、旧世代のままでも別アカウントの認証を持つ
                raise reg.AccountError(f"needs_relogin: アカウント {name} は登録し直しが要る")
            return new_lease(store, name, generation, CALL)
    except reg.AccountLockTimeout as exc:
        raise reg.AccountError(f"lock_timeout: アカウント {name} の排他を取れない") from exc
    except OSError as exc:
        raise reg.AccountError(f"write_failed: アカウント {name} の使用の届けを書けない") from exc
