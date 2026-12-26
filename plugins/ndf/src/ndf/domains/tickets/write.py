"""Redmine のチケットへの書き込みと読み直し（#5418）。Redmine へ書く関数（`Client.create`・`update`）を呼ぶのはこのモジュールだけ。

各操作は Redmine へ直接書き、書いた後に読み直して反映を確かめる（成功の応答だけを根拠にしない）。

- 起票と注記（状態の変更の理由の注記を含む）は識別子（`ident_of`）と書き込みの記録（`writes.jsonl`）を持つ。同じ識別子の行を読み、
  反映済みなら送らず、結果の分からない送信（送信中・結果不明）は識別子で探す。識別子ごとのロックを、記録を読んでから結果の行を足すまで持つ
- 反映済みにならずに停止した起票と注記は、停止理由によらず下書き（`drafts/<識別子>.json`）を残す
- 本文の更新・状態の値・属性の変更は、読んだ値と同じなら送らない。書き込みの記録は使わない
- 許可の表（`FIELDS`・`OWNED`）で、操作が決める名前と表に無い名前をどの経路でも断る
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from enum import StrEnum, auto
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple, Optional

from filelock import FileLock, Timeout

from ndf.adapters import http, private_rows
from ndf.adapters.redmine import Client, Kind, RedmineError, lf
from ndf.contracts import limits
from ndf.core import issue_body
from ndf.core.tracker import FILTER_KEY, ConfigError, Note, Overwrite, Ticket, WriteError, WriteResult, ticket_ref
from ndf.domains.tickets import read, ticket_filter
from ndf.domains.tickets.context import TicketsContext

LOCK_LIMIT = "tickets.write-lock"
# 本文の NDF のまとまりの位置を示す目印の行（`show` が返し、`edit` が読む）
BLOCK_MARK = "<!-- ndf-block -->"

_CREATE = frozenset(
    {
        "tracker_id",
        "priority_id",
        "assigned_to_id",
        "category_id",
        "fixed_version_id",
        "start_date",
        "due_date",
        "estimated_hours",
        "done_ratio",
        "custom_fields",
    }
)
# `--field` で足せる項目（操作 → 名前の集合）
FIELDS: dict[str, frozenset[str]] = {"create": _CREATE, "status": _CREATE - {"tracker_id"}, "note": frozenset()}
# 操作が自分で決める名前。どの経路からも上書きさせない
OWNED: dict[str, frozenset[str]] = {
    "create": frozenset({"project_id", "subject", "description", "parent_issue_id"}),
    "status": frozenset({"status_id", "notes"}),
    "note": frozenset({"notes"}),
}
# 内容のファイルと下書きが持てる、起票の項目
CONTENT = ("subject", "description", "parent_issue_id")
# 属性の変更で送れる項目（担当者は本人を付ける `assign_self` が、題はリファクタリングの Issue の書き直しで送る。#6534）
ATTRS = frozenset({"fixed_version_id", "parent_issue_id", "subject", "assigned_to_id"})
_LOCK_KINDS = ("lock", "field")
# 送ったが結果が分からない失敗の種類（ヘッダーを書き終えた後の無応答・5xx・番号の無い成功の応答）
_UNKNOWN_KINDS = frozenset({Kind.timeout, Kind.server, Kind.no_id, Kind.bad_body, Kind.too_large})
_OP_NOTE, _OP_CREATE, _OP_CLOSE = "note", "create", "close"
_NUMBER = re.compile(r"-?\d+(\.\d+)?")


class Op(StrEnum):
    """許可の表の操作の名前。"""

    create = auto()
    status = auto()
    note = auto()


class Phase(StrEnum):
    """書き込みの記録の状態。"""

    sending = auto()
    applied = auto()
    unknown = auto()
    unconfirmed = auto()
    failed = auto()


class WriteRow(NamedTuple):
    """書き込みの記録の 1 行。今の値は同じ識別子の最後の行。本文・題・注記の全文とキーは持たない。"""

    ident: str
    op: str
    endpoint: str
    target: str
    digest: str
    phase: str
    user: int
    at: str
    number: Optional[int]


class Job(NamedTuple):
    """記録の行に書く、1 件の書き込みの固定の項目。"""

    ident: str
    op: str
    target: str
    digest: str
    user: int


class StatusOpts(NamedTuple):
    """`set_status` の任意の項目。`fields` は `--field` の項目、`resend` は結果の分からない 1 件を送り直す指定。"""

    fields: Mapping[str, Any] = MappingProxyType({})
    resend: bool = False


def _clock_now() -> datetime:
    return datetime.now(UTC)


def _ticket_key(name: str) -> str:
    """送った名前を `to_ticket` の名前へ読み替える。"""
    return name.replace("issue_", "")


# --- 識別子・許可の表・状態の ID ---


def ident_of(ctx: TicketsContext, target: str, op: str, origin: str) -> str:
    """リポジトリ・接続先・対象・操作・由来のキーを並べた値の SHA-256 の先頭 16 文字。内容（本文や題）は含めない。"""
    repo = "/".join(ctx.state.parts[-2:])
    endpoint = "" if ctx.endpoint_id is None else ctx.endpoint_id
    text = "\n".join((repo, endpoint, str(target), op, origin))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def allowed_fields(op: str, fields: Mapping[str, Any], source: str) -> dict[str, Any]:
    """`fields` の名前を許可の表と突き合わせる。表に無い名前と操作が決める名前は、経路 `source` を示して `WriteError("field")`。"""
    for name in fields:
        if name in OWNED[op] or name not in FIELDS[op]:
            allowed = "・".join(sorted(FIELDS[op])) or "無し"
            raise WriteError("field", f"{source} の項目 {name} は {op} では渡せない（足せる項目: {allowed}）", fields=(name,))
    return dict(fields)


def check_statuses(ctx: TicketsContext) -> None:
    """`done`・`rejected` の状態が閉じた状態、`reopen` が開いた状態であることを状態の一覧（1 プロセスに 1 回）で確かめる。違えば `ConfigError`。"""
    known = read.statuses(ctx)
    for name, want in (("done", True), ("rejected", True), ("reopen", False)):
        status_id = ctx.cfg.statuses[name]
        if status_id not in known:
            raise ConfigError(f"issues.redmine.statuses.{name} の状態 {status_id} が状態の一覧に無い")
        if known[status_id] != want:
            raise ConfigError(f"issues.redmine.statuses.{name} の状態 {status_id} の is_closed が {known[status_id]}（{want} であるべき）")


# --- 書き込みの記録・下書き・ロック ---


def _writes_path(ctx: TicketsContext) -> Path:
    return ctx.state / "writes.jsonl"


def last_row(ctx: TicketsContext, ident: str) -> Optional[WriteRow]:
    """同じ識別子の最後の行（今の値）。無ければ `None`。"""
    rows = [r for r in private_rows.whole_rows(_writes_path(ctx)) if r.get("ident") == ident]
    return WriteRow(**{f: rows[-1].get(f) for f in WriteRow._fields}) if rows else None  # type: ignore[arg-type]


def _log_write_row(ctx: TicketsContext, job: Job, phase: Phase, number: Optional[int] = None) -> None:
    read.owner_only_dir(ctx)
    endpoint = "" if ctx.endpoint_id is None else ctx.endpoint_id
    row = WriteRow(job.ident, job.op, endpoint, job.target, job.digest, str(phase), job.user, _clock_now().isoformat(), number)
    path = _writes_path(ctx)
    with private_rows.file_lock(path, limits.seconds(LOCK_LIMIT)):
        private_rows.write_row(path, row._asdict())


def save_draft(ctx: TicketsContext, ident: str, fields: Mapping[str, Any]) -> None:
    """反映済みにならずに停止した起票と注記の、送ろうとした項目と値を残す。"""
    read.write_owner_only(read.owner_only_dir(ctx, "drafts") / f"{ident}.json", json.dumps({**fields, "ident": ident}, ensure_ascii=False))


def load_draft(ctx: TicketsContext, ident: str) -> Mapping[str, Any]:
    """下書きを読む。無い・壊れていれば `WriteError("invalid")`。"""
    try:
        doc = json.loads((ctx.state / "drafts" / f"{ident}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 無い・壊れた下書きは使えないので理由を示して止める
        raise WriteError("invalid", f"下書き {ident} が無いか読めない", ident=ident) from None
    if not isinstance(doc, dict):
        raise WriteError("invalid", f"下書き {ident} の形が違う", ident=ident)
    return doc


def drafts_of(ctx: TicketsContext) -> Sequence[str]:
    """残っている下書きの識別子。"""
    folder = ctx.state / "drafts"
    return sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []


def _delete_draft(ctx: TicketsContext, ident: str) -> None:
    (ctx.state / "drafts" / f"{ident}.json").unlink(missing_ok=True)


@contextmanager
def _ident_lock(ctx: TicketsContext, ident: str) -> Iterator[None]:
    """識別子ごとのロック。取れなければ `WriteError("lock")`。"""
    seconds = limits.seconds(LOCK_LIMIT)
    lock = FileLock(str(read.owner_only_dir(ctx) / f"writes-{ident}.lock"), timeout=seconds)
    try:
        lock.acquire()
    except Timeout:
        raise WriteError("lock", f"ほかの処理が同じ書き込み {ident} を行っている（{seconds:g} 秒待った）", ident=ident) from None
    try:
        yield
    finally:
        lock.release()


def _as_write_error(exc: RedmineError, ident: Optional[str], number: Optional[int]) -> WriteError:
    detail = f"{exc}" + (f"（下書き {ident}）" if ident else "")
    return WriteError(str(exc.kind), detail, number=number, ident=ident, errors=exc.errors)


@contextmanager
def _converting(
    ctx: TicketsContext, number: Optional[int], ident: Optional[str] = None, draft: Optional[Mapping[str, Any]] = None
) -> Iterator[None]:
    """`RedmineError` を `WriteError` にする。401・403・404 では対象のコピーを消す。

    `draft` を渡すと、停止するときに下書きを残し、反映済みなら消す。
    """
    try:
        yield
    except WriteError as exc:
        if draft is not None and ident is not None and exc.kind not in _LOCK_KINDS:
            save_draft(ctx, ident, draft)
            exc.ident = exc.ident or ident
        raise
    except RedmineError as exc:
        if number is not None and exc.kind in (Kind.auth, Kind.forbidden, Kind.not_found):
            read.drop_copy(ctx, number)
        if draft is not None and ident is not None:
            save_draft(ctx, ident, draft)
        raise _as_write_error(exc, ident if draft is not None else None, number) from exc
    else:
        if draft is not None and ident is not None:
            _delete_draft(ctx, ident)


# --- 読み直しの比較 ---


def _same_value(sent: Any, got: Any) -> bool:
    """送った値と読み直した値が同じか。空文字は `None` と、整数の ID は文字列の ID と同じ。"""
    if sent in ("", None):
        return got in ("", None)
    if isinstance(sent, (list, tuple)):
        return isinstance(got, list) and [str(x) for x in sent] == [str(x) for x in got]
    if isinstance(got, list) and len(got) == 1:  # 複数の値を持てるカスタムフィールドは、1 つの値も並びで返す
        return _same_value(sent, got[0])
    a, b = (lf(v) if isinstance(v, str) else v for v in (sent, got))
    if str(a) == str(b):
        return True
    return bool(_NUMBER.fullmatch(str(a)) and _NUMBER.fullmatch(str(b)) and float(a) == float(b))


def _check_custom_fields(raw: Mapping[str, Any], sent: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[str]]:
    got = raw["custom_fields"]
    wrong: list[str] = []
    unverified: list[str] = []
    for item in sent:
        label = f"custom_fields[{item['id']}]"
        if int(item["id"]) not in got:
            unverified.append(label)
        elif not _same_value(item["value"], got[int(item["id"])]):
            wrong.append(label)
    return wrong, unverified


def verify_sent(raw: Mapping[str, Any], sent: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """送った項目だけを読み直した値と比べ、`(違う項目, 確かめられない項目)` を返す。応答に無い項目は確かめられない項目にする。"""
    wrong: list[str] = []
    unverified: list[str] = []
    for name, value in sent.items():
        if name == "notes":
            continue
        if name == "custom_fields":
            w, u = _check_custom_fields(raw, value)
            wrong.extend(w)
            unverified.extend(u)
        elif _ticket_key(name) not in raw:
            unverified.append(name)
        elif not _same_value(value, raw[_ticket_key(name)]):
            wrong.append(name)
    return wrong, unverified


def _as_ticket(ctx: TicketsContext, raw: Mapping[str, Any]) -> Ticket:
    return Ticket.of(read.with_closed(ctx, raw), _clock_now().isoformat())


def _read_back(ctx: TicketsContext, client: Client, number: int) -> Ticket:
    """`include=journals` で読み直し、コピーを置き換える（次の `ensure_copies` が読み直すよう、未確定として残す）。"""
    found = _as_ticket(ctx, client.ticket(number))
    read.save_copy(ctx, found, settled=False)
    return found


def _notes_have_ident(notes: Sequence[Note], ident: str) -> bool:
    mark = issue_body.id_line(ident)
    return any(mark in n.text for n in notes)


def _status_ident(ctx: TicketsContext, number: int, which: str, origin: str) -> str:
    """状態の変更の理由の注記の識別子。"""
    return ident_of(ctx, str(number), _OP_CLOSE, f"close:{number}:{which}:{origin}")


def _body_changes(found: Ticket, boundary: int) -> list[Mapping[str, Any]]:
    return [j for j in found.raw["journals"] if j["id"] > boundary and any(d["name"] == "description" for d in j["details"])]


def _journal_body_after(journal: Mapping[str, Any]) -> Optional[str]:
    return next((d["new_value"] for d in journal["details"] if d["name"] == "description"), None)


# --- 本文の更新・属性の変更 ---


def _find_overwrites(found: Ticket, boundary: int, sent: str, changed: bool) -> Optional[tuple[Overwrite, ...]]:
    """境目の履歴の番号より後の本文の変更のうち、NDF の今回の更新（変えた後の値が送った本文と同じ最後の 1 件）以外を並べる。"""
    changes = _body_changes(found, boundary)
    own = next((j for j in reversed(changes) if _journal_body_after(j) == sent), None)
    others = tuple(Overwrite(j["id"], j["user_id"], j["created_on"]) for j in changes if j is not own)
    if own is None and changed and not others:
        return None
    return others


def update_body(ctx: TicketsContext, number: int, description: str, read_ticket: Ticket) -> WriteResult:
    """本文を送り、`include=journals` で 1 回読み直して一致を確かめる。

    `read_ticket` を読んだときの最後の履歴より後に、NDF の今回の更新でない本文の変更の履歴があれば、結果の `overwritten` に出す
    （今回の更新が見つからなければ `None`）。結果の `body` に読み直した本文を入れる。
    """
    sent = lf(description)
    with _converting(ctx, number):
        client = read.client_of(ctx)
        client.update(number, {"description": description}, http.SendHooks())
        found = _read_back(ctx, client, number)
    if found.description != sent:
        raise WriteError("mismatch", f"チケット {ticket_ref(number)} の本文が送った値と違う", number=number, fields=("description",))
    changed = sent != read_ticket.description
    return WriteResult(
        number,
        body=found.description,
        overwritten=_find_overwrites(found, read_ticket.last_journal_id, sent, changed),
        closed=found.is_closed,
    )


def edit_human(ctx: TicketsContext, number: int, human: str, since: int) -> WriteResult:
    """人が書いた部分を `human` で置き換え、NDF のまとまりはそのまま同じ位置に戻して書く。

    `since`（`show` が返した最後の履歴の番号）より後に本文を変えた履歴があれば、書かずに `WriteError("conflict")`。
    目印の行 `BLOCK_MARK` が 2 つ以上なら `WriteError("invalid")`、無ければ末尾にまとまりを置く。
    """
    if human.count(BLOCK_MARK) > 1:
        raise WriteError("invalid", f"目印の行 {BLOCK_MARK} が 2 つ以上ある", number=number)
    with _converting(ctx, number):
        found = _as_ticket(ctx, read.client_of(ctx).ticket(number))
    changes = _body_changes(found, since)
    if changes:
        last = changes[-1]
        raise WriteError(
            "conflict",
            f"チケット {ticket_ref(number)} の本文が `show` の後に変わっている（履歴 {last['id']}・利用者 {last['user_id']}・{last['created_on']}）。`show` から読み直す",
            number=number,
        )
    split = issue_body.split_body(found.description)
    block = issue_body.encode_block(split.sections) if split.sections else ""
    if BLOCK_MARK in human:
        before, _, after = human.partition(BLOCK_MARK)
        text = before + block + after
    else:
        text = human + ("\n" if block and human and not human.endswith("\n") else "") + block
    return update_body(ctx, number, text, found)


def set_attrs(ctx: TicketsContext, number: int, attrs: Mapping[str, Any]) -> WriteResult:
    """対象バージョン・親チケット・題・担当者を、今の値と違うときだけ送り、読み直す。値を外すときは `None`。"""
    for name in attrs:
        if name not in ATTRS:
            raise WriteError("field", f"属性の変更で送れない項目 {name}（送れる項目: {'・'.join(sorted(ATTRS))}）", fields=(name,))
    with _converting(ctx, number):
        client = read.client_of(ctx)
        found = _as_ticket(ctx, client.ticket(number))
        change = {k: ("" if v is None else v) for k, v in attrs.items() if not _same_value(v, found.raw[_ticket_key(k)])}
        if not change:
            return WriteResult(number, sent=False, skipped="same", closed=found.is_closed)
        client.update(number, change, http.SendHooks())
        after = _read_back(ctx, client, number)
    wrong, unverified = verify_sent(after.raw, change)
    if wrong or unverified:
        names = tuple(wrong + unverified)
        raise WriteError("mismatch", f"チケット {ticket_ref(number)} の {'・'.join(names)} が反映されていない", number=number, fields=names)
    return WriteResult(number, closed=after.is_closed)


# --- 起票と注記（識別子と書き込みの記録を持つ） ---


def _outcome_unknown(exc: RedmineError) -> bool:
    return exc.sent and exc.kind in _UNKNOWN_KINDS


def _content_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _note_block(text: str, kind: str, ident: str) -> str:
    return issue_body.encode_block(issue_body.with_id_line(text, ident), kind)


def _search_created(ctx: TicketsContext, client: Client, row: WriteRow) -> Optional[WriteResult]:
    """設定のプロジェクト（`include_subprojects` なら子プロジェクトも）の、同じ作成者・前日以降の起票を新しい順に読み、本文に識別子の行があるものを探す。"""
    since = (datetime.fromisoformat(row.at) - timedelta(days=1)).date().isoformat()
    params = {
        "project_id": str(read.project_id(ctx)),
        **read.subproject_params(ctx),
        "status_id": "*",
        "author_id": str(row.user),
        "created_on": f">={since}",
        "sort": "created_on:desc",
    }
    mark = issue_body.id_line(row.ident)
    for raw in client.tickets(params, int(limits.value("redmine.request", "pages"))):
        if mark in raw["description"]:
            return WriteResult(int(raw["number"]), sent=False, skipped="found", ident=row.ident)
    return None


def resolve_unknown(ctx: TicketsContext, row: WriteRow) -> Optional[WriteResult]:
    """結果の分からない起票か注記を識別子で探す。見つかれば結果、確かに無ければ `None`。

    今のキーの利用者が記録の行と違う・探し切れない（`pages` を読んでも終えられない）・読み取りに失敗したときは、送り直さずに
    `WriteError("unknown")` で止まる（見えないだけの可能性を消せないため）。
    """
    try:
        client = read.client_of(ctx)
        if read.current_user(ctx) != row.user:
            raise WriteError(
                "unknown", f"今のキーの利用者が記録の行の利用者（{row.user}）と違うので、探しても送り直さない", ident=row.ident
            )
        if row.op == _OP_CREATE:
            return _search_created(ctx, client, row)
        found = _as_ticket(ctx, client.ticket(int(row.target)))
    except RedmineError as exc:
        raise WriteError("unknown", f"結果の分からない書き込み {row.ident} を探せなかった: {exc}", ident=row.ident) from exc
    return WriteResult(found.number, sent=False, skipped="found", ident=row.ident) if _notes_have_ident(found.notes, row.ident) else None


def _search_pending(ctx: TicketsContext, last: Optional[WriteRow], resend: bool) -> Optional[WriteResult]:
    """最後の行が送信中か結果不明なら探す。見つかれば反映済みの行を足して結果を返し、見つからず `resend` が偽なら止まる。"""
    if last is None or last.phase not in (Phase.sending, Phase.unknown):
        return None
    found = resolve_unknown(ctx, last)
    if found is not None:
        _log_write_row(ctx, Job(last.ident, last.op, last.target, last.digest, last.user), Phase.applied, found.number)
        return found
    if not resend:
        raise WriteError(
            "unknown",
            f"結果の分からない書き込み {last.ident} を探したが見つからない。Redmine で確かめた後に `--resend` を付けて実行し直す",
            ident=last.ident,
        )
    return None


def _sent_result(last: Optional[WriteRow], number: Optional[int]) -> Optional[WriteResult]:
    if last is None or last.phase != Phase.applied:
        return None
    return WriteResult(number if last.number is None else last.number, sent=False, skipped="applied", ident=last.ident)


def _send_logged(ctx: TicketsContext, job: Job, call: Any) -> Any:
    """「送信中」の行を足して送り、結果の分からない失敗は「結果不明」、拒否と送っていない失敗は「失敗」の行を足す。"""
    _log_write_row(ctx, job, Phase.sending)
    try:
        return call()
    except RedmineError as exc:
        _log_write_row(ctx, job, Phase.unknown if _outcome_unknown(exc) else Phase.failed)
        raise


def write_note(ctx: TicketsContext, number: int, kind: str, text: str, origin: str, resend: bool = False) -> WriteResult:
    """注記を書いて読み直す。読み直しで同じ `ndf-id` の注記が見えなければ「結果不明」。"""
    ident = ident_of(ctx, str(number), _OP_NOTE, origin)
    draft = {"op": _OP_NOTE, "target": number, "kind": kind, "source": origin, "text": text}
    with _ident_lock(ctx, ident), _converting(ctx, number, ident, draft):
        last = last_row(ctx, ident)
        done = _sent_result(last, number) or _search_pending(ctx, last, resend)
        if done is not None:
            return done
        client = read.client_of(ctx)
        body = _note_block(text, kind, ident)
        job = Job(ident, _OP_NOTE, str(number), _content_digest(body), read.current_user(ctx))
        _send_logged(ctx, job, lambda: client.update(number, {"notes": body}, http.SendHooks()))
        try:
            found = _read_back(ctx, client, number)
        except RedmineError as exc:
            _log_write_row(ctx, job, Phase.unknown)
            raise WriteError("unknown", f"注記を送ったが読み直せなかった: {exc}", number=number, ident=ident) from exc
        if not _notes_have_ident(found.notes, ident):
            _log_write_row(ctx, job, Phase.unknown)
            raise WriteError("unknown", f"注記を送ったが、読み直しで ndf-id {ident} の注記が見えない", number=number, ident=ident)
        _log_write_row(ctx, job, Phase.applied, number)
        return WriteResult(number, ident=ident, closed=found.is_closed)


# 公開の名前は `note`（工程が `write.note` で呼ぶ）。同じ名前の別の関数があるため、定義は `write_note` に置く
note = write_note


def _content_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    """内容のファイルか下書きが持てる、起票の項目（題・本文・親チケット）だけを通す。題は必須。"""
    for name in fields:
        if name not in CONTENT:
            raise WriteError(
                "field", f"内容のファイルか下書きの項目 {name} は起票では渡せない（渡せる項目: {'・'.join(CONTENT)}）", fields=(name,)
            )
    if "subject" not in fields:
        raise WriteError("invalid", "起票の題が無い")
    return dict(fields)


def _confirm_new_ticket(ctx: TicketsContext, client: Client, number: int, sent: Mapping[str, Any], job: Job) -> WriteResult:
    """作った（か前に作った）チケットを読み直し、違う項目は更新で直して、送ったすべての項目を確かめる。"""
    found = _read_back(ctx, client, number)
    wrong, unverified = verify_sent(found.raw, sent)
    if wrong:
        fix = {k: v for k, v in sent.items() if k in wrong or (k == "custom_fields" and any(w.startswith("custom_fields[") for w in wrong))}
        client.update(number, fix, http.SendHooks())
        found = _read_back(ctx, client, number)
        wrong, unverified = verify_sent(found.raw, sent)
    if wrong or unverified:
        _log_write_row(ctx, job, Phase.unconfirmed, number)
        names = tuple(wrong + unverified)
        raise WriteError(
            Phase.unconfirmed,
            f"チケット {ticket_ref(number)} を作ったが、{'・'.join(names)} を確かめられない。もう一度実行しても POST しない",
            number=number,
            fields=names,
        )
    _log_write_row(ctx, job, Phase.applied, number)
    return WriteResult(number, ident=job.ident, closed=found.is_closed)


def _build_create(
    ctx: TicketsContext, content: Mapping[str, Any], extras: Mapping[str, Any], ident: str, keep_last: Optional[str]
) -> dict[str, Any]:
    """送る項目。抽出条件があれば、条件に当たる値を足す（#7178）。渡された値のために当たらなければ、送らずに `WriteError("filter")`。"""
    rule, subject = ctx.filter, content["subject"]
    given = {**extras, **{k: v for k, v in content.items() if k == "parent_issue_id" and v is not None}}
    text = ticket_filter.filing_text(rule, subject, content["description"] if "description" in content else "")
    sent = {**ticket_filter.filing_fields(rule, given), "project_id": read.project_id(ctx), "subject": subject}
    bad = [] if rule is None else _filing_misses(rule, sent, text)
    if bad:
        raise WriteError("filter", f"起票の内容が {FILTER_KEY} の {'・'.join(bad)} に当たらないので送らない", fields=tuple(bad))
    return {**sent, "description": issue_body.with_id_line(text, ident, keep_last)}


def _filing_misses(rule: ticket_filter.TicketFilter, sent: Mapping[str, Any], text: str) -> list[str]:
    """起票が満たさない条件の名前。子プロジェクトを含む条件では、起票先が入るかを起票の後に確かめる（`_tell_if_outside`）。"""
    split = issue_body.split_body(text)
    bad = ticket_filter.filing_misses(rule, sent, f"{sent['subject']}\n{split.before}{split.after}")
    mine = not rule.projects or any(p.include_subprojects or p.id == sent["project_id"] for p in rule.projects)
    return bad if mine else [ticket_filter.PROJECTS, *bad]


def _tell_if_outside(ctx: TicketsContext, number: int) -> None:
    """起票したチケットが抽出条件の外なら、標準エラーへ知らせる。Redmine が決めた値（既定のトラッカーなど）は、起票の後にしか分からないためである。"""
    try:
        if number in read.targets_among(ctx, [number]):
            return
        why = f"{FILTER_KEY} に当たらず、計画と棚卸しに入らない"
    except RedmineError as exc:  # 外部コマンド: 確かめられなくても、起票したチケットの番号を失わずに知らせる
        why = f"{FILTER_KEY} に当たるかを確かめられない: {exc}"
    print(f"起票したチケット {ticket_ref(number)} は {why}", file=sys.stderr, flush=True)


def create(
    ctx: TicketsContext,
    fields: Mapping[str, Any],
    origin: str,
    resend: bool = False,
    keep_last: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> WriteResult:
    """設定のプロジェクトに起票し、返った番号のチケットで送ったすべての項目を確かめる。

    `fields` は内容のファイルか下書きの項目（題・本文・親チケット）、`extra` は `--field` の項目。`project_id` は設定のプロジェクトで、
    どの経路からも変えさせない。番号を受け取った後は、もう一度実行しても `resend` によらず POST しない。
    """
    content = _content_fields(fields)
    extras = allowed_fields(Op.create, {} if extra is None else extra, "--field")
    project = ctx.cfg.project
    ident = ident_of(ctx, project, _OP_CREATE, origin)
    draft = {"op": _OP_CREATE, "target": project, "source": origin, "fields": content, "extra": extras, "keep_last": keep_last}
    with _ident_lock(ctx, ident), _converting(ctx, None, ident, draft):
        last = last_row(ctx, ident)
        done = _sent_result(last, None)
        if done is not None:
            return done
        client = read.client_of(ctx)
        sent = _build_create(ctx, content, extras, ident, keep_last)
        job = Job(ident, _OP_CREATE, project, _content_digest(json.dumps(sent, ensure_ascii=False, sort_keys=True)), read.current_user(ctx))
        if last is not None and last.phase == Phase.unconfirmed and last.number is not None:
            return _confirm_new_ticket(ctx, client, last.number, sent, job)
        found = _search_pending(ctx, last, resend)
        if found is not None:
            return found
        reply = _send_logged(ctx, job, lambda: client.create(sent, http.SendHooks()))
        _log_write_row(ctx, job, Phase.unconfirmed, reply.number)
        made = _confirm_new_ticket(ctx, client, reply.number, sent, job)
        _tell_if_outside(ctx, made.number)
        return made


def assign_self(ctx: TicketsContext, number: int) -> None:
    """チケット `number` の担当者を本人（キーの利用者）にする（#7114・#7115）。人が替えた担当者を戻さないよう、今起票したものか担当者のいないものにだけ呼ぶ。

    付けられなくても止めず、標準エラーへ知らせる。"""
    try:
        set_attrs(ctx, number, {"assigned_to_id": read.current_user(ctx)})
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、起票したチケットの番号を失わず、流すのも止めずに知らせる
        print(f"チケット {ticket_ref(number)} に担当者を付けられない: {exc}", file=sys.stderr, flush=True)


# --- 状態の変更 ---


class _Plan(NamedTuple):
    """状態の変更で、何を送るか。"""

    target: int
    want_closed: bool
    send_status: bool
    skipped: Optional[str]
    need_note: bool


def _plan_status_change(ctx: TicketsContext, which: str, ident: str, notes: Optional[str], current: Ticket, resend: bool) -> _Plan:
    """今の状態と記録から、状態と理由の注記のどちらを送るか決める。結果の分からない注記があれば探す。"""
    target, want_closed = ctx.cfg.statuses[which], which != "reopen"
    send_status = current.status_id != target and current.is_closed != want_closed
    skipped = None if send_status else ("already_closed" if current.is_closed else "already_open")
    last = last_row(ctx, ident)
    applied_before = last is not None and last.phase == Phase.applied
    seen_before = notes is not None and _notes_have_ident(current.notes, ident)
    if seen_before and not applied_before:
        # 前の送信で注記が反映されていた（結果不明のまま止まった）。2 件目は送らず、反映済みの行を足す
        _log_write_row(ctx, Job(ident, _OP_CLOSE, str(current.number), "", read.current_user(ctx)), Phase.applied, current.number)
    need_note = notes is not None and not seen_before and not applied_before
    if need_note and _search_pending(ctx, last, resend) is not None:
        need_note = False
    return _Plan(target, want_closed, send_status, skipped, need_note)


def _status_mismatches(after: Ticket, plan: _Plan, sent: Mapping[str, Any]) -> list[str]:
    """状態の変更の読み直しで、反映されていない項目（状態の ID・`is_closed`・一緒に送った項目）。"""
    if not plan.send_status:
        return []
    bad = []
    if after.status_id != plan.target:
        bad.append("status_id")
    if after.is_closed != plan.want_closed:
        bad.append("is_closed")
    wrong, unverified = verify_sent(after.raw, {k: v for k, v in sent.items() if k not in ("status_id", "notes")})
    return bad + wrong + unverified


def set_status(
    ctx: TicketsContext, number: int, which: str, origin: str, notes: Optional[str] = None, opts: Optional[StatusOpts] = None
) -> WriteResult:
    """状態を変え（`which` は `done`・`rejected`・`reopen`）、理由の注記を同じ更新で付けて、読み直す。

    完了とやらないは開いているチケットにだけ、開き直しは閉じているチケットにだけ送る。理由の注記は識別子と書き込みの記録を持ち、同じ
    `ndf-id` の注記が既にあれば送らない。読み直しで、状態の ID・`is_closed`・理由の注記を別々に確かめる。
    """
    if which not in ctx.cfg.statuses:
        raise WriteError("field", f"状態の変更の先 {which} が設定に無い（{'・'.join(ctx.cfg.statuses)}）")
    given = StatusOpts() if opts is None else opts
    extras = allowed_fields(Op.status, given.fields, "--field")
    ident = _status_ident(ctx, number, which, origin)
    draft = {"op": _OP_CLOSE, "target": number, "which": which, "source": origin, "notes": notes, "extra": extras}
    with _ident_lock(ctx, ident), _converting(ctx, number, ident, draft):
        client = read.client_of(ctx)
        check_statuses(ctx)
        current = _as_ticket(ctx, client.ticket(number))
        plan = _plan_status_change(ctx, which, ident, notes, current, given.resend)
        if not plan.send_status and not plan.need_note:
            return WriteResult(number, sent=False, skipped=plan.skipped, closed=current.is_closed, ident=ident)
        sending: dict[str, Any] = {**extras, "status_id": plan.target} if plan.send_status else {}
        body = _note_block("" if notes is None else notes, _OP_CLOSE, ident) if plan.need_note else ""
        if plan.need_note:
            sending["notes"] = body
        job = Job(ident, _OP_CLOSE, str(number), _content_digest(body), read.current_user(ctx) if plan.need_note else 0)
        if plan.need_note:
            _send_logged(ctx, job, lambda: client.update(number, sending, http.SendHooks()))
        else:
            client.update(number, sending, http.SendHooks())
        return _finish_status_change(ctx, client, job, plan, sending)


def _finish_status_change(ctx: TicketsContext, client: Client, job: Job, plan: _Plan, sending: Mapping[str, Any]) -> WriteResult:
    """送った後に読み直し、状態・`is_closed`・理由の注記を別々に確かめて、記録の行を足す。"""
    number = int(job.target)
    try:
        after = _read_back(ctx, client, number)
    except RedmineError as exc:
        if plan.need_note:
            _log_write_row(ctx, job, Phase.unknown)
        raise WriteError("unknown", f"状態の変更を送ったが読み直せなかった: {exc}", number=number, ident=job.ident) from exc
    bad = _status_mismatches(after, plan, sending)
    seen = plan.need_note and _notes_have_ident(after.notes, job.ident)
    if plan.need_note:
        _log_write_row(ctx, job, Phase.applied if seen else Phase.unknown, number)
    if bad:
        raise WriteError(
            "mismatch", f"チケット {ticket_ref(number)} の {'・'.join(bad)} が反映されていない", number=number, fields=tuple(bad)
        )
    if plan.need_note and not seen:
        raise WriteError("unknown", f"状態は反映されたが、読み直しで理由の注記 {job.ident} が見えない", number=number, ident=job.ident)
    return WriteResult(number, skipped=plan.skipped, closed=after.is_closed, ident=job.ident)
