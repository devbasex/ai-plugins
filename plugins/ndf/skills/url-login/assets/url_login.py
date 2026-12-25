"""会話に出した URL で認証を済ませるときの、URL を作る・照らす・トークンに替える処理。

    python3 url_login.py check --output <ログインのコマンドの出力のファイル> < <貼られた URL のファイル>
    python3 url_login.py start --client <OAuth クライアントの JSON> --scope <権限> [--scope <権限> ...]
    python3 url_login.py finish --dir <start が出したディレクトリ> < <貼られた URL のファイル>
    python3 url_login.py device --client <OAuth クライアントの JSON> --scope <権限> [--scope <権限> ...]
    python3 url_login.py wait --dir <device が出したディレクトリ>

check は、待ち受け中のコマンドが出した許可の URL と、貼られた URL の宛て先・`state` が同じことを確かめる。
start は、待ち受けるコマンドを使わずに、Google の許可の URL を PKCE（S256）と `state` を付けて作る。finish は、貼られた URL を照らして
認可コードをアクセストークンに替え、ファイル（0600）に置く。
device は、Google のデバイスの形を始め、開く URL と入れるコードを出す。wait は、許可されるまで待ってアクセストークンを同じ形で置く。
トークン・認可コード・`device_code`・クライアントの秘密は出力しない。
終了コードは 0（済んだ）・1（止まった。理由を標準エラーに出す）・2（引数の誤り）・3（デバイスの形を使えない。`127.0.0.1` へ戻る形で始める）。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
DEVICE_URL = "https://oauth2.googleapis.com/device/code"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
API_SCOPE = "https://www.googleapis.com/auth/"
# 短い名前で頼んだ権限も、Google は渡った権限をこの名前で返す
SCOPE_ALIASES = {"email": API_SCOPE + "userinfo.email", "profile": API_SCOPE + "userinfo.profile"}
# https://developers.google.com/identity/protocols/oauth2/limited-input-device の Allowed scopes
DEVICE_SCOPES = {
    "openid",
    *SCOPE_ALIASES,
    *SCOPE_ALIASES.values(),
    *(API_SCOPE + name for name in ("drive.file", "drive.appdata", "youtube", "youtube.readonly")),
}
SLOW_DOWN_SECONDS = 5  # RFC 8628 3.5。slow_down のたびに間隔へ足す
LOOPBACK = ("127.0.0.1", "localhost")
TIMEOUT_SECONDS = 30
PENDING = "pending.json"
DEVICE_PENDING = "device.json"
TOKEN = "token"


class Stop(Exception):
    """先へ進めない理由。利用者に見せてよい文だけを持つ。"""


class Spent(Stop):
    """出した許可の URL はもう使えない。start か device からやり直す（断られた・期限が切れた・認可コードを使った）。"""


class DeviceUnavailable(Stop):
    """デバイスの形を使えない。`127.0.0.1` へ戻る形で始める。"""

    def __init__(self, reason: str) -> None:
        super().__init__(f"{reason}。`127.0.0.1` へ戻る形に切り替えて始める")


def query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query, keep_blank_values=True)


def endpoint(url: str) -> tuple[str, Optional[str], Optional[int], str]:
    try:
        parts = urlsplit(url)
        return parts.scheme, parts.hostname, parts.port, parts.path or "/"
    except ValueError as exc:
        raise Stop("URL の形が正しくない。アドレス欄の URL の全体を貼ってもらう") from exc


def verify_return(returned: str, redirect_uri: str, state: Optional[str]) -> str:
    """貼られた URL の宛て先と `state` を照らし、認可コードを返す。`state` が None なら、許可の URL に `state` が無い。"""
    expected = endpoint(redirect_uri)
    if expected[0] != "http" or expected[1] not in LOOPBACK or expected[2] is None:
        raise Stop("許可の URL の戻り先が 127.0.0.1 か localhost のポートでない")
    if endpoint(returned) != expected:
        raise Stop("貼られた URL の宛て先が、出した URL の戻り先と違う。今の URL で許可し直してもらう")
    params = query(returned)
    if state is not None and params.get("state") != [state]:
        raise Stop("貼られた URL の state が、出した URL と違う。今の URL で許可し直してもらう")
    if "error" in params:
        raise Spent(f"許可されなかった（{params['error'][0]}）")
    if len(params.get("code", [])) != 1 or not params["code"][0]:
        raise Stop("貼られた URL に認可コードが無い。アドレス欄の URL の全体を貼ってもらう")
    return params["code"][0]


def check(output: Path, returned: str) -> None:
    urls = re.findall(r"https://\S+", output.read_text(encoding="utf-8", errors="replace"))
    issued = [params for params in map(query, urls) if "redirect_uri" in params]
    if not issued:
        raise Stop("コマンドの出力に、戻り先のある許可の URL が無い")
    state = issued[-1].get("state", [None])[0]
    verify_return(returned, issued[-1]["redirect_uri"][0], state)
    print("宛て先と state が、出した URL と同じ" if state is not None else "宛て先が、出した URL と同じ（出した URL に state が無い）")


def client_of(path: Path) -> dict[str, Any]:
    try:
        client = json.loads(path.read_text(encoding="utf-8"))["installed"]
        return {"client_id": client["client_id"], "client_secret": client["client_secret"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Stop(f"{path} を、デスクトップ アプリかデバイスの OAuth クライアントの JSON として読めない") from exc


def write_private(path: Path, text: str) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        out.write(text)


def start(client_path: Path, scopes: list[str]) -> None:
    client = client_of(client_path)
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    # 誰も待ち受けない。ブラウザは「接続できません」になり、アドレス欄に戻りの URL が残る
    redirect_uri = f"http://127.0.0.1:{49152 + secrets.randbelow(16384)}/"
    pending = {
        "client": str(client_path.resolve()),
        "redirect_uri": redirect_uri,
        "state": state,
        "verifier": verifier,
        "scopes": scopes,
    }
    directory = Path(tempfile.mkdtemp(prefix="url-login-"))
    write_private(directory / PENDING, json.dumps(pending))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "online",
    }
    print(f"許可の URL: {AUTH_URL}?{urlencode(params)}")
    print("渡る権限: " + " ".join(scopes))
    print(f"ディレクトリ: {directory}")


def post(url: str, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Google の窓口へ送り、HTTP の状態と応答の JSON を返す。JSON の object でない失敗の応答は空にする。"""
    try:
        with urllib.request.urlopen(url, urlencode(form).encode(), timeout=TIMEOUT_SECONDS) as reply:
            return 200, json.load(reply)
    except urllib.error.HTTPError as exc:
        try:
            body = json.load(exc)
        except ValueError:
            body = None
        return exc.code, body if isinstance(body, dict) else {}
    except (OSError, ValueError) as exc:
        raise Stop(f"Google の窓口から応答を読めなかった（{type(exc).__name__}）") from exc


def exchange(form: dict[str, str]) -> dict[str, Any]:
    """認可コードをトークンに替える。認可コードは 1 回しか使えないので、失敗はすべて `Spent`。応答の本文は `error` の値のほかは理由に載せない。"""
    try:
        status, body = post(TOKEN_URL, form)
    except Stop as exc:
        raise Spent(str(exc)) from exc
    if status != 200:
        error = body.get("error")
        if error == "invalid_grant":
            raise Spent("認可コードが期限切れか使用済み。start からやり直し、新しい URL を出す")
        raise Spent(f"トークンに替えられなかった（HTTP {status} {error or ''}）")
    return body


def load_pending(directory: Path, name: str, command: str) -> dict[str, Any]:
    try:
        return json.loads((directory / name).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Stop(f"{directory} に、待っている許可が無い。{command} からやり直す") from exc


def save_token(directory: Path, reply: dict[str, Any], scopes: list[str]) -> None:
    """アクセストークンだけをファイルに置き、渡った権限と、頼んだのに渡らなかった権限を出す。"""
    if not reply.get("access_token"):
        raise Spent("応答にアクセストークンが無い")
    # Google は更新用のトークンも返すことがある。使わないので置かない
    write_private(directory / TOKEN, reply["access_token"])
    granted = (reply.get("scope") or " ".join(scopes)).split()
    print(f"トークンのファイル: {directory / TOKEN}（{reply.get('expires_in')} 秒で切れる）")
    print(f"渡った権限: {' '.join(granted)}")
    missing = [scope for scope in scopes if not {scope, SCOPE_ALIASES.get(scope, scope)} & set(granted)]
    if missing:
        print(f"欠けた権限: {' '.join(missing)}")


def finish(directory: Path, returned: str) -> None:
    pending = load_pending(directory, PENDING, "start")
    client = client_of(Path(pending["client"]))
    try:
        code = verify_return(returned, pending["redirect_uri"], pending["state"])
        reply = exchange(
            {
                **client,
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": pending["verifier"],
                "redirect_uri": pending["redirect_uri"],
            }
        )
        save_token(directory, reply, pending["scopes"])
    except Spent:
        shutil.rmtree(directory)
        raise
    (directory / PENDING).unlink()


def device(client_path: Path, scopes: list[str]) -> None:
    unsupported = [scope for scope in scopes if scope not in DEVICE_SCOPES]
    if unsupported:
        raise DeviceUnavailable(f"デバイスの形では使えない権限がある（{' '.join(unsupported)}）")
    client = client_of(client_path)
    status, body = post(DEVICE_URL, {"client_id": client["client_id"], "scope": " ".join(scopes)})
    error = body.get("error") or body.get("error_code")
    if error == "invalid_client":
        raise DeviceUnavailable(
            "OAuth クライアントの種類が「テレビと入力が限られたデバイス」でないか、クライアントが無い（invalid_client）"
        )
    if error == "invalid_scope":
        raise DeviceUnavailable("デバイスの形では使えない権限だと断られた（invalid_scope）")
    if status != 200:
        raise Stop(f"デバイスの形を始められなかった（HTTP {status} {error or ''}）")
    try:
        url, user_code, expires_in = body["verification_url"], body["user_code"], body["expires_in"]
        pending = {
            "client": str(client_path.resolve()),
            "device_code": body["device_code"],
            "interval": body.get("interval", 5),
            "expires_at": time.time() + expires_in,
            "scopes": scopes,
        }
    except KeyError as exc:
        raise Stop(f"始める要求の応答に {exc.args[0]} が無い") from exc
    directory = Path(tempfile.mkdtemp(prefix="url-login-"))
    write_private(directory / DEVICE_PENDING, json.dumps(pending))
    print(f"開く URL: {url}")
    print(f"入れるコード: {user_code}")
    print("渡る権限: " + " ".join(scopes))
    print(f"期限: {expires_in // 60} 分")
    print(f"ディレクトリ: {directory}")


def poll(form: dict[str, str], interval: float, expires_at: float) -> dict[str, Any]:
    """許可されるまで `interval` 秒ごとに尋ね、トークンの応答を返す。応答を読めないときと 5xx は、待ち直せる `Stop`。"""
    while time.time() < expires_at:
        time.sleep(interval)
        status, body = post(TOKEN_URL, form)
        if status == 200:
            return body
        error = body.get("error")
        if error == "slow_down":
            interval += SLOW_DOWN_SECONDS
        elif error == "access_denied":
            raise Spent("許可されなかった（access_denied）")
        elif error in ("expired_token", "invalid_grant"):
            break
        elif status >= 500:
            raise Stop(f"Google の窓口が失敗した（HTTP {status}）。同じ wait をもう一度実行すれば続きから待つ")
        elif error != "authorization_pending":
            raise Spent(f"トークンを受け取れなかった（HTTP {status} {error or ''}）")
    raise Spent("コードの期限が切れた。device からやり直し、新しいコードを出す")


def wait(directory: Path) -> None:
    pending = load_pending(directory, DEVICE_PENDING, "device")
    client = client_of(Path(pending["client"]))
    form = {**client, "device_code": pending["device_code"], "grant_type": DEVICE_GRANT}
    try:
        save_token(directory, poll(form, pending["interval"], pending["expires_at"]), pending["scopes"])
    except Spent:
        shutil.rmtree(directory)
        raise
    (directory / DEVICE_PENDING).unlink()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="会話に出した URL で認証を済ませる")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("check", help="貼られた URL を、待ち受け中のコマンドが出した URL と照らす")
    one.add_argument("--output", type=Path, required=True)
    two = commands.add_parser("start", help="許可の URL を作る")
    two.add_argument("--client", type=Path, required=True)
    two.add_argument("--scope", action="append", required=True)
    three = commands.add_parser("finish", help="貼られた URL を照らし、トークンに替える")
    three.add_argument("--dir", type=Path, required=True)
    four = commands.add_parser("device", help="Google のデバイスの形を始め、開く URL と入れるコードを出す")
    four.add_argument("--client", type=Path, required=True)
    four.add_argument("--scope", action="append", required=True)
    five = commands.add_parser("wait", help="デバイスの形で許可されるまで待ち、トークンを置く")
    five.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            start(args.client, args.scope)
        elif args.command == "check":
            check(args.output, sys.stdin.read().strip())
        elif args.command == "finish":
            finish(args.dir, sys.stdin.read().strip())
        elif args.command == "device":
            device(args.client, args.scope)
        else:
            wait(args.dir)
    except DeviceUnavailable as exc:
        print(f"切り替える: {exc}", file=sys.stderr)
        return 3
    except (Stop, OSError) as exc:
        print(f"止まった: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
