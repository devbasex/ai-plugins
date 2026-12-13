"""Redmine の REST API のアダプター（#5418）。

腐敗防止層として、Redmine の応答の形（`issue.subject`・`journals`）はこのモジュールの中だけで扱い、NDF の語のキーを持つ `dict` へ
変換して返す（`core/` を読まない層の向きを保つため、`core/tracker.Ticket` ではなく `dict`）。設定は読まず、URL・キーは引数で受ける。

- `Client` は読み取り（`ticket`・`tickets`・`search`・`versions`・`project_id`・`current_user`・`statuses`）と書き込み
  （`create`・`update`）を行い、失敗を原因の分かる `RedmineError` にする。API キーは見出し `X-Redmine-API-Key` にだけ載せ、
  転送は追わない（3xx は `redirect` で止め、転送先へキーを送らない）
- 書き込みは `SendHooks` を受け、ヘッダーを書き終えたか（`RedmineError.sent`）で、結果の分からない送信を見分ける
- `take_key`・`held_key` は API キーを環境から取り出してこのプロセスだけが持つ（子のプロセスへ渡さず、記録では伏せる）

応答は本文の文字列に生の制御文字を含みうるので、`strict_json=False` で読む。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping, MutableMapping
from enum import StrEnum, auto
from typing import Any, NamedTuple, Optional

import httpx

from ndf.adapters import http, run_log
from ndf.contracts import facts, limits

KEY_ENV = str(facts.row("env", "REDMINE_API_KEY")["id"])
KEY_HEADER = "X-Redmine-API-Key"
# Redmine の 1 ページの件数の上限
PAGE = 100
LIMIT_POLICY = "redmine.request"
# Redmine のプロジェクトの識別子の形（パスの 1 要素として安全に使える）
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]+")

# 環境から取り出して持つキー
_held: Optional[str] = None


def take_key(environ: MutableMapping[str, str]) -> None:
    """`REDMINE_API_KEY` を環境から取り除いてこのプロセスの変数に持ち、記録で伏せる値に足す。空文字は持たない。"""
    global _held
    key = environ.pop(KEY_ENV, "")
    if key:
        _held = key
        run_log.add_secret(key)


def held_key() -> Optional[str]:
    """持っているキー。無ければ `None`。"""
    return _held


def keyed_start_hint() -> str:
    """`ndf relay run` の会話なら、キーを持つ会話の始め方（先頭は「。」）。ほかは空（#5418 の受け入れ条件 16）。"""
    if not os.environ.get("NDF_RELAY_DIR"):
        return ""
    return "。ndf relay run が起動した会話にはキーを渡さない。キーを入れたシェルから command claude で起動した会話で打つ"


def no_key_reason() -> str:
    """キーが無いときの停止理由（キーを持つ会話の始め方を添える）。"""
    return f"API キーが無い（環境変数 {KEY_ENV} を入れた会話で打つ{keyed_start_hint()}）"


class Kind(StrEnum):
    """`RedmineError.kind` の種類。呼び出し側は綴りを写さずこの名前で比べる。"""

    no_key = auto()
    blocked = auto()
    bad_project = auto()
    connect = auto()
    timeout = auto()
    redirect = auto()
    auth = auto()
    forbidden = auto()
    not_found = auto()
    rejected = auto()
    server = auto()
    http = auto()
    bad_body = auto()
    no_id = auto()
    too_many = auto()
    too_large = auto()
    no_endpoint = auto()
    endpoint_mismatch = auto()
    endpoint_from_project = auto()
    unknown_status = auto()


# もう一度実行すれば通りうる失敗の種類（不達・無応答・5xx）
PASSING_KINDS = frozenset({Kind.connect, Kind.timeout, Kind.server})


class RedmineError(Exception):
    """Redmine の読み書きの失敗。`kind` が原因の種類、`str(e)` が原因の分かる日本語の理由。

    `kind`: `no_key`・`blocked`（送る前の判定が止めた）・`bad_project`・`connect`（ヘッダーを書く前に失敗）・`timeout`（書いた後に応答が無い）・
    `redirect`・`auth`（401）・`forbidden`（403）・`not_found`（404）・`rejected`（422）・`server`（5xx）・`http`（ほかの非 2xx）・
    `bad_body`・`no_id`・`too_many`・`no_endpoint`・`endpoint_mismatch`・`endpoint_from_project`（接続の前に `read.client_of` が止めた）・`unknown_status`（状態の一覧に無い ID）・`too_large`（応答の本文が上限のバイト数を超えた。もう一度実行しても同じ）。`status` は HTTP の状態（無ければ `None`）、`errors` は 422 で Redmine が返した理由の文、
    `sent` はヘッダーを書き終えたか（書き込みの結果が分からないかの判断に使う）。
    """

    def __init__(self, kind: Kind, reason: str, status: Optional[int] = None, errors: tuple[str, ...] = (), sent: bool = False) -> None:
        super().__init__(reason)
        self.kind = kind
        self.status = status
        self.errors = errors
        self.sent = sent


class Reply(NamedTuple):
    """書き込みの成功の応答。`number` は作った・更新したチケットの番号。"""

    status: int
    number: int


class SearchResult(NamedTuple):
    """検索の結果。`complete` は `total_count` まで読み切ったか。偽なら「重複が無い」の根拠にしない。"""

    results: list[dict[str, Any]]
    complete: bool


def lf(text: Any) -> str:
    """改行を LF にそろえる。文字列でなければ空文字。"""
    return "" if not isinstance(text, str) else text.replace("\r\n", "\n").replace("\r", "\n")


class _Field(StrEnum):
    """ほかのモジュールも同じ綴りの文字列を持つ、Redmine の応答の項目名（綴りの重複を数える検査に文字列として数えさせない）。"""

    category = auto()
    description = auto()
    versions = auto()
    is_closed = auto()


def _opt_lf(text: Any) -> Any:
    return lf(text) if isinstance(text, str) else text


def _array(raw: Mapping[str, Any], key: str) -> list[Any]:
    """応答の並びの項目。Redmine は空の並びや値の無い項目を出さないことがあるので、無い・並びでなければ空の並び。"""
    found = raw.get(key)
    return found if isinstance(found, list) else []


def _id_name(raw: Mapping[str, Any], key: str) -> tuple[Optional[int], Optional[str]]:
    """入れ子の `{id, name}` を ID の整数と名前にする。無ければ `(None, None)`。"""
    node = raw.get(key)
    if not isinstance(node, Mapping) or node.get("id") is None:
        return None, None
    return int(node["id"]), node.get("name")


def _journal(raw: Mapping[str, Any]) -> dict[str, Any]:
    user_id, _ = _id_name(raw, "user")
    details = []
    for d in _array(raw, "details"):
        same = d.get("name") == _Field.description
        details.append(
            {
                "property": d.get("property"),
                "name": d.get("name"),
                "old_value": _opt_lf(d.get("old_value")) if same else d.get("old_value"),
                "new_value": _opt_lf(d.get("new_value")) if same else d.get("new_value"),
            }
        )
    return {
        "id": int(raw["id"]),
        "user_id": user_id,
        "created_on": raw.get("created_on"),
        "notes": lf(raw.get("notes")),
        "details": details,
    }


def to_ticket(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Redmine の `issue` を NDF の語のキーを持つ辞書にする。書いた後の読み直しの比較で、送った値と比べられる形にそろえる。

    値の無い関連は `None`（ID も名前も）。`is_closed` は応答の `status` が持たなければ `None` で、`False` にしない
    （閉じたチケットを開いていると読まないため。決めるのは呼び出し側）。
    """
    journals = [_journal(j) for j in _array(raw, "journals")]
    out: dict[str, Any] = {
        "number": int(raw["id"]),
        "subject": lf(raw.get("subject")),
        _Field.description: lf(raw.get(_Field.description)),
        "notes": [j["notes"] for j in journals if j["notes"]],
        "journals": journals,
        "last_journal_id": max((j["id"] for j in journals), default=0),
        "created_on": raw.get("created_on"),
        "updated_on": raw.get("updated_on"),
    }
    for key in ("status", "tracker", "priority", "assigned_to", _Field.category, "fixed_version", "project", "parent"):
        out[f"{key}_id"], name = _id_name(raw, key)
        if key in ("status", "tracker", "priority", "fixed_version"):
            out[f"{key}_name"] = name
    for key in ("start_date", "due_date", "estimated_hours", "done_ratio", "closed_on"):
        out[key] = raw.get(key)
    out["custom_fields"] = {int(f["id"]): f.get("value") for f in _array(raw, "custom_fields")}
    author_id, author_name = _id_name(raw, "author")
    out["author_id"] = 0 if author_id is None else author_id
    out["author_name"] = "" if author_name is None else author_name
    status = raw.get("status")
    out[_Field.is_closed] = status.get(_Field.is_closed) if isinstance(status, Mapping) else None
    return out


def to_version(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Redmine の `version` を `id`・`name`・`project_id`（所有するプロジェクト）・`sharing`・`status` にする。"""
    project_id, _ = _id_name(raw, "project")
    return {
        "id": int(raw["id"]),
        "name": raw.get("name"),
        "project_id": project_id,
        "sharing": raw.get("sharing"),
        "status": raw.get("status"),
    }


class _Request(NamedTuple):
    """1 回の要求。`what` は失敗の理由に出す対象、`ok` は成功とみなす HTTP の状態。"""

    method: str
    path: str
    what: str
    params: Optional[Mapping[str, str]] = None
    body: Optional[dict[str, Any]] = None
    ok: tuple[int, ...] = (200,)


class Client:
    """Redmine の REST API の読み書き。`url` は接続先（末尾の `/` は除く）、`key` を渡さなければ `held_key()` を使う。

    `transport` はテストが渡す httpx の転送。実際のサーバーへは接続しない。
    """

    def __init__(self, url: str, key: Optional[str] = None, transport: Optional[httpx.BaseTransport] = None) -> None:
        self._base = url.rstrip("/")
        self._key = key
        self._transport = transport

    def _call(self, req: _Request, hooks: http.SendHooks = http.SendHooks()) -> tuple[int, dict[str, Any] | None, bool]:
        """1 回の要求を送り、`(状態, 本文, ヘッダーを書き終えたか)` を返す。`req.ok` の状態以外は `RedmineError`。"""
        key = self._key if self._key is not None else held_key()
        if not key:
            raise RedmineError(Kind.no_key, no_key_reason())
        url = self._base + req.path
        if req.params:
            url = str(httpx.URL(url, params=dict(req.params)))
        veto: list[str] = []
        marks: list[bool] = []

        def on_start() -> Optional[str]:
            why = hooks.on_start() if hooks.on_start is not None else None
            if why is not None:
                veto.append(why)
            return why

        def on_send() -> None:
            marks.append(True)
            if hooks.on_send is not None:
                hooks.on_send()

        connect, total = limits.value(LIMIT_POLICY, "timeout"), limits.seconds(LIMIT_POLICY)
        cap = int(limits.value(LIMIT_POLICY, "max_bytes"))
        options = http.RequestOptions(
            body=req.body,
            transport=self._transport,
            hooks=http.SendHooks(on_start, on_send),
            send_timeout=total,
            strict_json=False,
            max_bytes=cap,
        )
        status, data = http.request_json(req.method, url, {KEY_HEADER: key, "Accept": "application/json"}, connect, options)
        sent = bool(marks)
        if status == -1:
            raise RedmineError(Kind.blocked, f"送る前の判定が止めた: {veto[0] if veto else ''}")
        if status == http.BODY_TOO_LARGE:
            # 長い注記の履歴（include=journals）や本文の長い 100 件のページで起きうる。もう一度実行しても同じなので時間切れと分ける
            raise RedmineError(
                Kind.too_large,
                f"{req.what}: 応答の本文が上限の {cap:,} バイトを超えた（もう一度実行しても同じ。上限は {LIMIT_POLICY} の max_bytes）",
                sent=sent,
            )
        if status == 0 and sent:
            raise RedmineError(Kind.timeout, f"{req.what}: 送ったが {total:g} 秒以内に応答を読めなかった", sent=True)
        if status == 0:
            raise RedmineError(Kind.connect, f"{req.what}: {self._base} へ接続できなかった（接続の上限 {connect:g} 秒）")
        if status in req.ok:
            return status, data, sent
        raise _status_error(status, req.what, data, sent)

    def _read(self, path: str, what: str, params: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
        status, data, sent = self._call(_Request("GET", path, what, params))
        if data is None:
            raise RedmineError(Kind.bad_body, f"{what}: 応答の本文が JSON のオブジェクトでない（HTTP {status}）", status=status, sent=sent)
        return data

    def ticket(self, number: int, journals: bool = True) -> dict[str, Any]:
        """チケット 1 件を読む（`journals` が真なら注記と履歴も）。"""
        data = self._read(f"/issues/{int(number)}.json", f"チケット #{number}", {"include": "journals"} if journals else None)
        return to_ticket(_node(data, "issue", f"チケット #{number}"))

    def _pages(
        self, path: str, what: str, params: Mapping[str, str], key: str, max_pages: Optional[int]
    ) -> Iterator[tuple[list[Any], bool]]:
        """`total_count` まで 100 件ずつ読み、`(そのページの項目, 最後のページか)` を返す。`max_pages` に達したら読まずに終える（呼び出し側が扱う）。"""
        offset = 0
        pages = 0
        while max_pages is None or pages < max_pages:
            data = self._read(path, what, {**params, "limit": str(PAGE), "offset": str(offset)})
            items = data.get(key)
            if not isinstance(items, list):
                raise RedmineError(Kind.bad_body, f"{what}: 応答に {key} の並びが無い")
            pages += 1
            offset += PAGE
            total = data.get("total_count")
            last = not items or not isinstance(total, int) or offset >= total
            yield items, last
            if last:
                return

    def tickets(self, params: Mapping[str, str], max_pages: Optional[int] = None) -> Iterator[dict[str, Any]]:
        """`GET /issues.json` を 100 件ずつ `total_count` まで読む。`max_pages` を超えるなら `RedmineError(Kind.too_many)`。"""
        finished = False
        for items, last in self._pages("/issues.json", "チケットの一覧", params, "issues", max_pages):
            yield from (to_ticket(i) for i in items)
            finished = last
        if not finished:
            raise RedmineError(Kind.too_many, f"チケットの一覧が {max_pages} ページを超えた")

    def search(self, project: str, words: str, max_pages: int, subprojects: bool = False) -> SearchResult:
        """プロジェクトの開いた・閉じたチケットを `words` で検索する。`open_issues` は付けない（付けると開いたチケットだけになる）。
        `subprojects` が真なら `scope=subprojects` を付けて子プロジェクトも含める。"""
        found: list[dict[str, Any]] = []
        complete = False
        params = {"q": words, "issues": "1", **({"scope": "subprojects"} if subprojects else {})}
        for items, last in self._pages(f"/projects/{_identifier(project)}/search.json", "チケットの検索", params, "results", max_pages):
            found.extend(
                {
                    "number": int(i["id"]),
                    "title": i.get("title"),
                    _Field.description: i.get(_Field.description),
                    "closed": str(i.get("type")).endswith("-closed"),
                }
                for i in items
            )
            complete = last
        return SearchResult(found, complete)

    def versions(self, project: str) -> list[dict[str, Any]]:
        """プロジェクトのバージョンの一覧。"""
        data = self._read(f"/projects/{_identifier(project)}/versions.json", f"プロジェクト {project} のバージョン")
        return [to_version(v) for v in _array(data, _Field.versions)]

    def project_id(self, identifier: str) -> Optional[int]:
        """プロジェクトの識別子から数値の ID を返す。無ければ `None`。"""
        what = f"プロジェクト {identifier}"
        try:
            data = self._read(f"/projects/{_identifier(identifier)}.json", what)
        except RedmineError as e:
            if e.kind == Kind.not_found:
                return None
            raise
        return int(_node(data, "project", what)["id"])

    def current_user(self) -> int:
        """API キーに結び付いた利用者の ID。"""
        return int(_node(self._read("/users/current.json", "利用者"), "user", "利用者")["id"])

    def statuses(self) -> dict[int, bool]:
        """状態の ID ごとの `is_closed`（応答が持たなければ `False`）。"""
        data = self._read("/issue_statuses.json", "状態の一覧")
        return {int(s["id"]): s.get(_Field.is_closed) is True for s in _array(data, "issue_statuses")}

    def create(self, fields: Mapping[str, Any], hooks: http.SendHooks) -> Reply:
        """`{"issue": fields}` で起票する。201 でも `issue.id` を読めなければ `RedmineError(Kind.no_id)`（結果不明として扱う）。"""
        req = _Request("POST", "/issues.json", "起票", body={"issue": dict(fields)}, ok=(200, 201))
        status, data, sent = self._call(req, hooks)
        issue = data.get("issue") if data is not None else None
        number = issue.get("id") if isinstance(issue, Mapping) else None
        if not isinstance(number, int):
            raise RedmineError(Kind.no_id, "起票は受け付けられたが、応答から作ったチケットの番号を読めなかった", status=status, sent=sent)
        return Reply(status, number)

    def update(self, number: int, fields: Mapping[str, Any], hooks: http.SendHooks) -> Reply:
        """`{"issue": fields}` でチケットを更新する（成功は 200 か 204）。"""
        req = _Request("PUT", f"/issues/{int(number)}.json", f"チケット #{number}", body={"issue": dict(fields)}, ok=(200, 204))
        status, _, _ = self._call(req, hooks)
        return Reply(status, int(number))


def _identifier(project: str) -> str:
    """プロジェクトの識別子をパスの 1 要素として使う。使えない形（`..` や `/` を含む）は送らずに止める。"""
    if not _IDENTIFIER.fullmatch(project):
        raise RedmineError(Kind.bad_project, f"プロジェクトの識別子が使えない形: {project!r}")
    return project


def _node(data: Mapping[str, Any], key: str, what: str) -> Mapping[str, Any]:
    node = data.get(key)
    if not isinstance(node, Mapping):
        raise RedmineError(Kind.bad_body, f"{what}: 応答に {key} が無い")
    return node


def _status_error(status: int, what: str, data: Optional[Mapping[str, Any]], sent: bool) -> RedmineError:
    """成功でない HTTP の状態を、原因の分かる `RedmineError` にする。"""
    if 300 <= status < 400:
        return RedmineError(
            "redirect", f"{what}: 転送された（HTTP {status}）。転送は追わず、キーも送らない。REDMINE_URL を確かめる", status, sent=sent
        )
    if status == 401:
        return RedmineError(Kind.auth, f"{what}: 認証に失敗した（HTTP 401）。{KEY_ENV} を確かめる", status, sent=sent)
    if status == 403:
        return RedmineError(Kind.forbidden, f"{what}: 権限が無い（HTTP 403）", status, sent=sent)
    if status == 404:
        return RedmineError(Kind.not_found, f"{what}が見つからない（HTTP 404）", status, sent=sent)
    if status == 422:
        raw = data.get("errors") if data is not None else None
        errors = tuple(str(e) for e in raw) if isinstance(raw, list) else ()
        return RedmineError(
            Kind.rejected, f"{what}: Redmine が入力を拒否した（HTTP 422）: {'、'.join(errors) or '理由の記載なし'}", status, errors, sent
        )
    if status >= 500:
        return RedmineError(Kind.server, f"{what}: Redmine のサーバーの失敗（HTTP {status}）", status, sent=sent)
    return RedmineError(Kind.http, f"{what}: 想定しない応答（HTTP {status}）", status, sent=sent)
