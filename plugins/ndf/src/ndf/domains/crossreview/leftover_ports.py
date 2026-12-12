"""直さずに残した指摘の起票の、GitHub と Redmine の読み書きの口（`leftover.Port` の実装。#3780・#5418・#5271）。

起票の判断と論点の Issue への寄せ方は `leftover` が持ち、ここは GitHub と Redmine の API を呼んで `Listed` と `Comment` へ写すだけである。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from typing import Any, Optional

from ndf.adapters.github import BOT_SUFFIX, Viewer
from ndf.adapters.github_pulls import PER_PAGE, Authored, account_id_of
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import limits
from ndf.core import issue_body, tracker
from ndf.core.tracker import RefError, Ticket, WriteError
from ndf.domains.crossreview import leftover_decide, threads
from ndf.domains.crossreview.leftover import ACCOUNT_IDS, REDMINE, TICKET_ACCOUNT_IDS, Comment, FilingFailed, Port, TooMany
from ndf.domains.crossreview.leftover_decide import Listed
from ndf.domains.tickets import TicketsContext, read, write

log = logging.getLogger(__name__)

# 起票の記録の URL が指す Issue を、GraphQL でまとめて読むときの欄
ISSUE_FIELDS = "url state body createdAt authorAssociation author { __typename login ... on User { databaseId } ... on Bot { databaseId } }"
# 論点の Issue への追記を Redmine の注記で書くときの、まとまりの種類
NOTE_KIND = "cross-review-topic-note"


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _author(row: Mapping[str, Any]) -> str:
    user = row.get("user")
    return _text(user.get("login")) if isinstance(user, Mapping) else ""


def _comment(row: Mapping[str, Any]) -> Comment:
    return Comment(
        int(row["id"]),
        _text(row.get("body")),
        _author(row),
        _text(row.get("author_association")),
        _text(row.get("updated_at")),
        account_id_of(row.get("user")),
    )


def _listed_of(row: Mapping[str, Any]) -> Listed:
    return Listed(
        _text(row.get("html_url")),
        _text(row.get("body")),
        _author(row),
        _text(row.get("author_association")),
        _text(row.get("created_at")),
        "/pull/" in _text(row.get("html_url")),
        account_id_of(row.get("user")),
        row.get("state") == "open",
    )


def _listed_node(node: Mapping[str, Any]) -> Listed:
    """GraphQL で読んだ Issue。bot の login は REST と同じ `<名前>[bot]` にそろえる。"""
    author = node.get("author")
    author = author if isinstance(author, Mapping) else {}
    login = _text(author.get("login"))
    if login and author.get("__typename") == "Bot":
        login += BOT_SUFFIX
    return Listed(
        _text(node.get("url")),
        _text(node.get("body")),
        login,
        _text(node.get("authorAssociation")),
        _text(node.get("createdAt")),
        False,
        account_id_of(author),
        node.get("state") == "OPEN",
    )


class GitHubIssues:
    """GitHub の API で起票を読み書きする `Port`。Issue は `publish.Publisher` の検査を通し、記録のコメントは呼び手が
    固定の文と形を確かめた値で組んだ本文を書く。書き込みは二次レート制限なら待って打ち直す（`threads.patient`）。"""

    def __init__(
        self,
        hub: Any,
        publisher: Any,
        errors: type[Exception],
        viewer: Callable[[], Viewer],
        sleep: Callable[[float], None] = time.sleep,
        block: Optional[Callable[[float], None]] = None,
    ):
        """`errors` は GitHub が断ったときの例外の型、`viewer` は実行している利用者を読む関数（`GitHub.viewer`。1 回だけ呼ぶ）。"""
        self.hub, self.publisher, self.errors = hub, publisher, errors
        self.sleep, self.block = sleep, block
        self._read_viewer = viewer
        self._me: Optional[Viewer] = None

    def _write(self, call: Callable[[], threads.T]) -> threads.T:
        return threads.patient(call, self.errors, self.sleep, self.block)

    def viewer(self) -> Viewer:
        if self._me is None:
            self._me = self._read_viewer()
        return self._me

    def trusts(self, author: str, association: str) -> bool:
        """所有者か、対象リポジトリで write 以上の権限を持つメンバー・共同作業者か（`GitHub.trusts`）。"""
        return bool(self.hub.trusts(Authored(author, association, "")))

    account_key = ACCOUNT_IDS

    def filer_id(self) -> int:
        return self.viewer().account_id

    def ticket_trusted(self, listed: Listed, recorded: Collection[int]) -> bool:
        """Issue の作者が、実行しているアカウントか、前に起票に使ったアカウントか、対象リポジトリの権限で信用できる作者か。"""
        mine = leftover_decide.trusted(listed.author_id, self.viewer().account_id, recorded)
        return mine or self.trusts(listed.author, listed.association)

    def pr_url(self, pr: int) -> str:
        return f"https://github.com/{self.hub.repo}/pull/{int(pr)}"

    def issues_url(self) -> str:
        """このリポジトリの Issue の URL の、番号より前。"""
        return f"https://github.com/{self.hub.repo}/issues/"

    def redact(self, *texts: str) -> list[str]:
        return [str(t) for t in self.publisher.guarded(*texts)[0]]

    def _pages(self, path: str, params: Mapping[str, Any]) -> Iterator[list[dict[str, Any]]]:
        """REST の一覧をページごとに返し、短いページで止まる。`github.list-pages` ページを超えたら `TooMany`。"""
        cap = int(limits.value(threads.LIST_PAGES, "count"))
        for page in range(1, cap + 1):
            rows = self.hub.rest("GET", path, params={**params, "per_page": PER_PAGE, "page": page})
            yield [r for r in rows if isinstance(r, dict)]
            if len(rows) < PER_PAGE:
                return
        raise TooMany(cap)

    def comments(self, pr: int) -> Iterator[Comment]:
        """PR のコメントをページごとに読んで返す。呼び手が読むのをやめれば、後のページは取らない。"""
        for rows in self._pages(f"/repos/{self.hub.repo}/issues/{int(pr)}/comments", {}):
            yield from map(_comment, rows)

    def comment(self, comment_id: int) -> Comment:
        return _comment(self.hub.rest("GET", f"/repos/{self.hub.repo}/issues/comments/{int(comment_id)}"))

    def _send(self, method: str, path: str, body: str) -> tuple[int, str]:
        made = self._write(lambda: self.hub.rest(method, f"/repos/{self.hub.repo}/{path}", {"body": body}))
        return int(made["id"]), str(made["updated_at"])

    def post(self, pr: int, body: str) -> tuple[int, str]:
        return self._send("POST", f"issues/{int(pr)}/comments", body)

    def edit(self, comment_id: int, body: str) -> tuple[int, str]:
        return self._send("PATCH", f"issues/comments/{int(comment_id)}", body)

    def belongs(self, listed: Listed) -> bool:
        """このリポジトリの Issue か。"""
        return listed.url.casefold().startswith(self.issues_url().casefold())

    def search(self, term: str, open_only: bool = False) -> list[Listed]:
        """本文に `term` を含む Issue。`open_only` なら開いている Issue だけを作成の古い順に、短いページまで読み切る。読み切れなければ `TooMany`、
        検索が途中で打ち切られれば `FilingFailed`（無いと確かめられない）。"""
        if open_only:
            return self._search_open(term)
        query = f'repo:{self.hub.repo} is:issue "{term}" in:body'
        found = self.hub.rest("GET", "/search/issues", params={"q": query, "per_page": PER_PAGE})
        return [_listed_of(r) for r in found["items"] if isinstance(r, dict)]

    def _search_open(self, term: str) -> list[Listed]:
        params = {"q": f'repo:{self.hub.repo} is:issue is:open "{term}" in:body', "sort": "created", "order": "asc", "per_page": PER_PAGE}
        cap = int(limits.value(threads.LIST_PAGES, "count"))
        out: list[Listed] = []
        for page in range(1, cap + 1):
            found = self.hub.rest("GET", "/search/issues", params={**params, "page": page})
            if found["incomplete_results"]:
                raise FilingFailed("Issue の検索が途中で打ち切られた")
            out += [_listed_of(r) for r in found["items"] if isinstance(r, dict)]
            # 短いページで読み終わる（ちょうど割り切れる件数は、空のページを 1 回多く読む）
            if len(found["items"]) < PER_PAGE:
                return out
        raise TooMany(cap, out)

    def recent(self, since: str) -> list[Listed]:
        """作成時刻が `since` 以後（同じ時刻を含む）の Issue と PR を、新しく作られた順に読む。ページの上限を超えれば、読めた分を
        持つ `TooMany`。"""
        out: list[Listed] = []
        try:
            for issue in self._newest():
                if issue.created_at < since:
                    break
                out.append(issue)
        except TooMany as exc:
            raise TooMany(exc.cap, out) from None
        return out

    def _newest(self) -> Iterator[Listed]:
        params = {"state": "all", "sort": "created", "direction": "desc"}
        for rows in self._pages(f"/repos/{self.hub.repo}/issues", params):
            yield from map(_listed_of, rows)

    def issues(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]:
        """URL ごとに、このリポジトリの Issue ならその中身。別の場所の URL と、無い（消された・Pull Request の）番号は None。
        GraphQL でまとめて読む（`GitHub.nodes`）。"""
        prefix = self.issues_url().lower()
        numbers = {u: int(u[len(prefix) :]) for u in urls if u.lower().startswith(prefix) and u[len(prefix) :].isdecimal()}
        read = self.hub.nodes(numbers.values(), "issue", ISSUE_FIELDS) if numbers else {}
        return {u: _listed_node(read[numbers[u]]) if u in numbers and read[numbers[u]] else None for u in urls}

    def create(self, title: str, body: str, mark: str) -> str:
        return str(self._write(lambda: self.publisher.create_issue(title, body, mark=mark)).url)

    def _comments_path(self, url: str) -> str:
        """このリポジトリの Issue の URL から、コメントの API のパス（`issues/<番号>/comments`）。"""
        return f"issues/{int(url[len(self.issues_url()) :])}/comments"

    def notes(self, url: str) -> list[Listed]:
        """Issue のコメント。ページの上限を超えれば `TooMany`。"""
        return [_listed_of(r) for rows in self._pages(f"/repos/{self.hub.repo}/{self._comments_path(url)}", {}) for r in rows]

    def append(self, url: str, body: str, mark: str) -> None:
        """Issue へコメントを足す。本文は公開の検査を通し、目印の行は検査の後に足す（`create_issue` と同じ）。"""
        (safe,) = self.redact(body)
        self._send("POST", self._comments_path(url), f"{safe.rstrip()}\n\n{mark}\n")


# 作られていないとはっきり分かる書き込みの失敗の種類（`WriteError.kind`。`_refused` の対象にする）。
# `field` と `invalid` は `WriteError` だけの停止理由で、`Kind` に無い
_NOT_CREATED = frozenset(
    {
        "field",
        "invalid",
        Kind.rejected,
        Kind.auth,
        Kind.forbidden,
        Kind.no_key,
        Kind.blocked,
        Kind.no_endpoint,
        Kind.endpoint_mismatch,
        Kind.endpoint_from_project,
    }
)
_REJECTED = 422


def _ticket_of(ticket: Ticket) -> Listed:
    """読んだチケットを `Listed` にする（URL は参照 `redmine#<番号>`。作者の ID と名前は Redmine の値で、GitHub の権限は持たない）。"""
    return Listed(
        tracker.github_ref(ticket.number),
        ticket.description,
        ticket.author_name,
        "",
        str(ticket.created_on) if ticket.created_on else "",
        False,
        ticket.author_id,
        not ticket.is_closed,
        ticket.project_id if type(ticket.project_id) is int else 0,
    )


class RedmineFiling:
    """起票の 6 つ（`search`・`recent`・`issues`・`notes`・`create`・`append`）を Redmine のチケットで行う `Port`。PR のコメントは GitHub の実装（`github`）のまま使う。

    読み取りは `read.search_all`・`read.ticket_list`・`read.ticket`、書き込みは `write.create` と `write.note` だけを使う。記録の参照は `redmine#<番号>`。失敗は
    `FilingFailed`（公開できる文だけ）にして、詳しい理由はログに残す。作者の信用は Redmine の利用者 ID で照らす。
    """

    account_key = TICKET_ACCOUNT_IDS

    def __init__(self, github: Port, ctx: TicketsContext):
        self.github, self.ctx = github, ctx

    # PR のコメントと伏せ字は GitHub の実装のまま
    def viewer(self) -> Viewer:
        return self.github.viewer()

    def trusts(self, author: str, association: str) -> bool:
        return self.github.trusts(author, association)

    def pr_url(self, pr: int) -> str:
        return self.github.pr_url(pr)

    def redact(self, *texts: str) -> list[str]:
        return self.github.redact(*texts)

    def comments(self, pr: int) -> Iterable[Comment]:
        return self.github.comments(pr)

    def comment(self, comment_id: int) -> Comment:
        return self.github.comment(comment_id)

    def post(self, pr: int, body: str) -> tuple[int, str]:
        return self.github.post(pr, body)

    def edit(self, comment_id: int, body: str) -> tuple[int, str]:
        return self.github.edit(comment_id, body)

    def issues_url(self) -> str:
        """記録の番号を `redmine#<番号>` の形で書いて読む。"""
        return f"{REDMINE}#"

    def filer_id(self) -> int:
        try:
            return int(read.current_user(self.ctx))
        except RedmineError as exc:
            raise self._failed("起票に使う利用者を読めない", exc) from exc

    def ticket_trusted(self, listed: Listed, recorded: Collection[int]) -> bool:
        """作者が今のキーの Redmine の利用者か、前に起票に使った利用者（`recorded`）のときだけ信用する。GitHub の権限では確かめない。"""
        # 作者が分からない（0）チケットでは、利用者を読みに行かない
        return listed.author_id > 0 and leftover_decide.trusted(listed.author_id, self.filer_id(), recorded)

    @staticmethod
    def _failed(reason: str, exc: Exception, status: Optional[int] = None) -> FilingFailed:
        log.warning("%s: %s: %s", reason, type(exc).__name__, exc)
        return FilingFailed(reason, status)

    def _read_many(self, numbers: Iterable[int]) -> dict[int, Listed]:
        """番号のチケットを、1 回の一覧の照会（100 件まで）ごとに読む。権限で見えない番号は結果に入れない。"""
        wanted = list(dict.fromkeys(numbers))
        found: dict[int, Listed] = {}
        try:
            for params in read.number_queries(wanted):
                found.update({t.number: _ticket_of(t) for t in read.ticket_list(self.ctx, params)})
        except RedmineError as exc:
            raise self._failed("チケットを読めない", exc) from exc
        return found

    def belongs(self, listed: Listed) -> bool:
        """設定のプロジェクトのチケットか（検索はサブプロジェクトのチケットも返す）。"""
        try:
            return listed.project_id == read.project_id(self.ctx)
        except RedmineError as exc:
            raise self._failed("設定のプロジェクトを読めない", exc) from exc

    def search(self, term: str, open_only: bool = False) -> list[Listed]:
        """`term` を含むチケット。`open_only` でも同じ範囲を読む（閉じたチケットは呼び手が `Listed.open` で除く）。"""
        try:
            result = read.search_all(self.ctx, term)
        except RedmineError as exc:
            raise self._failed("チケットを探せない", exc) from exc
        if not result.complete:
            # 探し切れていないのに「重複が無い」とは返さない
            raise FilingFailed("起票済みか確かめられない")
        found = self._read_many(int(r["number"]) for r in result.results)
        return list(found.values())

    def recent(self, since: str) -> list[Listed]:
        cap = int(limits.value(threads.LIST_PAGES, "count"))
        try:
            params = dict(project_id=str(read.project_id(self.ctx)), status_id="*", created_on=f">={since}", sort="created_on:desc")
            return [_ticket_of(t) for t in read.ticket_list(self.ctx, params, cap)]
        except RedmineError as exc:
            if exc.kind == Kind.too_many:
                raise TooMany(cap) from exc
            raise self._failed("チケットの一覧を読めない", exc) from exc

    def _number_of(self, ref: str) -> Optional[int]:
        """参照が指すチケットの番号。参照として読めない文字列は None（チケットを指さない）。"""
        try:
            return tracker.parse_ref(ref, self.ctx.cfg)
        except RefError:  # noqa: NDF401 利用者の入力: 参照として読めない文字列は、チケットを指さない
            return None

    def issues(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]:
        """参照（`redmine#<番号>` と、設定の `url` のチケットの URL）ごとのチケット。読めない参照・無い番号は None。"""
        numbers = {url: number for url in urls if (number := self._number_of(url)) is not None}
        read_back = self._read_many(numbers.values()) if numbers else {}
        return {url: read_back.get(numbers[url]) if url in numbers else None for url in urls}

    def create(self, title: str, body: str, mark: str) -> str:
        """指摘の目印を由来のキーにして起票し、`redmine#<番号>` を返す。本文は、`body`・`ndf-id` の行・目印の順に並ぶ（目印が最後の行）。"""
        description = f"{body.rstrip(chr(10))}\n\n{mark}\n"
        fields = {"subject": title, "description": description}
        made = self._sent("起票", lambda: write.create(self.ctx, fields, f"cross-review:{mark}", keep_last=mark))
        return tracker.github_ref(made.number)

    def _sent(self, what: str, call: Callable[[], write.WriteResult]) -> write.WriteResult:
        """書き込みの失敗を `FilingFailed` にする。`what` は理由に出す操作の名前。"""
        try:
            return call()
        except WriteError as exc:
            status = _REJECTED if exc.kind in _NOT_CREATED else None
            raise self._failed(f"{what}に失敗した" if status else f"{what}済みか確かめられない", exc, status) from exc
        except RedmineError as exc:
            raise self._failed(f"{what}に失敗した", exc) from exc

    def _ticket_number(self, ref: str) -> int:
        number = self._number_of(ref)
        if number is None:
            raise FilingFailed("チケットの参照を読めない")
        return number

    def notes(self, url: str) -> list[Listed]:
        """チケットの注記。NDF が書いた注記は、まとまりの中身から末尾の `ndf-id` の行を除いた本文で返す。"""
        try:
            ticket = read.ticket(self.ctx, self._ticket_number(url))
        except RedmineError as exc:
            raise self._failed("チケットの注記を読めない", exc) from exc
        return [
            Listed(url, _note_body(n.text), "", "", _text(n.created_on), False, n.user_id if type(n.user_id) is int else 0)
            for n in ticket.notes
            if n.text
        ]

    def append(self, url: str, body: str, mark: str) -> None:
        """チケットへ注記で足す。呼び手が注記の目印の無いことを確かめた後に呼ぶので、前の送信の結果が分からなくても、`write.note` が
        探して無ければ送り直す（`resend`）。"""
        number = self._ticket_number(url)
        text = f"{body.rstrip()}\n\n{mark}"
        self._sent("追記", lambda: write.note(self.ctx, number, NOTE_KIND, text, f"cross-review:{mark}", resend=True))


def _note_body(text: str) -> str:
    """注記の本文。`write.note` が足したまとまりの囲みと、末尾の `ndf-id` の行を除く。"""
    block = issue_body.decode_block(text)
    if block is None:
        return text
    head, _, last = block.text.rstrip().rpartition("\n")
    return head if last.startswith(issue_body.id_line("")) else block.text
