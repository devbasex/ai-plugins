"""課題の本文・要求仕様書・追跡されたファイルの一覧・設計文書から、モードの判定の材料を組む（#3569・#4735 の決定 7）。

課題ごとに、種類・公開インタフェースの変更の有無（要求仕様書の「影響」の表）・触るファイルの候補・候補ごとのテストのファイルを
組む。種類と公開インタフェースは要求仕様書だけから読み、要求仕様書が無ければ `記載なし` にする（報告の本文は読まない）。
候補は報告の本文と要求仕様書の両方から拾う。判定表の行は選ばない（行を選ぶのは conductor）。候補は code span とリンク先からだけ取り、取れなければ候補 0 件と
出す（推して埋めない）。要求仕様書のリンク先は要求仕様書の置き場から解き、リポジトリの根からのパスにする。Markdown は
markdown-it-py で 1 本につき 1 回だけ読み、コードの囲みの中は読まない。
"""

from __future__ import annotations

import os
import posixpath
import re
import stat
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from markdown_it import MarkdownIt
from markdown_it.token import Token

from ndf import contracts
from ndf.core.plan.inputs_decide import files_cell
from ndf.core.requirements_decide import Doc
from ndf.domains.relay import signals

LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")
# リンク先の書き出しの URI スキーム（`mailto:` など。ファイルのパスではない）
URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
TEST_FORMS = ("test_{}.", "{}_test.", "{}.test.", "{}.spec.")
# 設計文書の保存先（課題の番号ごと）と、触るファイルを持つセクション
DESIGN_FILE = re.compile(r"^issues/issue-(\d+)-design[^/]*\.md$")
RESULTS_HEADING = "設計の結果"
ISSUE_CELL = re.compile(r"^#(\d+)$")
KIND_HEADING = "種類"
IMPACT_HEADING = "影響"
INTERFACE_ROW = "公開インタフェース"
NOT_STATED = "記載なし"
# 「公開インタフェース」の 2 列目の書き出しと値。書き出しが重なる値があるので、長い順に当てる
_INTERFACE = "/properties/items/items/properties/public_interface/properties/value"
_INTERFACE_ENUM = contracts.schema_enum(contracts.schema_path("io/materials.result"), _INTERFACE)
INTERFACE_VALUES = tuple(sorted((v for v in _INTERFACE_ENUM if v != NOT_STATED), key=len, reverse=True))


class Head(NamedTuple):
    title: str
    level: int
    line: int


class Table(NamedTuple):
    line: int
    rows: list[list[str]]


class Parsed(NamedTuple):
    """1 回読んだ Markdown。候補・種類・公開インタフェースの読み取りで共有する。"""

    text: str
    tokens: list[Token]
    heads: list[Head]


class Gathered(NamedTuple):
    """読めた課題の材料（`items`）と、読めなかった課題（`gaps`）。"""

    items: list[dict[str, Any]]
    gaps: list[dict[str, str]]


def _tokens(body: str) -> list[Token]:
    return MarkdownIt("commonmark").enable("table").parse(body)


def parse(text: str) -> Parsed:
    tokens = _tokens(text)
    return Parsed(text, tokens, _heads(tokens))


def _line(tok: Token) -> int:
    return tok.map[0] if tok.map else 0


def _heads(tokens: list[Token]) -> list[Head]:
    return [Head(tokens[i + 1].content.strip(), int(tok.tag[1:]), _line(tok)) for i, tok in enumerate(tokens) if tok.type == "heading_open"]


def _section(heads: list[Head], title: str) -> Optional[tuple[int, int]]:
    """見出しが `title` のセクションの行の範囲（見出しの次の行から、同じか上の水準の次の見出しの前まで）。"""
    for i, head in enumerate(heads):
        if head.title == title:
            end = next((h.line for h in heads[i + 1 :] if h.level <= head.level), None)
            return head.line + 1, end if end is not None else 1 << 30
    return None


def _section_of(heads: list[Head], line: int) -> str:
    return next((h.title for h in reversed(heads) if h.line <= line), "")


def _link_path(href: str) -> Optional[str]:
    """リンク先の URL のパス成分をパーセントデコードして返す。URI スキーム・ホストつき・パスが空（`#` だけなど）は None。

    markdown-it はリンク先の日本語や空白をパーセントエンコードするので、追跡されたファイルのパスと照合する前に戻す。
    クエリとフラグメントは落とす。ホストつき（`//` で始まる）は解析の前に落とす。`//[host:port]/docs` のような記入例を
    `urlsplit` に渡すと `ValueError` になり、材料の収集の全体が止まるためである。
    """
    if URI_SCHEME.match(href) or href.startswith("//"):
        return None
    parts = urllib.parse.urlsplit(href)
    if parts.netloc:
        return None
    return urllib.parse.unquote(parts.path) or None


def _inline_refs(tokens: list[Token]) -> list[tuple[int, str, bool]]:
    """インラインの code span の中身とリンク先のパスを (行, 文字列, リンクか) で並べる。パスの無いリンクは並べない。"""
    found: list[tuple[int, str, bool]] = []
    for tok in tokens:
        if tok.type != "inline" or tok.children is None:
            continue
        for child in tok.children:
            if child.type == "code_inline":
                found.append((_line(tok), child.content, False))
            elif child.type == "link_open":
                path = _link_path(str(child.attrGet("href")))
                if path is not None:
                    found.append((_line(tok), path, True))
    return found


def _tables(tokens: list[Token]) -> list[Table]:
    tables: list[Table] = []
    for i, tok in enumerate(tokens):
        if tok.type != "table_open":
            continue
        rows: list[list[str]] = []
        for t in tokens[i + 1 :]:
            if t.type == "table_close":
                break
            if t.type == "tr_open":
                rows.append([])
            elif t.type == "inline" and rows:
                rows[-1].append(t.content)
        tables.append(Table(_line(tok), rows))
    return tables


def _section_tables(doc: Parsed, title: str) -> list[Table]:
    """見出しが `title` のセクションの行の範囲に始まる表（出てくる順）。セクションが無ければ空。"""
    span = _section(doc.heads, title)
    if span is None:
        return []
    return [table for table in _tables(doc.tokens) if span[0] <= table.line < span[1]]


def _from_folder(href: str, folder: str) -> Optional[str]:
    """`folder` に置いた文書のリンク先を、リポジトリの根からのパスにする。根の外・URI スキームは None。`/` で始まれば根から。"""
    if URI_SCHEME.match(href):
        return None
    if href.startswith("/"):
        return href.lstrip("/") or None
    joined = posixpath.normpath(posixpath.join(folder, href))
    if joined in (".", "..") or joined.startswith("../"):
        return None
    return joined + "/" if href.endswith("/") else joined


def raw_candidates(doc: Parsed, folder: Optional[str] = None) -> list[tuple[str, str, bool]]:
    """文書の code span の中身とリンク先を整えて (パス, セクションの見出し, リンクか) で返す（出てくる順）。

    `folder` は文書を置いたディレクトリ（リポジトリの根からのパス。根なら `""`）で、リンク先をそこから解く。`None` は
    リポジトリの外の文書（課題の本文）で、リンク先を根から解く。課題の本文の `/` で始まるリンク（`/orgs/example` など）は
    GitHub のサイトのページを指すので拾わない。どちらでも根の外へ出るリンク先は拾わない。code span は根からのパスとして読む。
    空白を含む code span は語とみなして拾わない。リンク先はデコードしたパスなので、空白を含むファイル名も拾う。
    """
    out: list[tuple[str, str, bool]] = []
    for line, text, link in sorted(_inline_refs(doc.tokens), key=lambda t: t[0]):
        s: Optional[str] = LINE_SUFFIX.sub("", text.strip().removeprefix("./"))
        if not s or (not link and any(ch.isspace() for ch in s)) or s[0] in "-$#" or "://" in s:
            continue
        if link:
            if folder is None and s.startswith("/"):
                continue
            s = _from_folder(s, folder or "")
            if s is None:
                continue
        out.append((s, _section_of(doc.heads, line), link))
    return out


def exists_in(path: str, files: list[str], fileset: set[str]) -> bool:
    """追跡されたファイルに同じパスがあるか、そのパスで始まるディレクトリに当たるか。"""
    base = path.rstrip("/")
    return base in fileset or any(f.startswith(base + "/") for f in files)


def looks_new(path: str, files: list[str], fileset: set[str], link: bool = False) -> bool:
    """新しく作るファイル・ディレクトリに見えるもの。リンク先は置くディレクトリが根か追跡されたディレクトリのもの、
    code span は `/` を含み拡張子を持つか `/` で終わるもの。

    code span は識別子や語（`foo.bar` など）と見分けるため `/` と拡張子（か末尾の `/`）を要する。リンク先はファイルを
    指すと明示されているので、直下の新しいファイル（`config.toml`）や拡張子の無いファイル（`Dockerfile`・`.gitignore`）も当たる。
    ただし置くディレクトリがリポジトリに無いリンク先（`orgs/example` など）は、リポジトリの中のパスとして解けないので当たらない。
    """
    if link:
        parent = posixpath.dirname(path.rstrip("/"))
        return parent == "" or exists_in(parent, files, fileset)
    return "/" in path and (path.endswith("/") or PurePosixPath(path).suffix != "")


def is_test(path: str) -> bool:
    """`tests/` の下か、`test_<名>.*`・`<名>_test.*`・`<名>.test.*`・`<名>.spec.*` の名前のファイル。"""
    p = PurePosixPath(path)
    first = p.name.split(".")[0]
    return "tests" in p.parts[:-1] or p.name.startswith("test_") or first.endswith("_test") or ".test." in p.name or ".spec." in p.name


def tests_of(path: str, files: list[str], fileset: set[str]) -> list[str]:
    """存在するファイルのテストのファイル。テストのファイル自身なら自分だけ。ディレクトリ・無いファイルは空。"""
    if path not in fileset:
        return []
    if is_test(path):
        return [path]
    names = tuple(f.format(PurePosixPath(path).stem) for f in TEST_FORMS)
    return [f for f in files if PurePosixPath(f).name.startswith(names) and f != path]


def issue_kind(doc: Parsed) -> Optional[str]:
    """文書の「種類」のセクションの最初の空でない行。セクションが無ければ None。"""
    span = _section(doc.heads, KIND_HEADING)
    if span is None:
        return None
    lines = doc.text.splitlines()[span[0] : span[1]]
    return next((x.strip() for x in lines if x.strip()), None)


def _interface_cell(rows: list[list[str]]) -> Optional[str]:
    """表の行のうち最初の `公開インタフェース` の行の 2 列目（前後の空白を落とす）。行が無ければ None（空のセルと区別する）。"""
    return next((row[1].strip() for row in rows if len(row) >= 2 and row[0].strip() == INTERFACE_ROW), None)


def _interface_value(cell: str) -> dict[str, str]:
    """セルを値（書き出しが `INTERFACE_VALUES` のどれか。どれでもなければ `記載なし`）とセルの組にする。"""
    return {"value": next((v for v in INTERFACE_VALUES if cell.startswith(v)), NOT_STATED), "cell": cell}


def public_interface(doc: Parsed) -> dict[str, str]:
    """文書の「影響」の表の `公開インタフェース` の行の 2 列目。無ければ `記載なし`。"""
    for table in _section_tables(doc, IMPACT_HEADING):
        cell = _interface_cell(table.rows)
        if cell is not None:
            return _interface_value(cell)
    return {"value": NOT_STATED, "cell": ""}


def issue_materials(number: int, body: str, files: list[str], designs: list[tuple[str, list[str]]], doc: Optional[Doc]) -> dict[str, Any]:
    """1 つの課題の材料。`designs` は (設計文書のパス, その課題の「触るファイル」) の並び、`doc` はその課題の要求仕様書。

    種類と公開インタフェースは `doc` から読み、`doc` が無ければ両方 `記載なし`。候補は本文 → 要求仕様書 → 設計の順に拾う。
    要求仕様書は 1 回だけ読み、候補・種類・公開インタフェースで共有する。要求仕様書のリンク先はその置き場から解く。
    """
    fileset = set(files)
    seen: dict[str, dict[str, Any]] = {}
    texts: list[tuple[Parsed, Optional[str], str]] = [(parse(body), None, "本文")]
    req: Optional[Parsed] = None
    if doc is not None:
        req = parse(doc.body)
        texts.append((req, posixpath.dirname(doc.path), "要求仕様書"))
    for text, folder, source in texts:
        for path, section, link in raw_candidates(text, folder):
            if path in seen:
                continue
            exists = exists_in(path, files, fileset)
            if exists or looks_new(path, files, fileset, link):
                seen[path] = {"path": path, "exists": exists, "source": source, "section": section}
    for design, paths in designs:
        for path in paths:
            if path not in seen:
                seen[path] = {"path": path, "exists": exists_in(path, files, fileset), "source": "設計", "section": design}
    out = [{**f, "tests": tests_of(f["path"], files, fileset) if f["exists"] else []} for f in seen.values()]
    kind = issue_kind(req) if req is not None else NOT_STATED
    interface = public_interface(req) if req is not None else {"value": NOT_STATED, "cell": ""}
    return {"number": number, "kind": kind, "public_interface": interface, "files": out, "files_found": len(out)}


def design_rows(text: str, number: int) -> list[str]:
    """設計文書の「設計の結果」の表から、課題 `number` の行の触るファイル（バッククォートで囲んだパス）を読む。"""
    found: list[str] = []
    for table in _section_tables(parse(text), RESULTS_HEADING):
        for row in table.rows[1:]:
            hit = ISSUE_CELL.match(row[0].strip()) if row else None
            if hit is not None and int(hit.group(1)) == number and len(row) >= 4:
                found += files_cell(row[3])[0]
    return list(dict.fromkeys(found))


def tracked_names(raw: bytes) -> list[str]:
    """`git ls-files -z` の出力を名前の並びにする。UTF-8 で読めない名前は落とし、ほかの名前の照合を続ける。"""
    out: list[str] = []
    for name in raw.split(b"\0"):
        try:
            text = name.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text:
            out.append(text)
    return out


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def _read_inside(root: Path, rel: str) -> Optional[bytes]:
    """作業ツリーの根の記述子から `rel` の各段をリンクをたどらずに開き、開いた記述子が通常ファイルのときだけ中身を返す。

    確かめたパスを開き直すと、その間に名前を差し替えられて作業ツリーの外を読むため、確かめと読み出しを同じ記述子で行う。
    途中か末尾がリンク・通常ファイルでないもの・開けないものは None。FIFO で止まらないよう `O_NONBLOCK` で開く。
    """
    parts = PurePosixPath(rel).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        return None
    fds: list[int] = []
    try:
        fds.append(os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        for part in parts[:-1]:
            fds.append(os.open(part, _DIR_FLAGS, dir_fd=fds[-1]))
        fds.append(os.open(parts[-1], _FILE_FLAGS, dir_fd=fds[-1]))
        if not stat.S_ISREG(os.fstat(fds[-1]).st_mode):
            return None
        with os.fdopen(os.dup(fds[-1]), "rb") as fh:
            return fh.read()
    except OSError:
        return None
    finally:
        for fd in fds:
            os.close(fd)


def design_files(root: Path, number: int, files: Iterable[str]) -> list[tuple[str, list[str]]]:
    """課題の設計文書（`issues/issue-<番号>-design*.md`）ごとの、その課題の触るファイル。読めない文書は飛ばす。

    作業ツリーの中の通常ファイルだけを、リンクをたどらずに読む。外を指すリンクを読むと、利用者のほかのファイルの表が材料と下書きに載るためである。
    """
    out: list[tuple[str, list[str]]] = []
    for rel in sorted(f for f in files if (m := DESIGN_FILE.match(f)) is not None and int(m.group(1)) == number):
        raw = _read_inside(root, rel)
        if raw is None:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:  # noqa: S112 ファイル: 読めない設計文書は材料にしない（旧い design_files と同じ）
            continue
        paths = design_rows(text, number)
        if paths:
            out.append((rel, paths))
    return out


def gather(root: Path, numbers: list[int], files: list[str], body_of: Callable[[int], str], docs: Mapping[int, Doc]) -> Gathered:
    """課題ごとの材料と、本文を読めなかった課題を返す。`body_of` は本文を返し、読めなければ `OSError`・`ValueError`。

    `docs` は番号ごとの要求仕様書で、無い番号は要求仕様書なしとして扱う。
    """
    items: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    for n in numbers:
        try:
            body = body_of(n)
        except (OSError, ValueError) as exc:
            gaps.append({"kind": "材料", "name": f"#{n}", "reason": f"課題の本文を読めない: {exc}"})
            continue
        items.append(issue_materials(n, body, files, design_files(root, n, files), docs.get(n)))
    return Gathered(items, gaps)


def draft(items: list[dict[str, Any]]) -> dict[str, Any]:
    """判定の根拠のファイルの下書き。`files` は存在する候補だけ。row・mode・condition は conductor が埋める。"""
    return {
        "issues": [
            {
                "number": it["number"],
                "row": None,
                "mode": None,
                "condition": "",
                "files": [f["path"] for f in it["files"] if f["exists"]],
                "materials": it,
            }
            for it in items
        ]
    }


def write_draft(path: Path, data: Mapping[str, Any]) -> None:
    """下書きを一時ファイルからの置き換えで書く。"""
    signals.replace_json(path, data)
