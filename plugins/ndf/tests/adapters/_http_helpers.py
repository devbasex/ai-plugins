"""HTTP の差し替えの共通の部品。

`httpx.MockTransport` は httpcore を通らないので、`http.SendHooks` の `on_send` を呼ぶ trace を出さない。`TracingTransport` は、
応答を返す関数を呼ぶ前に要求の `extensions["trace"]` を `http11.send_request_headers` の始まりと終わりで呼ぶ
（`tests/domains/relay/test_cli_account.py` の差し替えと同じ形）。応答の関数が例外を投げれば、ヘッダーを書き終えた後の
無応答を作れる。
"""

from __future__ import annotations

from collections.abc import Callable

import httpcore
import httpx

Handler = Callable[[httpx.Request], httpx.Response]


class TracingTransport(httpx.BaseTransport):
    """要求を記録し、trace を呼んでから `handler` の応答を返す。"""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.seen: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        trace = request.extensions.get("trace")
        if trace is not None:
            trace("http11.send_request_headers.started", {"request": httpcore.Request(request.method.encode(), str(request.url))})
            trace("http11.send_request_headers.complete", {"return_value": None})
        return self.handler(request)
