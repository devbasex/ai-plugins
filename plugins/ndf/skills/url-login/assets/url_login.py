"""会話に出した URL で認証を済ませるときの、URL を作る・照らす・トークンに替える処理。

    python3 url_login.py url --output <ログインのコマンドの出力のファイル>
    python3 url_login.py check --output <ログインのコマンドの出力のファイル> < <貼られた URL のファイル>
    python3 url_login.py start --client <OAuth クライアントの JSON> --scope <権限> [--scope <権限> ...]
    python3 url_login.py finish --dir <start が出したディレクトリ> < <貼られた URL のファイル>

url は、待ち受け中のコマンドの出力から、会話に出す許可の URL だけを、端末の制御文字を除いて出す。
check は、待ち受け中のコマンドが出した許可の URL と、貼られた URL の宛て先・`state` が同じことを確かめる。
start は、待ち受けるコマンドを使わずに、Google の許可の URL を PKCE（S256）と `state` を付けて作る。finish は、貼られた URL を照らして
認可コードをアクセストークンに替え、ファイル（0600）に置く。トークン・認可コード・クライアントの秘密は出力しない。
終了コードは 0（済んだ）・1（止まった。理由を標準エラーに出す）・2（引数の誤り）。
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
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
LOOPBACK = ("127.0.0.1", "localhost")
TIMEOUT_SECONDS = 30
PENDING = "pending.json"
TOKEN = "token"


class Stop(Exception):
    """先へ進めない理由。利用者に見せてよい文だけを持つ。"""


class Spent(Stop):
    """出した許可の URL はもう使えない。start からやり直す（断られた・認可コードを使った）。"""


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


def issued_url(output: Path) -> str:
    """コマンドが最後に出した許可の URL。端末のリンクは同じ URL を制御文字でつないで 2 回出すので、制御文字でも区切る。"""
    urls = re.findall(r"https://[^\s\x00-\x1f\x7f-\x9f]+", output.read_text(encoding="utf-8", errors="replace"))
    issued = [url for url in urls if "redirect_uri" in query(url)]
    if not issued:
        raise Stop("コマンドの出力に、戻り先のある許可の URL が無い")
    return issued[-1]


def check(output: Path, returned: str) -> None:
    issued = query(issued_url(output))
    state = issued.get("state", [None])[0]
    verify_return(returned, issued["redirect_uri"][0], state)
    print("宛て先と state が、出した URL と同じ" if state is not None else "宛て先が、出した URL と同じ（出した URL に state が無い）")


def client_of(path: Path) -> dict[str, Any]:
    try:
        client = json.loads(path.read_text(encoding="utf-8"))["installed"]
        return {"client_id": client["client_id"], "client_secret": client["client_secret"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Stop(f"{path} を、デスクトップ アプリの OAuth クライアントの JSON として読めない") from exc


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


def exchange(form: dict[str, str]) -> dict[str, Any]:
    """認可コードをトークンに替える。認可コードは 1 回しか使えないので、失敗はすべて `Spent`。応答の本文は `error` の値のほかは理由に載せない。"""
    try:
        with urllib.request.urlopen(TOKEN_URL, urlencode(form).encode(), timeout=TIMEOUT_SECONDS) as reply:
            body = json.load(reply)
    except urllib.error.HTTPError as exc:
        try:
            error = json.load(exc).get("error")
        except (ValueError, AttributeError):
            error = None
        if error == "invalid_grant":
            raise Spent("認可コードが期限切れか使用済み。start からやり直し、新しい URL を出す") from exc
        raise Spent(f"トークンに替えられなかった（HTTP {exc.code} {error or ''}）") from exc
    except (OSError, ValueError) as exc:
        raise Spent(f"トークンの窓口から応答を読めなかった（{type(exc).__name__}）") from exc
    if not body.get("access_token"):
        raise Spent("応答にアクセストークンが無い")
    return body


def finish(directory: Path, returned: str) -> None:
    try:
        pending = json.loads((directory / PENDING).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Stop(f"{directory} に、待っている許可が無い。start からやり直す") from exc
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
    except Spent:
        shutil.rmtree(directory)
        raise
    (directory / PENDING).unlink()
    # Google はデスクトップ アプリに更新用のトークンも返すことがある。使わないので置かない
    write_private(directory / TOKEN, reply["access_token"])
    print(f"トークンのファイル: {directory / TOKEN}（{reply.get('expires_in')} 秒で切れる）")
    print(f"渡った権限: {reply.get('scope') or ' '.join(pending['scopes'])}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="会話に出した URL で認証を済ませる")
    commands = parser.add_subparsers(dest="command", required=True)
    zero = commands.add_parser("url", help="待ち受け中のコマンドの出力から、許可の URL を取り出す")
    zero.add_argument("--output", type=Path, required=True)
    one = commands.add_parser("check", help="貼られた URL を、待ち受け中のコマンドが出した URL と照らす")
    one.add_argument("--output", type=Path, required=True)
    two = commands.add_parser("start", help="許可の URL を作る")
    two.add_argument("--client", type=Path, required=True)
    two.add_argument("--scope", action="append", required=True)
    three = commands.add_parser("finish", help="貼られた URL を照らし、トークンに替える")
    three.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            start(args.client, args.scope)
        elif args.command == "url":
            print(issued_url(args.output))
        elif args.command == "check":
            check(args.output, sys.stdin.read().strip())
        else:
            finish(args.dir, sys.stdin.read().strip())
    except (Stop, OSError) as exc:
        print(f"止まった: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
