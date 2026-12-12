"""直さずに残した指摘の起票と、起票の記録（#3780）。

起票の記録は、元の PR（状態ファイルの `pr`）に置く専用のコメントである。Issue を作る前に、試みる指摘の識別値を書く。状態の
保存先が違う打ち直しも同じコメントを読み、URL の無い識別値は検索と一覧で確かめてから起票する（2 件作らない）。記録の URL は、
指す Issue を読んで確かめてから使う。何を起票するかと、
文と記録の形は `leftover_decide` が持つ。GitHub の失敗では指摘を失わず、行の `issue_error` と注意に残す。
"""

from __future__ import annotations

import functools
import hashlib
import logging
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git
from ndf.adapters.github import BOT_SUFFIX, Viewer
from ndf.adapters.github_pulls import PER_PAGE, Authored, account_id_of
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import limits
from ndf.core import tracker
from ndf.core.tracker import RefError, Ticket, WriteError
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import leftover_decide, report_decide, settings, store, threads
from ndf.domains.crossreview.leftover_decide import CARRIED_URLS, PARKED, Filed, Listed
from ndf.domains.tickets import TicketsContext, read, write
from ndf.values import str_of

log = logging.getLogger(__name__)

# 状態ファイルのキー: 起票に使ったアカウント ID・起票の記録のコメントの番号・一覧が上限を超えたときの上限の値
ACCOUNT_IDS = "issue_account_ids"
RECORD_ID = "issue_record_id"
LIST_FULL = "issue_list_full"
# 起票の記録へ書けなかった URL（識別値 → URL）。次の公開が書き直す
UNRECORDED = "issue_unrecorded"
# 起票を見送った理由の状態のキー。見送りの理由はここにだけ持ち、行の `issue_error`（起票の失敗）と分ける。
# 起票先を GitHub にしない設定で見送ったときは値が null（キーが無い状態と分ける）
SKIPPED = "issue_skipped"
# Redmine で起票したときに、起票に使った Redmine の利用者の ID を残す状態のキー（GitHub のアカウント ID の `issue_account_ids` と
# 別の番号の空間なので、並びを分ける）。起票の記録のコメントにも同じキーで残す
TICKET_ACCOUNT_IDS = leftover_decide.ACCOUNTS_KEY
# 起票先にできる `.ndf/project.json` の `issues.primary` の値
GITHUB = "github"
REDMINE = tracker.REDMINE
FILING = (GITHUB, REDMINE)
# `issues.primary` が未設定（読めない・`unknown` を含む）のときの注意
UNDECLARED = (
    f"直さずに残した指摘を起票していない（起票するには {settings.settings_path(Path(), 'project').as_posix()} の "
    f"issues.primary を {GITHUB} か {REDMINE} に設定する）"
)
# 起票の記録の URL が指す Issue を、GraphQL でまとめて読むときの欄
ISSUE_FIELDS = "url body createdAt authorAssociation author { __typename login ... on User { databaseId } ... on Bot { databaseId } }"

Entries = dict[str, dict[str, Any]]


class Comment(NamedTuple):
    """PR のコメント（`updated_at` は GitHub が記録した更新時刻。`author_id` は作者のアカウント ID で、無ければ 0）。"""

    id: int
    body: str
    author: str
    association: str
    updated_at: str
    author_id: int = 0


class TooMany(Exception):
    """Issue の一覧が、確かめ終える前に `github.list-pages` のページ数（`cap`）を超えた。`listed` は超えるまでに読めた分。"""

    def __init__(self, cap: int, listed: Sequence[Listed] = ()):
        self.cap, self.listed = cap, list(listed)
        super().__init__(f"Issue の一覧が {cap} ページを超える（上限 {threads.LIST_PAGES}）")


class FilingFailed(Exception):
    """Redmine への起票の失敗。`str` は PR のコメントへ書ける理由だけで、Redmine の応答の文・URL・題は入れない（詳しい理由は手元のログ）。
    `status` は、作られていないとはっきり分かるときの 4xx（`_refused`）で、それ以外は None。"""

    def __init__(self, reason: str, status: Optional[int] = None):
        super().__init__(reason)
        self.status = status


class Port(Protocol):
    """起票の読み書きの口（テストは GitHub の偽物）。失敗は例外で、GitHub が断ったものは HTTP の状態 `status` を持つ。"""

    def viewer(self) -> Viewer: ...

    def trusts(self, author: str, association: str) -> bool: ...

    def pr_url(self, pr: int) -> str: ...

    def issues_url(self) -> str: ...

    # 起票に使った利用者の ID を状態に持つキー
    account_key: str

    def filer_id(self) -> int: ...

    def ticket_trusted(self, listed: Listed, recorded: Collection[int]) -> bool: ...

    def redact(self, *texts: str) -> list[str]: ...

    def comments(self, pr: int) -> Iterable[Comment]: ...

    def comment(self, comment_id: int) -> Comment: ...

    def post(self, pr: int, body: str) -> tuple[int, str]: ...

    def edit(self, comment_id: int, body: str) -> tuple[int, str]: ...

    def search(self, ident: str) -> list[Listed]: ...

    def recent(self, since: str) -> list[Listed]: ...

    def issues(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]: ...

    def create(self, title: str, body: str, mark: str) -> str: ...


def primary_of(main: Optional[Path]) -> tuple[Optional[str], Optional[str]]:
    """メインディレクトリ `main` の `.ndf/project.json` の `issues.primary` と、未設定（読めない・`unknown` を含む）のときの注意。"""
    value = tracker.kind_of(main) if main is not None else None
    return (value, None) if value else (None, UNDECLARED)


def unconfirmed_target(main: Path, state_repo: Optional[str], make: Callable[[Path], git.Git] = git.Git) -> Optional[str]:
    """起票先が `main` の設定のリポジトリだと確かめられないときの注意（確かめられれば None）。起票先は状態ファイルの対象の
    リポジトリ（`state_repo`）だけで決め、無ければ確かめられない。`--repo` との食い違いは、呼び手が公開の前に断る。"""
    skipped = "直さずに残した指摘を起票していない"
    if not state_repo:
        return f"{skipped}（状態ファイルに対象のリポジトリが無く、元の PR のリポジトリを確かめられない）"
    try:
        # 主 worktree は分かっているので、リモート名を決めるための `git worktree list` を起動し直さない
        own = make(main).remote_repo(git.remote_of(main))
    except (git.GitError, OSError) as exc:
        return f"{skipped}（メインディレクトリのリポジトリを確かめられない: {exc}）"
    if own.casefold() != state_repo.casefold():
        return f"{skipped}（起票先 {state_repo} とメインディレクトリのリポジトリ {own} が違う）"
    return None


def _carried_urls(data: Mapping[str, Any]) -> list[str]:
    """状態に引き継いだ起票の URL。"""
    return [url for url in store.list_of(data, CARRIED_URLS) if isinstance(url, str)]


def _checked_value(text: str, urls: Sequence[str]) -> str:
    """照らした指摘の本文と引き継いだ URL の組の値（どちらかが変われば違う値になる）。"""
    joined = "\n".join([leftover_decide.normalized(text), *sorted(urls)])
    return hashlib.sha256(joined.encode()).hexdigest()[:12]


def unrecorded_urls(data: Mapping[str, Any]) -> dict[str, str]:
    """起票の記録へ書けていない URL（識別値 → URL）。"""
    held = data.get(UNRECORDED)
    return {str(i): url for i, url in held.items() if isinstance(url, str)} if isinstance(held, Mapping) else {}


def candidates(data: Mapping[str, Any], *, manual: bool = False) -> list[dict[str, Any]]:
    """起票の候補の行（未解決で、まだ起票しておらず、止めない重さか直さずに残した（`parked`）指摘のうち、起票する種類を持つもの。
    直さずに残した指摘は、引き継いだ起票の URL を持つものも含む。起票の種類は `kinds.filed` から広げない。#5271 の 20）。

    状態に引き継いだ URL（`CARRIED_URLS`）があれば、どの指摘の Issue かは読むまで分からないので、残した指摘をすべて突き合わせの
    候補にする。起票する種類を持たない行は突き合わせるだけで、起票はしない（`_Filing.sort`）。同じ指摘と URL の組で照らして Issue が
    無かった行（`Filed.CHECKED`）は、候補にしない。Issue の本文や作者の権限はこの組に入らないので、利用者が打った公開
    （`manual`）は照らし直す。"""
    return _unfiled_rows(
        data, manual, lambda row: bool(row.get(PARKED) or leftover_decide.not_blocking(row)) and leftover_decide.files_issue(row)
    )


def files_alone(row: Mapping[str, Any]) -> bool:
    """指摘ごとに Issue を 1 件作る起票（`_Filing`）へ渡してよい行か。直さずに残した重い指摘のうち、行の `protect` か判定役の
    `tracks` が起票する種類に当たるもの。`candidates` が足した行（止めない重さ・相手役の `tracks` だけの行）は、論点ごとの Issue へ
    寄せる起票ができるまで渡さない（指摘ごとに作ると、API の呼び出しと Issue が指摘の数だけ増える）。"""
    if not row.get(PARKED) or leftover_decide.not_blocking(row):
        return False
    return leftover_decide.files_issue({**row, "tracks": None})


def filing_rows(data: Mapping[str, Any], *, manual: bool = False) -> list[dict[str, Any]]:
    """今の起票へ渡す行（`files_alone` の行と、引き継いだ起票の URL と照らす行）。"""
    return _unfiled_rows(data, manual, files_alone)


def _unfiled_rows(data: Mapping[str, Any], manual: bool, files: Callable[[Mapping[str, Any]], bool]) -> list[dict[str, Any]]:
    """未解決でまだ起票していない行のうち、`files` が真の行と、引き継いだ起票の URL と照らす行。"""
    pool = _carried_urls(data)
    return [
        row
        for row in store.list_of(data, store.FINDINGS)
        if isinstance(row, dict)
        and row.get("outcome") == fin.UNRESOLVED
        and not row.get(Filed.URL)
        and isinstance(row.get("text"), str)
        and (
            files(row)
            or (
                row.get(PARKED)
                and (row.get(Filed.PRIOR) or (pool and (manual or row.get(Filed.CHECKED) != _checked_value(row["text"], pool))))
            )
        )
    ]


def defer(data: dict[str, Any], rows: Iterable[dict[str, Any]], reason: Optional[str]) -> None:
    """起票を見送った理由を状態に残し、候補の行の前の起票の失敗を消す。`reason` が None（起票先を GitHub にしないと
    設定している）でもキーは null で残し、設定を変えた後の打ち直しが起票できるようにする。理由が変われば公開済みの記録は古いので、打ち直しが公開し直すようにする。"""
    if data.get(SKIPPED) != reason:
        data.pop(report_decide.PUBLISHED_KEY, None)
    data[SKIPPED] = reason
    for row in rows:
        row.pop(Filed.ERROR, None)


def _place(row: Mapping[str, Any]) -> str:
    """指摘の場所（`<パス>:<行>`。パスが無ければ `section`）。"""
    path, line = str_of(row, "path"), row.get("line")
    if not path:
        return str_of(row, "section")
    return f"{path}:{line}" if type(line) is int else path


def _refused(exc: Exception) -> bool:
    """GitHub が作成をはっきり拒んだ（4xx）失敗か。ほかは作られたかどうかが分からない。"""
    status = getattr(exc, "status", None)
    return type(status) is int and 400 <= status < 500


def _reason(exc: Exception) -> str:
    if isinstance(exc, FilingFailed):
        return str(exc)  # 公開できる文だけ（詳しい理由は手元のログにある）
    return f"{type(exc).__name__}: {exc}"


@dataclass
class _Filing:
    """`file_issues` の 1 回分。`rows` は識別値ごとの候補の行、`errors` は起票できなかった識別値の理由。"""

    data: dict[str, Any]
    ref: store.StateRef
    port: Port
    save: Callable[[], None]
    rows: dict[str, list[dict[str, Any]]]
    errors: dict[str, str] = field(default_factory=dict)
    entries: Entries = field(default_factory=dict)
    record_id: Optional[int] = None
    # 識別値ごとの伏せた後の (本文, 起きること, 場所) と、元の PR と今の PR の URL
    texts: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    urls: list[str] = field(default_factory=list)
    me: int = 0  # 実行しているアカウントの ID
    recorded_ids: list[int] = field(default_factory=list)  # 起票の記録のコメントが持つ Redmine の利用者の ID（起票先が Redmine のときだけ）
    unsure_post: bool = False  # 記録の新規の POST が、作られたかどうか分からないまま失敗した

    def account_ids(self) -> list[int]:
        return [x for x in store.list_of(self.data, ACCOUNT_IDS) if type(x) is int]

    def ticket_ids(self) -> list[int]:
        """起票に使った利用者の ID（状態と、起票先が Redmine なら起票の記録のコメントの両方から）。"""
        held = [x for x in store.list_of(self.data, self.port.account_key) if type(x) is int]
        return list(dict.fromkeys([*held, *self.recorded_ids]))

    def fail(self, ident: str, reason: str) -> None:
        self.errors[ident] = reason

    def fail_all(self, idents: Iterable[str], reason: str) -> None:
        """どの識別値にも同じ理由の失敗を記録する。"""
        for ident in idents:
            self.fail(ident, reason)

    def done(self, ident: str, url: str) -> None:
        for row in self.rows[ident]:
            row[Filed.URL] = url
            row.pop(Filed.ERROR, None)
            row.pop(Filed.PRIOR, None)
            row.pop(Filed.CHECKED, None)

    def read(self) -> None:
        """起票の記録を読む。`at` の無い項目（記録を書いた後に中断した）には、コメントの更新時刻を当てる。"""
        self.me = self.port.viewer().account_id
        if not self.me:
            # ID が分からないまま進むと、自分の書いた記録と Issue を見分けられず 2 件作る
            raise ValueError("実行しているアカウントの ID を読めない")
        found = self._record()
        if found is None:
            return
        self.record_id = self.data[RECORD_ID] = found.id
        self.entries = leftover_decide.record_entries(found.body, self.port.issues_url())
        if self.port.account_key == TICKET_ACCOUNT_IDS:
            # 記録が持つのは Redmine の利用者 ID なので、GitHub へ起票するときは読まない（同じ数の GitHub のアカウントを信用しない）
            self.recorded_ids = leftover_decide.record_accounts(found.body)
        for entry in self.entries.values():
            entry.setdefault("at", found.updated_at)
        # 書き込みが届いて応答だけ失われた URL は、書き直さない
        self.hold(
            {
                i: url
                for i, url in unrecorded_urls(self.data).items()
                if not ((held := self.url_of(i)) and held.casefold() == url.casefold())
            }
        )

    def hold(self, pending: dict[str, str]) -> None:
        """起票の記録へ書けていない URL を状態に残す（無ければ消す）。"""
        if pending:
            self.data[UNRECORDED] = pending
        else:
            self.data.pop(UNRECORDED, None)

    def _trusts(self, author: str, author_id: int, association: str) -> bool:
        return leftover_decide.trusted(author_id, self.me, self.account_ids()) or self.port.trusts(author, association)

    def _usable(self, comment: Comment) -> bool:
        return comment.body.startswith(leftover_decide.RECORD_MARK) and self._trusts(comment.author, comment.author_id, comment.association)

    def _record(self) -> Optional[Comment]:
        """起票の記録のコメント。番号を持てばその番号で読み、無い（消された）ときだけ元の PR のコメントの一覧から探す。"""
        known = self.data.get(RECORD_ID)
        if type(known) is int:
            try:
                comment = self.port.comment(known)
            except Exception as exc:
                # 消されたコメントだけ探し直し、ほかは呼び手へ返す
                if getattr(exc, "status", None) != 404:
                    raise
            else:
                if self._usable(comment):
                    return comment
        return next((c for c in self.port.comments(self.ref.origin_pr) if self._usable(c)), None)

    def redact(self, idents: Sequence[str]) -> None:
        """起票に使う値を、全文のまま 1 回で伏せる（切り出しは伏せた後）。"""
        prs = list(dict.fromkeys((self.ref.origin_pr, self.ref.current_pr)))
        raw = [self.port.pr_url(pr) for pr in prs]
        for ident in idents:
            row = self.rows[ident][0]
            raw += [str_of(row, "text"), str_of(row, "impact"), _place(row)]
        safe = self.port.redact(*raw)
        self.urls = safe[: len(prs)]
        rest = safe[len(prs) :]
        self.texts = {ident: (rest[i * 3], rest[i * 3 + 1], rest[i * 3 + 2]) for i, ident in enumerate(idents)}

    def _match(self, ident: str, listed: Sequence[Listed]) -> Optional[str]:
        """この指摘を扱う、信用する作者の Issue の URL。"""
        for issue in listed:
            if leftover_decide.matches_finding(issue, ident, self.ref.origin_pr) and self.port.ticket_trusted(issue, self.ticket_ids()):
                return issue.url
        return None

    def _search(self, idents: Sequence[str]) -> tuple[dict[str, str], list[str]]:
        """識別値で検索した結果を、見つかった URL と、見つからない識別値に分ける。"""
        found: dict[str, str] = {}
        missing: list[str] = []
        for ident in idents:
            try:
                url = self._match(ident, self.port.search(ident))
            except Exception as exc:  # noqa: BLE001 ネットワーク: この候補を起票せず、打ち直しで確かめる
                self.fail(ident, _reason(exc))
                continue
            if url is None:
                missing.append(ident)
            else:
                found[ident] = url
        return found, missing

    def _listed(self, idents: Sequence[str], manual: bool) -> tuple[dict[str, str], list[str]]:
        """検索に無い識別値を、試みた時刻以後に作られた Issue の一覧（1 回だけ読む）で確かめ、見つかった URL と、無いと確かめた
        識別値を返す。前の一覧が上限を超えていれば、上限を上げるか利用者が打ち直すまで読まない。"""
        if not idents:
            return {}, []
        full = self.data.get(LIST_FULL)
        cut: Optional[TooMany] = None
        try:
            if not manual and type(full) is int and int(limits.value(threads.LIST_PAGES, "count")) <= full:
                raise TooMany(full)
            listed = self.port.recent(min(self.entries[i]["at"] for i in idents))
        except TooMany as exc:
            # 読めた分の一致は使い、見つからない候補だけを保留する
            cut, listed, self.data[LIST_FULL] = exc, exc.listed, exc.cap
        except Exception as exc:  # noqa: BLE001 ネットワーク: 無いと確かめられない候補は起票しない
            for ident in idents:
                self.fail(ident, _reason(exc))
            return {}, []
        found = {i: url for i in idents if (url := self._match(i, listed)) is not None}
        missing = [i for i in idents if i not in found]
        if cut is None:
            return found, missing
        for ident in missing:
            self.fail(ident, _reason(cut))
        return found, []

    def url_of(self, ident: str) -> Optional[str]:
        """起票の記録にある Issue の URL。"""
        entry = self.entries[ident] if ident in self.entries else {}
        return str(entry["url"]) if "url" in entry else None

    def _named(
        self, ident: str, urls: Sequence[Optional[str]], read: Mapping[str, Optional[Listed]], prs_of: Callable[[str], Sequence[int]]
    ) -> Optional[str]:
        """`urls` のうち、指す Issue が信用する作者のこの指摘の Issue である最初の URL。"""
        text = self.rows[ident][0]["text"]
        for url in urls:
            issue = read[url] if url else None
            if issue and leftover_decide.names_finding(issue, ident, text, prs_of) and self.port.ticket_trusted(issue, self.ticket_ids()):
                return url
        return None

    def known(self) -> bool:
        """起票の記録・行の引き継ぎ（`prior_issue`）・状態の引き継ぎ（`CARRIED_URLS`）の URL が信用する作者のこの指摘の Issue なら、
        起票せず行に書く。起票の記録と行の URL が違えば捨て、起票の記録か作る候補として扱う。読めなければ起票も採用もしない。
        Issue はまとめて読む（`GitHub.nodes`）。起票の記録に無かった URL を使えば真を返し、呼び手が記録へ書く。"""
        recorded = {ident: url for ident in self.rows if (url := self.url_of(ident))}
        carried = {ident: str(row[Filed.PRIOR]) for ident, rows in self.rows.items() for row in rows if row.get(Filed.PRIOR)}
        urls = carried | recorded
        pool = _carried_urls(self.data)
        wanted = list(dict.fromkeys([*urls.values(), *pool]))
        if not wanted:
            return False
        # 引き継いだ Issue の本文の解析は、候補の数によらず本文ごとに 1 回にする
        prs_of = functools.cache(leftover_decide.issue_prs)
        try:
            read = self.port.issues(wanted)
            usable = {ident: url for ident in self.rows if (url := self._named(ident, [urls.get(ident), *pool], read, prs_of))}
        except Exception as exc:  # noqa: BLE001 ネットワーク: 確かめられない URL は使わず、打ち直しで確かめる
            # 状態の引き継ぎの URL は、どの候補の Issue かが読むまで分からないので、全部の候補を保留する
            for ident in self.rows if pool else urls:
                self.fail(ident, _reason(exc))
            return False
        for ident, rows in self.rows.items():
            for row in rows:
                row.pop(Filed.PRIOR, None)
            if ident in usable:
                self.entries.setdefault(ident, {})["url"] = usable[ident]
                self.done(ident, usable[ident])
            elif ident in recorded:
                del self.entries[ident]["url"]
        return any(recorded.get(ident) != url for ident, url in usable.items())

    def sort(self, manual: bool) -> tuple[list[str], bool]:
        """URL の記録の無い候補を確かめ、作る識別値と、記録に無かった URL を見つけたかを返す。作成を試みた記録のある識別値は、
        扱う Issue が無いと確かめられたときだけ作る。引き継いだ URL を確かめられなかった識別値と、起票する種類を持たない
        識別値は作らない。"""
        pending = [i for i in self.rows if not self.url_of(i) and i not in self.errors]
        unknown = [i for i in pending if i in self.entries]
        if pending:
            self.redact(pending)
        searched, missing = self._search(unknown)
        listed, absent = self._listed(missing, manual)
        found = {**searched, **listed}
        for ident, url in found.items():
            self.entries[ident] = {**self.entries[ident], "url": url}
            self.done(ident, url)
        if len(found) + len(absent) == len(unknown):
            self.data.pop(LIST_FULL, None)
        fresh = [i for i in pending if i not in self.entries or i in absent]
        return [i for i in fresh if any(map(files_alone, self.rows[i]))], bool(found)

    def write(self) -> str:
        """起票の記録を書き、GitHub が記録した更新時刻を返す。"""
        # Redmine の利用者 ID は GitHub の権限で確かめられないので、記録のコメントに残す（状態の無い環境で実行し直しても信用できる）
        accounts = self.ticket_ids() if self.port.account_key == TICKET_ACCOUNT_IDS else ()
        body = leftover_decide.record_body(self.entries, self.port.issues_url(), accounts)
        if self.record_id is None:
            self.record_id, at = self.port.post(self.ref.origin_pr, body)
        else:
            self.record_id, at = self.port.edit(self.record_id, body)
        self.data[RECORD_ID] = self.record_id
        return at

    def announce(self, idents: Sequence[str]) -> Optional[str]:
        """作る前に、使うアカウント ID を状態へ残し、起票の記録へ識別値を書く。試みた時刻（この書き込みの応答の更新時刻）を返し、
        書けなければ None（作らない）。"""
        try:
            filer = self.port.filer_id()
        except Exception as exc:  # noqa: BLE001 ネットワーク: 起票に使う利用者を読めなければ作らない
            self.fail_all(idents, _reason(exc))
            return None
        self.data[self.port.account_key] = list(dict.fromkeys([*self.ticket_ids(), filer]))
        self.save()
        before = {ident: self.entries[ident] for ident in idents if ident in self.entries}
        for ident in idents:
            self.entries[ident] = {}
        try:
            at = self.write()
        except Exception as exc:  # noqa: BLE001 ネットワーク: 記録を書けないまま作ると、打ち直しで 2 件になる
            self.unsure_post = self.record_id is None and not _refused(exc)
            self.fail_all(idents, f"起票の記録を書けない: {_reason(exc)}")
            for ident in idents:
                # 作っていない識別値は、結果の書き込みに試みた記録として残さない
                del self.entries[ident]
            self.entries.update(before)
            return None
        self.save()
        return at

    def create(self, idents: Sequence[str], at: str) -> None:
        for ident in idents:
            title, body = leftover_decide.issue_parts(*self.texts[ident], self.urls)
            try:
                url = self.port.create(title, body, leftover_decide.issue_mark(ident))
            except Exception as exc:  # noqa: BLE001 ネットワーク: 指摘ごとに失敗を残し、ほかの候補を続ける
                self.fail(ident, _reason(exc))
                if _refused(exc):
                    del self.entries[ident]
                else:
                    self.entries[ident] = {"at": at}
                continue
            self.entries[ident] = {"at": at, "url": url}
            self.done(ident, url)

    def run(self, manual: bool) -> list[str]:
        try:
            self.read()
        except Exception as exc:  # noqa: BLE001 ネットワーク: 記録を読めなければ、どの候補も起票しない
            for ident in self.rows:
                self.fail(ident, f"起票の記録を読めない: {_reason(exc)}")
            notes = self._finish()
            return notes if self.rows else [f"起票の記録に結果を書けなかった: 起票の記録を読めない: {_reason(exc)}"]
        if not self.rows:
            return self._close(False)
        adopted = self.known()
        try:
            fresh, found = self.sort(manual)
        except Exception as exc:  # noqa: BLE001 ネットワーク: 伏せ字か作者の権限の確かめに失敗すれば起票しない
            for ident in self.rows:
                if not self.url_of(ident):
                    self.fail(ident, _reason(exc))
            return self._close(adopted)
        at = self.announce(fresh) if fresh else None
        if at is not None:
            self.create(fresh, at)
        # 結果の書き込み（作ったとき、または引き継ぎ・検索・一覧で見つけた URL を記録へ足すとき。作る前の書き込みに失敗しても、
        # 見つけた URL は書くか、書けなければ状態に残す）。引き継いだ URL も書くのは、巻き直し後の PR の別の保存先が、
        # この指摘の出ない記録のコメントの後でも引けるようにするためである
        return self._close(at is not None or bool(found or adopted))

    def _hold_unrecorded(self, pending: Iterable[str]) -> None:
        """起票の記録へ書けなかった識別値（`pending` と候補）のうち、URL のあるものを状態に残す。"""
        self.hold({i: url for i in [*pending, *self.rows] if (url := self.url_of(i))})

    def _close(self, record: bool) -> list[str]:
        """`record` か、前に書けなかった URL があれば、起票の記録へ結果を書き、注意を返す。書けなければ URL を状態に残す
        （行は起票済みで候補から外れるので、次の公開はこれを見て書き直す）。記録の新規の POST の結果が分からないときは、もう一度
        POST すると記録が 2 つになりうるので書かず、URL を状態に残して、記録を読み直す次の公開に任せる。"""
        pending = unrecorded_urls(self.data)
        for ident, url in pending.items():
            self.entries.setdefault(ident, {}).setdefault("url", url)
        if (record or pending) and self.unsure_post:
            self._hold_unrecorded(pending)
        elif record or pending:
            try:
                self.write()
            except Exception as exc:  # noqa: BLE001 ネットワーク: 次の公開が書き直す
                self._hold_unrecorded(pending)
                return [*self._finish(), f"起票の記録に結果を書けなかった: {_reason(exc)}"]
            self.hold({})
        return self._finish()

    def _finish(self) -> list[str]:
        """失敗を行に書いて保存し、理由ごとにまとめた注意を返す。失敗の無い行は前の失敗を消し、起票しない行で Issue が
        無かったものには、照らした組を残す。"""
        reasons: dict[str, list[str]] = {}
        for ident, reason in self.errors.items():
            for row in self.rows[ident]:
                row[Filed.ERROR] = reason
                # 照らし直しに失敗した行は、次の公開でも候補にする
                row.pop(Filed.CHECKED, None)
                reasons.setdefault(reason, []).append(str(row.get("id")))
        pool = _carried_urls(self.data)
        for ident, rows in self.rows.items():
            if ident in self.errors:
                continue
            for row in rows:
                row.pop(Filed.ERROR, None)
                if pool and not row.get(Filed.URL) and not files_alone(row):
                    row[Filed.CHECKED] = _checked_value(row["text"], pool)
        self.save()
        return [f"指摘 {'・'.join(ids)} を起票できなかった: {reason}" for reason, ids in reasons.items()]


def file_issues(
    data: dict[str, Any],
    ref: store.StateRef,
    port: Port,
    save: Callable[[], None],
    *,
    manual: bool = False,
) -> list[str]:
    """起票の候補を起票し、行の `issue`・`issue_error`・`prior_issue` と状態の `issue_account_ids`・`issue_record_id`・`issue_list_full`・
    `issue_unrecorded` を書いて注意を返す。候補も記録へ書けていない URL も無ければ GitHub を呼ばない。呼び手は起票先が `github` のときだけ呼ぶ。`manual` は利用者が打った公開である。

    呼び手は、今の PR の番号と元の PR の番号の公開のロック（同じ番号なら 1 回）を持つ。"""
    rows: dict[str, list[dict[str, Any]]] = {}
    for row in filing_rows(data, manual=manual):
        rows.setdefault(leftover_decide.identity(ref.origin_pr, row["text"]), []).append(row)
    if not rows and not unrecorded_urls(data):
        return []
    return _Filing(data, ref, port, save, rows).run(manual)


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

    def search(self, ident: str) -> list[Listed]:
        query = f'repo:{self.hub.repo} is:issue "{ident}" in:body'
        found = self.hub.rest("GET", "/search/issues", params={"q": query, "per_page": PER_PAGE})
        return [_listed_of(r) for r in found["items"] if isinstance(r, dict)]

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
    )


class RedmineFiling:
    """起票の 4 つ（`search`・`recent`・`issues`・`create`）を Redmine のチケットで行う `Port`。PR のコメントは GitHub の実装（`github`）のまま使う。

    読み取りは `read.search_all`・`read.ticket_list`、書き込みは `write.create` だけを使う。記録の参照は `redmine#<番号>`。失敗は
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

    def search(self, ident: str) -> list[Listed]:
        try:
            result = read.search_all(self.ctx, ident)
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
        try:
            made = write.create(self.ctx, {"subject": title, "description": description}, f"cross-review:{mark}", keep_last=mark)
        except WriteError as exc:
            status = _REJECTED if exc.kind in _NOT_CREATED else None
            raise self._failed("起票に失敗した" if status else "起票済みか確かめられない", exc, status) from exc
        except RedmineError as exc:
            raise self._failed("起票に失敗した", exc) from exc
        return tracker.github_ref(made.number)
