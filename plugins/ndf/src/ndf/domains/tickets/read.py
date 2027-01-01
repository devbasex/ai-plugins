"""Redmine のチケットの読み取りとコピー（#5418）。

redmine-cli（`redmine`）を使えるかどうかで Redmine かコピーかを選ぶ。CLI の無いプロセスは Redmine へ接続せず、コピーだけを読む
（不変条件 I1）。NDF は API キーを扱わず、接続先と資格情報は CLI の管理に従う（#5574）。

コピーは `tickets/<所有者>/<リポジトリ>/copies/<接続先>/<番号>.json`。一時ファイルからの置き換えで書くので、同時に読んでも壊れない。
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import redmine
from ndf.adapters.redmine import Client, Kind, RedmineError, SearchResult
from ndf.contracts import limits
from ndf.core import issue_body, places
from ndf.core.tracker import FILTER_KEY, ConfigError, CopyUnavailable, Ticket, ticket_ref
from ndf.domains.tickets import ticket_filter
from ndf.domains.tickets.context import TicketsContext

# 100 件ずつ読む（Redmine の 1 ページの上限）
_CHUNK = 100

Version = dict[str, Any]
# プロセスで 1 回だけ読む値（設定の検査・プロジェクトの ID・利用者の ID・状態の一覧）。`forget` で消す
_cache: dict[tuple[Any, ...], Any] = {}


def reset_cache() -> None:
    """プロセスで覚えた値を消す（テスト用）。"""
    _cache.clear()


def _process_once(key: tuple[Any, ...], make: Any) -> Any:
    if key not in _cache:
        _cache[key] = make()
    return _cache[key]


class ClosedStates(NamedTuple):
    """番号ごとの開閉。`closed` は読めた番号の閉じているか、`unread` は読めなかった番号、`reason` は読めなかった理由と直し方（すべて読めたら `None`）。"""

    closed: dict[int, bool]
    unread: frozenset[int]
    reason: Optional[str]


def client_of(ctx: TicketsContext) -> Client:
    """redmine-cli を呼ぶ `Client` を作る。CLI が無ければ `RedmineError(Kind.no_cli)`（接続しない）。"""
    if not redmine.available():
        raise RedmineError(Kind.no_cli, redmine.no_cli_reason())
    return Client(runner=ctx.runner)


# --- プロジェクト・利用者・状態の一覧 ---


def project_id(ctx: TicketsContext) -> int:
    """設定のプロジェクトの数値の ID（1 プロセスに 1 回読む）。"""

    def read() -> int:
        found = client_of(ctx).project_id(ctx.cfg.project)
        if found is None:
            raise RedmineError(Kind.not_found, f"プロジェクト {ctx.cfg.project} が見つからない")
        return found

    return _process_once(("project", ctx.state, ctx.cfg.endpoint, ctx.cfg.project), read)


def current_user(ctx: TicketsContext) -> int:
    """キーの利用者の ID（1 プロセスに 1 回読む）。"""
    return _process_once(("user", ctx.state, ctx.cfg.endpoint), lambda: client_of(ctx).current_user())


def known_user(ctx: TicketsContext) -> Optional[int]:
    """チケットの担当者と照らす本人（キーの利用者）の ID。利用者を読む権限か口が無ければ None（#7113）。"""
    try:
        return current_user(ctx)
    except RedmineError as exc:
        if exc.kind in (Kind.forbidden, Kind.not_found):
            return None
        raise


def statuses(ctx: TicketsContext) -> dict[int, bool]:
    """状態の ID ごとの `is_closed`（1 プロセスに 1 回読む）。"""
    return _process_once(("statuses", ctx.state, ctx.cfg.endpoint), lambda: client_of(ctx).statuses())


def with_closed(ctx: TicketsContext, raw: Mapping[str, Any]) -> dict[str, Any]:
    """`is_closed` が `None` なら、`status_id` を状態の一覧と照らして決めた値を入れて返す。状態の一覧に無い ID は `unknown_status`。"""
    out = dict(raw)
    if out.get("is_closed") is not None:
        return out
    known = statuses(ctx)
    status_id = out.get("status_id")
    if status_id not in known:
        raise RedmineError(Kind.unknown_status, f"チケット {ticket_ref(out['number'])} の状態 {status_id} が状態の一覧に無い")
    out["is_closed"] = known[status_id]
    return out


def is_closed_status(ctx: TicketsContext, number: int, status_id: int) -> bool:
    """チケット `number` の履歴にある状態 `status_id` が完了の扱いか。状態の一覧に無い ID は `unknown_status`（#8046）。"""
    return bool(with_closed(ctx, {"number": number, "status_id": status_id})["is_closed"])


# --- コピー ---


def _read_clock() -> datetime:
    return datetime.now(UTC)


def owner_only_dir(ctx: TicketsContext, *parts: str) -> Path:
    """`ctx.state` の下の保存先（所有者だけの権限）を作って返す。リポジトリのworktreeの中なら、何も作らずに止まる。"""
    path = ctx.state.joinpath(*parts)
    for parent in (path, *path.parents):
        if os.path.lexists(parent / ".git"):
            raise places.PlaceError(
                "precondition", f"{path} が Git のworktreeの中にある。環境変数 NDF_STATE_HOME か XDG_STATE_HOME を直す", (path,)
            )
    path.mkdir(parents=True, exist_ok=True)
    for made in (path, *(p for p in path.parents if p == ctx.state or ctx.state in p.parents)):
        os.chmod(made, 0o700)
    return path


def write_owner_only(path: Path, text: str) -> None:
    """所有者だけが読める（0600）ファイルを一時ファイルからの置き換えで書く。"""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_path(ctx: TicketsContext, number: int) -> Optional[Path]:
    endpoint = ctx.endpoint_id
    return None if endpoint is None else ctx.state / "copies" / endpoint / f"{int(number)}.json"


def save_copy(ctx: TicketsContext, ticket: Ticket, settled: bool = True) -> None:
    """コピーを置き換える。`settled` が偽（書いた後の読み直し）のコピーは、`ensure_copies` が次の呼び出しで読み直す。"""
    endpoint = ctx.endpoint_id
    if endpoint is None:
        return
    folder = owner_only_dir(ctx, "copies", endpoint)
    doc = {"raw": dict(ticket.raw), "read_at": ticket.read_at, "settled": settled}
    write_owner_only(folder / f"{int(ticket.raw['number'])}.json", json.dumps(doc, ensure_ascii=False))


def _load_copy_doc(ctx: TicketsContext, number: int) -> Optional[tuple[Ticket, bool]]:
    path = _copy_path(ctx, number)
    if path is None:
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return Ticket.of(doc["raw"], doc["read_at"]), bool(doc["settled"])
    except (OSError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 無い・壊れたコピーは無いものとして読み直す
        return None


def read_copy(ctx: TicketsContext, number: int) -> Ticket:
    """今の接続先のコピー。無ければ `CopyUnavailable`。"""
    found = _load_copy_doc(ctx, number)
    if found is None:
        raise CopyUnavailable(
            f"チケット {ticket_ref(number)} のコピーが無い（redmine-cli を使える会話で `ndf tickets show {number}` を打つ）"
        )
    return found[0]


def drop_copy(ctx: TicketsContext, number: int) -> None:
    """401・403・404 のチケットのコピーを消す。"""
    path = _copy_path(ctx, number)
    if path is not None:
        path.unlink(missing_ok=True)


def ticket(ctx: TicketsContext, number: int) -> Ticket:
    """キーがあれば Redmine を読んでコピーを置き換え、無ければコピーを返す。401・403・404 ではコピーを消して `RedmineError`。"""
    if not redmine.available():
        return read_copy(ctx, number)
    client = client_of(ctx)
    try:
        raw = client.ticket(number)
    except RedmineError as exc:
        if exc.kind in (Kind.auth, Kind.forbidden, Kind.not_found):
            drop_copy(ctx, number)
        raise
    found = Ticket.of(with_closed(ctx, raw), _read_clock().isoformat())
    save_copy(ctx, found)
    return found


# --- 一覧・検索・バージョン ---


def ticket_list(ctx: TicketsContext, params: Mapping[str, str], max_pages: Optional[int] = None) -> list[Ticket]:
    """一覧を全ページ読む（キーが必須。コピーは置き換えない）。`project_id` があれば、設定の `include_subprojects` が偽のとき
    サブプロジェクトのチケットは含めない。"""
    return list(_iter_tickets(ctx, {**params, **(subproject_params(ctx) if "project_id" in params else {})}, max_pages))


def _iter_tickets(ctx: TicketsContext, params: Mapping[str, str], max_pages: Optional[int] = None) -> Iterator[Ticket]:
    """条件 `params` のままの一覧を、読めた順に返す（読む側が途中でやめれば、残りのページは読まない）。"""
    now = _read_clock().isoformat()
    for raw in client_of(ctx).tickets(params, max_pages):
        yield Ticket.of(with_closed(ctx, raw), now)


def subproject_params(ctx: TicketsContext) -> dict[str, str]:
    """一覧の条件に足す、サブプロジェクトの扱い。含めない設定なら `subproject_id=!*`、含める設定なら何も足さない。"""
    return {} if ctx.cfg.include_subprojects else {"subproject_id": "!*"}


# --- 抽出条件（`issues.redmine.filter`。#7178）---

# 設定のプロジェクトのすべてが当たる条件
WHOLE = ticket_filter.TicketFilter((), {}, {}, ticket_filter.Choice())


def project_params(ctx: TicketsContext, rule: ticket_filter.TicketFilter) -> list[dict[str, str]]:
    """条件の対象のプロジェクトごとの、一覧の条件。条件にプロジェクトが無ければ設定の `project`。"""
    if not rule.projects:
        return [{"project_id": ctx.cfg.project, **subproject_params(ctx)}]
    return [{"project_id": str(p.id), **({} if p.include_subprojects else {"subproject_id": "!*"})} for p in rule.projects]


def fits_filter(rule: ticket_filter.TicketFilter, found: Ticket) -> bool:
    """プロジェクトのほかの条件に当たるか。NDF が後から書き換える NDF のまとまりは、語の条件で見ない。"""
    split = issue_body.split_body(found.description)
    return not ticket_filter.misses(rule, found.raw, f"{found.subject}\n{split.before}{split.after}")


def target_tickets(ctx: TicketsContext, params: Mapping[str, str]) -> list[Ticket]:
    """一覧の条件 `params` に合うチケットのうち、このリポジトリの対象のもの（キーが必須）。抽出条件が無ければ設定のプロジェクトのすべて。"""
    rule = ctx.filter
    if rule is None:
        return ticket_list(ctx, {"project_id": ctx.cfg.project, **params})
    found: dict[int, Ticket] = {}
    for project in project_params(ctx, rule):
        found.update({int(t.number): t for t in _iter_tickets(ctx, {**params, **project}) if fits_filter(rule, t)})
    return list(found.values())


def recent_query(status: str) -> dict[str, str]:
    """状態が `status` のチケットを、新しく変わった順に読む一覧の条件。"""
    return {"status_id": status, "sort": "updated_on:desc"}


class Capped(NamedTuple):
    """上限つきで読んだ一覧。`pages` は使ったページ数、`complete` は読み切ったか。"""

    tickets: list[Ticket]
    pages: int
    complete: bool


def capped_tickets(ctx: TicketsContext, rule: Optional[ticket_filter.TicketFilter], params: Mapping[str, str], pages: int) -> Capped:
    """条件 `rule` のプロジェクトの中のチケットを、合わせて `pages` ページまで読む（ほかの条件は見ない）。`rule` が無ければ見えるすべてから読む。"""
    scopes: list[dict[str, str]] = [{}] if rule is None else project_params(ctx, rule)
    found: dict[int, Ticket] = {}
    used, complete = 0, True
    for i, project in enumerate(scopes):
        room = -(-(pages - used) // (len(scopes) - i))  # 残りのプロジェクトで分ける（切り上げ）
        got = list(islice(_iter_tickets(ctx, {**params, **project}), room * _CHUNK))
        used += min(room, len(got) // _CHUNK + 1)
        complete = complete and len(got) < room * _CHUNK
        found.update({int(t.number): t for t in got})
    return Capped(list(found.values()), used, complete)


def open_targets(ctx: TicketsContext) -> list[Ticket]:
    """このリポジトリの対象の開いたチケット。抽出条件に当たるチケットが、閉じたものも含めて 1 件も無ければ `ConfigError`。

    条件の書き誤りを、流すチケットが無くなったことと取り違えないためである。"""
    found = target_tickets(ctx, {"status_id": "open"})
    if not found and ctx.filter is not None:
        _need_any_target(ctx, ctx.filter)
    return found


def _need_any_target(ctx: TicketsContext, rule: ticket_filter.TicketFilter) -> None:
    pages = int(limits.value("redmine.request", "pages"))
    for project in project_params(ctx, rule):
        try:
            if any(fits_filter(rule, t) for t in _iter_tickets(ctx, {**recent_query("*"), **project}, pages)):
                return
        except RedmineError as exc:
            if exc.kind != Kind.too_many:
                raise
    raise ConfigError(
        f"{FILTER_KEY} に当たるチケットが 1 件も無い（閉じたものも含めて、プロジェクトごとに新しい {pages * _CHUNK} 件まで調べた）。"
        "プロジェクトの全部には広げない。条件を直す"
    )


def targets_among(ctx: TicketsContext, numbers: Collection[int]) -> set[int]:
    """番号 `numbers`（閉じたものも含む）のうち、このリポジトリの対象のもの。抽出条件が無ければ読まずにすべて。"""
    if ctx.filter is None:
        return set(numbers)
    return {int(t.number) for query in number_queries(sorted(numbers)) for t in target_tickets(ctx, query)}


def left_targets(ctx: TicketsContext, numbers: Collection[int], since: str) -> set[int]:
    """対象だった番号 `numbers` のうち、`since` の後に変わって対象から外れたもの。

    対象の一覧の差分には外れたチケットが現れないので、番号で読む。抽出条件が無ければ読まずに空。"""
    if ctx.filter is None:
        return set()
    queries = [{**query, **redmine.updated_since(since)} for query in number_queries(sorted(numbers))]
    changed = {int(t.number) for query in queries for t in ticket_list(ctx, query)}
    return changed - targets_among(ctx, changed)


def number_queries(numbers: Sequence[int]) -> Iterator[dict[str, str]]:
    """番号のチケットを、閉じたものも含めて `_CHUNK` 件ずつ照会する一覧の条件。番号は渡された順に分ける（重複は呼び出し側が除く）。"""
    for start in range(0, len(numbers), _CHUNK):
        yield {"issue_id": ",".join(map(str, numbers[start : start + _CHUNK])), "status_id": "*"}


def search_all(ctx: TicketsContext, words: str) -> SearchResult:
    """設定のプロジェクトの開いた・閉じたチケットを検索する（キーが必須）。`include_subprojects` が真なら子プロジェクトも含める。

    重複を探すためのものなので、抽出条件では絞らない。条件のプロジェクトは、設定のプロジェクトに足して探す。"""
    pages = int(limits.value("redmine.request", "pages"))
    client = client_of(ctx)
    mine = client.search(ctx.cfg.project, words, pages, ctx.cfg.include_subprojects)
    if ctx.filter is None or not ctx.filter.projects:
        return mine
    got = [mine, *(client.search(str(p.id), words, pages, p.include_subprojects) for p in ctx.filter.projects)]
    rows = {row["number"]: row for found in got for row in found.results}
    return SearchResult(list(rows.values()), all(found.complete for found in got))


def version_list(ctx: TicketsContext) -> list[Version]:
    """設定のプロジェクトで使える対象バージョン（キーが必須）。"""
    return client_of(ctx).versions(ctx.cfg.project)


# --- `issues/` の文書の片付け ---


def _closed_in_chunk(ctx: TicketsContext, client: Client, query: Mapping[str, str]) -> tuple[dict[int, bool], Optional[str]]:
    """1 回の照会（`number_queries` の 1 つ）の開閉を読む。`(読めた開閉, 読めなかった理由)`。"""
    closed: dict[int, bool] = {}
    reason: Optional[str] = None
    try:
        for raw in client.tickets(query):
            try:
                closed[int(raw["number"])] = bool(with_closed(ctx, raw)["is_closed"])
            except RedmineError as exc:
                reason = reason or str(exc)
    except RedmineError as exc:
        reason = reason or str(exc)
    return closed, reason


def closed_states(ctx: TicketsContext, numbers: Iterable[int]) -> ClosedStates:
    """番号をまとめた一覧の照会で開閉を読む。コピーを読まず、置き換えない。読めなかった番号は `unread` にして理由を `reason` に入れる。"""
    wanted = sorted({int(n) for n in numbers})
    if not wanted:
        return ClosedStates({}, frozenset(), None)
    try:
        client = client_of(ctx)
    except RedmineError as exc:
        return ClosedStates({}, frozenset(wanted), str(exc))
    closed: dict[int, bool] = {}
    reason: Optional[str] = None
    for query in number_queries(wanted):
        got, why = _closed_in_chunk(ctx, client, query)
        closed.update(got)
        reason = reason or why
    unread = frozenset(wanted) - closed.keys()
    if unread and reason is None:
        reason = f"チケット {len(unread)} 件が応答に無い（削除されたか、キーの利用者に見えない）"
    return ClosedStates(closed, unread, reason)
