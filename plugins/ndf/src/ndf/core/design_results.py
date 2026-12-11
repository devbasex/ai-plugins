"""設計 PR のマージのコミットの中の設計の文書から、課題の並びの触るファイルを求める（#4295 の決定 1・2）。

読み方の手順と、課題の記載の扱いは確定仕様「触る場所の観測」の「設計の結果の読み方」。表は単位の扱いを読む
読み手（`inputs_decide`）と同じもので読み、コミットの中の文書は `units_files.Tree` で読む。作業場所と HEAD は読まない。
"""

from __future__ import annotations

import posixpath
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.core import issue_docs
from ndf.core.plan import inputs_decide, queue_decide, units_files

# 先頭が新しい見出し。後ろは見出しを変える前（11.x の途中まで）の設計 PR にある旧い見出しで、進行中のスプリントの設計も読めるように残す
MAP_HEADINGS = ("## モジュールマップ", "## 地図")
PATH_COLUMN = "パス"
# Issue のディレクトリの中の文書の名前（旧い形はこの名前に `issue-<番号の並び>-` を付けたもの）
DESIGN_FILE = issue_docs.KINDS[issue_docs.DESIGN_SUFFIX]
DETAIL_FILE = issue_docs.KINDS[issue_docs.DETAIL_SUFFIX]
CLOSE_HANDLING = "閉じる"


class DocsUnreadable(Exception):
    """設計 PR かそのマージのコミットを取得できない（GitHub・git の失敗と時間切れ）。次の周で取得し直せる。"""


class Scope(NamedTuple):
    """`files` は触るファイル（`::` より前のパス）。読めなければ None で、`reason` が理由。`sources` は読んだ文書。"""

    files: Optional[tuple[str, ...]]
    sources: tuple[dict[str, Any], ...] = ()
    reason: str = ""
    # 文書を選ぶときの注意（移行の衝突で旧い形が新しい形と並んで残り、新しい形を採った、など）
    warnings: tuple[str, ...] = ()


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


def _numbers_of(path: str) -> frozenset[int]:
    """設計の文書のパス（新旧どちらの形でも）の名前の番号の集合。"""
    parts = issue_docs.legacy_parts(path)
    return parts[0] if parts else issue_docs.dir_numbers(path)


def _chosen_docs(
    tree: units_files.Tree, groups: Iterable[frozenset[int]], kind: str, warnings: list[str]
) -> dict[frozenset[int], tuple[str, str]]:
    """番号の並びごとに、新しい形と旧い形の候補をまとめて読み、`chosen_path` で採る文書の（パス, 本文）を返す。どちらも無い並びは含めない。

    過去のコミットの設計の文書は書き換えないので、移行の前のコミットは旧い形だけ、後は新しい形、衝突で旧い形を残した
    コミットは両方を持つ。1 回の読み出しで候補をそろえ、どのコミットでも同じ規則（新しい形が先）で採る。採った本文は
    この読み出しのものを返し、呼び出し元は読み直さない（`ls-tree` と本文の取得を種類ごとに 1 回にするため）。旧い形も
    並んで残っていれば、`chosen_path` の警告を `warnings` へ足す。
    """
    pairs = {numbers: (issue_docs.doc_path(numbers, kind), issue_docs.legacy_doc_path(numbers, kind)) for numbers in groups}
    if not pairs:
        return {}
    texts = tree.read_all([path for pair in pairs.values() for path in pair])
    present = {path for path, text in texts.items() if text is not None}
    out: dict[frozenset[int], tuple[str, str]] = {}
    for numbers, pair in pairs.items():
        path, warning = issue_docs.chosen_path(*pair, present)
        if warning is not None:
            warnings.append(warning)
        if path is not None:
            out[numbers] = (path, str(texts[path]))
    return out


def _groups(names: Sequence[str], issues: Iterable[int], kind: str) -> set[frozenset[int]]:
    """`names`（`issues/` の項目）のうち、Issue のどれかを名前の番号に持つ、`kind` の文書の番号の並び。

    旧い形は名前（`issue-<並び>-<kind>`）、新しい形は Issue のディレクトリ（`issues/<並び>/`）と、その中の文書の名前から読む。
    """
    wanted = set(issues)
    found: set[frozenset[int]] = set()
    for name in names:
        parts = issue_docs.legacy_parts(name)
        if parts is not None:
            numbers = parts[0] if parts[1] == kind else frozenset()
        else:
            nested = issue_docs.dir_numbers(name) if posixpath.basename(name) == kind else frozenset()
            numbers = nested or (
                issue_docs.issue_dir_numbers(posixpath.basename(name)) if posixpath.dirname(name) == issue_docs.folder() else frozenset()
            )
        if numbers & wanted:
            found.add(numbers)
    return found


def _results_documents(
    tree: units_files.Tree, issues: Sequence[int], names: Sequence[str], warnings: list[str]
) -> dict[int, tuple[str, str]]:
    """課題ごとの、「設計の結果」の表にその課題の記載がある設計書の（パス, 本文）。当たる文書が 1 つでなければ `_Missing`。"""
    chosen = _chosen_docs(tree, _groups(names, issues, DESIGN_FILE), DESIGN_FILE, warnings)
    texts = dict(chosen.values())
    tables = {path: inputs_decide.design_handlings(text) for path, text in texts.items()}
    out: dict[int, tuple[str, str]] = {}
    for issue in issues:
        found = sorted(path for numbers, (path, _) in chosen.items() if issue in numbers and issue in tables[path])
        if len(found) != 1:
            raise _Missing(f"#{issue} の記載がある設計書が{'無い' if not found else '2 つ以上ある'}: {'・'.join(found)}")
        out[issue] = (found[0], str(texts[found[0]]))
    return out


def _detail_files(
    tree: units_files.Tree, documents: Mapping[str, tuple[str, list[int]]], warnings: list[str]
) -> tuple[list[str], list[tuple[str, list[int]]]]:
    """詳細設計のモジュールマップのパスのうち、どの「設計の結果」の記載にも無いものと、読んだ詳細設計（手順 4・5）。"""
    listed = {
        _compared_path(v)
        for text, _ in documents.values()
        for cells in inputs_decide.design_cells(text).values()
        for cell in cells
        for v in _files_in_cell(cell)
    }
    # 詳細設計は設計書と同じ番号の並びの文書（設計書のパスの形は問わない）
    by_numbers = {_numbers_of(path): issues for path, (_, issues) in documents.items()}
    chosen = _chosen_docs(tree, by_numbers, DETAIL_FILE, warnings)
    found = {path: by_numbers[numbers] for numbers, (path, _) in chosen.items()}
    extra: list[str] = []
    for path, text in chosen.values():
        paths = map_paths(text)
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
    warnings: list[str] = []
    for issue, (path, text) in _results_documents(tree, issues, names, warnings).items():
        added = _issue_files(text, issue)
        files += added
        read.setdefault(path, []).append(issue)
        if added:
            documents.setdefault(path, (text, []))[1].append(issue)
    extra, details = _detail_files(tree, documents, warnings)
    sources = [_source(tree, path, "design", held) for path, held in read.items()]
    sources += [_source(tree, path, "detail", held) for path, held in details]
    return Scope(tuple(dict.fromkeys(_plain(v) for v in (*files, *extra))), tuple(sources), warnings=tuple(dict.fromkeys(warnings)))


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
