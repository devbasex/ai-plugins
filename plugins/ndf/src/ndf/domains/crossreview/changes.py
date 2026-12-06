"""変更の読み取りと、PR が足した MVV の根拠の記述の確かめ（#4076）。

`base...HEAD` で変わったファイルと、Markdown の本文・セクション、差分とそのファイルごとの行を読む。2 ラウンド目以降に渡す
前の head からの差分（マージ先のマージで入った変更を差し引く。#4850）と、比較基点の変化で新しく PR の変更になったファイル、線引きに使う
変えた行（#3780）も読む。差分の行の番号は git の
数え方（`\\n` だけで区切る）なので、Markdown の解析の行の番号（`\\r` でも区切る）とは `_markdown_rows` で対応させる。

根拠の記述は、`- 根拠: Value 5（MVV バージョン 11）` のように、決定がどの MVV の項目に基づくかを書いた行である。`citations` が、
PR 全体の差分で本文に増えた根拠の記述を、ベースブランチの承認済みの MVV のバージョンと項目に突き合わせる。
"""

from __future__ import annotations

import ast
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git
from ndf.domains.crossreview import criteria_decide, leftover_decide, scope_decide, settings
from ndf.domains.records import mvv, mvv_decide


class Changed(NamedTuple):
    """`base...HEAD` で変わったファイルと、そのうち Markdown の中身（パスから本文）。1 ラウンドに 1 回だけ読む。"""

    files: tuple[str, ...]
    docs: dict[str, str]


def _regular_blobs(g: git.Git, paths: Sequence[str]) -> dict[str, str]:
    """HEAD のツリーで通常のファイル（シンボリックリンク・サブモジュールでない）の `paths` の、パスから blob の ID。
    `git ls-tree` を 1 回だけ打つ。"""
    if not paths:
        return {}
    out: dict[str, str] = {}
    for entry in g.run("ls-tree", "--full-tree", "-z", "HEAD", "--", *paths).split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        mode, kind, oid = meta.split()
        if kind == "blob" and mode in git.REGULAR_MODES:
            out[path] = oid
    return out


def _local_text(root: Path, path: str, oid: str) -> Optional[str]:
    """HEAD の通常のファイル `path`（blob `oid`）の本文を、作業場所のファイルから git を起動せずに読む（リンクをたどらず、
    そのままか改行を LF にそろえると同じ blob のときだけ。`core.autocrlf`・`eol=crlf` で取り出したファイルも読める。
    PR 3944 の r7-4）。読めなければ None。"""
    target = root / path
    if target.is_symlink() or target.parent.resolve() != (root.resolve() / path).parent:
        return None
    try:
        raw = target.read_bytes()
    except OSError:  # noqa: NDF401 ファイル: 作業場所に無い・読めなければ呼び手がコミットから読む
        return None
    for candidate in (raw, raw.replace(b"\r\n", b"\n")):
        if mvv.blob_id(candidate, len(oid)) == oid:
            return candidate.decode("utf-8", errors="replace")
    return None


# `git grep` ですべての行を `<コミット>:<パス>\0<行>` の形で出す引数（利用者の設定の行番号・列・色・textconv を打ち消す）
_GREP_ALL = (
    "--literal-pathspecs",
    "grep",
    "-a",
    "-z",
    "--full-name",
    "--no-color",
    "--no-line-number",
    "--no-column",
    "--no-textconv",
    "-e",
    "",
)


def _committed_texts(g: git.Git, commit: str, paths: Sequence[str]) -> dict[str, str]:
    """`commit` の `paths` の本文（改行は変えず、末尾に無ければ足す。通常のファイルでなければ空）。
    何件あっても git を 1 回だけ起動する（PR 3944 の r7-4）。"""
    texts: dict[str, list[str]] = {p: [] for p in paths}
    # 1 は一致する行が無い（空のファイルだけ）
    out = g.run_bytes(*_GREP_ALL, commit, "--", *paths, codes=(0, 1)).decode("utf-8", errors="replace")
    for row in re.finditer(rf"{re.escape(commit)}:([^\0]*)\0([^\n]*\n)", out):
        if row.group(1) in texts:
            texts[row.group(1)].append(row.group(2))
    return {p: "".join(lines) for p, lines in texts.items()}


def _docs(g: git.Git, files: Sequence[str], root: Path) -> dict[str, str]:
    """`files` のうち Markdown の本文。本文はレビューするコミット（HEAD）の通常のファイルの blob だけから読む
    （シンボリックリンクは差分の上のリンクとして扱い、リンク先を読まない。PR 3944 の r6-1）。作業場所のファイルから読めない
    本文はまとめて 1 回で読む（PR 3944 の r7-4）。"""
    blobs = _regular_blobs(g, [p for p in files if p.endswith(".md")])
    docs: dict[str, Optional[str]] = {path: _local_text(root, path, oid) for path, oid in blobs.items()}
    missing = {path: blobs[path] for path, text in docs.items() if text is None}
    if missing:
        texts = _committed_texts(g, "HEAD", list(missing))
        # 手元に無い blob を、git grep は失敗にせずに飛ばす（遅延取得を止めたとき）。空のファイルなら行が無くてよい
        unread = [p for p, oid in missing.items() if not texts[p] and oid != mvv.blob_id(b"", len(oid))]
        if unread:
            raise git.GitError(f"HEAD の本文を読めない: {', '.join(unread)}")
        docs |= texts
    return {path: text for path, text in docs.items() if text is not None}


def changed(g: git.Git, base: str, root: Path) -> Changed:
    """変わったファイルと、そのうち Markdown の本文。"""
    files = tuple(g.changed_files(base, "HEAD"))
    return Changed(files, _docs(g, files, root))


def sections(docs: dict[str, str]) -> list[str]:
    return [s for path, text in docs.items() for s in scope_decide.sections_of(path, text)]


def changed_sections(g: git.Git, base: str, root: Path) -> list[str]:
    """`base...HEAD` で変わった Markdown のセクション（`<パス>#<見出し>`）。改名を調べない（調べると部分クローンで前の本文が
    要る。改名前のパスは HEAD に無く、セクションは同じになる）。HEAD に無いパスは、ツリーを読まなくて済むように除く。"""
    return sections(_docs(g, g.changed_files(base, "HEAD", NO_RENAMES, "--diff-filter=d"), root))


# --- 差分 -----------------------------------------------------------------------------------

# 差分の形（接頭辞・パス・hunk の前後の行数とつなぎ方・改名の検出・サブモジュール・本文の変換）を利用者の設定によらず同じに
# する引数。改名の検出の上限は git の既定と同じ 1000（超えると、書き換えて改名したファイルは足したファイルになる）
_DIFF = (
    "-c",
    "core.quotePath=false",
    "-c",
    "diff.noprefix=false",
    "-c",
    "diff.mnemonicPrefix=false",
    "-c",
    "diff.suppressBlankEmpty=false",
    "diff",
    *git.FIXED_DIFF,
    "--no-relative",
    "--unified=3",
    "--inter-hunk-context=0",
    "--find-renames",
    "-l1000",
    "--submodule=short",
)
# hunk の見出し（行数の省略は 1 行）
# 名前を変えたファイルを削除と追加の 2 つに分けて数える（`round_scope` の起点どうしの比較も同じ）
NO_RENAMES = "--no-renames"

_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# パスの行の始まりと、その行が示す側（ベースか）・パスの接頭辞
_NAMES = {"--- ": (True, "a/"), "+++ ": (False, "b/"), "rename from ": (True, ""), "rename to ": (False, "")}
# Markdown の解析が 1 行とみなす本文と改行
_MARKDOWN_ROW = re.compile(r"([^\r\n]*)(\r\n|\r|\n|\Z)")


class Line(NamedTuple):
    """差分の本文の 1 行。`base`・`head` はそれぞれの側の行の番号（1 始まり。足した行は `base`、消した行は `head` が None）。"""

    base: Optional[int]
    head: Optional[int]
    text: str
    newline: bool = True

    @property
    def key(self) -> str:
        """行を比べるときの値。末尾に改行の無い行は、同じ本文の改行のある行と別の値にする（本文は改行を含まない）。"""
        return self.text if self.newline else f"{self.text}\n"


class Hunk(NamedTuple):
    """差分の 1 つの hunk。`head` は head の最初の行の番号（head の側が 0 行なら、その後ろの行の番号）。"""

    head: int
    lines: tuple[Line, ...]


class DiffFile(NamedTuple):
    """差分の 1 つのファイル。`path` は head のパス、`base_path` はベースのパス（改名なら改名前。足したファイルなら None）。
    行の番号は git の数え方。行の本文は CRLF の `\\r` を残す。"""

    path: str
    base_path: Optional[str]
    hunks: tuple[Hunk, ...]

    @property
    def added(self) -> dict[int, str]:
        """足した行の、head の行の番号から本文。"""
        return {x.head: x.text for hunk in self.hunks for x in hunk.lines if x.base is None and x.head is not None}

    @property
    def removed(self) -> list[str]:
        """消した行の本文。"""
        return [x.text for hunk in self.hunks for x in hunk.lines if x.head is None]


class Target(NamedTuple):
    """根拠の行を確かめる対象（コミット `merge_base` から `head` まで）。`docs` は head の Markdown の本文（読んでいない文書は
    含まない）。`full_diff` は全差分（`review_diff`）のファイルで、無ければ None。改行を変えずに読む（`read_text` は `\\r` を
    改行に変え、hunk の行数が合わなくなる）。"""

    merge_base: str
    head: str
    docs: Mapping[str, str]
    full_diff: Optional[Path]


def review_diff(g: git.Git, base: str, head: str) -> str:
    """`base...head` の差分。利用者の設定によらず同じ形で、行とその番号はコミットの blob のとおり（UTF-8 でない字は置き換える）。"""
    return g.run_bytes(*_DIFF, f"{base}...{head}").decode("utf-8", errors="replace")


def _path(value: str, prefix: str) -> Optional[str]:
    """差分の見出しの行のパス（`/dev/null` は None）。git は、空白を含むパスの後ろにタブを足し、制御文字・`"`・`\\` を含む
    パスを `"` で囲んで C のエスケープで書く（Python の文字列リテラルとして読める）。"""
    value = value.removesuffix("\t")
    if value == "/dev/null":
        return None
    if value.startswith('"'):
        value = str(ast.literal_eval(value))
    return value.removeprefix(prefix)


def _read_name(line: str, names: dict[bool, Optional[str]]) -> None:
    """パスの行なら、`names`（ベースの側か → パス）に入れる。"""
    for start, (of_base, prefix) in _NAMES.items():
        if line.startswith(start):
            names[of_base] = _path(line.removeprefix(start), prefix)


def _end_without_newline(lines: Sequence[Line]) -> tuple[Line, ...]:
    """`lines` の最後の行を、末尾に改行の無い行にする（`\\ No newline at end of file` は直前の行を指す）。"""
    return (*lines[:-1], lines[-1]._replace(newline=False))


def _hunk(header: re.Match[str], rest: Iterator[str]) -> Hunk:
    """見出し `header` の hunk を、示された行数だけ `rest` から読む（見出しに見える本文の行を読み違えない）。"""
    base_left, head_left = (int(n) if n is not None else 1 for n in (header[2], header[4]))
    # 0 行の側の番号は、その前の行を指す
    base = int(header[1]) + (base_left == 0)
    head = first = int(header[3]) + (head_left == 0)
    lines: list[Line] = []
    while base_left or head_left:
        line = next(rest)
        if line.startswith("\\"):
            lines = list(_end_without_newline(lines))
            continue
        in_base, in_head = line[0] != "+", line[0] != "-"
        lines.append(Line(base if in_base else None, head if in_head else None, line[1:]))
        base, base_left = base + in_base, base_left - in_base
        head, head_left = head + in_head, head_left - in_head
    return Hunk(first, tuple(lines))


def _file_blocks(text: str) -> list[tuple[dict[bool, Optional[str]], list[Hunk]]]:
    """`review_diff` の差分の、ファイルごとのパス（ベースの側か → パス）と hunk。"""
    files: list[tuple[dict[bool, Optional[str]], list[Hunk]]] = []
    rest = iter(text.split("\n"))
    for line in rest:
        header = _HUNK.match(line)
        if line.startswith("diff --git "):
            files.append(({}, []))
        elif header is not None:
            files[-1][1].append(_hunk(header, rest))
        elif line.startswith("\\"):
            # hunk の最後の行を指すものは、示された行数を読み終えた後に来る
            last = files[-1][1][-1]
            files[-1][1][-1] = last._replace(lines=_end_without_newline(last.lines))
        elif files:
            _read_name(line, files[-1][0])
    return files


def _diff_files(text: str) -> list[DiffFile]:
    """`review_diff` の差分を、ファイルごとに分ける。消したファイルと、パスの行の無いファイル（バイナリ・実行権限だけの変更・
    空のファイル）は返さない。"""
    blocks = _file_blocks(text)
    return [DiffFile(path, names.get(True), tuple(hunks)) for names, hunks in blocks if (path := names.get(False)) is not None]


def _base_lines(hunks: Sequence[Hunk], head_line: int) -> Optional[int]:
    """head の行の番号 `head_line` に当たる、ベースの行の番号（足した行なら None）。"""
    offset = 0
    for hunk in hunks:
        if head_line < hunk.head:
            break
        for line in hunk.lines:
            if line.head == head_line:
                return line.base
        offset += sum((x.head is None) - (x.base is None) for x in hunk.lines)
    return head_line + offset


def _markdown_rows(text: str) -> list[tuple[int, str]]:
    """本文の行を Markdown の解析と同じ数え方（`\\n`・`\\r\\n`・`\\r` で区切る）で並べ、git の行の番号（`\\n` だけで区切る）と
    本文を返す。並びの n 番目が Markdown の n 行目で、`\\r` だけの改行を含む文書では git の番号と違う。"""
    out: list[tuple[int, str]] = []
    no = 1
    for row in _MARKDOWN_ROW.finditer(text):
        if row[0]:
            out.append((no, row[1]))
            no += row[2].endswith("\n")
    return out


# --- 前のラウンドからの差分（#3780）--------------------------------------------------------------

# 変わったファイルの種別・モード・blob と、行で比べられるかを読む引数（改名の検出は `_DIFF` と同じ）
_LISTING = (
    "-c",
    "core.quotePath=false",
    "diff",
    "--raw",
    "--numstat",
    "-z",
    "--no-abbrev",
    "--no-ext-diff",
    "--no-textconv",
    "--no-relative",
    "--find-renames",
    "-l1000",
)


class Range(NamedTuple):
    """1 つの PR の差分の両端のコミット（比較基点と head）。"""

    base: str
    head: str


class _Entry(NamedTuple):
    """`git diff --raw` の 1 件。`status` は種別の 1 字、`old`・`new` は前後のパス（改名でなければ同じ）。"""

    status: str
    old: str
    new: str
    modes: tuple[str, str]
    blobs: tuple[str, str]

    @property
    def kind(self) -> tuple[str, str, str, tuple[str, str]]:
        """中身によらない変更の形（種別・前後のパス・前後のモード）。"""
        return self.status, self.old, self.new, self.modes


class _Delta(NamedTuple):
    """1 つの差分。`entries`・`hunks` は後ろの側のパス（消したファイルは前のパス）で引き、`binary` は行で比べられないパス。"""

    entries: dict[str, _Entry]
    binary: frozenset[str]
    hunks: dict[str, tuple[Hunk, ...]]


# 差分の範囲から、その一覧（変わったファイルと、そのうち行で比べられないもの）。呼び手が空の辞書を作り、同じラウンドの
# `new_in_pr` と `with_new_in_pr` へ渡して、同じ範囲の一覧を 2 回読まない
Listings = dict[str, tuple[dict[str, _Entry], frozenset[str]]]


def _span_listing(g: git.Git, span: str, listed: Listings) -> tuple[dict[str, _Entry], frozenset[str]]:
    """差分 `span` の一覧。`listed` に無ければ読んで入れる。"""
    if span not in listed:
        listed[span] = _read_listing(g, span)
    return listed[span]


def _read_listing(g: git.Git, span: str) -> tuple[dict[str, _Entry], frozenset[str]]:
    """差分 `span` の変わったファイルと、そのうち行で比べられないもの。UTF-8 でないパスは、git へ渡し直せる形で読む。"""
    fields = iter(git.decode_output(g.run_bytes(*_LISTING, span)).split("\0"))
    entries: dict[str, _Entry] = {}
    binary: set[str] = set()
    for field in fields:
        if field.startswith(":"):
            old_mode, new_mode, old_blob, new_blob, status = field[1:].split(" ")
            old = next(fields)
            new = next(fields) if status[0] in "RC" else old
            entries[new] = _Entry(status[0], old, new, (old_mode, new_mode), (old_blob, new_blob))
        elif field:
            added, _, path = field.split("\t", 2)
            if not path:
                # 改名と複製は、パスの欄が空で、前後のパスが続く
                next(fields)
                path = next(fields)
            if added == "-":
                binary.add(path)
    return entries, frozenset(binary)


def _delta(g: git.Git, span: str, listed: Listings) -> _Delta:
    entries, binary = _span_listing(g, span, listed)
    return _Delta(entries, binary, _span_hunks(g, span))


def _span_hunks(g: git.Git, span: str) -> dict[str, tuple[Hunk, ...]]:
    """差分 `span` の行の差分を、後ろの側のパス（消したファイルは前のパス）ごとに返す。一覧は読まない。"""
    return _parsed_hunks(git.decode_output(g.run_bytes(*_DIFF, span)))


def _parsed_hunks(text: str) -> dict[str, tuple[Hunk, ...]]:
    """行の差分の本文 `text` を `_span_hunks` の形にする。"""
    hunks: dict[str, tuple[Hunk, ...]] = {}
    for names, found in _file_blocks(text):
        path = names.get(False) or names.get(True)
        if path is not None:
            hunks[path] = (*(hunks[path] if path in hunks else ()), *found)
    return hunks


def _changed_rows(hunks: Sequence[Hunk]) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """足した行と消した行の、後ろの側の行の番号と本文。消した行の番号は、消した箇所のすぐ後ろの行の番号。"""
    added: list[tuple[int, str]] = []
    removed: list[tuple[int, str]] = []
    for hunk in hunks:
        at = hunk.head
        for line in hunk.lines:
            if line.head is None:
                removed.append((at, line.key))
                continue
            if line.base is None:
                added.append((line.head, line.key))
            at = line.head + 1
    return added, removed


class _Block(NamedTuple):
    """前の head からの差分の、変えた行が続くひとかたまり。`start`・`end` は今の head の行の番号（`end` はすぐ後ろの残る行）、
    `base` は前の head の最初の行の番号、`removed` は消した行の本文。"""

    start: int
    end: int
    base: int
    removed: tuple[str, ...]


def _append_block(blocks: list[_Block], block: _Block) -> None:
    """`block` を `blocks` の後ろへ足す。前のかたまりとの間に残る行が無ければ 1 つにする。"""
    if blocks and (blocks[-1].end, blocks[-1].base + len(blocks[-1].removed)) == (block.start, block.base):
        before = blocks.pop()
        block = _Block(before.start, block.end, before.base, before.removed + block.removed)
    blocks.append(block)


def _changed_blocks(hunks: Sequence[Hunk]) -> list[_Block]:
    """`hunks` の変えた行のかたまりを、行の順に返す。間に残る行の無いかたまりは 1 つにする（種別の変更は、削除と追加が
    同じ位置の別の hunk になる）。"""
    blocks: list[_Block] = []
    offset = 0
    for hunk in hunks:
        head, base = hunk.head, hunk.head + offset
        for changed_here, group in groupby(hunk.lines, key=lambda x: x.base is None or x.head is None):
            lines = list(group)
            end = head + sum(x.head is not None for x in lines)
            if changed_here:
                _append_block(blocks, _Block(head, end, base, tuple(x.key for x in lines if x.head is None)))
            base += sum(x.base is not None for x in lines)
            head = end
        offset = base - head
    return blocks


def _locate(blocks: Sequence[_Block], starts: Sequence[int], at: int) -> tuple[int, Optional[int]]:
    """今の head の `at` 行目に当たる前の head の行の番号と、`at` がかたまりの中かすぐ後ろならそのかたまりの `blocks` の番号。
    かたまりの中の行（足した行）の番号は、かたまりのすぐ後ろの行の番号にする。`starts` は `blocks` の `start`。"""
    index = bisect_right(starts, at) - 1
    if index < 0:
        return at, None
    block = blocks[index]
    after = block.base + len(block.removed)
    return (after, index) if at <= block.end else (at + after - block.end, None)


def _removals_unread(
    removed: Sequence[tuple[int, str]], seen_removed: Sequence[tuple[int, str]], blocks: Sequence[_Block], starts: Sequence[int]
) -> bool:
    """今の PR の差分が消した行 `removed` に、読んでおらず今回も消さないものがあるか。消した箇所の前後の残る行に挟まれた
    範囲ごとに、既読の削除と今回の削除を前の head の順に並べ、その並びに同じ順で現れるかを確かめる。今回の削除に当てるのは、
    今の head での位置も同じときだけである（同じ範囲の別の位置で同じ本文を消した変更は、今回渡る差分に出ない）。"""
    seen: defaultdict[int, list[tuple[Optional[int], str]]] = defaultdict(list)
    for at, text in seen_removed:
        # 既読の削除は範囲の中のどこでも当たる（位置は None）
        seen[at].append((None, text))
    # キーに `_Block` を入れると、消した行ごとに `removed` の全体をハッシュする
    gaps: dict[tuple[int, Optional[int]], list[tuple[int, str]]] = {}
    for at, text in removed:
        gaps.setdefault(_locate(blocks, starts, at), []).append((at, text))
    for (end, index), rows in gaps.items():
        known: list[tuple[Optional[int], str]] = []
        if index is not None:
            block = blocks[index]
            for number, gone in enumerate(block.removed, block.base):
                known += [*seen[number], (block.start, gone)]
        rest = iter([*known, *seen[end]])
        # `any` は `rest` を一致した所まで進めるので、順序も確かめる
        if not all(any(text == gone and where in (None, at) for where, gone in rest) for at, text in rows):
            return True
    return False


def _has_unread_lines(path: str, now: _Delta, seen: _Delta, since: _Delta) -> bool:
    """今の PR の差分の `path` に、今回渡す差分にも既読の差分にも同じ位置で現れない足した行か消した行があるか。位置は今の head の
    行の番号で、既読の差分とは前の head の行の番号へ直して比べる（消した行は `_removals_unread`）。消したファイルには残る行が
    無いので、本文と件数だけを比べる。"""
    deleted = now.entries[path].status == "D"
    step = since.entries.get(path)
    before = step.old if step is not None else path
    steps = since.hunks[path] if path in since.hunks else ()
    blocks = _changed_blocks(steps)
    starts = [block.start for block in blocks]
    added, removed = _changed_rows(now.hunks[path] if path in now.hunks else ())
    since_added, since_removed = _changed_rows(steps)
    seen_added, seen_removed = _changed_rows(seen.hunks[before] if before in seen.hunks else ())
    read = set(seen_added)
    fresh = set(since_added)
    for at, text in added:
        # 今回足した行でなければ、`_locate` の番号はその行の前の head の番号
        if (at, text) not in fresh and (_locate(blocks, starts, at)[0], text) not in read:
            return True
    if not deleted:
        return _removals_unread(removed, seen_removed, blocks, starts)
    known = Counter(text for _, text in (*since_removed, *seen_removed))
    return bool(Counter(text for _, text in removed) - known)


def _has_unread(path: str, kinds: frozenset[tuple], now: _Delta, seen: _Delta, since: _Delta) -> bool:
    """今の PR の差分の `path` の変更に、読んでおらず今回も渡らないものがあるか。`kinds` は既読の差分と今回渡す差分の
    変更の形。行で比べられないファイルは `_binary_unread` で照らす。"""
    entry = now.entries[path]
    if entry.kind not in kinds:
        return True
    if path not in now.binary:
        return _has_unread_lines(path, now, seen, since)
    return _binary_unread(path, now, seen, since)


def _binary_unread(path: str, now: _Delta, seen: _Delta, since: _Delta) -> bool:
    """行で比べられない `path` の今の PR の変更に、相手役が確かめる材料が渡っていないか。材料は差分のブロックの変更前後の
    blob ID（`index` の行）で、相手役は作業場所のリポジトリからその ID の中身を読む。変更後の blob は、今回渡す差分か既読の
    差分が持つ。変更前の blob が、そのどちらの変更前とも違えば未読にする（ベースが同じファイルを変えた）。今回渡す差分が
    中身を変えない（権限だけ・名前だけ）なら、既読の差分の変更前だけと照らす。"""
    step = since.entries.get(path)
    read = seen.entries.get(step.old if step is not None else path)
    given = [read] if read is not None else []
    if step is not None and step.blobs[0] != step.blobs[1]:
        given.append(step)
    return now.entries[path].blobs[0] not in {entry.blobs[0] for entry in given}


def new_in_pr(g: git.Git, previous: Range, current: Range, listed: Listings) -> Optional[tuple[str, ...]]:
    """比較基点が変わったことで PR の変更になり、前のラウンドで読んでおらず今回の前の head からの差分にも出ない変更のある
    ファイル（#3780）。`previous.head` は `current.head` の祖先であること。比べるコミットや blob が手元に無ければ None。"""
    try:
        seen = _delta(g, f"{previous.base}...{previous.head}", listed)
        now = _delta(g, f"{current.base}...{current.head}", listed)
        since = _delta(g, f"{previous.head}..{current.head}", listed)
    except git.GitError:  # noqa: NDF401 外部コマンド: 比べられないことを None で返し、呼び手は全差分にする
        return None
    kinds = frozenset(e.kind for delta in (seen, since) for e in delta.entries.values())
    return tuple(path for path in now.entries if _has_unread(path, kinds, now, seen, since))


def _with_old_paths(entries: Mapping[str, _Entry], paths: Sequence[str]) -> list[str]:
    """`paths` と、そのうち改名の元のパス（元を指定しないと、足したファイルの差分になる）。"""
    return sorted({p for path in paths for p in ((entries[path].old, path) if path in entries else (path,))})


def _diff_of(g: git.Git, span: str, paths: Sequence[str]) -> str:
    """差分 `span` の `paths` の分（`paths` はパターンとして読ませない）。"""
    return g.run_bytes("--literal-pathspecs", *_DIFF, span, "--", *paths).decode("utf-8", errors="replace")


# --- マージ先のマージを差し引いた差分（#4850 の決定 8）---------------------------------------------

# 衝突して帰属を判定できないファイルの差分の前に置く行の言葉
UNKNOWN_MARK = "帰属を判定できない"


class MergedDiff(NamedTuple):
    """相手役へ渡すラウンドの差分と、その行の帰属。`tree` は起点とマージ先をマージしたツリー（起点より後にマージ先のマージが
    無ければ None で、`text` は `start..head` の差分そのもの）。`rows` は `text` の変更行、`base_rows` はマージ先の側だけが変えた行、
    `unknown` は衝突したファイルの塊の行（どれも head の行の番号）。`added` は `with_new_in_pr` で足したファイルのパス。"""

    start: str
    head: str
    text: str = ""
    tree: Optional[str] = None
    rows: Mapping[str, frozenset[int]] = {}
    base_rows: Mapping[str, frozenset[int]] = {}
    unknown: Mapping[str, tuple[range, ...]] = {}
    added: tuple[str, ...] = ()


def _added_rows(hunks: Mapping[str, Sequence[Hunk]]) -> dict[str, frozenset[int]]:
    """行の差分の、足した行と書き換えた行の head の側の番号。"""
    return {path: frozenset(n for n, _ in _changed_rows(found)[0]) for path, found in hunks.items()}


def _without(found: Mapping[str, frozenset[int]], others: Mapping[str, frozenset[int]]) -> dict[str, frozenset[int]]:
    """`found` の行の番号から、同じパスの `others` の番号を除く。"""
    return {path: rows - others[path] if path in others else rows for path, rows in found.items()}


def _merged_tree(g: git.Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]:
    """`ours` と `theirs` をメモリの上でマージしたツリーと、衝突したファイル。作業場所と index は変えない。終了コード 1 は衝突の
    ほか解決できない参照でも返るので、ツリーの ID が出たかで見分ける。"""
    why = "git merge-tree --write-tree でマージ先のマージを差し引けない（git は 2.38 以降が要る）"
    try:
        raw = g.run_bytes("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs, codes=(0, 1))
        tree, *conflicted = git.decode_output(raw).split("\0")
        if not git.FULL_SHA.match(tree):
            raise git.GitError(f"{ours} と {theirs} をマージしたツリーが出ない")
    except git.GitError as exc:
        raise git.GitError(f"{why}。{g.run('version').strip()}: {exc}") from None
    return tree, tuple(dict.fromkeys(p for p in conflicted if p))


def _hunk_rows(hunk: Hunk) -> range:
    """hunk に載る head の側の行の番号。"""
    return range(hunk.head, hunk.head + sum(x.head is not None for x in hunk.lines))


def merged_since(g: git.Git, start: str, head: str, base: str, target: Optional[str] = None) -> MergedDiff:
    """起点 `start` から `head` までの差分から、起点より後にマージ先 `base` のマージで入った変更を行の単位で差し引く。`start` は
    `head` の祖先であること。`target` は求め済みの `base` と `head` の merge-base（無ければここで求める）。衝突したファイルは `start..head` の差分にし、その塊を帰属を判定できないと記録する。"""
    # 同じ SHA どうしの差分は空なので Git を起動しない
    if start == head:
        return MergedDiff(start, head)
    # `head` が含むマージ先の最新のコミット。`head` そのもの（PR がマージ先に入った後）なら差し引かない
    target = target or g.merge_base(head, base)
    if target in (start, head) or g.is_ancestor(target, start):
        return MergedDiff(start, head, review_diff(g, start, head))
    tree, conflicted = _merged_tree(g, start, target)
    excluded = [f":(top,exclude,literal){path}" for path in conflicted]
    text = g.run_bytes(*_DIFF, tree, head, "--", ":/", *excluded).decode("utf-8", errors="replace")
    rows = _added_rows(_parsed_hunks(text))
    since = _added_rows(_span_hunks(g, f"{start}..{head}"))
    base_rows = _without({p: found for p, found in since.items() if p not in conflicted}, rows)
    unknown: dict[str, tuple[range, ...]] = {}
    for path in conflicted:
        one = _diff_of(g, f"{start}..{head}", [path])
        unknown[path] = tuple(_hunk_rows(h) for found in _parsed_hunks(one).values() for h in found)
        text += f"# {UNKNOWN_MARK}（マージ先のマージと衝突した。次のファイルの塊）: {path!r}\n{one}"
    return MergedDiff(start, head, text, tree, rows, base_rows, unknown)


def with_new_in_pr(g: git.Git, merged: MergedDiff, current: Range, added: Sequence[str], listed: Listings) -> MergedDiff:
    """`merged` に、比較基点が変わって新しく PR の変更になったファイル `added`（`new_in_pr` の返り。#3780）の今の PR の差分
    （改名は元のパスを含む）を続ける。`added` が空なら git を起動しない。"""
    if not added:
        return merged
    now, _ = _span_listing(g, f"{current.base}...{current.head}", listed)
    paths = _with_old_paths(now, added)
    text = _diff_of(g, f"{current.base}...{current.head}", paths)
    fresh = _added_rows(_parsed_hunks(text))
    both = {p: merged.rows[p] | fresh[p] for p in merged.rows.keys() & fresh.keys()}
    rows = {**fresh, **merged.rows, **both}
    return merged._replace(text=merged.text + text, rows=rows, base_rows=_without(merged.base_rows, fresh), added=tuple(paths))


def handed_files(g: git.Git, merged: MergedDiff) -> tuple[str, ...]:
    """`merged` の差分に載るファイルのパス（改名の元のパスを含む）。"""
    if merged.start == merged.head:
        return merged.added
    # 改名の元のパスも差分に出るので、改名を検出せずに読む
    names = g.diff_between(merged.tree or merged.start, merged.head, "--name-only", "-z", NO_RENAMES, "--no-relative")
    return (*(p for p in names.split("\0") if p), *merged.added)


def attribution(merged: MergedDiff, path: Optional[str], line: Optional[int]) -> str:
    """指摘の場所が、PR の変更・マージ先の変更・判定できないのどれか（`leftover_decide` の FROM_*）。マージ先の側だけが変えた行の
    ほかは PR の変更にする（行の無い指摘と、どちらも変えていない行は、今の扱いのまま修正担当へ渡す）。"""
    if path is None or line is None:
        return leftover_decide.FROM_PR
    path = leftover_decide.plain_path(path)
    if path in merged.unknown and any(line in rows for rows in merged.unknown[path]):
        return leftover_decide.FROM_UNKNOWN
    from_base = path in merged.base_rows and line in merged.base_rows[path]
    return leftover_decide.FROM_BASE if from_base else leftover_decide.FROM_PR


def _touched_rows(block: _Block) -> range:
    """かたまり `block` の変えた行の番号。足した行と書き換えた行が無ければ（消しただけ）、消した箇所の前後の行。"""
    return range(block.start, block.end) if block.end > block.start else range(max(block.start - 1, 1), block.start + 1)


def _given_or_read(g: git.Git, span: str, text: Optional[str]) -> dict[str, tuple[Hunk, ...]]:
    """差分 `span` の行の差分。取得済みの本文 `text` があれば git を起動しない。`text` のパスに置き換え文字があれば
    （`review_diff` は UTF-8 でない字を置き換えるので、元のパスが分からない）読み直す。"""
    if text is not None:
        hunks = _parsed_hunks(text)
        if not any("\ufffd" in path for path in hunks):
            return hunks
    return _span_hunks(g, span)


def touched_since(
    g: git.Git,
    since: str,
    current: Range,
    listed: Listings,
    since_lines: Optional[str] = None,
    pr_lines: Optional[str] = None,
) -> leftover_decide.Touched:
    """`since` の後、今の head（`current.head`）までに変わったファイルと、head の側の変えた行の番号、今の PR の差分
    （`current`）に載る head の側の行の番号（#3780）。行で比べられないファイルは行を持たない。`listed` は同じラウンドで読んだ
    一覧（`new_in_pr` が読んだ範囲なら読み直さない）。`since_lines` は取得済みの `since..head` の行の差分（比較基点が起点と
    同じラウンドでマージ先のマージが無い `merged_since` の本文）、`pr_lines` は取得済みの `current.base...current.head` の全差分（`review_diff` の返り）。
    渡せばその行の差分を読み直さない（ファイルから読むときは改行を変換しない）。コミットが手元に無ければ `git.GitError`。"""
    span = f"{since}..{current.head}"
    entries, _ = _span_listing(g, span, listed)
    changed = _given_or_read(g, span, since_lines)
    # PR の差分は行の番号だけを使うので、一覧は読まない
    shown = _given_or_read(g, f"{current.base}...{current.head}", pr_lines)
    lines = {path: frozenset(n for b in _changed_blocks(hunks) for n in _touched_rows(b)) for path, hunks in changed.items()}
    return leftover_decide.Touched(frozenset(entries), lines, _head_rows(shown))


def _head_rows(shown: Mapping[str, Sequence[Hunk]]) -> dict[str, frozenset[int]]:
    """行の差分に載る、head の側の行の番号。"""
    return {path: frozenset(x.head for h in hunks for x in h.lines if x.head is not None) for path, hunks in shown.items()}


def commentable_lines(pr_lines: str) -> dict[str, frozenset[int]]:
    """取得済みの PR の全差分（`review_diff` の返り）に載る head の側の行の番号（行コメントを付けられる行）。"""
    return _head_rows(_parsed_hunks(pr_lines))


# --- 根拠の記述の確かめ -------------------------------------------------------------------------

# コードブロックの囲みの行（引用の `>` とリストの行頭の記号の後ろも）
_FENCE = re.compile(r"(?:[\s>]|[-*+](?=\s)|[0-9]+[.)](?=\s))*(?:`{3}|~{3})")


class CitationRun(Protocol):
    """確かめが読み書きする、1 回の起動の値（`drive._Run`）。`last_target` は最後のラウンドの確かめる対象、`checked_head` は
    最後に確かめ終えた head、`citations` は（ベースとの共通の祖先・head・MVV を見分ける値）から、見つけた誤り。"""

    g: git.Git
    warnings: list[str]
    snapshot: Optional[mvv.Snapshot]
    checked_head: Optional[str]
    last_target: Optional[Target]
    citations: dict[tuple[str, str, str], list[dict[str, Any]]]

    @property
    def cfg(self) -> settings.RunConfig: ...


class _Row(NamedTuple):
    """head の文書の根拠の記述 1 行。`line` は git の行の番号、`part` はその中の `\\r` で区切った何番目の行か、`decision` は
    決定の見出しの下にあるか。"""

    file: DiffFile
    line: int
    part: int
    text: str
    decision: bool


def _cites(text: str) -> bool:
    """差分の行に、根拠の記述の書き出し（`根拠:`）があるか。"""
    return any(mvv_decide.parse_citation(line, True) is not None for _, line in _markdown_rows(text))


def _fence_changed(file: DiffFile, added: Mapping[int, str]) -> bool:
    """コードブロックの囲みの行を足したか（`added` は足した行）消したか。"""
    return any(_FENCE.match(line) for text in (*added.values(), *file.removed) for _, line in _markdown_rows(text))


def _numbered(text: str) -> dict[int, list[int]]:
    """git の行の番号から、その中の行の Markdown の番号の並び。"""
    out: dict[int, list[int]] = {}
    for at, (no, _) in enumerate(_markdown_rows(text), 1):
        out.setdefault(no, []).append(at)
    return out


def _cited_rows(file: DiffFile, text: str) -> list[_Row]:
    """head の本文 `text` の、コードブロックの外にある根拠の記述。"""
    code, decisions = mvv.fenced_lines(text), mvv.decision_lines(text)
    rows: list[_Row] = []
    last_no = part = 0
    for at, (no, line) in enumerate(_markdown_rows(text), 1):
        # git の番号は減らないので、前の行と同じ番号なら同じ git の行の続き
        part = part + 1 if no == last_no else 0
        last_no = no
        decision = at in decisions
        if at not in code and mvv_decide.parse_citation(line, decision) is not None:
            rows.append(_Row(file, no, part, line, decision))
    return rows


def _came_out(g: git.Git, commit: str, rows: Sequence[_Row]) -> list[_Row]:
    """足していない行 `rows` のうち、ベース（`commit`）ではコードブロックの中にあったもの。ベースの本文は 1 回でまとめて読む。"""
    paths = {row.file.base_path: None for row in rows if row.file.base_path is not None}
    if not paths:
        return []
    texts = _committed_texts(g, commit, list(paths))
    held = {path: (_numbered(text), mvv.fenced_lines(text)) for path, text in texts.items()}
    out = []
    for row in rows:
        base_line = _base_lines(row.file.hunks, row.line)
        if row.file.base_path is None or base_line is None:
            continue
        numbers, code = held[row.file.base_path]
        if numbers[base_line][row.part] in code:
            out.append(row)
    return out


class _Candidate(NamedTuple):
    """根拠の記述が本文に増えうるファイル。`added` は足した行（ファイルごとに 1 回だけ求める。候補の行ごとに全 hunk を走査
    しない）、`fenced` はコードブロックの囲みの行を変えたか。"""

    file: DiffFile
    added: Mapping[int, str]
    fenced: bool


def _diff_text(g: git.Git, target: Target) -> str:
    """確かめる対象の差分（全差分のファイルがあればその中身、無ければ git から読む）。"""
    if target.full_diff is not None:
        return target.full_diff.read_bytes().decode("utf-8")
    return review_diff(g, target.merge_base, target.head)


def _candidates(files: Sequence[DiffFile]) -> list[_Candidate]:
    """`files` のうち、コードブロックの囲みの行を変えたか、根拠の記述の書き出しのある行を足したもの。"""
    found = [_Candidate(file, added, _fence_changed(file, added)) for file in files for added in (file.added,)]
    return [c for c in found if c.fenced or any(_cites(text) for text in c.added.values())]


def _new_rows(g: git.Git, target: Target) -> list[_Row]:
    """PR で本文に増えた根拠の記述: 足した行と、変わっていないがコードブロックの囲みを変えたので本文に出た行。"""
    candidates = _candidates(_diff_files(_diff_text(g, target)))
    missing = [c.file.path for c in candidates if c.file.path not in target.docs]
    texts = {**target.docs, **(_committed_texts(g, target.head, missing) if missing else {})}
    added: list[_Row] = []
    kept: list[_Row] = []
    for candidate in candidates:
        for row in _cited_rows(candidate.file, texts[candidate.file.path]):
            if row.line in candidate.added:
                added.append(row)
            elif candidate.fenced:
                kept.append(row)
    return sorted([*added, *_came_out(g, target.merge_base, kept)], key=lambda row: (row.file.path, row.line, row.part))


def _unchecked(run: CitationRun, exc: Exception) -> None:
    run.warnings.append(f"PR が足した根拠の記述が承認済みの MVV に合うかを確かめられない: {exc}")


def citations(run: CitationRun, target: Target) -> Optional[list[dict[str, Any]]]:
    """PR が足した根拠の記述の誤り（`mvv_decide.citation_errors` の形に、指摘の文 `text` を足したもの）。確かめられなければ
    注意に載せて None。承認済みの MVV が無ければ、git を起動せずに空。同じ対象と MVV の確かめは、1 回の起動で 1 回だけ打つ。"""
    snap = criteria_decide.approved(run.snapshot)
    if snap is None or snap.version is None:
        return []
    key = (target.merge_base, target.head, snap.identity)
    if key not in run.citations:
        try:
            rows = _new_rows(run.g, target)
        except (git.GitError, OSError, UnicodeDecodeError) as exc:
            return _unchecked(run, exc)
        lines = [(row.file.path, row.line, row.text, row.decision) for row in rows]
        errors = mvv_decide.citation_errors(lines, {snap.version: snap.items})
        run.citations[key] = [{**e, "text": criteria_decide.citation_text(e, snap.version)} for e in errors]
    run.checked_head = target.head
    return run.citations[key]


def _final_target(run: CitationRun, head: str) -> Target:
    """終わり方を決める head の確かめる対象。最後のラウンドと同じ head なら、そのラウンドの対象をそのまま使う。"""
    if run.last_target is not None and run.last_target.head == head:
        return run.last_target
    return Target(run.g.merge_base(run.cfg.base_commit, head), head, {}, None)


def final_citations(run: CitationRun, head: str) -> Optional[list[dict[str, Any]]]:
    """終わり方を決める直前の確かめ（`citations` と同じ値）。呼び手は承認済みの MVV があるときだけ呼ぶ。"""
    try:
        target = _final_target(run, head)
    except git.GitError as exc:
        return _unchecked(run, exc)
    return citations(run, target)


# --- 指摘の行の出所（#4850 の決定 10）----------------------------------------------------------

# 利用者の設定（読み飛ばすコミット・本文の変換）によらず、行を最後に変えたコミットを返させる引数
_BLAME = ("blame", "--porcelain", "--no-textconv", "--ignore-revs-file=")
# `git blame --porcelain` の行の見出し（コミット・元の行の番号・今の行の番号）
_BLAME_HEAD = re.compile(r"([0-9a-f]{40,64}) [0-9]+ ([0-9]+)(?: [0-9]+)?")


def _git_row_count(data: bytes) -> int:
    """git の数え方（`\\n` で区切る。末尾に改行の無い行も数える）の行数。"""
    return data.count(b"\n") + bool(data and not data.endswith(b"\n"))


def _blamed(text: str) -> dict[int, Optional[str]]:
    """`git blame --porcelain` の出力を、行の番号からコミットにする。範囲の境界のコミットの行は None。"""
    rows: dict[int, str] = {}
    boundary: set[str] = set()
    commit = ""
    for line in text.split("\n"):
        header = _BLAME_HEAD.fullmatch(line)
        if header is not None:
            commit = header[1]
            rows[int(header[2])] = commit
        elif line == "boundary":
            boundary.add(commit)
    return {no: None if sha in boundary else sha for no, sha in rows.items()}


def blame_lines(g: git.Git, start: str, head: str, path: str, lines: Sequence[int]) -> dict[int, Optional[str]]:
    """`head` のファイル `path` の行 `lines` を最後に変えたコミット（`start` 以前の行は None）。`git blame` は 1 回だけ起動する。
    `head` に無いファイルと、ファイルの行数を超える行は返さない（git は行数を超える `-L` が 1 つでもあると全体を失敗にするので、
    先に除く）。git が失敗すれば空。"""
    # 改行と NUL を含むパスは、1 行に 1 つの名前を渡す `cat-file --batch` で別の名前に分かれる
    if not lines or "\n" in path or "\0" in path:
        return {}
    try:
        data = g.blobs(f"{head}:{path}")[0]
        wanted = [] if data is None else sorted({n for n in lines if 0 < n <= _git_row_count(data)})
        if not wanted:
            return {}
        spans = [arg for n in wanted for arg in ("-L", f"{n},{n}")]
        out = g.run_bytes(*_BLAME, *spans, f"{start}..{head}", "--", path)
    except git.GitError:
        # 読めない行は、呼び手が出所の分からない指摘（unknown）にする
        return {}
    return _blamed(out.decode("utf-8", errors="replace"))
