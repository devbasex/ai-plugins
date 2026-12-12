"""GitHub の上限の見分けと待ちの秒（#4016 の決定 7・8・10。`github.py` から分けた）。

- 二次レート制限の見分けと待ちの秒は `limit_of` の 1 か所で決める。REST の 403・429 の応答も、GraphQL の HTTP 200 の誤りも
  ここを通す。GitHub が待ちの秒（`retry-after`、または一次の残量 0 と `x-ratelimit-reset`）を示したときだけ `hinted` を真にし、
  示さなければ `cross-review.secondary-rate-limit` の指数的な待ち（`routing.backoff`）の 1 回目の秒にする
- 応答のフック（`watcher`）は、httpx が応答を返す前（送信のロックを放す前）に二次レート制限を見分けて待ちの終わりを
  記録する。後続の書き込みが古い記録を読んで送らない。HTTP 200 の本文を読むのは送信のロックを持つ mutation だけで、
  GraphQL の読み取りの誤りは `GitHub.graphql` の写しが知らせる（本文を二重に解析しない。PR 4265 の r2-1）
- githubkit の打ち直しの判断（`RetryWithin`）は、二次レート制限なら打ち直すかに依らず（最後の試行でも）待ちの終わりを
  `WriteGate.block` でマシン全体へ知らせる
- 同じ応答について知らせた秒は応答（`extensions` の `BLOCKED`）に残し、それより長く待つとき（打ち直しの回数で延ばした
  待ち）だけ知らせ直す。フック・打ち直しの判断・失敗の写しが同じ待ちで記録を書き直さない（PR 4265 の r2-2）
- 拒否の理由（`reasons_of`）は応答の本文の全体から読み、切り詰めない
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from http import HTTPStatus
from typing import Any, NamedTuple, Optional

import httpx
from githubkit import GitHub as Client
from githubkit.exception import GitHubException, RateLimitExceeded, RequestError, RequestFailed, SecondaryRateLimitExceeded
from githubkit.retry import RETRY_DEFAULT, RetryOption
from githubkit.throttling import BaseThrottler

from ndf.adapters import write_gate
from ndf.adapters.write_gate import WriteGate
from ndf.contracts import limits, routing

# 上限に当たったスロット（`GitHubError.quota`）
REST, GRAPHQL = "rest", "graphql"
# 二次レート制限を返す HTTP の状態（REST）
LIMIT_STATUSES = (HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS)
# REST の `message`（JSON でなければ本文）と、GraphQL の誤りの `message` が二次レート制限を表す語（小文字で比べる）。
# REST は githubkit の見分け（`secondary rate`）とそろえる
REST_PHRASES = ("secondary rate",)
GRAPHQL_PHRASES = ("secondary rate limit", "submitted too quickly")
# `errors[]` の辞書から理由の文へつなぐ欄
REASON_KEYS = ("message", "code", "field", "resource")
# 同じ応答について `WriteGate.block` へ知らせた待ちの秒を残す、httpx の応答の `extensions` のキー
BLOCKED = "ndf.blocked"
# githubkit が待ちの指定の無い（0 秒の `timedelta` も含む）打ち直しの前に眠る秒（githubkit 0.17.1 の core.py）
SDK_DEFAULT_SLEEP = 60.0


class Expired(Exception):
    """読み込みの期限を過ぎたので、要求を送らなかったか、読み込みを待つのをやめた（#4754）。GitHub の失敗（`GitHubError`）にしない。"""

    def __init__(self, detail: str = "GitHub の読み込みの期限を過ぎた") -> None:
        super().__init__(detail)


class Failure(NamedTuple):
    """`github.GitHubError` へ写す失敗（`GitHubError.of(failure)` で作る）。"""

    detail: str
    status: int = 0
    retry_after: Optional[float] = None
    quota: Optional[str] = None
    unreached: bool = False
    secondary: bool = False
    hinted: bool = False
    reasons: tuple[str, ...] = ()
    recorded: bool = False  # `retry_after` 以上の待ちを同じ応答について知らせ済み（`tell` が知らせ直さない）
    types: tuple[str, ...] = ()  # GraphQL の誤りの種類（`errors[].type`）
    unsent: bool = False  # 要求を送り出す前に失敗した（接続できない・順番の待ちが予算を越えた）。応答の読み取りの失敗は偽


class GitHubError(Exception):
    """GitHub の要求が失敗した。`status` は HTTP の状態（届かなければ 0）、`retry_after` は上限の回復までの秒、
    `quota` は上限に当たったスロット（`rest`・`graphql`。上限でなければ None）。`unreached` は要求が GitHub へ届かなかったマーカーで、
    状態が 0 でも届いて断られた失敗（GraphQL の誤り・repository が null・ページの上限・認証が無い）は False。
    `secondary` は二次レート制限か、`hinted` は GitHub が待ちの秒を示したか、`reasons` は拒否の理由の全文（切り詰めない。`of` が書く）。
    `recorded` は同じ応答について待ちの終わりを知らせ済みか（`_translating` が知らせ直さない）。
    `partial` は GraphQL の応答が誤りと一緒に返した `data`（無ければ None）、`paths` は `NOT_FOUND` 以外の誤りの `path`
    （GitHub が付けなかった誤りは None）。実行資源の上限に当たると、GitHub は読めた分と誤りを同じ応答で返す（`GitHub.aliased_partial`）。"""

    secondary = hinted = recorded = False
    reasons: tuple[str, ...] = ()
    types: tuple[str, ...] = ()  # GraphQL の誤りの種類（`of` が書く）
    # 要求を送り出す前に失敗した（`of` が書く）。`unreached` は応答が無い失敗をすべて含み、送った後の読み取りの切れ目も真になる。
    # 一度きりの書き込み（CD の起動）は、これが真のときだけ GitHub が受けていないと決められる（PR 5319 の r3-1）
    unsent = False
    partial: Optional[dict[str, Any]] = None
    paths: tuple[Optional[tuple[int | str, ...]], ...] = ()
    absent: tuple[tuple[int | str, ...], ...] = ()  # `paths` のうち、`NOT_FOUND` の誤りの `path`（`every_error` の要求だけで入る）

    def __init__(
        self, detail: str, status: int = 0, retry_after: Optional[float] = None, quota: Optional[str] = None, unreached: bool = False
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.retry_after = retry_after
        self.quota = quota
        self.unreached = unreached

    @property
    def passing(self) -> bool:
        """打ち直せば通りうる失敗（不達・5xx・上限）か。状態が 0 でも相手が受けて断った失敗（GraphQL の誤り・認証が無い）は偽。"""
        return self.unreached or self.status >= 500 or self.retry_after is not None or self.status == 429

    @property
    def stop_kind(self) -> str:
        """停止理由の種類。打ち直せば通りうる失敗（`passing`。不達・5xx・上限）は transient、ほかは precondition。

        状態が 0 でも届いて断られた失敗（GraphQL の誤り・repository が null・認証が無い）は precondition。分け方はここ 1 か所に置く。
        """
        return "transient" if self.passing else "precondition"

    @property
    def recoverable(self) -> bool:
        """打ち直せば通りうる失敗（`passing`）か、上限に当たった失敗（`quota` がある。待ちの秒が無い 403 も）か。"""
        return self.passing or self.quota is not None

    @property
    def blocks_rest(self) -> bool:
        """分けた残りの要求も同じ理由で読めない失敗（不達・5xx・上限・認証の 401 と 403）か（`GitHub.aliased_partial`）。"""
        return self.recoverable or self.status in (401, 403)

    @classmethod
    def of(cls, failure: Failure) -> GitHubError:
        """写した失敗（`Failure`）から作る。"""
        made = cls(failure.detail, failure.status, failure.retry_after, failure.quota, failure.unreached)
        made.secondary, made.hinted, made.reasons, made.recorded = failure.secondary, failure.hinted, failure.reasons, failure.recorded
        made.types, made.unsent = failure.types, failure.unsent
        return made


class Limit(NamedTuple):
    """二次レート制限の待ちの秒と、GitHub が待ちの秒を示したか。"""

    seconds: float
    hinted: bool


def backoff(attempt: int) -> float:
    """GitHub が待ちの秒を示さないときの、`attempt` 回目（0 から）の待ちの秒（`interval × factor^attempt`、頭打ちあり）。

    方針は cross-review の打ち直し（`throttle_decide.wait_before_retry`）と共有する `cross-review.secondary-rate-limit`。
    """
    return routing.backoff(limits.policy("cross-review.secondary-rate-limit"), attempt, None, None)


def _number(headers: Mapping[str, str], name: str) -> Optional[float]:
    """ヘッダーの整数の値。無い・数でなければ None（そのヘッダーが無いとして扱う）。"""
    raw = headers.get(name)
    if raw is None or not (raw.isascii() and raw.isdigit()):
        return None
    return float(int(raw))


def _hint(headers: Mapping[str, str], now: float) -> Optional[float]:
    """GitHub が示した待ちの秒。`retry-after`、無ければ一次の残量が 0 のときの `x-ratelimit-reset` までの秒。"""
    retry = _number(headers, "retry-after")
    if retry is not None:
        return retry
    reset = _number(headers, "x-ratelimit-reset")
    if headers.get("x-ratelimit-remaining") == "0" and reset is not None:
        return max(0.0, reset - now)
    return None


def _is_limited(status: int, headers: Mapping[str, str], message: str, known: bool) -> bool:
    """二次レート制限の応答か（見分けの条件は `limit_of` の説明のとおり）。"""
    text = message.lower()
    if status in LIMIT_STATUSES:
        return known or _number(headers, "retry-after") is not None or any(p in text for p in REST_PHRASES)
    return status == HTTPStatus.OK and any(p in text for p in GRAPHQL_PHRASES)


def limit_of(status: int, headers: Mapping[str, str], message: str, now: float, known: bool = False) -> Optional[Limit]:
    """二次レート制限なら待ちの秒と `hinted`、ほかは None。

    REST は 403・429 で、`known`（githubkit が `SecondaryRateLimitExceeded` と見分けた）か、数の `retry-after` があるか、
    `message`（JSON の `message`。`rest_message` が取り出す）に `secondary rate` があるもの（一次の残量が正で `retry-after` の
    無い通常の `RequestFailed` も）。GraphQL は HTTP 200 の誤りの `message` に `secondary rate limit` か `submitted too quickly` が
    あるもの。`x-ratelimit-reset` だけでは `hinted` を真にしない（GitHub は一次の上限の情報としてほぼすべての応答に付ける）。
    示された待ちが 0 秒なら githubkit が眠る秒（`sdk_sleep`）に読み替える。応答のフック・`RetryWithin`・`failure_of` が
    同じ秒を使い、同じ応答について記録を書き直さない（PR 4267 の r3-1）。
    """
    if not _is_limited(status, headers, message, known):
        return None
    hint = _hint(headers, now)
    if hint is None:
        return Limit(backoff(0), False)
    return Limit(sdk_sleep(hint), True)


def _parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:  # 本文が JSON でなければ本文の全体を理由にする
        return text


def _reason(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(str(item[key]) for key in REASON_KEYS if item.get(key) is not None)
    return str(item)


def reasons_of(text: str) -> tuple[str, ...]:
    """応答の本文から拒否の理由を順に返す（`message` と `errors[]` のそれぞれ）。JSON でなければ本文の全体を 1 つ。切り詰めない。"""
    body = _parsed(text)
    if not isinstance(body, dict):
        return (text,)
    found = [body["message"]] if isinstance(body.get("message"), str) else []
    errors = body.get("errors")
    if isinstance(errors, list):
        found += [_reason(e) for e in errors]
    return tuple(found)


def rest_message(text: str) -> str:
    """REST の拒否の本文のうち、二次レート制限の語を探す文。JSON なら `message`（無ければ空）、JSON でなければ本文の全体。"""
    body = _parsed(text)
    if isinstance(body, dict):
        return body["message"] if isinstance(body.get("message"), str) else ""
    return text if isinstance(body, str) else ""


def graphql_messages(text: str) -> str:
    """GraphQL の応答の本文の誤りの `message` を `; ` でつないだ文。誤りが無い・JSON でなければ空。"""
    body = _parsed(text)
    errors = body.get("errors") if isinstance(body, dict) else None
    if not isinstance(errors, list):
        return ""
    return "; ".join(str(e["message"]) for e in errors if isinstance(e, dict) and e.get("message") is not None)


def _recorded(response: httpx.Response, seconds: float) -> bool:
    """同じ応答について `seconds` 以上の待ちを知らせ済みか。"""
    blocked = response.extensions.get(BLOCKED)
    return blocked is not None and blocked >= seconds


def share(gate: WriteGate, response: httpx.Response, seconds: float) -> None:
    """待ちの終わりを `gate` へ知らせる。同じ応答について `seconds` 以上を知らせ済みなら知らせ直さない（r2-2）。"""
    if _recorded(response, seconds):
        return
    gate.block(seconds)
    response.extensions[BLOCKED] = seconds


def limit_of_failure(exc: RequestFailed, now: float) -> Optional[Limit]:
    """githubkit の失敗（`SecondaryRateLimitExceeded` も通常の `RequestFailed` も）の二次レート制限。"""
    response = exc.response
    known = isinstance(exc, SecondaryRateLimitExceeded)
    return limit_of(response.status_code, response.headers, rest_message(response.raw_response.text), now, known)


def limit_of_response(response: httpx.Response, now: float) -> Optional[Limit]:
    """httpx の応答（本文を読んだもの）の二次レート制限。HTTP 200 は GraphQL への POST の誤りだけを見る。"""
    status = response.status_code
    if status in LIMIT_STATUSES:
        return limit_of(status, response.headers, rest_message(response.text), now)
    request = response.request
    if status != HTTPStatus.OK or request.method != "POST" or request.url.path != write_gate.GRAPHQL_PATH:
        return None
    messages = graphql_messages(response.text)
    return limit_of(status, response.headers, messages, now) if messages else None


def _watched(response: httpx.Response) -> bool:
    """本文を読んで見分ける応答か（REST の 403・429 と、送信のロックを持つ GraphQL の mutation の 200）。

    GraphQL の読み取りの 200 は読まない。成功した一括の読み取りの本文を githubkit の前に解析し直さない（r2-1）。
    分類は `WriteGate` が送信前に残した結果を使い、要求の JSON を解析し直さない（r3-1）。
    """
    request = response.request
    if response.status_code in LIMIT_STATUSES:
        return True
    if response.status_code != HTTPStatus.OK or request.method != "POST" or request.url.path != write_gate.GRAPHQL_PATH:
        return False
    return write_gate.classified(request) is not None


def _record(gate: WriteGate, response: httpx.Response) -> None:
    limit = limit_of_response(response, time.time())
    if limit is not None:
        share(gate, response, limit.seconds)


def watcher(gate: WriteGate) -> Callable[[httpx.Response], None]:
    """httpx の応答のフック。二次レート制限なら、応答を返す前（`WriteGate` の送信のロックを放す前）に待ちの終わりを記録する。"""

    def watch(response: httpx.Response) -> None:
        if _watched(response):
            response.read()
            _record(gate, response)

    return watch


def async_watcher(gate: WriteGate) -> Callable[[httpx.Response], Awaitable[None]]:
    """`watcher` の非同期版。記録は送信のロックを持つ手順と同じ専用のスレッド（`write_gate._FINISHER`）で書く。"""

    async def watch(response: httpx.Response) -> None:
        if _watched(response):
            await response.aread()
            await asyncio.get_running_loop().run_in_executor(write_gate._FINISHER, _record, gate, response)

    return watch


def client_options(gate: Optional[WriteGate], remaining: Optional[Callable[[], float]] = None) -> dict[str, Any]:
    """githubkit のクライアントへ渡す throttler と応答のフック（`gate` が無ければ空）。

    `remaining`（待ちの予算）があれば、throttler は順番の待ちをその中に収める `gate.within(remaining)` にする（決定 10）。
    """
    if gate is None:
        return {}
    throttler = gate if remaining is None else gate.within(remaining)
    hooks = {"event_hooks": {"response": [watcher(gate)]}, "async_event_hooks": {"response": [async_watcher(gate)]}}
    return {"throttler": throttler, **hooks}


class _ThenCall(BaseThrottler):
    """順番を `inner` で取った後、送る直前に `call` を呼ぶ throttler（`once_client`）。`call` が例外を出せば、要求を送らずに出る。
    そのときは順番に `write_gate.Unsent` で知らせて予約を取り消させ（送らなかった試行で次の書き込みの間隔を延ばさない）、
    呼び手へは `call` の出した例外をそのまま返す。"""

    def __init__(self, inner: BaseThrottler, call: Callable[[], None]) -> None:
        self.inner, self.call = inner, call

    def _call(self) -> None:
        try:
            self.call()
        except Exception as exc:  # noqa: BLE001 ネットワーク: 送らずに出る理由はどの例外でも、予約を取り消してから元の例外へ戻す
            raise write_gate.Unsent(exc) from None

    @contextmanager
    def acquire(self, request: httpx.Request) -> Iterator[None]:
        try:
            with self.inner.acquire(request):
                self._call()
                yield
        except write_gate.Unsent as unsent:
            raise unsent.cause from None

    @asynccontextmanager
    async def async_acquire(self, request: httpx.Request) -> AsyncIterator[None]:
        try:
            async with self.inner.async_acquire(request):
                self._call()
                yield
        except write_gate.Unsent as unsent:
            raise unsent.cause from None


def once_client(api: Client, before_send: Callable[[], None]) -> Client:
    """`api` と同じ設定で、失敗（5xx・上限）を再試行で送り直さず、書き込みの順番（throttler）を取った後・送る直前に `before_send` を
    呼ぶクライアント。結果の分からない書き込みを、呼び手が今の状態を読み直して確かめるときに使う（#5099 の r2-3）。"""
    config = dataclasses.replace(api.config, throttler=_ThenCall(api.config.throttler, before_send), auto_retry=None)
    return type(api)(api.auth, config=config)


def deadline_client(api: Client, remaining: Callable[[], float]) -> Client:
    """`api` と同じ設定で、残りの秒 `remaining` が 0 以下なら何も送らずに `Expired` を出すクライアント（#4754）。

    確かめは送る直前（throttler の順番を取った後）なので、初回の送信にも githubkit の再送にも働く。再送の前の待ちが
    残りの秒を超える失敗は、サーバーの誤り（5xx）も再送しない。二次レート制限は再送せず、呼び手が再試行する。
    """

    def check() -> None:
        if remaining() <= 0:
            raise Expired

    retry = RetryWithin(remaining, write_gate.gate_of(api.config.throttler), every=True)
    config = dataclasses.replace(api.config, throttler=_ThenCall(api.config.throttler, check), auto_retry=retry)
    return type(api)(api.auth, config=config)


class RetryWithin:
    """githubkit の再試行の判断（既定の判断に、上限の待ちの残りを足す）。

    githubkit の既定は上限（rate limit）の解除の時刻まで同期で眠るため、待ちの予算を持つ呼び手（CI の監視）が
    数十分戻らない。githubkit が実際に眠る秒（`sdk_sleep`。`Retry-After: 0` なら 60 秒）が `remaining`（呼んだ時点で
    待ちに使える残りの秒）を越える上限（一次も二次も）は再試行せず、
    `GitHubError` の `retry_after` で呼び手へ返す。残りは呼び手が自分の予算の数え方で返す（`Watch.remaining` は
    ランナーの割り当ての待ちを予算に数えない）。サーバーの誤り（5xx）の再試行は既定のまま。`every` が真なら 5xx の再試行も
    同じ条件にし、残りが無ければ再試行しない。二次レート制限は再試行せず、呼び手（`threads.patient`）に任せる（`deadline_client`）。
    二次レート制限なら、打ち直すかに依らず `gate.block` で待ちの終わりをマシン全体へ知らせる（決定 7）。
    """

    def __init__(self, remaining: Callable[[], float], gate: Optional[WriteGate] = None, every: bool = False) -> None:
        self.remaining = remaining
        self.gate = gate
        self.every = every

    def __call__(self, exc: GitHubException, retry_count: int) -> RetryOption:
        if self.gate is not None and isinstance(exc, RequestFailed):
            limit = limit_of_failure(exc, time.time())
            if limit is not None:
                share(self.gate, exc.response.raw_response, limit.seconds if limit.hinted else backoff(retry_count))
        option = RETRY_DEFAULT(exc, retry_count)
        if self.every and isinstance(exc, SecondaryRateLimitExceeded):
            # 二次レート制限の再試行は呼び手（`threads.patient`）だけが持つ。ここでも再試行すると、呼び直すたびに githubkit の再試行の回数が戻り
            # 要求が増える。一次の上限は `patient` が扱わないので、解除までの待ちが残りに収まれば下の判断で再試行する
            return RetryOption(False)
        if option.do_retry and (self.every or isinstance(exc, RateLimitExceeded)):
            wait = sdk_sleep(option.retry_after.total_seconds() if option.retry_after else 0.0)
            left = self.remaining()
            if wait > left or (self.every and left <= 0):
                return RetryOption(False)
        return option


def sdk_sleep(seconds: float) -> float:
    """githubkit が打ち直しの前に実際に眠る秒。待ちの指定が無いか 0 秒（`Retry-After: 0`）なら 60 秒眠る（githubkit 0.17.1）。

    `RetryWithin` が予算と比べる秒で、打ち直しを見送った上限（`RateLimitExceeded`）の `retry_after` にも同じ秒を使う。"""
    return seconds or SDK_DEFAULT_SLEEP


def no_wait() -> float:
    """上限の待ちに使える残りの秒（0。上限を再試行しない）。"""
    return 0.0


def quota_of(label: str) -> str:
    """要求の名前（`GET /path`・`graphql`）から、上限に数えるスロット。"""
    return GRAPHQL if label == GRAPHQL else REST


# 要求を送り出す前に起きる httpx の失敗（接続・接続の待ち・接続の取り合い・プロキシ・URL の形）。読み取りと書き込みの
# 切れ目（`ReadTimeout`・`ReadError`・`WriteTimeout`・`RemoteProtocolError` など）は、GitHub が要求を受けた後でも起きる
BEFORE_SEND = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol)


def failure_of(exc: RequestFailed | RequestError | write_gate.Busy, label: str, detail_body: bool, now: float) -> Failure:
    """githubkit の失敗の写し。上限（`RateLimitExceeded`）と二次レート制限（本文で見分けた通常の 403 も）は回復までの秒を、
    HTTP の拒否は状態を添える。`detail_body` なら拒否の文へ応答の本文の先頭 300 字を足す。理由の全文は `reasons` が持つ。
    順番の待ちが予算に収まらない（`write_gate.Busy`）なら、送っていないので `busy_failure` で写す（決定 10）。"""
    if isinstance(exc, write_gate.Busy):
        return busy_failure(exc.seconds, label)
    if not isinstance(exc, RequestFailed):
        return Failure(f"GitHub へ届かない: {label}: {exc}", unreached=True, unsent=isinstance(exc.exc, BEFORE_SEND))
    status, text = exc.response.status_code, exc.response.raw_response.text
    reasons, limit = reasons_of(text), limit_of_failure(exc, now)
    if limit is not None:  # 二次の上限は待てば戻る（#3941）。0 秒の待ちは `limit_of` が読み替え済み
        detail = f"GitHub の上限（{quota_of(label)} のスロット・secondary rate limit）: {label}"
        recorded = _recorded(exc.response.raw_response, limit.seconds)
        quota = quota_of(label)
        return Failure(detail, status, limit.seconds, quota, secondary=True, hinted=limit.hinted, reasons=reasons, recorded=recorded)
    if isinstance(exc, RateLimitExceeded):  # 一次の上限。待ちは `RetryWithin` が予算と比べた秒にそろえる
        detail = f"GitHub の上限（{quota_of(label)} のスロット）: {label}"
        return Failure(detail, status, sdk_sleep(exc.retry_after.total_seconds()), quota_of(label), reasons=reasons)
    body = f": {text[:300]}" if detail_body else ""
    return Failure(f"GitHub が断った（{status}）: {label}{body}", status, reasons=reasons)


def graphql_failure(messages: str, response: httpx.Response, types: tuple[str, ...] = ()) -> Failure:
    """GraphQL の HTTP 200 の誤り（`messages` は誤りの `message` を `; ` でつないだ文）の写し。二次レート制限なら上限として写す。"""
    limit = limit_of(HTTPStatus.OK, response.headers, messages, time.time())
    if limit is None:
        return Failure(f"GraphQL の誤り: {messages}", types=types)
    detail = f"GitHub の上限（{GRAPHQL} のスロット・secondary rate limit）: {GRAPHQL}: {messages}"
    recorded = _recorded(response, limit.seconds)
    return Failure(detail, 0, limit.seconds, GRAPHQL, secondary=True, hinted=limit.hinted, reasons=(messages,), recorded=recorded)


def error_paths(errors: Iterable[Any], every_error: bool) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """GraphQL の誤り `errors` から（`GitHubError.paths`, `GitHubError.absent`）を作る。`every_error` が偽なら `NOT_FOUND` を載せない。"""
    told = [(tuple(e.path) if getattr(e, "path", None) else None, e.type) for e in errors if every_error or e.type != "NOT_FOUND"]
    return tuple(path for path, _ in told), tuple(path for path, kind in told if path and kind == "NOT_FOUND")


def graphql_limited(exc: RateLimitExceeded) -> Optional[Failure]:
    """githubkit が GraphQL の HTTP 200 の誤り（`RATE_LIMITED`）から作った上限が二次レート制限なら、その写し。ほかは None。"""
    if exc.response.status_code != HTTPStatus.OK:
        return None
    messages = "; ".join(e.message for e in exc.response.parsed_data.errors)
    failure = graphql_failure(messages, exc.response.raw_response)
    return failure if failure.secondary else None


def busy_failure(seconds: float, label: str) -> Failure:
    """順番の待ちが予算に収まらない（`write_gate.Busy`）の写し。上限の待ちが予算を越えたときと同じく `retry_after` を持つ。"""
    return Failure(f"書き込みの順番の待ち（{seconds:.1f} 秒）が予算に収まらない: {label}", 0, seconds, quota_of(label), unsent=True)


def tell(gate: Optional[WriteGate], secondary: bool, retry_after: Optional[float], recorded: bool = False) -> None:
    """二次レート制限なら、待ちの終わりを `gate` へ知らせる（決定 7）。`recorded`（同じ応答について知らせ済み）なら知らせ直さない。"""
    if secondary and retry_after is not None and gate is not None and not recorded:
        gate.block(retry_after)
