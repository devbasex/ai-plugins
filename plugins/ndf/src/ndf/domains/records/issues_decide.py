"""閉じた Issue の文書の判定（#5300 の決定 4。詳細設計の issues_decide）。

走査したファイルを Issue のディレクトリにまとめ、各 Issue の開閉から、名前のすべての番号が閉じたディレクトリ（`stale_docs`）と、
開閉を読めなかった番号を持つディレクトリ（`unreadable`）、旧い形のファイルと参照（`legacy_layout`・`legacy_reference`）の行にする。
ファイルと GitHub には触れない。`items` の `category` の値の SSOT は `records.result.schema.json`。
"""

from __future__ import annotations

import fnmatch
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


_STAR = "*"
# 旧い形のパスの、番号の並びの後の状態（接頭辞の後の 1 文字目・番号の続き・`-` の直後・残りの名前）
_FIRST, _DIGITS, _DASH, _NAME_STATE = "first", "digits", "dash", "name"
_NOT_IN_NAME = "/\r\n"


def _glob_tokens(glob: str) -> list[str]:
    """glob を `fnmatch` と同じ規則で 1 文字ずつの要素（`*`・`?`・`[...]`・1 文字）に分ける。閉じない `[` は文字として扱う。"""
    tokens: list[str] = []
    i = 0
    while i < len(glob):
        c = glob[i]
        if c == "*":
            while i < len(glob) and glob[i] == "*":
                i += 1
            tokens.append(_STAR)
            continue
        if c == "[":
            j = i + 1
            if j < len(glob) and glob[j] == "!":
                j += 1
            if j < len(glob) and glob[j] == "]":
                j += 1
            while j < len(glob) and glob[j] != "]":
                j += 1
            if j < len(glob):
                tokens.append(glob[i : j + 1])
                i = j + 1
                continue
        tokens.append(c)
        i += 1
    return tokens


def _token_matches(token: str, c: str) -> bool:
    if token == "?":
        return True
    if len(token) > 1:
        return fnmatch.fnmatchcase(c, token)
    return token == c


def _legacy_steps(state: Any, c: str, prefix: str) -> list[Any]:
    """旧い形のパス `<接頭辞><番号の並び>-<名前>` を読む非決定性の状態遷移。"""
    if isinstance(state, int):
        if prefix[state] != c:
            return []
        return [state + 1] if state + 1 < len(prefix) else [_FIRST]
    if state == _FIRST:
        return [_DIGITS] if c in "123456789" else []
    if state == _DIGITS:
        return [_DIGITS] if c.isascii() and c.isdigit() else [_DASH] if c == "-" else []
    if c in _NOT_IN_NAME:
        return []
    return [_DIGITS, _NAME_STATE] if state == _DASH and c in "123456789" else [_NAME_STATE]


def _legacy_witness(glob: str) -> Optional[str]:
    """glob と旧い形のパスの両方に当たるパスの 1 つ。無ければ None。

    glob の位置と旧い形の状態の組をたどって、文字クラス・`?`・`*` が許す文字と旧い形の規則が両立するかを確かめる。
    文字は、glob と規則が区別する文字と、どちらも区別しない文字 1 つだけを試せば足りる。"""
    prefix = f"{issue_docs.folder()}/{issue_docs.PREFIX}"
    tokens = _glob_tokens(glob)
    known = set(glob) | set(prefix) | set("0123456789-") | set(_NOT_IN_NAME)
    alphabet = sorted(known) + [next(c for c in "x_~あ" if c not in known)]
    start: tuple[int, Any] = (0, 0)
    seen: dict[tuple[int, Any], str] = {start: ""}
    queue = [start]
    while queue:
        i, state = queue.pop(0)
        path = seen[(i, state)]
        if i == len(tokens) and state == _NAME_STATE:
            return path
        nexts: list[tuple[tuple[int, Any], str]] = []
        if i < len(tokens):
            token = tokens[i]
            if token == _STAR:
                nexts.append(((i + 1, state), path))
            for c in alphabet:
                if token == _STAR or _token_matches(token, c):
                    nexts += [((i if token == _STAR else i + 1, s), path + c) for s in _legacy_steps(state, c, prefix)]
        for key, text in nexts:
            if key not in seen:
                seen[key] = text
                queue.append(key)
    return None


def _is_legacy_glob(glob: str) -> bool:
    """用語集の検査の対象パスの glob が、旧い形のファイルに当たり、新しい形のファイルに当たらないか。

    旧い形に当たるかは、glob と旧い形のパスの規則の両方に当たるパスがあるかで決め、見つけたパスを旧い形のパスの定義
    （`issue_docs.legacy_parts`）で確かめ直す（`issues/issue-53*-design.md`・`issues/issue-[0-9][0-9]-design.md` や任意の文書名も拾う）。"""
    names = (*issue_docs.KINDS.values(), "design-decisions.md")
    if any(fnmatch.fnmatchcase(f"{issue_docs.folder()}/1/{name}", glob) for name in names):
        return False
    witness = _legacy_witness(glob)
    return witness is not None and issue_docs.legacy_parts(witness) is not None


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
