"""設計 PR のマージのコミットの中の設計の文書から、課題の並びの触るファイルを求める（#4295 の決定 1・2）。

読み方の手順と、課題の記載の扱いは確定仕様「触る場所の観測」の「設計の結果の読み方」。表は単位の扱いを読む
読み手（`inputs_decide`）と同じもので読み、コミットの中の文書は `units_files.Tree` で読む。作業場所と HEAD は読まない。
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.core.plan import inputs_decide, queue_decide, units_files

# 先頭が新しい見出し。後ろは見出しを変える前（11.x の途中まで）の設計 PR にある旧い見出しで、進行中のスプリントの設計も読めるように残す
MAP_HEADINGS = ("## モジュールマップ", "## 地図")
PATH_COLUMN = "パス"
DETAIL_SUFFIX = "-design-detail.md"
DESIGN_SUFFIX = "-design.md"
CLOSE_HANDLING = "閉じる"


class DocsUnreadable(Exception):
    """設計 PR かそのマージのコミットを取得できない（GitHub・git の失敗と時間切れ）。次の周で取得し直せる。"""


class Scope(NamedTuple):
    """`files` は触るファイル（`::` より前のパス）。読めなければ None で、`reason` が理由。`sources` は読んだ文書。"""

    files: Optional[tuple[str, ...]]
    sources: tuple[dict[str, Any], ...] = ()
    reason: str = ""


class _Missing(Exception):
    """取得できた資料に必要な記載が無い。"""


def design_commit(cwd: Path, number: int, repo: str, remote: str, deadline: float) -> Optional[str]:
    """設計 PR `number` のマージのコミット。手元に無ければ `git fetch` を 1 回打つ。マージ済みでなければ None。

    PR の読み出しにも git の呼び出しにも `deadline`（`time.monotonic()` の値）を当てる。取得できなければ `DocsUnreadable`。
    """
    left = deadline - time.monotonic()
    if left <= 0:
        raise DocsUnreadable(f"設計 PR #{number} を読む時間が残っていない")
    try:
        pull = github.GitHub(repo, github.client()).pull(number, timeout=left)
        if not pull.merged:
            return None
        if not pull.merge_sha:
            raise DocsUnreadable(f"設計 PR #{number} のマージのコミットが分からない")
        g = Git(cwd, deadline=deadline)
        if g.commit_or_none(pull.merge_sha) is None:
            g.run("fetch", "-q", "--", remote, pull.merge_sha)
        return pull.merge_sha
    except (github.GitHubError, GitError) as exc:
        raise DocsUnreadable(f"設計 PR #{number} のマージのコミットを取得できない: {exc}") from None


def _without_notes(cell: str) -> str:
    """コードスパンの外の括弧の注記（全角と半角。入れ子は扱わない）を除いたセル。"""
    out: list[str] = []
    in_code, closing = False, ""
    for char in cell:
        if closing:
            if char == closing:
                closing = ""
            continue
        if char == "`":
            in_code = not in_code
        elif not in_code and char == "（":
            closing = "）"
            continue
        elif not in_code and char == "(":
            closing = ")"
            continue
        out.append(char)
    return "".join(out)


def _plain(value: str) -> str:
    return queue_decide.split_symbol(value)[0]


def _compared_path(value: str) -> str:
    return queue_decide._norm(_plain(value))


def _files_in_cell(cell: str) -> Sequence[str]:
    """触るファイルのセル 1 つから、注記を除いて読んだ値。"""
    return inputs_decide.files_cell(_without_notes(cell))[0]


def _cell_files(cells: Mapping[int, Sequence[str]], issue: int) -> list[str]:
    return [v for cell in (cells[issue] if issue in cells else ()) for v in _files_in_cell(cell)]


def _issue_files(text: str, issue: int) -> list[str]:
    """設計書の中の課題の記載の扱いで足す触るファイル（手順 3）。読めなければ `_Missing`。"""
    handlings, cells = inputs_decide.design_handlings(text), inputs_decide.design_cells(text)
    handling, target = handlings[issue]
    if handling == CLOSE_HANDLING:
        return []
    if handling == inputs_decide.MERGE_HANDLING:
        if target is None or target not in handlings or handlings[target][0] != units_files.IMPLEMENT_HANDLING:
            raise _Missing(f"#{issue} の統合先の記載が同じ設計書に無いか、扱いが {units_files.IMPLEMENT_HANDLING} でない")
        issue = target
    elif handling != units_files.IMPLEMENT_HANDLING:
        raise _Missing(f"#{issue} の扱い {handling} を読めない")
    found = _cell_files(cells, issue)
    if not found:
        raise _Missing(f"#{issue} の触るファイルのセルが空")
    return found


def map_paths(text: str) -> Optional[list[str]]:
    """詳細設計のモジュールマップ（旧い見出しは「地図」）の表の「パス」の列の値。表か列が無いか、値の無い行があれば None。"""
    tables = (t for heading in MAP_HEADINGS for t in inputs_decide.section_tables(text, heading))
    table = next((t for t in tables if PATH_COLUMN in t[0]), None)
    if table is None:
        return None
    at = table[0].index(PATH_COLUMN)
    out: list[str] = []
    for row in table[2:]:
        found = inputs_decide.files_cell(row[at])[0] if len(row) > at else ()
        if not found:
            return None
        out += found
    return out


def _results_documents(tree: units_files.Tree, issues: Sequence[int], names: Sequence[str]) -> dict[int, tuple[str, str]]:
    """課題ごとの、「設計の結果」の表にその課題の記載がある設計書の（パス, 本文）。当たる文書が 1 つでなければ `_Missing`。"""
    texts = tree.read_all(units_files.design_paths(names, issues))
    tables = {path: inputs_decide.design_handlings(text) for path, text in texts.items() if text is not None}
    out: dict[int, tuple[str, str]] = {}
    for issue in issues:
        found = [p for p in units_files.design_paths(names, [issue]) if p in tables and issue in tables[p]]
        if len(found) != 1:
            raise _Missing(f"#{issue} の記載がある設計書が{'無い' if not found else '2 つ以上ある'}: {'・'.join(found)}")
        out[issue] = (found[0], str(texts[found[0]]))
    return out


def _detail_files(
    tree: units_files.Tree, documents: Mapping[str, tuple[str, list[int]]], names: Sequence[str]
) -> tuple[list[str], list[tuple[str, list[int]]]]:
    """詳細設計のモジュールマップのパスのうち、どの「設計の結果」の記載にも無いものと、読んだ詳細設計（手順 4・5）。"""
    listed = {
        _compared_path(v)
        for text, _ in documents.values()
        for cells in inputs_decide.design_cells(text).values()
        for cell in cells
        for v in _files_in_cell(cell)
    }
    wanted = {path.removesuffix(DESIGN_SUFFIX) + DETAIL_SUFFIX: issues for path, (_, issues) in documents.items()}
    found = {path: issues for path, issues in wanted.items() if path in names}
    extra: list[str] = []
    for path, text in tree.read_all(list(found)).items():
        paths = None if text is None else map_paths(text)
        if paths is None:
            raise _Missing(f"{path} のモジュールマップの表か「{PATH_COLUMN}」の列を読めない")
        extra += [p for p in paths if _compared_path(p) not in listed]
    return extra, list(found.items())


def _source(tree: units_files.Tree, path: str, role: str, issues: Sequence[int]) -> dict[str, Any]:
    return {"path": path, "role": role, "issues": list(issues), "commit": tree.commit}


def _read(issues: Sequence[int], tree: units_files.Tree) -> Scope:
    names = tree.names()
    files: list[str] = []
    documents: dict[str, tuple[str, list[int]]] = {}
    read: dict[str, list[int]] = {}
    for issue, (path, text) in _results_documents(tree, issues, names).items():
        added = _issue_files(text, issue)
        files += added
        read.setdefault(path, []).append(issue)
        if added:
            documents.setdefault(path, (text, []))[1].append(issue)
    extra, details = _detail_files(tree, documents, names)
    sources = [_source(tree, path, "design", held) for path, held in read.items()]
    sources += [_source(tree, path, "detail", held) for path, held in details]
    return Scope(tuple(dict.fromkeys(_plain(v) for v in (*files, *extra))), tuple(sources))


def scope_of(issues: Sequence[int], tree: units_files.Tree) -> Scope:
    """コミット `tree` の設計の文書から、課題の並びの触るファイルを求める。

    記載が足りなければ `files=None` と理由、コミットを git で読めなければ（時間切れを含む）`DocsUnreadable`。
    すべての課題が「閉じる」なら空の並びである。
    """
    try:
        return _read(sorted(set(issues)), tree)
    except (_Missing, units_files.UnitsFileError) as exc:
        return Scope(None, reason=str(exc))
    except GitError as exc:
        raise DocsUnreadable(f"コミット {tree.commit} の設計の文書を読めない: {exc}") from None
