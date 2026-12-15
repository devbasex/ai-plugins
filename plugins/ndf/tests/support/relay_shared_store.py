"""1 つの登録簿を共有するホスト（コンテナ）1 つ分の動き（#6029）。起動の用意・届け・終わりの書き戻しと、token の更新を繰り返す。

`python relay_shared_store.py <保存先の親> <回数> [<ホスト名> [no-flock]]` で起動する。`no-flock` は、`flock` がホストの間で効かない
共有ディレクトリ（macOS の Docker Desktop。#6146）の代わりに、錠のファイルをホストごとに分ける。テストは 2 つのプロセスを別のホスト名で、実機の確かめは
ボリュームを共有する 2 つのコンテナで同時に起動する。最後の行に、用意できた回数と断られた理由を JSON で出す。
"""

from __future__ import annotations

import fcntl
import json
import os
import random
import socket
import sys
import time
from pathlib import Path

import httpx
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import accounts, shared_lock, signals
from relay_usage_world import ACCESS, REFRESH, SCOPES, _oauth, _usage_body, _write_json

NAME, GENERATION = "work2", "g2"
SERVER = "token-server.json"


def make(root: Path, in_file: bool = False) -> None:
    """期限の切れた token を持つアカウント 1 つの登録簿と、token を払い出すサーバーの状態を作る。`in_file` はファイルへ移したアカウント。"""
    shared = root / "shared"
    _write_json(shared / ".claude.json", {"projects": {}})
    acc = reg.account_dir(_store(root), NAME)
    _write_json(acc / reg.ACCOUNT_FILE, {"name": NAME, "email": "w@example.com", "needs_relogin": False, "generation": GENERATION})
    _write_json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": "w@example.com"}})
    _write_json(acc / reg.CRED_FILE, {"claudeAiOauth": _oauth(ACCESS, REFRESH, time.time() - 10)})
    if in_file:
        (acc / shared_lock.FILE_MARK).touch()
    _write_json(root / SERVER, {"valid": REFRESH, "posts": 0, "rejected": 0})


def _store(root: Path) -> Path:
    return root / "shared" / "ndf" / "accounts"


def check(root: Path) -> dict:
    """両方が終わった後の登録簿を確かめ、サーバーの状態を返す。"""
    server = json.loads((root / SERVER).read_text())
    store = _store(root)
    acc = reg.account_dir(store, NAME)
    for p in [*acc.glob("*.json"), root / "shared" / ".claude.json", acc / reg.CRED_FILE]:
        json.loads(p.read_text())
    account = reg.load(store, NAME)
    assert account is not None and not account.needs_relogin and account.generation == GENERATION
    assert server["rejected"] == 0  # 1 度使った更新の token を、もう片方が送っていない
    assert json.loads((acc / reg.CRED_FILE).read_text())["claudeAiOauth"]["refreshToken"] == server["valid"]  # 最後の更新が残っている
    assert not list(reg.lease_dir(store, NAME).glob("*")) and not (acc / ad.REFRESH_LOCK).exists()
    return server


def _serve(root: Path, request: httpx.Request) -> httpx.Response:
    """更新の token を 1 度しか受けないサーバー。払い出す token はすぐ期限が近づき、次の取得がまた更新する。"""
    if request.method == "GET":
        return httpx.Response(200, json=_usage_body(time.time() + 3600))
    with open(root / SERVER, "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        row = json.load(f)
        ok = json.loads(request.content)["refresh_token"] == row["valid"]
        row["posts" if ok else "rejected"] += 1
        if ok:
            row["valid"] = f"fake-refresh-{row['posts']}"
        f.seek(0)
        f.truncate()
        json.dump(row, f)
    time.sleep(random.uniform(0, 0.02))
    if not ok:
        return httpx.Response(400, json={"error": "invalid_grant"})
    body = {"access_token": f"fake-access-{row['posts']}", "refresh_token": row["valid"], "expires_in": 5, "scope": " ".join(SCOPES)}
    return httpx.Response(200, json=body)


def split_flock(host: str) -> None:
    """登録簿の `flock` の錠のファイルをホストごとに分け、ほかのホストから見えなくする。"""
    file_lock, held = reg.FileLock, signals.held
    reg.FileLock = lambda path: file_lock(f"{path}.{host}")
    signals.held = lambda path, wait: held(path.with_name(f"{path.name}.{host}"), wait)


def run(root: Path, rounds: int) -> dict:
    """起動と token の更新を `rounds` 回ずつ試した結果。"""
    store, shared = _store(root), root / "shared"
    environ = {"CLAUDE_CONFIG_DIR": str(shared)}
    launch = ad.Launch({"CLAUDE_CONFIG_DIR": str(reg.account_dir(store, NAME))}, root, ["claude"])
    options = accounts.FetchOptions(httpx.MockTransport(lambda request: _serve(root, request)))
    out: dict = {"host": socket.gethostname(), "pid": os.getpid(), "started": 0, "refused": []}
    for _ in range(rounds):
        accounts.fetch_usage(accounts.FetchTarget(store, NAME, GENERATION), time.time(), True, accounts.FetchGate(), options)
        time.sleep(random.uniform(0, 0.02))
        got = ad.prepare(store, NAME, environ, launch)
        if not got.ok or got.lease is None:
            out["refused"].append(got.reason)
            continue
        assert ad.attach(store, NAME, got.lease, os.getpid()) is None  # もう片方が届けを消していれば lease_lost
        time.sleep(random.uniform(0, 0.02))
        assert ad.settle(store, NAME, environ, got.generation, got.lease) is None
        out["started"] += 1
        time.sleep(random.uniform(0, 0.02))
    return out


if __name__ == "__main__":
    if len(sys.argv) > 3:
        socket.gethostname = lambda: sys.argv[3]
    if "no-flock" in sys.argv[4:]:
        split_flock(sys.argv[3])
    print(json.dumps(run(Path(sys.argv[1]), int(sys.argv[2]))))
