"""閉じた Issue の文書の判定（#5300 の決定 4。詳細設計の issues_decide）。

走査したファイルを Issue のディレクトリにまとめ、各 Issue の開閉から、名前のすべての番号が閉じたディレクトリ（`stale_docs`）と、
開閉を読めなかった番号を持つディレクトリ（`unreadable`）、旧い形のファイルと参照（`legacy_layout`・`legacy_reference`）の行にする。
ファイルと GitHub には触れない。`items` の `category` の値の SSOT は `records.result.schema.json`。
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from ndf.contracts import result
from ndf.core import issue_docs


@dataclass(frozen=True)
class FileSeen:
    """走査した 1 ファイル。`tracked` は Git のインデックスにあるか。"""

    path: str
    in_head: bool
    in_index: bool
    in_worktree: bool
    sha256: Optional[str] = None
    glossary_terms: tuple[str, ...] = ()

    @property
    def tracked(self) -> bool:
        return self.in_index


@dataclass(frozen=True)
class GlossaryRef:
    """用語集の語が `pending_source` に持つ文書のパス。"""

    term: str
    path: str


@dataclass(frozen=True)
class IssueDir:
    """Issue のディレクトリ（`issues/<番号の並び>`）とその中のファイル（パスの昇順）。"""

    path: str
    numbers: frozenset[int]
    entries: tuple[FileSeen, ...]


def issue_dirs(files: Sequence[FileSeen]) -> list[IssueDir]:
    """worktree にあるファイルを Issue のディレクトリごとにまとめる。ファイルを持たないディレクトリと、番号を持たない名前は含めない。"""
    prefix = issue_docs.folder() + "/"
    grouped: dict[str, list[FileSeen]] = {}
    for f in files:
        if not f.in_worktree or not f.path.startswith(prefix):
            continue
        parts = f.path.split("/")
        if len(parts) >= 3 and issue_docs.issue_dir_numbers(parts[1]):
            grouped.setdefault(parts[1], []).append(f)
    return [
        IssueDir(f"{prefix}{name}", issue_docs.issue_dir_numbers(name), tuple(sorted(found, key=lambda e: e.path)))
        for name, found in grouped.items()
    ]


def _row(root: Optional[str], **fields: Any) -> dict[str, Any]:
    return {**fields, "root": root} if root is not None else fields


def stale_items(dirs: Sequence[IssueDir], closed: Mapping[int, bool], unread: frozenset[int], root: Optional[str]) -> list[dict[str, Any]]:
    """名前のすべての番号が閉じたディレクトリを `stale_docs`、読めなかった番号を持つディレクトリを `unreadable` の行にする。

    番号が 1 つでも開いていれば行にしない（開いた Issue と共有する文書は作業中の文書）。開閉が分からない番号は読めなかった番号として扱う。
    """
    rows: list[dict[str, Any]] = []
    for d in dirs:
        numbers = sorted(d.numbers)
        if any(n in unread or n not in closed for n in numbers):
            rows.append(_row(root, category="unreadable", numbers=numbers, path=d.path))
        elif all(closed[n] for n in numbers):
            entries = [{"path": e.path, "tracked": e.tracked, "glossary_terms": list(e.glossary_terms)} for e in d.entries]
            rows.append(_row(root, category="stale_docs", numbers=numbers, path=d.path, entries=entries))
    return rows


# glob の 1 つのワイルドカード（`*`・`?`・`[...]`）
_WILDCARD = re.compile(r"\*+|\?|\[!?\]?[^\]]*\]")


def _filled(m: re.Match[str]) -> str:
    """ワイルドカードを埋める 1 つの例。`*` は番号の続きと名前の両方になれる `1-x`、`?` は `1`、`[...]` は最初の文字。"""
    token = m.group(0)
    if token.startswith("*"):
        return "1-x"
    if token == "?" or token.startswith("[!"):
        return "1"
    return token[1]


def _is_legacy_glob(glob: str) -> bool:
    """用語集の検査の対象パスの glob が、旧い形のファイルに当たり、新しい形のファイルに当たらないか。

    ワイルドカードを埋めた例が旧い形のパスの定義（`issue_docs.legacy_parts`）に当たるか、どの番号・名前でも当たる glob が
    旧い形の例に当たれば旧い形とみなす（`issues/issue-53*-design.md` や任意の文書名も拾う）。"""
    names = (*issue_docs.KINDS.values(), "design-decisions.md")
    current = [f"{issue_docs.folder()}/1/{name}" for name in names]
    if any(fnmatch.fnmatchcase(p, glob) for p in current):
        return False
    legacy = [f"{issue_docs.folder()}/{issue_docs.PREFIX}1-{name}" for name in names]
    return issue_docs.legacy_parts(_WILDCARD.sub(_filled, glob)) is not None or any(fnmatch.fnmatchcase(p, glob) for p in legacy)


def legacy_items(
    files: Sequence[FileSeen], refs: Sequence[GlossaryRef], root: Optional[str], globs: Sequence[str] = ()
) -> list[dict[str, Any]]:
    """旧い形のファイルを `legacy_layout`、用語集の旧い形の参照と対象パスの旧い形の glob を `legacy_reference` の行にする。"""
    rows: list[dict[str, Any]] = []
    for f in files:
        parts = issue_docs.legacy_parts(f.path)
        if f.in_worktree and parts is not None:
            rows.append(_row(root, category="legacy_layout", numbers=sorted(parts[0]), path=f.path))
    rows += [_row(root, category="legacy_reference", path=r.path, term=r.term) for r in refs if issue_docs.legacy_parts(r.path) is not None]
    rows += [
        _row(root, category="legacy_reference", path=g, reason="対象パスの glob が旧い形のファイルに当たる")
        for g in globs
        if _is_legacy_glob(g)
    ]
    return rows


def verdict(items: Sequence[Mapping[str, Any]], unread: frozenset[int]) -> tuple[str, Optional[str]]:
    """（状態, 停止理由）。開閉を 1 つでも読めなければ `github`、行が 1 つ以上あれば `check_failed`、それ以外は `ok`。"""
    if unread:
        return result.STOPPED, "github"
    if items:
        return result.STOPPED, "check_failed"
    return result.OK, None
