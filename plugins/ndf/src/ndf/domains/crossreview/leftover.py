"""直さずに残した指摘の起票と、起票の記録（#3780）。

起票の記録は、元の PR（状態ファイルの `pr`）に置く専用のコメントである。Issue を作る前に、試みる指摘の識別値を書く。状態の
保存先が違う打ち直しも同じコメントを読み、URL の無い識別値は検索と一覧で確かめてから起票する（2 件作らない）。記録の URL は、
指す Issue を読んで確かめてから使う。

指摘は論点ごとに開いている Issue 1 件へ寄せる（#5271 の決定 9）。寄せ先の決定・作成・追記は、「起票先と論点」ごとのロックの中で行う
（`_Filing.place`）。何を起票するかと、文と記録の形と寄せ先の選び方は `leftover_decide` が持つ。GitHub の失敗では指摘を失わず、
行の `issue_error` と注意に残す。
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from filelock import FileLock, Timeout

from ndf.adapters import git
from ndf.adapters.github import Viewer
from ndf.contracts import limits
from ndf.core import tracker
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import leftover_decide, report_decide, settings, severity_decide, store, threads
from ndf.domains.crossreview.leftover_decide import APPENDED, APPENDING, CARRIED_URLS, PARKED, Filed, Listed
from ndf.values import str_of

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
# 検索への反映を待つ猶予の方針の名前（この秒だけさかのぼった一覧も読む）
INDEX_GRACE = "cross-review.topic-index-grace"
# 寄せ先を確かめられず、作成も追記もしなかったときの理由の先頭
UNSETTLED = "論点の Issue を確かめられない"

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

    def belongs(self, listed: Listed) -> bool: ...

    def search(self, term: str, open_only: bool = False) -> list[Listed]: ...

    def recent(self, since: str) -> list[Listed]: ...

    def notes(self, url: str) -> list[Listed]: ...

    def issues(self, urls: Sequence[str]) -> dict[str, Optional[Listed]]: ...

    def create(self, title: str, body: str, mark: str) -> str: ...

    def append(self, url: str, body: str, mark: str) -> None: ...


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
    pool = _carried_urls(data)
    return [
        row
        for row in store.list_of(data, store.FINDINGS)
        if isinstance(row, dict)
        and row.get("outcome") == fin.UNRESOLVED
        and not row.get(Filed.URL)
        and isinstance(row.get("text"), str)
        and (
            _filed_kind(row)
            or (
                row.get(PARKED)
                and (row.get(Filed.PRIOR) or (pool and (manual or row.get(Filed.CHECKED) != _checked_value(row["text"], pool))))
            )
        )
    ]


def _filed_kind(row: Mapping[str, Any]) -> bool:
    """起票する行か（止めない重さか直さずに残した指摘のうち、起票する種類を持つもの）。"""
    return bool(row.get(PARKED) or leftover_decide.not_blocking(row)) and leftover_decide.files_issue(row)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Setup(NamedTuple):
    """起票の 1 回の前提。`locks` は論点のロックのファイルの保存先、`manual` は利用者が打った公開、`clock` と `pause` はロックを
    待つ時刻と待ち（テストが差し替える）。"""

    locks: Path
    manual: bool = False
    clock: Callable[[], datetime] = _utc_now
    pause: Callable[[float], None] = time.sleep


def _unmarked(body: str, mark: str) -> str:
    """本文の末尾の目印 `mark` を除く（伏せ字の検査を通す前に外し、検査の後で口が足す）。"""
    return body.rstrip().removesuffix(mark).rstrip() + "\n"


def _acquired(lock: FileLock) -> bool:
    """ロックを待たずに取れたか。別の起票が持つ論点は飛ばし、呼び手が試し直すか候補に残す。"""
    try:
        lock.acquire()
    except Timeout:  # noqa: NDF401 ファイル: 別の起票が持つロックは取れないのが期待する値で、呼び手が試し直す
        return False
    return True


@contextlib.contextmanager
def topic_locks(locks: Path, target: str, topics: Sequence[str]) -> Iterator[frozenset[str]]:
    """「起票先と論点」ごとのロックのうち、待たずに取れるものを論点の名前の順に取り、取れた論点の集合を渡す。取れない論点は
    飛ばす。ロックを持ったまま待たないので、2 つの処理が待ち合って止まることは無い。`locks` はロックのファイルの保存先、
    `target` は起票先の URL の番号より前（ファイル名には値を入れず、ハッシュにする）。"""
    key = hashlib.sha256(target.casefold().encode()).hexdigest()[:12]
    locks.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        held = set()
        for topic in sorted(topics):
            lock = FileLock(str(locks / f"{key}-{topic}.lock"), timeout=0)
            if _acquired(lock):
                stack.callback(lock.release)
                held.add(topic)
        yield frozenset(held)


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
    setup: Setup
    errors: dict[str, str] = field(default_factory=dict)
    entries: Entries = field(default_factory=dict)
    record_id: Optional[int] = None
    # 識別値ごとの伏せた後の (本文, 起きること, 場所) と、元の PR と今の PR の URL
    texts: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    urls: list[str] = field(default_factory=list)
    me: int = 0  # 実行しているアカウントの ID
    recorded_ids: list[int] = field(default_factory=list)  # 起票の記録のコメントが持つ Redmine の利用者の ID（起票先が Redmine のときだけ）
    unsure_post: bool = False  # 記録の新規の POST が、作られたかどうか分からないまま失敗した
    changed: bool = False  # 起票の記録に、まだ書いていない結果がある
    # 本文にある PR の番号の読み取り（本文の解析は、候補の数によらず本文ごとに 1 回にする）
    prs_of: Callable[[str], tuple[int, ...]] = field(default_factory=lambda: functools.cache(leftover_decide.issue_prs))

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
                if not ((held := self.filed_url(i)) and held.casefold() == url.casefold())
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

    def owners(self) -> frozenset[int]:
        """起票に使うアカウントの ID（今の利用者と、前に起票に使った利用者）。論点の Issue の作者はこの ID だけで信用する。"""
        return frozenset({self.port.filer_id(), *self.ticket_ids()})

    def _ours(self, issue: Listed) -> bool:
        """論点の Issue が起票先に属し、起票に使うアカウントが作ったものか。"""
        return self.port.belongs(issue) and leftover_decide.trusted(issue.author_id, 0, self.owners())

    def _match(self, ident: str, listed: Sequence[Listed]) -> Optional[str]:
        """この指摘の作成に使った、信用する作者の Issue の URL（指摘ごとの Issue か、本文に指摘の目印を載せた論点の Issue）。"""
        for issue in listed:
            if leftover_decide.matches_topic_creation(issue, ident, self.ref.origin_pr) and self._ours(issue):
                return issue.url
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

    def _listed(self, idents: Sequence[str]) -> tuple[dict[str, str], list[str]]:
        """検索に無い識別値を、試みた時刻以後に作られた Issue の一覧（1 回だけ読む）で確かめ、見つかった URL と、無いと確かめた
        識別値を返す。前の一覧が上限を超えていれば、上限を上げるか利用者が打ち直すまで読まない。"""
        if not idents:
            return {}, []
        full = self.data.get(LIST_FULL)
        cut: Optional[TooMany] = None
        try:
            if not self.setup.manual and type(full) is int and int(limits.value(threads.LIST_PAGES, "count")) <= full:
                raise TooMany(full)
            listed = self.port.recent(min(self.entries[i]["at"] for i in idents))
        except TooMany as exc:
            # 読めた分の一致は使い、見つからない候補だけを保留する
            cut, listed, self.data[LIST_FULL] = exc, exc.listed, exc.cap
        except Exception as exc:  # noqa: BLE001 ネットワーク: 無いと確かめられない候補は起票しない
            self.fail_all(idents, _reason(exc))
            return {}, []
        try:
            found = {i: url for i in idents if (url := self._match(i, listed)) is not None}
        except Exception as exc:  # noqa: BLE001 ネットワーク: 作者の権限を確かめられない候補は起票しない
            self.fail_all(idents, _reason(exc))
            return {}, []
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

    def topic_url_of(self, ident: str) -> Optional[str]:
        """起票の記録にある、追記を始めたか追記した論点の Issue の URL。"""
        entry = self.entries[ident] if ident in self.entries else {}
        return str(entry["topic"]) if "topic" in entry else None

    def filed_url(self, ident: str) -> Optional[str]:
        """起票が済んだ指摘の、起票の記録の Issue の URL（追記が済んでいない論点の Issue は含めない）。"""
        entry = self.entries[ident] if ident in self.entries else {}
        return self.url_of(ident) or (self.topic_url_of(ident) if entry.get(APPENDED) else None)

    def _topic_named(self, url: str, idents: Sequence[str], read: Mapping[str, Optional[Listed]]) -> frozenset[str]:
        """論点の Issue `url` で起票が済んだ識別値。起票先への所属と作者を先に確かめ、Issue の本文、コメント（Redmine は注記）の順に
        照らす。コメントは本文で当たらない識別値があるときだけ、1 回読む。PR を巻き直すと識別値が変わるので、本文にある PR の番号から
        作る識別値も受ける（`leftover_decide.names_finding` と同じ）。"""
        issue = read[url]
        if issue is None or not self._ours(issue):
            return frozenset()

        def named(ident: str, prs: Sequence[int]) -> dict[str, int]:
            text = self.rows[ident][0]["text"]
            return {leftover_decide.identity(pr, text): pr for pr in prs} | {ident: self.ref.origin_pr}

        in_body = self.prs_of(issue.body)
        found = {
            i for i in idents if any(leftover_decide.matches_topic_creation(issue, known, pr) for known, pr in named(i, in_body).items())
        }
        rest = [i for i in idents if i not in found]
        if not rest:
            return frozenset(found)
        owners = self.owners()
        for note in self.port.notes(url):
            mark = leftover_decide.final_ident(note.body)
            if mark and leftover_decide.trusted(note.author_id, 0, owners):
                found |= {i for i in rest if mark == i or mark in named(i, self.prs_of(note.body))}
        return frozenset(found)

    def _named(
        self, ident: str, urls: Sequence[Optional[str]], read: Mapping[str, Optional[Listed]], topics: Mapping[str, frozenset[str]]
    ) -> Optional[str]:
        """`urls` のうち、指す Issue が信用する作者のこの指摘の Issue である最初の URL。論点の Issue は `topics`（`_topic_named` の結果）
        だけで決める（本文の途中の目印や、リポジトリの権限で信用できる作者では済んだとしない）。"""
        text = self.rows[ident][0]["text"]
        for url in urls:
            issue = read[url] if url else None
            if url is not None and url in topics:
                if ident in topics[url]:
                    return url
            elif (
                issue
                and leftover_decide.names_finding(issue, ident, text, self.prs_of)
                and self.port.ticket_trusted(issue, self.ticket_ids())
            ):
                return url
        return None

    def known(self) -> None:
        """起票の記録・行の引き継ぎ（`prior_issue`）・状態の引き継ぎ（`CARRIED_URLS`）の URL が信用する作者のこの指摘の Issue なら、
        起票せず行に書く。起票の記録と行の URL が違えば捨て、起票の記録か作る候補として扱う。読めなければ起票も採用もしない。
        Issue はまとめて読む（`GitHub.nodes`）。起票の記録に無かった結果を使えば `changed` を立て、呼び手が記録へ書く。"""
        carried = {ident: str(row[Filed.PRIOR]) for ident, rows in self.rows.items() for row in rows if row.get(Filed.PRIOR)}
        recorded = {ident: url for ident in self.rows if (url := self.url_of(ident) or self.topic_url_of(ident))}
        urls = carried | recorded
        pool = _carried_urls(self.data)
        wanted = list(dict.fromkeys([*urls.values(), *pool]))
        if not wanted:
            return
        try:
            read = self.port.issues(wanted)
            topics = {
                url: self._topic_named(url, [i for i in self.rows if url in pool or (i in urls and urls[i] == url)], read)
                for url in wanted
                if (issue := read[url]) and leftover_decide.is_topic_issue(issue)
            }
            usable = {ident: url for ident in self.rows if (url := self._named(ident, [urls.get(ident), *pool], read, topics))}
        except Exception as exc:  # noqa: BLE001 ネットワーク: 確かめられない URL は使わず、打ち直しで確かめる
            # 状態の引き継ぎの URL は、どの候補の Issue かが読むまで分からないので、全部の候補を保留する
            self.fail_all(self.rows if pool else urls, _reason(exc))
            return
        for ident, rows in self.rows.items():
            for row in rows:
                row.pop(Filed.PRIOR, None)
            if ident in usable:
                self._adopt(ident, usable[ident])
            elif self.url_of(ident):
                del self.entries[ident]["url"]
            elif self.topic_url_of(ident):
                # 追記は届いていない。作成を試みた記録ではないので、項目ごと捨てて新しい候補に戻す
                del self.entries[ident]

    def _adopt(self, ident: str, url: str) -> None:
        """確かめた URL を起票の記録と行に書く。"""
        if self.filed_url(ident) != url:
            self.changed = True
            if self.topic_url_of(ident) == url:
                self.entries[ident] = {"topic": url, APPENDED: True}
            else:
                self.entries.setdefault(ident, {})["url"] = url
        self.done(ident, url)

    def sort(self) -> dict[str, list[str]]:
        """まだ起票していない候補の識別値を、論点ごとにまとめて返す（`place` へ渡す）。引き継いだ URL を確かめられなかった識別値と、
        起票する種類を持たない識別値は含めない。"""
        pending = [i for i, rows in self.rows.items() if not self.filed_url(i) and i not in self.errors and any(map(_filed_kind, rows))]
        if pending:
            self.redact(pending)
        table = severity_decide.load_severity_table()
        groups: dict[str, list[str]] = {}
        for ident in pending:
            # 一覧に無い・欠けた論点は表の最後の値（`other`）にする。論点は目印とロックのファイル名に入るので、表の値に限る
            groups.setdefault(severity_decide.topic_of(table, self.rows[ident][0].get("topic")), []).append(ident)
        return groups

    def place(self, groups: Mapping[str, Sequence[str]]) -> None:
        """論点ごとに、開いている論点の Issue へ追記するか、無ければ 1 件作る。

        初めて起票する識別値だけの論点を先に書き、前に作成を試みた識別値（記録に残る）を含む論点は、作成済みかを確かめた後に書く。
        確かめは起票先へ書かないので、どの論点のロックも持たずに行う。確かめられなかった識別値を含む論点は、前の作成で論点の Issue が
        できていることがあるので、ほかの識別値も書かない（2 件目の論点の Issue を作るため）。"""
        until = self.setup.clock() + timedelta(seconds=float(limits.value(store.STATE_LOCK, "lock")))
        tried = {topic: [i for i in idents if i in self.entries] for topic, idents in groups.items()}
        self._settle({topic: idents for topic, idents in groups.items() if not tried[topic]}, until)
        unknown = [i for idents in tried.values() for i in idents]
        if not unknown:
            return
        self._confirm(unknown)
        ready: dict[str, Sequence[str]] = {}
        for topic, idents in groups.items():
            if not tried[topic]:
                continue
            left = [i for i in idents if not self.filed_url(i)]
            if any(i in self.errors for i in left):
                self.fail_all([i for i in left if i not in self.errors], f"{UNSETTLED}: 同じ論点の前の起票を確かめられない")
            elif left:
                ready[topic] = left
        self._settle(ready, until)

    def _confirm(self, idents: Sequence[str]) -> None:
        """前に作成を試みた識別値の Issue を、閉じたものも含めて検索と一覧で確かめ、見つかったものを起票済みにする。確かめられない
        識別値には失敗を残す。検索で見つけた URL は、一覧を読む前に状態へ保存する。"""
        searched, missing = self._search(idents)
        self._keep_found(searched)
        listed, absent = self._listed(missing)
        self._keep_found(listed)
        if len(searched) + len(listed) + len(absent) == len(idents):
            self.data.pop(LIST_FULL, None)

    def _keep_found(self, found: Mapping[str, str]) -> None:
        """見つけた URL を起票の記録と行に書き、記録のコメントへ書くまで状態に残す。"""
        if not found:
            return
        for ident, url in found.items():
            self.entries[ident] = {**self.entries[ident], "url": url}
            self.done(ident, url)
        self.hold({**unrecorded_urls(self.data), **found})
        self.save()

    def _settle(self, groups: Mapping[str, Sequence[str]], until: datetime) -> None:
        """論点のロックを待たずに取れるだけ取り、取れた論点から書く。取れない論点は `until` まで試し直し、取れなければ候補に残す
        （取れた論点は、ほかの論点の待ちを待たない）。"""
        left = dict(groups)
        while left:
            with topic_locks(self.setup.locks, self.port.issues_url(), list(left)) as held:
                if held:
                    self._write_topics({topic: left.pop(topic) for topic in sorted(held)})
            if left and self.setup.clock() >= until:
                for idents in left.values():
                    self.fail_all(idents, f"{UNSETTLED}: 同じ論点の別の起票が終わらない")
                return
            if left:
                self.setup.pause(store.LOCK_POLL)

    def _write_topics(self, groups: Mapping[str, Sequence[str]]) -> None:
        """ロックを取った論点のまとまりを書く。寄せ先の一覧はまとまりごとに 1 回、検索は論点ごとに 1 回読む。"""
        # GitHub の作成時刻（`YYYY-MM-DDTHH:MM:SSZ`）と文字列で比べる形にする
        since = (self.setup.clock() - timedelta(seconds=limits.seconds(INDEX_GRACE))).isoformat(timespec="seconds").replace("+00:00", "Z")
        try:
            owners = self.owners()
            near = self.port.recent(since)
        except Exception as exc:  # noqa: BLE001 ネットワーク: 寄せ先の有無を確かめられなければ、作成も追記もしない
            for idents in groups.values():
                self.fail_all(idents, f"{UNSETTLED}: {_reason(exc)}")
            return
        self.data[self.port.account_key] = sorted(owners)
        for topic, idents in groups.items():
            try:
                found = self.port.search(leftover_decide.topic_mark(topic), open_only=True)
                target = leftover_decide.topic_target([*found, *near], topic, owners, self.port.belongs)
            except Exception as exc:  # noqa: BLE001 ネットワーク: この論点だけを候補に残し、ほかの論点を続ける
                self.fail_all(idents, f"{UNSETTLED}: {_reason(exc)}")
                continue
            if target is None:
                self.create(topic, idents)
            else:
                self.append(target.url, idents)
            self.save()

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

    def announce(self, idents: Sequence[str], entry: Mapping[str, Any]) -> Optional[str]:
        """書く前に、起票の記録へ識別値ごとの項目 `entry` を書く。試みた時刻（この書き込みの応答の更新時刻）を返し、書けなければ
        None（作成も追記もしない）。"""
        if self.unsure_post:
            # もう一度 POST すると記録が 2 つになりうる
            self.fail_all(idents, "起票の記録を書けない: 前の書き込みの結果が分からない")
            return None
        before = {ident: self.entries[ident] for ident in idents if ident in self.entries}
        self.entries.update({ident: dict(entry) for ident in idents})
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
        self.changed = True
        self.save()
        return at

    def create(self, topic: str, idents: Sequence[str]) -> None:
        """論点の Issue を 1 件作る。本文の目印・試みた記録・起票済みの記録は、どれもこの `idents` だけに付ける。"""
        at = self.announce(idents, {})
        if at is None:
            return
        title, body = leftover_decide.topic_issue_parts(topic, [self.texts[i] for i in idents], self.urls, idents)
        marks = leftover_decide.topic_marks(topic, idents)
        try:
            url = self.port.create(title, _unmarked(body, marks), marks)
        except Exception as exc:  # noqa: BLE001 ネットワーク: この論点の失敗を残し、ほかの論点を続ける
            self.fail_all(idents, _reason(exc))
            for ident in idents:
                if _refused(exc):
                    del self.entries[ident]
                else:
                    self.entries[ident] = {"at": at}
            return
        for ident in idents:
            self.entries[ident] = {"at": at, "url": url}
            self.done(ident, url)

    def append(self, url: str, idents: Sequence[str]) -> None:
        """論点の Issue へ指摘を 1 件ずつ追記する。成否の分からない追記の後は、この論点の残りを書かずに候補へ残す。"""
        if self.announce(idents, {"topic": url, APPENDING: True}) is None:
            return
        for n, ident in enumerate(idents):
            mark = leftover_decide.issue_mark(ident)
            try:
                self.port.append(url, _unmarked(leftover_decide.append_body(*self.texts[ident], self.urls, ident), mark), mark)
            except Exception as exc:  # noqa: BLE001 ネットワーク: 追記を始めた記録を残し、次の起票がコメントの目印で確かめる
                self.fail(ident, _reason(exc))
                if _refused(exc):
                    del self.entries[ident]
                    continue
                self.fail_all(idents[n + 1 :], f"{UNSETTLED}: 同じ論点の前の追記の結果が分からない")
                return
            self.entries[ident] = {"topic": url, APPENDED: True}
            self.done(ident, url)

    def run(self) -> list[str]:
        try:
            self.read()
        except Exception as exc:  # noqa: BLE001 ネットワーク: 記録を読めなければ、どの候補も起票しない
            self.fail_all(self.rows, f"起票の記録を読めない: {_reason(exc)}")
            notes = self._finish()
            return notes if self.rows else [f"起票の記録に結果を書けなかった: 起票の記録を読めない: {_reason(exc)}"]
        if not self.rows:
            return self._close()
        self.known()
        try:
            self.place(self.sort())
        except Exception as exc:  # noqa: BLE001 ネットワーク: 伏せ字・重さの表・ロックの用意に失敗すれば起票しない
            self.fail_all([i for i in self.rows if not self.filed_url(i) and i not in self.errors], _reason(exc))
        # 作る前の書き込みに失敗しても、見つけた URL は書くか、書けなければ状態に残す。引き継いだ URL も書くのは、巻き直し後の
        # PR の別の保存先が、この指摘の出ない記録のコメントの後でも引けるようにするためである
        return self._close()

    def _hold_unrecorded(self, pending: Iterable[str]) -> None:
        """起票の記録へ書けなかった識別値（`pending` と候補）のうち、URL のあるものを状態に残す。"""
        self.hold({i: url for i in [*pending, *self.rows] if (url := self.filed_url(i))})

    def _close(self) -> list[str]:
        """書いていない結果（`changed`）か、前に書けなかった URL があれば、起票の記録へ結果を書き、注意を返す。書けなければ URL を状態に残す
        （行は起票済みで候補から外れるので、次の公開はこれを見て書き直す）。記録の新規の POST の結果が分からないときは、もう一度
        POST すると記録が 2 つになりうるので書かず、URL を状態に残して、記録を読み直す次の公開に任せる。"""
        pending = unrecorded_urls(self.data)
        for ident, url in pending.items():
            if not self.filed_url(ident):
                self.entries[ident] = {"url": url}
        if (self.changed or pending) and self.unsure_post:
            self._hold_unrecorded(pending)
        elif self.changed or pending:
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
                if pool and not row.get(Filed.URL) and not _filed_kind(row):
                    row[Filed.CHECKED] = _checked_value(row["text"], pool)
        self.save()
        return [f"指摘 {'・'.join(ids)} を起票できなかった: {reason}" for reason, ids in reasons.items()]


def file_issues(
    data: dict[str, Any],
    ref: store.StateRef,
    port: Port,
    save: Callable[[], None],
    setup: Setup,
) -> list[str]:
    """起票の候補を起票し、行の `issue`・`issue_error`・`prior_issue` と状態の `issue_account_ids`・`issue_record_id`・`issue_list_full`・
    `issue_unrecorded` を書いて注意を返す。候補も記録へ書けていない URL も無ければ GitHub を呼ばない。呼び手は起票先が `github` のときだけ呼ぶ。`setup` は起票の前提（`Setup`）である。

    呼び手は、今の PR の番号と元の PR の番号の公開のロック（同じ番号なら 1 回）を持つ。"""
    rows: dict[str, list[dict[str, Any]]] = {}
    for row in candidates(data, manual=setup.manual):
        rows.setdefault(leftover_decide.identity(ref.origin_pr, row["text"]), []).append(row)
    if not rows and not unrecorded_urls(data):
        return []
    return _Filing(data, ref, port, save, rows, setup).run()
