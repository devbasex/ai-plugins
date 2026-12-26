"""応答のヘッダーだけを読む `http.read_header`（#7245）。"""

from __future__ import annotations

import httpx
import pytest
from ndf.adapters import http

URL = "https://staging.example.test/health"


@pytest.mark.parametrize("status", [200, 401])
def test_断る応答からもヘッダーを読む(status: int) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(status, headers={"Service-Version": "abc1234"}))
    assert http.read_header(URL, "service-version", 1, transport) == "abc1234"


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"{request.url} に届かない")


@pytest.mark.parametrize("answer", [lambda request: httpx.Response(200), _unreachable])
def test_ヘッダーが無いか届かなければ_URL_を載せない理由で失敗する(answer) -> None:
    with pytest.raises(http.FetchError) as failed:
        http.read_header(URL, "service-version", 1, httpx.MockTransport(answer))
    assert URL not in str(failed.value)


def test_URL_の形が違えば失敗する() -> None:
    with pytest.raises(http.FetchError):
        http.read_header("ftp://example.test", "v", 1)
