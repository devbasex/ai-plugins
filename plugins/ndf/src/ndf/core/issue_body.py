"""Issue（か PR）の本文の書き換え: 番号ごとのロックの中で読み、自分のセクションだけを差し替える（#4735）。

確認の記録（`ndf loop acceptance`）・進捗記録（`ndf.progress.records`）・クリーンアップの記録
（`ndf.domains.records.cleanup_stage`）が同じ本文を PATCH で丸ごと書き換えるので、3 つともここを通す。ロックの外で読んだ
本文は PATCH しない。画面の編集と別のマシンの書き込みはロックの外にあり、本文の更新には「読んだ後に変わっていなければ書く」という指定が
無いので防げない（消えた内容は GitHub の編集履歴から戻す）。
"""

from __future__ import annotations

import re
import secrets
import string
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import NamedTuple, Optional, Protocol

from filelock import FileLock, Timeout

from ndf.adapters.github import BODY_FIELDS, GitHub
from ndf.contracts import limits
from ndf.core import places


class BodyStore(Protocol):
    """本文の読み書きの差し替え口。"""

    def read(self, number: int) -> str: ...

    def write(self, number: int, body: str) -> None: ...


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
    """書き換えの結果。最後に読んだか書いた本文・1 度でも書いたか・確かめが通ったか（`verify` が無ければ真）。"""

    body: str
    wrote: bool
    settled: bool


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
    やり直す。`change` は同じ入力で同じ本文を返すこと。ロックを待ち切れなければ `filelock.Timeout`、ロックを用意できなければ
    `LockError`、読み書きの失敗は `store` の例外（GitHub は `GitHubError`）をそのまま返す。
    """
    path = locks.path(issue)
    lock = FileLock(str(path), timeout=limits.seconds("locks.append"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock.acquire()
    except Timeout:  # `Timeout` は `OSError` の下位なので、先に通す
        raise
    except OSError as exc:
        raise LockError(f"本文のロックを用意できない: {exc}") from exc
    try:
        body, wrote = store.read(issue), False
        for _ in range(1 + retries):
            if verify is not None and verify(body):
                break
            new = change(body)
            if new == body:
                break
            store.write(issue, new)
            wrote = True
            if verify is None:
                return Rewritten(new, True, True)
            body = store.read(issue)
        return Rewritten(body, wrote, verify is None or verify(body))
    finally:
        lock.release()


# --- Redmine の本文の NDF のまとまり（#5418）。HTTP も Redmine も読まない純粋な関数 ---

SECTIONS_SEPARATOR = "<!-- ndf-sections -->"
BLOCK_KIND = "record"
_NONCE_LENGTH = 16
_BLOCK = re.compile(
    r"<pre>\r?\nndf-block-begin ([a-z][a-z-]*) ([A-Za-z0-9]{16})\r?\n(.*?)\r?\nndf-block-end \1 \2\r?\n</pre>", re.DOTALL
)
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


def encode_block(text: str, kind: str = BLOCK_KIND) -> str:
    """中身の `&` と `<` を置き換え、種類と乱数の目印を付けて `<pre>` で囲む。乱数が中身に出たら作り直す。"""
    alphabet = string.ascii_letters + string.digits
    while True:
        nonce = "".join(secrets.choice(alphabet) for _ in range(_NONCE_LENGTH))
        if nonce not in text:
            break
    body = text.replace("&", "&amp;").replace("<", "&lt;")
    return f"<pre>\nndf-block-begin {kind} {nonce}\n{body}\nndf-block-end {kind} {nonce}\n</pre>"


def _decoded(raw: str) -> str:
    return _ESCAPED.sub(lambda m: "&" if m.group(1) == "amp" else "<", raw.replace("\r\n", "\n"))


def decode_block(text: str) -> Optional[Block]:
    """`text` の中の最初のまとまりを取り出す。開始と終了の乱数か種類がそろわなければ None。"""
    found = _BLOCK.search(text)
    return Block(found.group(1), _decoded(found.group(3))) if found else None


def id_line(ident: str) -> str:
    """起票と注記の末尾に書く、打ち直しでの重複を見分ける識別子の行。"""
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
    found = [m for m in _BLOCK.finditer(description) if m.group(1) == BLOCK_KIND]
    if not found:
        return SplitBody(description, "", "")
    last = found[-1]
    return SplitBody(description[: last.start()], _decoded(last.group(3)), description[last.end() :])


def join_body(split: SplitBody) -> str:
    """人の文（前と後ろ）の後ろに、区切りの行と NDF のセクションの中身を並べる（GitHub の本文と同じ形）。まとまりが無ければ人の文だけ。"""
    human = split.before + split.after
    return f"{human}\n{SECTIONS_SEPARATOR}\n{split.sections}" if split.sections else human
