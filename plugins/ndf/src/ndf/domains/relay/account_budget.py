"""API キーの付与の予算: 付与（額・期間）の登録・NDF の費用の記録・残り（#5935）。

残り = 付与の額 − 期間の消費。期間の消費は、Analytics API の値（`data_refreshed_at` まで。ほかのマシンと手作業の分を含む）と、
それより後のこのマシンの NDF の費用の記録の和である。`ndf run` の呼び出しは、残りから余裕（`relay.key-budget` の `reserve`）と
同時に動いている呼び出しの見込みを引いた額に、1 回の見込みの費用が入るキーだけを並びに入れる。

数えられないキー（付与が無い・期限切れ・管理用の資格情報が無いか切れた）は並びに入れず、`ndf run` の復帰先にだけ使う（対話の会話では使わない。#6230）。

- `<保存先>/.key-costs/<名前>.jsonl`: NDF が起動した呼び出しの費用（`at`・`usd`）
- `<保存先>/.key-costs/<名前>.json`: 最後に読んだ消費（`relay.key-budget` の秒の間は読み直さない）
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Mapping, NamedTuple, Optional, Sequence

import httpx

from ndf.contracts import limits
from ndf.domains.relay import account_admin, account_lease
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_decide import KEY_PREFIX, Usage
from ndf.domains.relay.account_metered import MeteredError, amount, key_row

POLICY = "relay.key-budget"
COSTS_DIR = ".key-costs"
# 付与の状態。READY だけを並びに入れる。SPENT（残高切れ・残り無し）と UNREAD（一時的に読めない）は、付与の額を超えうるので復帰先にも使わない
READY, NO_GRANT, EXPIRED, SPENT, NO_ADMIN, UNREAD = "ready", "no_grant", "expired", "spent", "no_admin", "unread"
FALLBACK = (NO_GRANT, EXPIRED, NO_ADMIN)
STATE_TEXT = {
    EXPIRED: "付与の期限切れ",
    SPENT: "残高切れ",
    NO_ADMIN: "サインインし直しが必要",
    UNREAD: "消費を取れない",
}
NOTES = {
    EXPIRED: "ndf-relay: API キー {name} の付与の期限が過ぎた。次の付与を ndf relay account api-key-grant {name} <額> <付与の日時> <有効期限> で登録する",
    NO_ADMIN: "ndf-relay: API キー {name} の消費を読めない（管理用の資格情報が無いか切れた）。ndf relay account api-key-admin {name} でサインインし直す",
}


class Grant(NamedTuple):
    """付与 1 つ。`start`・`end` は付与の日時と有効期限（Unix 秒）。"""

    usd: float
    start: float
    end: float

    def row(self) -> dict[str, Any]:
        return {"usd": self.usd, "granted_at": reg.iso_utc(self.start), "expires_at": reg.iso_utc(self.end)}


class Budget(NamedTuple):
    """API キー 1 本の予算。`left` は付与の額 − 期間の消費、`room` は次の呼び出しに使える額（数えられなければ None）。"""

    name: str
    state: str
    grant: Optional[Grant] = None
    left: Optional[float] = None
    room: Optional[float] = None

    @property
    def fits(self) -> bool:
        return self.state == READY and self.room is not None and self.room >= call_usd()

    def usage(self) -> Usage:
        """選ぶ並びの行（入りきるキーだけで作る）。予算の期限を 7 日の窓のリセットの代わりに置く。"""
        return Usage(KEY_PREFIX + self.name, None, None, None, self.grant.end if self.grant else None, False)


def _share(name: str) -> float:
    ratios = limits.policy(POLICY).ratios
    assert ratios is not None  # 方針のファイルが必ず持つ
    return float(ratios[name])


def _unix_time(at: Any) -> Optional[float]:
    """ISO 8601 の時刻（時間帯が無ければ利用者の時間帯）→ Unix 秒。読めなければ None。"""
    try:
        return datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):  # noqa: NDF401 利用者の入力: 読めない時刻は呼び手が誤りの文言で止めるか、付与が無いとして扱う
        return None


# ---------------------------------------------------------------- 付与の登録


def parse_grant(usd: Optional[str], granted_at: Optional[str], expires_at: Optional[str]) -> Optional[Grant]:
    """引数の付与。どれも無ければ None、欠けか形の誤りは `MeteredError`。"""
    if usd is None and granted_at is None and expires_at is None:
        return None
    if usd is None or granted_at is None or expires_at is None:
        raise MeteredError("input_missing", "付与は額・付与の日時・有効期限の 3 つを渡す")
    value, start, end = amount(usd), _unix_time(granted_at), _unix_time(expires_at)
    if value is None or start is None or end is None or start >= end:
        raise MeteredError("invalid", "付与の日時と有効期限は ISO 8601（例 2027-01-06T03:39+09:00）で、有効期限を後にする")
    return Grant(value, start, end)


def add_grant(store: Path, name: str, grant: Grant) -> dict[str, Any]:
    """登録済みの API キーに付与を足す（同じ付与の日時なら置き換える）。残高切れの記録を消す。"""
    with reg.locked(store, reg.BOOK_LOCK):
        book = reg.read_book(store)
        row = key_row(book, name)
        row["grants"] = [
            g.row() for g in sorted([*(g for g in _grants(row) if int(g.start) != int(grant.start)), grant], key=lambda g: g.end)
        ]
        row.pop("spent_until", None)
        reg.write(reg.book_path(store), book)
    return {"name": name, "kind": "api_key", **list_cells(Budget(name, READY, grant)), "use": str(book.get("use"))}


def _grants(row: Mapping[str, Any]) -> list[Grant]:
    rows = row.get("grants")
    out = []
    for g in rows if isinstance(rows, list) else []:
        usd, start, end = (
            (reg.positive(g.get("usd")), _unix_time(g.get("granted_at")), _unix_time(g.get("expires_at")))
            if isinstance(g, dict)
            else (None,) * 3
        )
        if usd is not None and start is not None and end is not None:
            out.append(Grant(usd, start, end))
    return out


# ---------------------------------------------------------------- NDF の費用の記録


def _costs_path(store: Path, name: str, suffix: str) -> Path:
    return store / COSTS_DIR / f"{name}{suffix}"


def spend(store: Path, name: str, usd: float, now: float) -> None:
    """NDF が起動した呼び出し 1 回の費用を足す。"""
    path = _costs_path(store, name, ".jsonl")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now, "usd": usd}) + "\n")


def _ledger_since(store: Path, name: str, since: float) -> float:
    """`since` より後の NDF の費用の記録の和。"""
    try:
        lines = _costs_path(store, name, ".jsonl").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:  # noqa: NDF401 ファイル: まだ起動していないキーは費用の記録が無い
        return 0.0
    return sum(float(r["usd"]) for r in map(json.loads, lines) if r["at"] > since)


@contextmanager
def holding_key(store: Path, name: str) -> Iterator[None]:
    """呼び出しが動いている間、使用の届けを置く（同時に動いている呼び出しの見込みの費用を数えるため）。"""
    target = KEY_PREFIX + name
    lease = account_lease.new_lease(store, target, "", account_lease.CALL)
    try:
        yield
    finally:
        account_lease.drop_lease(store, target, lease)


def call_usd() -> float:
    """`ndf run` の 1 回の呼び出しが使う見込みの費用（USD）。費用を読めずに終わった呼び出しもこの額で数える。"""
    return _share("call.usd")


def mark_spent(store: Path, name: str, now: float) -> None:
    """残高切れのエラーを受けたキーを、今の付与の有効期限まで外す。付与の登録が無ければ期限が分からないので書かない。"""
    with reg.locked(store, reg.BOOK_LOCK):
        book = reg.read_book(store)
        row = book["keys"].get(name)
        grant = _grant_now(row, now) if isinstance(row, dict) else None
        if grant is not None:
            row["spent_until"] = reg.iso_utc(grant.end)
            reg.write(reg.book_path(store), book)


# ---------------------------------------------------------------- 残り


def is_spent(row: Any, now: float) -> bool:
    """登録簿の 1 行が、残高切れで外している間か。"""
    until = _unix_time(row.get("spent_until")) if isinstance(row, dict) else None
    return until is not None and now < until


def _grant_now(row: Mapping[str, Any], now: float) -> Optional[Grant]:
    """今使える付与のうち、有効期限の最も早いもの。"""
    return min((g for g in _grants(row) if g.start <= now < g.end), key=lambda g: g.end, default=None)


def _book_state(book: Mapping[str, Any], row: Mapping[str, Any], now: float) -> tuple[str, Optional[Grant]]:
    """登録簿だけで分かる状態と、今の付与。"""
    grant = _grant_now(row, now)
    if is_spent(row, now):
        return SPENT, grant
    if grant is None:
        return (EXPIRED if any(g.end <= now for g in _grants(row)) else NO_GRANT), None
    if not row.get("api_key_id") or not account_admin.orgs(book).get(row.get("org")):
        return NO_ADMIN, grant
    return READY, grant


def _saved(store: Path, name: str) -> dict[str, Any]:
    try:
        got = json.loads(_costs_path(store, name, ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):  # ファイル: 無い・壊れたキャッシュは読み直す
        return {}
    return got if isinstance(got, dict) else {}


class Source(NamedTuple):
    """残りを読む元: アカウントの保存先・環境・今の時刻と、要求の転送（テストが差し替える）。"""

    store: Path
    environ: Mapping[str, str]
    now: float
    transport: Optional[httpx.BaseTransport] = None


def _analytics_spent(src: Source, name: str, book: Mapping[str, Any], grant: Grant) -> account_admin.Spent:
    """付与の期間の Analytics API の消費。新しいキャッシュがあれば読み直さない。資格情報が切れていれば、キャッシュに記録して `Refused`。"""
    store, environ, now, transport = src
    row = book["keys"][name]
    key = [row["api_key_id"], grant.start]
    saved = _saved(store, name)
    if saved.get("key") == key and not saved.get("refused") and 0 <= now - saved["at"] < limits.seconds(POLICY):
        return account_admin.Spent(saved["usd"], saved["until"])
    path = _costs_path(store, name, ".json")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        headers = account_admin.headers_of(store, environ, account_admin.orgs(book)[row["org"]])
        got = account_admin.read_spent(headers, row["api_key_id"], grant.start, now, transport)
    except account_admin.Refused:
        reg.write(path, {"key": key, "refused": True})
        raise
    reg.write(path, {"key": key, "at": now, "usd": got.usd, "until": got.until})
    return got


def budget_of(src: Source, name: str, book: Mapping[str, Any]) -> Budget:
    """API キー `name` の今の予算。"""
    store, now = src.store, src.now
    state, grant = _book_state(book, book["keys"][name], now)
    if state != READY or grant is None:
        return Budget(name, state, grant)
    try:
        got = _analytics_spent(src, name, book, grant)
    except account_admin.Refused:  # サインインし直すまで数えられない
        return Budget(name, NO_ADMIN, grant)
    except account_admin.Unread:  # 一時的な失敗。次の呼び出しで読み直す
        return Budget(name, UNREAD, grant)
    left = grant.usd - got.usd - _ledger_since(store, name, got.until)
    busy = len(reg.alive_leases(store, KEY_PREFIX + name)) * call_usd()
    room = left - grant.usd * _share("reserve") - busy
    return Budget(name, READY if left > 0 else SPENT, grant, left, room)


def budgets(store: Path, environ: Mapping[str, str], now: float, transport: Optional[httpx.BaseTransport] = None) -> list[Budget]:
    """登録済みの API キーの予算（名前の順）。登録簿が壊れていれば空。"""
    try:
        book = reg.read_book(store)
    except reg.AccountError:  # 壊れた登録簿のキーは使わない（一覧が警告を出す）
        return []
    return [
        budget_of(Source(store, environ, now, transport), n, book) for n in sorted(book["keys"]) if reg.row_key(book["keys"][n]) is not None
    ]


def notes(found: Sequence[Budget]) -> list[str]:
    """人の操作で直るキーの知らせ（次の付与の登録・サインインし直し）。"""
    return [NOTES[b.state].format(name=b.name) for b in found if b.state in NOTES]


def local_notes(store: Path, now: float) -> list[str]:
    """通信をせずに、登録簿と最後に読んだ結果だけで分かる知らせ（ラッパーの起動で出す）。"""
    try:
        book = reg.read_book(store)
    except reg.AccountError:  # 壊れた登録簿のキーは使わない（一覧が警告を出す）
        return []
    found = []
    for name in sorted(n for n, row in book["keys"].items() if isinstance(row, dict)):
        state, grant = _book_state(book, book["keys"][name], now)
        found.append(Budget(name, NO_ADMIN if state == READY and _saved(store, name).get("refused") else state, grant))
    return notes(found)


def list_cells(b: Budget) -> dict[str, Any]:
    """一覧の行に足す値。付与の無いキーには足さない。"""
    if b.grant is None:
        return {"state": STATE_TEXT[b.state]} if b.state in STATE_TEXT else {}
    out: dict[str, Any] = {"grant_usd": b.grant.usd, "left_usd": b.left, "grant_expires_at": reg.iso_utc(b.grant.end)}
    return out if b.state not in STATE_TEXT else {**out, "state": STATE_TEXT[b.state]}
