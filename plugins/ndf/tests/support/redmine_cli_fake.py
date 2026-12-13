"""redmine-cli（`redmine api <endpoint> -X <method> -i -o json [-f k=v]... [--input -]`）の偽物（#5574）。

`adapters/redmine.Client` の `runner` に渡す。引数を httpx の要求に直して `transport` へ渡し、応答を CLI と同じ
`{"status_code", "status", "headers", "body"}` の JSON にして返す。実際の Redmine にも CLI にも接続しない。
`transport` が `httpx.TimeoutException` を投げれば標準エラーの `{"error": {"code": "timeout"}}`、ほかの `httpx.TransportError` なら
`{"error": {"code": "unknown"}}` を返す（CLI が応答を得ずに終わった形）。
"""

from __future__ import annotations

import json
from typing import Optional

import httpx

BASE = "https://redmine.example.test"


def _parse(argv: list[str]) -> tuple[str, str, list[tuple[str, str]]]:
    assert argv[1] == "api", argv
    path, method, params = argv[2], "GET", []
    rest = argv[3:]
    while rest:
        flag = rest.pop(0)
        if flag == "-X":
            method = rest.pop(0)
        elif flag == "-f":
            key, _, value = rest.pop(0).partition("=")
            params.append((key, value))
        elif flag == "--input":
            rest.pop(0)
    return method, path, params


def run_via(transport: httpx.BaseTransport, argv: list[str], stdin: Optional[bytes], seconds: float) -> tuple[int, bytes, bytes]:
    """`argv` の要求を `transport` へ送り、CLI の終了コード・標準出力・標準エラーを返す。"""
    method, path, params = _parse(argv)
    request = httpx.Request(method, httpx.URL(BASE + path, params=params), content=stdin or b"")
    try:
        response = transport.handle_request(request)
        response.read()
    except httpx.TimeoutException as exc:
        return 1, b"", json.dumps({"error": {"code": "timeout", "message": str(exc)}}).encode()
    except httpx.TransportError as exc:
        return 1, b"", json.dumps({"error": {"code": "unknown", "message": str(exc)}}).encode()
    raw = response.content
    try:
        body = json.loads(raw, strict=False) if raw else None
    except ValueError:
        body = {"body": raw.decode("utf-8", errors="replace")}
    out = {"status_code": response.status_code, "status": str(response.status_code), "headers": {}, "body": body}
    return (0 if response.status_code < 400 else 1), json.dumps(out, ensure_ascii=False).encode("utf-8"), b""


def runner(transport: httpx.BaseTransport):
    """`Client(runner=...)` に渡す関数。"""
    return lambda argv, stdin, seconds: run_via(transport, argv, stdin, seconds)
