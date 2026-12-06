"""中継のアカウントの使用率の取得のテストの部品（`test_relay_usage_fetch`・`test_relay_usage_fetch_macos` が共有する）。

偽の API（`httpx.MockTransport`）・テストが進める時計・一時ディレクトリの登録簿を作る。トークンの値はすべて偽の値。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
from ndf.adapters import claude_usage
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import accounts

NOW = 1_795_000_000.0
LATER = NOW + 3600
WEEK = NOW + 5 * 86400


ACCESS = "fake-access-u5b2-fetch"
REFRESH = "fake-refresh-u5b2-fetch"
NEW_ACCESS = "fake-new-access-u5b2-fetch"
NEW_REFRESH = "fake-new-refresh-u5b2-fetch"
OTHER_ACCESS = "fake-other-access-u5b2-fetch"
OTHER_REFRESH = "fake-other-refresh-u5b2-fetch"
SHARED_ACCESS = "fake-shared-access-u5b2-fetch"
TOKENS = (ACCESS, REFRESH, NEW_ACCESS, NEW_REFRESH, OTHER_ACCESS, OTHER_REFRESH, SHARED_ACCESS)
SCOPES = ["user:inference", "user:profile"]


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _usage_body(five_resets: float = LATER) -> dict:
    return {
        "five_hour": {"utilization": 40, "resets_at": _iso(five_resets)},
        "seven_day": {"utilization": 20, "resets_at": _iso(WEEK)},
        "limits": [{"kind": "weekly_scoped", "scope": {"model": {"id": "opus"}}, "percent": 95, "resets_at": _iso(WEEK)}],
        "extra_usage": {"spend_limit_reached": True},
    }


TOKEN_BODY = {"access_token": NEW_ACCESS, "expires_in": 3600, "refresh_token": NEW_REFRESH}


def _oauth(access: str, refresh: str, expires: float, scopes=SCOPES) -> dict:
    o = {"accessToken": access, "refreshToken": refresh, "expiresAt": int(expires * 1000)}
    if scopes is not None:
        o["scopes"] = list(scopes)
    return o


def _write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".test.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)  # 置き換えで書く（認証ファイルの実体が替わる）
    return path


class _Clock:
    """テストが進める時計（排他の中の時刻はすべてこれで読む）。"""

    def __init__(self, t: float = NOW) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class _Api:
    """偽の API。使用率の GET とトークンの更新の POST を数え、並べた応答を順に返す（最後の応答を繰り返す）。"""

    def __init__(self, usage=None, token=None, on_post=None) -> None:
        self.usage = list(usage or [(200, _usage_body())])
        self.token = list(token or [(200, TOKEN_BODY)])
        self.on_post = on_post
        self.gets: list[str] = []
        self.posts: list[dict] = []

    @staticmethod
    def _next(queue: list):
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "GET" and url == claude_usage.USAGE_URL:
            self.gets.append(request.headers.get("authorization", ""))
            status, body = self._next(self.usage)
        elif request.method == "POST" and url == claude_usage.TOKEN_URL:
            self.posts.append(json.loads(request.content))
            if self.on_post:
                self.on_post()
            status, body = self._next(self.token)
        else:
            return httpx.Response(404)
        return httpx.Response(status, json=body)


def _usage_world(tmp_path, monkeypatch) -> dict:
    """共有の設定ディレクトリの下の登録簿に、動いていない登録済みアカウント `work2`（世代 g2）を 1 つ置く。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    shared = tmp_path / "shared"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(shared))
    monkeypatch.delenv("NDF_SHARED_CONFIG_DIR", raising=False)
    monkeypatch.delenv("NDF_ACCOUNTS_DIR", raising=False)
    # 資格情報の保存先を認証ファイルに固定する（macOS で動かしても本物の Keychain へつながない）
    monkeypatch.setattr(ad.account_files, "keeps_in_keychain", lambda: False)
    _write_json(shared / ".claude.json", {"projects": {}})
    _write_json(shared / reg.CRED_FILE, {"claudeAiOauth": _oauth(SHARED_ACCESS, "fake-shared-refresh", LATER)})
    store = shared / "ndf" / "accounts"
    acc = store / "work2"
    _write_json(acc / reg.ACCOUNT_FILE, {"name": "work2", "email": "work2@example.com", "needs_relogin": False, "generation": "g2"})
    _write_json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": "work2@example.com"}})
    w = {"store": store, "acc": acc, "state": tmp_path / "state", "shared": shared, "auth": acc / reg.CRED_FILE}
    _set_auth(w, _oauth(ACCESS, REFRESH, LATER))
    return w


def _set_auth(w: dict, oauth: dict) -> None:
    _write_json(w["auth"], {"claudeAiOauth": oauth, "mcpOAuth": {"server": {"kept": True}}})


def _auth(w: dict) -> dict:
    return json.loads(w["auth"].read_text(encoding="utf-8"))


def _fetch(w: dict, api: _Api, clock: _Clock, gate=None, force=False):
    target = accounts.FetchTarget(w["store"], "work2", "g2")
    options = accounts.FetchOptions(httpx.MockTransport(api), clock)
    return accounts.fetch_usage(target, clock(), force, gate or accounts.FetchGate(), options)


def _target(w: dict) -> ad.account_files.Target:
    return ad.account_files.Target(w["store"], "work2", os.environ)
