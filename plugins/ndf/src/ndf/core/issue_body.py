"""Issue（か PR）の本文の書き換え: 番号ごとのロックの中で読み、自分のセクションだけを差し替える（#4735）。

確認の記録・進捗記録・クリーンアップの記録
（`ndf.domains.records.cleanup_stage`）が同じ本文を PATCH で丸ごと書き換えるので、3 つともここを通す。ロックの外で読んだ
本文は PATCH しない。画面の編集と別のマシンの書き込みはロックの外にあり、本文の更新には「読んだ後に変わっていなければ書く」という指定が
無いので防げない（消えた内容は GitHub の編集履歴から戻す）。

管理先が Redmine のリポジトリ（`tracker.kind_of`）では、`body_store` がチケットの本文の保存先 `RedmineBodies` を返す（#5418）。書いた後の
読み直しで見つけた上書きは `Rewritten.overwritten` で返す。
"""

from __future__ import annotations

import re
import secrets
import string
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from functools import cached_property
from pathlib import Path
from typing import NamedTuple, Optional, Protocol

from filelock import FileLock, Timeout

from ndf import identity
from ndf.adapters.git import Git
from ndf.adapters.github import BODY_FIELDS, GitHub, client
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import limits
from ndf.core import places, tracker
from ndf.core.tracker import Overwrite, Ticket, WriteResult


class Written(NamedTuple):
    """書いた後に読み直した本文（`read` と同じ形）と、上書きした履歴（`None` は「確かめられない」）。"""

    body: str
    overwritten: Optional[tuple[Overwrite, ...]] = ()


class BodyStore(Protocol):
    """本文の読み書きの差し替え口。`write` は、書いた後に自分で読み直した保存先だけが `Written` を返す。"""

    def read(self, number: int) -> str: ...

    def read_many(self, numbers: Iterable[int]) -> dict[int, Optional[str]]: ...

    def write(self, number: int, body: str) -> Optional[Written]: ...


@dataclass(frozen=True)
class GitHubBodies:
    """GitHub の本文の読み書き。"""

    hub: GitHub

    def read(self, number: int) -> str:
        return self.hub.issue_body(number).body

    def read_many(self, numbers: Iterable[int]) -> dict[int, Optional[str]]:
        """番号ごとの本文を 1 回の GraphQL のクエリ（`github.graphql-batch` 件ごと）でまとめて読む。

        返す辞書は渡した番号の順に並べる。Issue でも PR でもない・本文が文字列でない番号は None。照会の失敗は `GitHubError`。
        """
        wanted = [int(n) for n in numbers]
        got = self.hub.nodes(wanted, "issueOrPullRequest", BODY_FIELDS)
        return {n: _body_of(got.get(n)) for n in wanted}

    def write(self, number: int, body: str) -> None:
        self.hub.rest("PATCH", f"/repos/{self.hub.repo}/issues/{int(number)}", {"body": body})


def _body_of(node: object) -> Optional[str]:
    """照会の節点の本文。節点が無い・本文が文字列でなければ None。"""
    body = node.get("body") if isinstance(node, dict) else None
    return body if isinstance(body, str) else None


class Rewritten(NamedTuple):
    """書き換えの結果。最後に読んだか書いた本文・1 度でも書いたか・確かめが通ったか（`verify` が無ければ真）・上書きした履歴。

    `overwritten` の `None` は、上書きの有無を「確かめられない」。空の組（上書き無し）と分けて扱う。
    """

    body: str
    wrote: bool
    settled: bool
    overwritten: Optional[tuple[Overwrite, ...]] = ()


def merged_overwrites(old: Optional[tuple[Overwrite, ...]], new: Optional[tuple[Overwrite, ...]]) -> Optional[tuple[Overwrite, ...]]:
    """2 回の書き込みの上書きの報告を集める。上書きが 1 件も無く、どちらかが「確かめられない」なら `None`。"""
    if old is not None and new is not None:
        return old + new
    known = old if new is None else new
    if not known:
        return None
    return known


def body_lock_wait() -> float:
    """本文のロックと、本文へ書く前の手元の記録のロックを待つ秒。"""
    return limits.seconds("locks.append")


class LockError(OSError):
    """ロックのディレクトリかファイルを用意できない（権限が無いなど）。"""


@dataclass
class BodyLocks:
    """番号ごとの本文のロックの保存先。保存先の表の行 `ndf-locks` に置き、同じリポジトリの worktree のすべてが共有する。

    まとめて書く側は 1 つを作って全部の番号に使い回す。保存先を求めて用意するのは、最初に使うときの 1 回で済む。
    保存先を求められない・用意できなければ `LockError`。
    """

    cwd: Path

    @cached_property
    def directory(self) -> Path:
        try:
            return places.prepare_locks(self.cwd)
        except (places.PlaceError, OSError) as exc:
            raise LockError(f"本文のロックの保存先を用意できない: {exc}") from exc

    def path(self, issue: int) -> Path:
        return self.directory / f"acceptance-{int(issue)}.lock"


def _rewrite_locked(
    store: BodyStore, issue: int, change: Callable[[str], str], verify: Optional[Callable[[str], bool]], retries: int
) -> Rewritten:
    """ロックを持ったまま、読む・差し替える・書く・確かめるを `retries` 回までやり直す（`rewrite` の本体）。"""
    body, wrote = store.read(issue), False
    overwritten: Optional[tuple[Overwrite, ...]] = ()
    for _ in range(1 + retries):
        if verify is not None and verify(body):
            break
        new = change(body)
        if new == body:
            break
        written = store.write(issue, new)
        wrote = True
        if written is not None:
            body, overwritten = (written.body, merged_overwrites(overwritten, written.overwritten))
        elif verify is None:
            body = new
        else:
            body = store.read(issue)
        if verify is None:
            break
    return Rewritten(body, wrote, verify is None or verify(body), overwritten)


def rewrite(
    store: BodyStore,
    locks: BodyLocks,
    issue: int,
    change: Callable[[str], str],
    *,
    verify: Optional[Callable[[str], bool]] = None,
    retries: int = 0,
) -> Rewritten:
    """番号のロックの中で本文を読み、`change` で差し替え、変わったときだけ PATCH する。

    `verify` を渡すと、読んだ本文が通れば書かず、書いた後は読み直して確かめ、通らなければ読んだ本文から `retries` 回まで
    やり直す。`change` は同じ入力で同じ本文を返すこと。`store.write` が `Written` を返せば、その本文で確かめて
    読み直さない。ロックを待ち切れなければ `filelock.Timeout`、ロックを用意できなければ `LockError`、読み書きの失敗は `store` の例外（GitHub は `GitHubError`）をそのまま返す。
    """
    path = locks.path(issue)
    lock = FileLock(str(path), timeout=body_lock_wait())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock.acquire()
    except Timeout:  # `Timeout` は `OSError` の下位なので、先に通す
        raise
    except OSError as exc:
        raise LockError(f"本文のロックを用意できない: {exc}") from exc
    try:
        return _rewrite_locked(store, issue, change, verify, retries)
    finally:
        lock.release()


# --- 本文の章と `## 着手の条件` の行（条件の種類ごとの読み方は `ndf.domains.run.start_conditions`）---

START_HEADING = "## 着手の条件"
# 確かめの Issue の目印のラベル
VERIFY_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: verify"
# 条件待ちの目印のラベル
WAITING_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: waiting"
# 条件の 1 行（1 つ目の組は行頭のチェック、2 つ目は文）
CONDITION_ROW = re.compile(r"^\s*[-*]\s+(?:\[([ xX])\]\s+)?(.*\S)\s*$")
# マージ後の確かめの行。揃うと流さずに閉じるので、着手を待たせない
_CONFIRM = "check:"
# NDF が `## 進行` に書く行の頭（#7102）。人の作業（`human:`）は人が `## 進行` に結果を書くと済んだと読む（`queue.start_waits`）ので、
# NDF が書いた行で済んだと読まないよう、NDF はこの一覧の頭で始まる 1 行（`progress_line`）だけを書く。書く所を足すときは頭もここに足す。
# レフェリーが決めたこと（#6488・#6505）
REFEREE_DECIDED = "レフェリーが決めた"
# オーガナイザーが受け付けで捌いた質問（#6518）
ORGANIZER_ANSWERED, ORGANIZER_RETRACTED = "オーガナイザーが回答した", "オーガナイザーが取り下げた"
# `ndf run --restart` が片付けたもの（#6481）
RESTARTED = "最初からやり直した"
# `ndf run` が Issue を分けたときに GitHub へ書けなかったこと（#7095）
SPLIT_FAILED = "ndf run が分けたときに書けなかった"
# 遊んで確かめる回答（#6702）
PLAYED = "遊んで確かめた"
# `ndf verify` が確かめの Issue を閉じるときの結果
VERIFY_RESULT = "ndf verify の結果"
# 決めることの質問（`ndf ask`）の回答の選択肢。回答は `<選択肢>: decide: <判断>` の行で写す（#6437）
# 「変更要求」の回答の、直す所を写す本文の見出し
FIXES = "## 直す所"
APPROVE, CHANGE, DROP = "承認する", "変更要求", "作らない"
_OPTIONS = "|".join((APPROVE, CHANGE, DROP))
_STAMP = r"(?P<stamp>[^（）]*・(?P<at>\d{4}-\d{2}-\d{2}[^（）]*))"
# チェックの付いた行の後ろの回答と、`## 進行` に写した回答の行（`queue.decisions.apply_answer` が書く）
TICKED_ANSWER = re.compile(rf"（(?P<option>{_OPTIONS}): {_STAMP}）")
SAID_ANSWER = re.compile(rf"^[-*]\s+(?P<option>{_OPTIONS}):\s*(?P<asked>.*?)（{_STAMP}）")
# 決めることの回答と、これまでの作業を書く本文の見出し
PROGRESS_HEADING = "## 進行"
PROGRESS_HEADS = (
    REFEREE_DECIDED,
    ORGANIZER_ANSWERED,
    ORGANIZER_RETRACTED,
    RESTARTED,
    SPLIT_FAILED,
    PLAYED,
    VERIFY_RESULT,
    *(f"{option}: decide" for option in (APPROVE, CHANGE, DROP)),
)
_HEAD_STARTS = tuple(f"- {head}:" for head in PROGRESS_HEADS)
# 設計書か画面モックを先に作るかの判定（`design_first`）を書く見出し
DESIGN_FIRST_HEADING = "## 設計書か画面モックを先に作るか"
# 改名した見出しから、古い Issue の本文に残る前の見出しへ。読むときは同じ章とみなし、書き直すと新しい見出しになる（#7739）
FORMER_HEADINGS = {DESIGN_FIRST_HEADING: "## 先に作るか"}


def section_pattern(heading: str) -> re.Pattern[str]:
    """本文の見出し `heading` の章（次の `## ` の見出しまで）に当たる形。GitHub の画面で書き換えた本文の改行（`\\r\\n`）でも当たる。
    当たらないと、章を書くたびに同じ見出しを末尾に足してしまう（#6437）。"""
    names = "|".join(re.escape(name) for name in (heading, FORMER_HEADINGS.get(heading)) if name)
    return re.compile(rf"^(?:{names})[ \t]*\r?\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def section_text(body: Optional[str], heading: str) -> Optional[str]:
    """本文の見出し `heading` の章の中身（次の `## ` の見出しまで。改行は `\\n` にそろえる）。見出しが無ければ None。"""
    found = section_pattern(heading).search(body) if body else None
    return None if found is None else found[1].replace("\r\n", "\n").strip()


def blocking_start(body: Optional[str]) -> list[str]:
    """本文の `## 着手の条件` の、着手を待たせる（`check:` でない）行のうち、行頭のチェックの無い行の文（#7093）。"""
    section = section_text(body, START_HEADING)
    rows = [] if section is None else [CONDITION_ROW.match(line) for line in section.splitlines()]
    return [r[2] for r in rows if r is not None and r[1] not in ("x", "X") and not r[2].startswith(_CONFIRM)]


# --- Redmine の本文の NDF のまとまり（#5418）。HTTP も Redmine も読まない純粋な関数 ---

SECTIONS_SEPARATOR = "<!-- ndf-sections -->"
# NDF がコメントに置くマーカーの行（知らせ・承認の証跡・リリース記録など）の始まり
_OWN_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:"
_NONCE_LENGTH = 16
_BLOCK = re.compile(r"<pre>\r?\nndf-block-begin ([a-z][a-z-]*) ([A-Za-z0-9]{16})\r?\n(.*?)\r?\nndf-block-end \1 \2\r?\n</pre>", re.DOTALL)
_ESCAPED = re.compile(r"&(amp|lt);")


class Block(NamedTuple):
    """`<pre>` のまとまりの種類と、エスケープを戻した中身。"""

    kind: str
    text: str


class SplitBody(NamedTuple):
    """本文を分けた結果。まとまりの前と後ろ（人が書いた文）と、まとまりの中身（無ければ空）。"""

    before: str
    sections: str
    after: str


def encode_block(text: str, kind: str = "record") -> str:
    """中身の `&` と `<` を置き換え、種類と乱数の目印を付けて `<pre>` で囲む。乱数が中身に出たら作り直す。"""
    alphabet = string.ascii_letters + string.digits
    while True:
        nonce = "".join(secrets.choice(alphabet) for _ in range(_NONCE_LENGTH))
        if nonce not in text:
            break
    body = text.replace("&", "&amp;").replace("<", "&lt;")
    return f"<pre>\nndf-block-begin {kind} {nonce}\n{body}\nndf-block-end {kind} {nonce}\n</pre>"


def _unescaped(raw: str) -> str:
    return _ESCAPED.sub(lambda m: "&" if m.group(1) == "amp" else "<", raw.replace("\r\n", "\n"))


def decode_block(text: str) -> Optional[Block]:
    """`text` の中の最初のまとまりを取り出す。開始と終了の乱数か種類がそろわなければ None。"""
    found = _BLOCK.search(text)
    return Block(found.group(1), _unescaped(found.group(3))) if found else None


def as_notice(text: str) -> str:
    """NDF が書く知らせのコメントの文 `text` にマーカーを付ける。本人のアカウントで書くので、本人が書いた文とはこれで見分ける。
    もうマーカーがある文（承認の証跡など）は、末尾のマーカーを読む側が読めるよう、そのまま返す。"""
    return text if is_own_notice(text) else f"{text}\n\n{_OWN_MARK}notice -->"


def is_own_notice(text: str) -> bool:
    """コメントの文が NDF の書いたものか。始めか終わりの行が NDF のマーカーか、Redmine の NDF のまとまりの中にマーカーの行がある。"""
    block, lines = decode_block(text), text.strip().splitlines()
    return any(line.startswith(_OWN_MARK) for line in ((*lines[:1], *lines[-1:]) if block is None else block.text.splitlines()))


def id_line(ident: str) -> str:
    """起票と注記の末尾に書く、再実行での重複を見分ける識別子の行。"""
    return f"ndf-id: {ident}"


def with_id_line(body: str, ident: str, keep_last: Optional[str] = None) -> str:
    """本文の末尾に識別子の行を足す。`keep_last` の行で本文が終わるときは、その行を最後に残して前へ入れる。"""
    lines = body.rstrip("\n").split("\n")
    if keep_last is not None and lines[-1] == keep_last:
        head = "\n".join(lines[:-1]).rstrip("\n")
        return (f"{head}\n\n" if head else "") + f"{id_line(ident)}\n\n{keep_last}\n"
    return f"{body.rstrip(chr(10))}\n\n{id_line(ident)}\n"


def split_body(description: str) -> SplitBody:
    """本文を、まとまりの前の文・まとまりの中身・後ろの文に分ける。まとまりが 2 つ以上なら最後のものを使う。"""
    found = [m for m in _BLOCK.finditer(description) if m.group(1) == "record"]
    if not found:
        return SplitBody(description, "", "")
    last = found[-1]
    return SplitBody(description[: last.start()], _unescaped(last.group(3)), description[last.end() :])


def join_body(split: SplitBody) -> str:
    """人の文（前と後ろ）の後ろに、区切りの行と NDF のセクションの中身を並べる（GitHub の本文と同じ形）。まとまりが無ければ人の文だけ。"""
    human = split.before + split.after
    return f"{human}\n{SECTIONS_SEPARATOR}\n{split.sections}" if split.sections else human


def answered_after(at: str, other: str) -> bool:
    """回答の時刻 `at` が、別の回答の時刻 `other` より後と言い切れるか。読めない時刻と、日付だけで前後の決まらない時刻なら偽。
    時差が無ければ UTC とみなす。"""
    first, last = _moment(at, time.min), _moment(other, time.max)
    return first is not None and last is not None and first > last


def _moment(text: str, clock: time) -> Optional[datetime]:
    """時刻 `text`。日付だけなら、その日の `clock` とする。時刻でなければ None。"""
    text = text.strip()
    try:
        found = datetime.combine(date.fromisoformat(text), clock) if len(text) == len("2026-01-01") else datetime.fromisoformat(text)
    except ValueError:  # noqa: NDF401 ファイル: 人が書いた時刻なので、読めなければ前後が決まらないとする
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=timezone.utc)


def progress_line(head: str, text: str) -> str:
    """`## 進行` に書く 1 行。`text` の改行は空白にする。2 行目からは頭を持たず、人の行と見分けられないためである。"""
    return f"- {head}: {' '.join(text.split())}"


def human_progress(progress: Optional[str]) -> list[str]:
    """`## 進行` の中身 `progress` のうち、NDF が書いた行と空行を除いた、人が書いた行。"""
    lines = [] if progress is None else [line.strip() for line in progress.splitlines()]
    return [line for line in lines if line and not line.startswith(_HEAD_STARTS)]


# --- Redmine の本文の保存先（#5418）---

# `read` が返す文で、人の文に残った古いまとまりの代わりに出す行（中身を出すと、古い `## 進行` を今のセクションと取り違える）
_OLD_BLOCK = "<!-- ndf-old-block -->"


class TicketIO(Protocol):
    """チケットの読み書きの口。`core/` は `domains/` を読まないので、呼び出し側が実装（`domains/tickets.ticket_io`）を渡す。"""

    def ticket(self, number: int) -> Ticket: ...

    def update_body(self, number: int, description: str, read: Ticket) -> WriteResult: ...


def _human_text(split: SplitBody) -> str:
    """人の文。中に残った古いまとまりは 1 行のコメント `_OLD_BLOCK` に置き換える。"""
    return _BLOCK.sub(_OLD_BLOCK, split.before + split.after)


def store_view(description: str) -> str:
    """`read` が返す形（GitHub の本文と同じ形）。"""
    split = split_body(description)
    return join_body(SplitBody(_human_text(split), split.sections, ""))


def _sections_in(body: str, split: SplitBody) -> str:
    """`read` が返した文を書き換えた `body` から、NDF のセクションを取り出す。人の文が `split` と違えば `ValueError`。

    セクションがまだ無い文には区切りの行が無い。呼び出し側は末尾の改行を落としてから足すので、末尾の改行の数の違いは変更とみなさない。
    """
    human = _human_text(split)
    if split.sections:
        head = f"{human}\n{SECTIONS_SEPARATOR}"
    else:
        head = human.rstrip("\n") if human.strip() else ""
    rest = body[len(head) :]
    if not body.startswith(head) or (head and rest and not rest.startswith("\n")):
        raise ValueError("人が書いた部分が読んだときと違う（NDF のセクションだけを差し替えるか、末尾へ足す）")
    return rest.lstrip("\n")


def _with_sections(split: SplitBody, sections: str) -> str:
    """人の文（前と後ろ）をそのまま残し、まとまりだけを包み直した本文。初めて足すまとまりは行の先頭から始める。"""
    if not sections:
        return split.before + split.after
    starts_line = split.sections or not split.before or split.before.endswith("\n")
    return split.before + ("" if starts_line else "\n") + encode_block(sections) + split.after


@dataclass(frozen=True)
class RedmineBodies:
    """Redmine のチケットの本文の読み書き。NDF のセクションだけを差し替え、人の文はそのまま送る。"""

    io: TicketIO
    # 番号 → 直前の `read` が読んだチケット。書くときの基準と、上書きを見分ける境目になる
    _read: dict[int, Ticket] = field(default_factory=dict, compare=False, repr=False)

    def read(self, number: int) -> str:
        found = self.io.ticket(number)
        self._read[number] = found
        return store_view(found.description)

    def read_many(self, numbers: Iterable[int]) -> dict[int, Optional[str]]:
        """番号の順に `read` と同じ文を返す。Redmine に無いチケット（404）は None、ほかの失敗は例外のまま返す。"""
        return {int(n): self._body_or_none(int(n)) for n in numbers}

    def _body_or_none(self, number: int) -> Optional[str]:
        try:
            return store_view(self.io.ticket(number).description)
        except RedmineError as exc:
            if exc.kind is Kind.not_found:
                return None
            raise

    def write(self, number: int, body: str) -> Written:
        """`read` が返した文を書き換えた `body` を書く。人の文が変わっていれば、書かずに `ValueError`。

        読んだチケットは 1 回の書き込みで使い切る。続けて書くときは読み直し、自分の先の書き込みを上書きと数えない。
        """
        base = self._read.pop(number, None) or self.io.ticket(number)
        split = split_body(base.description)
        result = self.io.update_body(number, _with_sections(split, _sections_in(body, split)), base)
        return Written(store_view("" if result.body is None else result.body), result.overwritten)


def body_store(main: Path, io_of: Callable[[Path], TicketIO]) -> BodyStore:
    """Issue の本文の保存先。管理先が `redmine` ならチケット、そのほかは GitHub の Issue。`io_of` は `redmine` のときだけ呼ぶ。"""
    if tracker.kind_of(main) == tracker.REDMINE:
        return RedmineBodies(io_of(main))
    return GitHubBodies(GitHub(Git(main).remote_repo(), client()))
