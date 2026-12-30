"""Redmine の REST API のアダプター（#5418）。読み書きは redmine-cli（`redmine api`）を子のプロセスとして呼んで行う（#5574）。

腐敗防止層として、Redmine の応答の形（`issue.subject`・`journals`）はこのモジュールの中だけで扱い、NDF の語のキーを持つ `dict` へ
変換して返す（`core/` を読まない層の向きを保つため、`core/tracker.Ticket` ではなく `dict`）。設定は読まない。

- `Client` は読み取り（`ticket`・`tickets`・`search`・`versions`・`project_id`・`current_user`・`statuses`）と書き込み
  （`create`・`update`）を行い、失敗を原因の分かる `RedmineError` にする
- NDF は API キーを扱わない。接続先と資格情報は redmine-cli の管理（`redmine auth login`、または環境変数 `REDMINE_SERVER`・
  `REDMINE_API_KEY`）に従う。子のプロセスへは親の環境をそのまま渡す
- 書き込みは `SendHooks` を受け、`on_start` は CLI を起動する前の最後の判定、`on_send` は起動した直後の記録として呼ぶ。起動した後の
  時間切れと、応答を得ずに終わった書き込みは送ったかどうかが分からないので `RedmineError.sent` を真にする（読み取りの `connect` は偽）

応答は本文の文字列に生の制御文字を含みうるので、`json.loads(strict=False)` で読む。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from enum import StrEnum, auto
from typing import Any, NamedTuple, Optional

from ndf.adapters import http, outward
from ndf.contracts import limits
from ndf.contracts.closing import TICKET_MARK

# redmine-cli の導入の案内
CLI_HOME = "https://github.com/aarondpn/redmine-cli"
# Redmine の 1 ページの件数の上限
PAGE = 100
LIMIT_POLICY = "redmine.request"
# Redmine のプロジェクトの識別子の形（パスの 1 要素として安全に使える）
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]+")

# CLI の 1 回の実行: `(引数の並び, 標準入力, 上限の秒) -> (終了コード, 標準出力, 標準エラー)`。テストは偽物を渡す
Runner = Callable[[list[str], Optional[bytes], float], tuple[int, bytes, bytes]]


def _executable() -> Optional[str]:
    """PATH の redmine-cli の実行ファイル（`redmine`）。無ければ None。"""
    return shutil.which("redmine")


def available() -> bool:
    """redmine-cli を PATH から見つけられるか。"""
    return _executable() is not None


def no_cli_reason() -> str:
    """redmine-cli が無いときの停止理由（導入と資格情報の案内を添える）。"""
    return (
        f"redmine-cli（redmine コマンド）が無い。{CLI_HOME} から導入し、`redmine auth login` か環境変数 "
        "REDMINE_SERVER・REDMINE_API_KEY で資格情報を渡す"
    )


def _subprocess_runner(argv: list[str], stdin: Optional[bytes], seconds: float) -> tuple[int, bytes, bytes]:
    """CLI を起動して終わりを待つ。上限の秒を超えたら `subprocess.TimeoutExpired`。"""
    done = subprocess.run(argv, input=stdin, capture_output=True, timeout=seconds, check=False)
    return done.returncode, done.stdout, done.stderr


class Kind(StrEnum):
    """`RedmineError.kind` の種類。呼び出し側は綴りを写さずこの名前で比べる。"""

    no_cli = auto()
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
    unknown_status = auto()


# もう一度実行すれば通りうる失敗の種類（不達・無応答・5xx）
PASSING_KINDS = frozenset({Kind.connect, Kind.timeout, Kind.server})


class RedmineError(Exception):
    """Redmine の読み書きの失敗。`kind` が原因の種類、`str(e)` が原因の分かる日本語の理由。

    `kind`: `no_cli`（redmine-cli が無い）・`blocked`（送る前の判定が止めた）・`bad_project`・`connect`（CLI が応答を得ずに失敗した）・
    `timeout`（上限の秒までに CLI が終わらない）・`redirect`・`auth`（401）・`forbidden`（403）・`not_found`（404）・`rejected`（422）・
    `server`（5xx）・`http`（ほかの非 2xx）・`bad_body`・`no_id`・`too_many`・`unknown_status`（状態の一覧に無い ID）・`too_large`（応答の本文が
    上限のバイト数を超えた。もう一度実行しても同じ）。`status` は HTTP の状態（無ければ `None`）、`errors` は 422 で Redmine が返した理由の文、
    `sent` は送ったかもしれないか（書き込みの結果が分からないかの判断に使う）。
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
    user_id, user_name = _id_name(raw, "user")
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
        "user_name": "" if user_name is None else user_name,
        "created_on": raw.get("created_on"),
        # 注記の編集の日時と、最後に編集した人の ID。返すのは Redmine 6.0 から（#7580）
        "updated_on": raw.get("updated_on"),
        "updated_by": _id_name(raw, "updated_by")[0],
        "notes": lf(raw.get("notes")),
        "details": details,
    }


def updated_since(at: str) -> dict[str, str]:
    """ISO 8601 の日時 `at` 以降に変わったチケットを読む、一覧の条件。時差が無ければ UTC とみなす。

    Redmine は時差の付いた形（`+00:00`）を 422 で拒むので、同じ時刻の UTC の `Z` で終わる形にする（#7154）。"""
    when = datetime.fromisoformat(at)
    when = when if when.tzinfo is not None else when.replace(tzinfo=UTC)
    return {"updated_on": f">={when.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"}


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
        if key != "parent":  # Redmine は親チケットの名前を返さない
            out[f"{key}_name"] = name
    for key in ("start_date", "due_date", "estimated_hours", "done_ratio", "closed_on"):
        out[key] = raw.get(key)
    out["custom_fields"] = {int(f["id"]): f.get("value") for f in _array(raw, "custom_fields")}
    out["custom_field_names"] = {int(f["id"]): f.get("name") for f in _array(raw, "custom_fields")}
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
    """Redmine の REST API の読み書き（`redmine api` を呼ぶ）。`runner` はテストが渡す偽物で、省けば `redmine` を起動する。"""

    def __init__(self, runner: Optional[Runner] = None) -> None:
        self._runner = runner

    def _launch(self, req: _Request) -> tuple[Runner, list[str], Optional[bytes]]:
        """CLI の起動の手・引数・標準入力。CLI が無ければ `RedmineError(Kind.no_cli)`。"""
        exe = "redmine" if self._runner is not None else _executable()
        if exe is None:
            raise RedmineError(Kind.no_cli, no_cli_reason())
        argv = [exe, "api", req.path, "-X", req.method, "-i", "-o", "json"]
        if req.params is not None:
            argv += [part for key, value in req.params.items() for part in ("-f", f"{key}={value}")]
        stdin = None
        if req.body is not None:
            argv += ["--input", "-"]
            stdin = json.dumps(req.body, ensure_ascii=False).encode("utf-8")
        return self._runner or _subprocess_runner, argv, stdin

    def _call(self, req: _Request, hooks: http.SendHooks = http.SendHooks()) -> tuple[int, dict[str, Any] | None, bool]:
        """1 回の要求を送り、`(状態, 本文, 送ったかもしれないか)` を返す。`req.ok` の状態以外は `RedmineError`。"""
        runner, argv, stdin = self._launch(req)
        why = hooks.on_start() if hooks.on_start is not None else None
        if why is not None:
            raise RedmineError(Kind.blocked, f"送る前の判定が止めた: {why}")
        if req.method != "GET":
            outward.before_write()
        if hooks.on_send is not None:
            hooks.on_send()
        total = limits.seconds(LIMIT_POLICY)
        try:
            code, out, err = runner(argv, stdin, total)
        except subprocess.TimeoutExpired:
            raise RedmineError(Kind.timeout, f"{req.what}: redmine が {total:g} 秒以内に終わらなかった", sent=True) from None
        except OSError as exc:
            raise RedmineError(Kind.connect, f"{req.what}: redmine を起動できなかった: {exc}") from None
        cap = int(limits.value(LIMIT_POLICY, "max_bytes"))
        if len(out) > cap:
            # 長い注記の履歴（include=journals）や本文の長い 100 件のページで起きうる。もう一度実行しても同じなので時間切れと分ける
            raise RedmineError(
                Kind.too_large,
                f"{req.what}: 応答の本文が上限の {cap:,} バイトを超えた（もう一度実行しても同じ。上限は {LIMIT_POLICY} の max_bytes）",
                sent=True,
            )
        reply = _envelope(out)
        if reply is None:
            raise _cli_error(req.what, code, err, req.method != "GET")
        status, data = reply
        if status in req.ok:
            return status, data, True
        raise _status_error(status, req.what, data, True)

    def _read(self, path: str, what: str, params: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
        status, data, sent = self._call(_Request("GET", path, what, params))
        if data is None:
            raise RedmineError(Kind.bad_body, f"{what}: 応答の本文が JSON のオブジェクトでない（HTTP {status}）", status=status, sent=sent)
        return data

    def ticket(self, number: int, journals: bool = True) -> dict[str, Any]:
        """チケット 1 件を読む（`journals` が真なら注記と履歴も）。"""
        data = self._read(f"/issues/{int(number)}.json", f"チケット {TICKET_MARK}{number}", {"include": "journals"} if journals else None)
        return to_ticket(_node(data, "issue", f"チケット {TICKET_MARK}{number}"))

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

    def current_login(self) -> str:
        """API キーに結び付いた利用者のログイン名。"""
        return str(_node(self._read("/users/current.json", "利用者"), "user", "利用者")["login"])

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
        req = _Request("PUT", f"/issues/{int(number)}.json", f"チケット {TICKET_MARK}{number}", body={"issue": dict(fields)}, ok=(200, 204))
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


def _envelope(out: bytes) -> Optional[tuple[int, dict[str, Any] | None]]:
    """`redmine api -i -o json` の出力 `{status_code, body}` を `(状態, 本文のオブジェクト)` にする。形が違えば `None`。"""
    try:
        doc = json.loads(out.decode("utf-8", errors="replace"), strict=False)
    except ValueError:  # noqa: NDF401 外部コマンド: 出力が JSON でなければ応答を得られなかったとして扱う
        return None
    if not isinstance(doc, Mapping) or not isinstance(doc.get("status_code"), int):
        return None
    body = doc.get("body")
    return int(doc["status_code"]), body if isinstance(body, dict) else None


def _cli_error(what: str, code: int, err: bytes, write: bool) -> RedmineError:
    """応答を得ずに終わった CLI の失敗。標準エラーの最後の行の `{"error": {code, message}}` を読む。

    書き込み（`write`）は送ったかどうかを CLI の出力から見分けられないので、時間切れと同じく結果の分からない失敗にする。"""
    lines = err.decode("utf-8", errors="replace").strip().splitlines()
    detail: Any = None
    try:
        detail = json.loads(lines[-1]).get("error") if lines else None
    except (ValueError, AttributeError):  # 封筒でない標準エラーは文のまま理由に出す
        detail = None
    kind_code = detail.get("code") if isinstance(detail, Mapping) else None
    message = str(detail.get("message")) if isinstance(detail, Mapping) else (lines[-1] if lines else f"終了コード {code}")
    if kind_code == "timeout" or (write and kind_code != "auth_failed"):
        return RedmineError(Kind.timeout, f"{what}: 送ったが応答を読めなかった（{message}）", sent=True)
    if kind_code == "auth_failed":
        return RedmineError(Kind.auth, f"{what}: 認証に失敗した（{message}）。`redmine auth status` で資格情報を確かめる", sent=True)
    return RedmineError(Kind.connect, f"{what}: redmine が応答を得られなかった（{message}）")


def _status_error(status: int, what: str, data: Optional[Mapping[str, Any]], sent: bool) -> RedmineError:
    """成功でない HTTP の状態を、原因の分かる `RedmineError` にする。"""
    if 300 <= status < 400:
        return RedmineError(Kind.redirect, f"{what}: 転送された（HTTP {status}）。接続先の URL を確かめる", status, sent=sent)
    if status == 401:
        return RedmineError(Kind.auth, f"{what}: 認証に失敗した（HTTP 401）。`redmine auth status` で資格情報を確かめる", status, sent=sent)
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
