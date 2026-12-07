"""課題の本文・要求仕様書・追跡されたファイルの一覧・設計文書から、モードの判定の材料を組む（#3569・#4735 の決定 7）。

課題ごとに、種類・公開インタフェースの変更の有無（要求仕様書の「影響」の表）・触るファイルの候補・候補ごとのテストのファイルを
組む。種類と公開インタフェースは要求仕様書だけから読み、要求仕様書が無ければ `記載なし` にする（報告の本文は読まない）。
候補は報告の本文と要求仕様書の両方から拾う。判定表の行は選ばない（行を選ぶのは conductor）。候補は code span とリンク先からだけ取り、取れなければ候補 0 件と
出す（推して埋めない）。要求仕様書のリンク先は要求仕様書の保存先から解き、リポジトリの根からのパスにする。Markdown は
markdown-it-py で 1 本につき 1 回だけ読み、コードの囲みの中は読まない。
"""

from __future__ import annotations

import posixpath
import re
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional, Union

from markdown_it import MarkdownIt
from markdown_it.token import Token

from ndf import contracts
from ndf.contracts import worker_paths
from ndf.core import issue_docs
from ndf.core.issue_docs import design_issues
from ndf.core.plan.inputs_decide import files_cell
from ndf.core.plan.queue_decide import split_symbol
from ndf.core.requirements_decide import Doc
from ndf.domains.relay import signals

LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")
# リンク先の書き出しの URI スキーム（`mailto:` など。ファイルのパスではない）
URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
TEST_FORMS = ("test_{}.", "{}_test.", "{}.test.", "{}.spec.")
# 設計文書の触るファイルを持つセクション。保存先は `design_folder` が保存先の表から得る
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

    markdown-it はリンク先の日本語や空白をパーセントエンコードするので、追跡されたファイルのパスと突き合わせる前に戻す。
    クエリとフラグメントは落とす。ホストつき（`//` で始まる）は解析の前に落とす。`//[host:port]/docs` のような記入例を
    `urlsplit` に渡すと `ValueError` になり、材料の収集の全体が止まるためである。
    """
    if URI_SCHEME.match(href) or href.startswith("//"):
        return None
    parts = urllib.parse.urlsplit(href)
    if parts.netloc:
        return None
    path = urllib.parse.unquote(parts.path)
    if not path:
        return None
    return path


def _inline_refs(tokens: list[Token]) -> list[tuple[int, str, bool]]:
    """インラインの code span の中身とリンク先のパスを (行, 文字列, リンクか) で並べる。パスの無いリンクは並べない。"""
    found: list[tuple[int, str, bool]] = []
    for tok in tokens:
        if tok.type == "inline" and tok.children is not None:
            found += [(_line(tok), *ref) for child in tok.children if (ref := _child_ref(child)) is not None]
    return found


def _child_ref(child: Token) -> Optional[tuple[str, bool]]:
    """インラインの子の code span の中身かリンク先のパスを (文字列, リンクか) で返す。どちらでもない・パスの無いリンクは None。"""
    if child.type == "code_inline":
        return child.content, False
    if child.type != "link_open":
        return None
    path = _link_path(str(child.attrGet("href")))
    return None if path is None else (path, True)


def _table_blocks(tokens: list[Token]) -> list[Table]:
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
    return [table for table in _table_blocks(doc.tokens) if span[0] <= table.line < span[1]]


def _from_folder(href: str, folder: Optional[str]) -> Optional[str]:
    """`folder` に置いた文書のリンク先を、リポジトリの根からのパスにする。根の外・URI スキームは None。`/` で始まれば根から。

    `folder` が None なら根に置いた文書として解く。
    """
    if URI_SCHEME.match(href):
        return None
    if href.startswith("/"):
        top = href.lstrip("/")
        return top if top != "" else None
    joined = posixpath.normpath(href if folder is None else posixpath.join(folder, href))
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
            s = _from_folder(s, folder)
            if s is None:
                continue
        out.append((s, _section_of(doc.heads, line), link))
    return out


class Tracked(NamedTuple):
    """追跡されたファイルの一覧と、突き合わせに使う集合。収集の 1 回につき 1 回だけ作る（`tracked`）。"""

    files: list[str]
    names: set[str]
    dirs: set[str]


def tracked(files: list[str]) -> Tracked:
    """追跡されたファイルの一覧から、ファイルの集合と、そのファイルを含むディレクトリの集合を作る。

    候補ごとに一覧を走査し直さないためである（候補の数 × 追跡されたファイルの数の比較になる）。
    """
    dirs: set[str] = set()
    for name in files:
        parent = posixpath.dirname(name)
        while parent and parent not in dirs:
            dirs.add(parent)
            parent = posixpath.dirname(parent)
    return Tracked(files, set(files), dirs)


def exists_in(path: str, known: Tracked) -> bool:
    """追跡されたファイルに同じパスがあるか、追跡されたファイルを含むディレクトリに当たるか。"""
    base = path.rstrip("/")
    return base in known.names or base in known.dirs


def looks_new(path: str, known: Tracked, link: bool = False) -> bool:
    """新しく作るファイル・ディレクトリに見えるもの。

    code span は `/` を含み、拡張子を持つか `/` で終わるもの。識別子や語（`foo.bar` など）と見分けるためである。
    リンク先は、置くディレクトリが根か追跡されたディレクトリなら当たる。ファイルを指すと明示されているので、直下の新しい
    ファイル（`config.toml`）や拡張子の無いファイル（`Dockerfile`・`.gitignore`）も当たる。置くディレクトリも新しく作る
    リンク先は、拡張子を持つファイル（`newpkg/mod.py`）だけが当たる。拡張子の無い `settings/profile`・`orgs/example` のような
    リンクは GitHub のサイトのページを指す案内と見分けられないので、新規の候補にしない。
    """
    if link:
        base = path.rstrip("/")
        parent = posixpath.dirname(base)
        if parent == "" or parent in known.dirs:
            return True
        return not path.endswith("/") and PurePosixPath(base).suffix != ""
    return "/" in path and (path.endswith("/") or PurePosixPath(path).suffix != "")


def is_test(path: str) -> bool:
    """`tests/` の下か、`test_<名>.*`・`<名>_test.*`・`<名>.test.*`・`<名>.spec.*` の名前のファイル。"""
    p = PurePosixPath(path)
    first = p.name.split(".")[0]
    return "tests" in p.parts[:-1] or p.name.startswith("test_") or first.endswith("_test") or ".test." in p.name or ".spec." in p.name


def tests_of(path: str, known: Tracked) -> list[str]:
    """存在するファイルのテストのファイル。テストのファイル自身なら自分だけ。ディレクトリ・無いファイルは空。"""
    if path not in known.names:
        return []
    if is_test(path):
        return [path]
    names = tuple(f.format(PurePosixPath(path).stem) for f in TEST_FORMS)
    return [f for f in known.files if PurePosixPath(f).name.startswith(names) and f != path]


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


def issue_materials(
    number: int, body: str, files: Union[list[str], Tracked], designs: list[tuple[str, list[str]]], doc: Optional[Doc]
) -> dict[str, Any]:
    """1 つの課題の材料。`designs` は (設計文書のパス, その課題の「触るファイル」) の並び、`doc` はその課題の要求仕様書。

    種類と公開インタフェースは `doc` から読み、`doc` が無ければ両方 `記載なし`。候補は本文 → 要求仕様書 → 設計の順に拾う。
    要求仕様書は 1 回だけ読み、候補・種類・公開インタフェースで共有する。要求仕様書のリンク先はその保存先から解く。
    `files` は追跡されたファイルの一覧か、`gather` が収集の 1 回につき 1 回だけ作った `tracked` の結果である。
    """
    known = files if isinstance(files, Tracked) else tracked(files)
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
            exists = exists_in(path, known)
            if exists or looks_new(path, known, link):
                seen[path] = {"path": path, "exists": exists, "source": source, "section": section}
    for design, paths in designs:
        for path in paths:
            if path not in seen:
                seen[path] = {"path": path, "exists": exists_in(path, known), "source": "設計", "section": design}
    out = [{**f, "tests": tests_of(f["path"], known) if f["exists"] else []} for f in seen.values()]
    kind = issue_kind(req) if req is not None else NOT_STATED
    interface = public_interface(req) if req is not None else {"value": NOT_STATED, "cell": ""}
    return {"number": number, "kind": kind, "public_interface": interface, "files": out, "files_found": len(out)}


def design_rows(text: str, number: int) -> list[str]:
    """設計文書の「設計の結果」の表から、課題 `number` の行の触るファイルを読む。

    値はバッククォートで囲んだパスか `<パス>::<名前>` で、`::` より前だけを返す。
    """
    found: list[str] = []
    for table in _section_tables(parse(text), RESULTS_HEADING):
        for row in table.rows[1:]:
            hit = ISSUE_CELL.match(row[0].strip()) if row else None
            if hit is not None and int(hit.group(1)) == number and len(row) >= 4:
                found += (split_symbol(value)[0] for value in files_cell(row[3])[0])
    return list(dict.fromkeys(found))


def tracked_names(raw: bytes) -> list[str]:
    """`git ls-files -z` の出力を名前の並びにする。UTF-8 で読めない名前は落とし、ほかの名前の突き合わせを続ける。"""
    out: list[str] = []
    for name in raw.split(b"\0"):
        try:
            text = name.decode("utf-8")
        except UnicodeDecodeError:  # noqa: S112 外部コマンド: git の UTF-8 で読めない名前は落とし、ほかの名前を続ける
            continue
        if text:
            out.append(text)
    return out


def design_folder() -> str:
    """設計文書の保存先（保存先の表の行 `issues`）の、根からの相対パス。追跡パスとの突き合わせとディレクトリを開く処理の
    両方がここを使う。"""
    return issue_docs.folder()


def design_files(root: Path, numbers: Iterable[int], files: Iterable[str]) -> dict[int, list[tuple[str, list[str]]]]:
    """課題ごとの、設計文書（`issues/<番号の並び>/design*.md`。ディレクトリの番号のどれかが当たれば読む）と、その文書にある課題の触るファイル。読めない文書は飛ばす。

    要求仕様書の読み出し（`requirements_docs.worktree_candidates`）と同じく、worktree の根を祖先のリンクを検査しながら開き
    （`worker_paths.open_resolved`）、その記述子から `issues/` をリンクをたどらずに開く。`issues/` から根までの項目をほかの
    利用者が差し替えられないこと（`check_unshared`）を確かめてから、その記述子を起点に文書を読む（`read_bytes`）。
    根か祖先を差し替えられると、worktree の外の文書の表が材料と下書きに載るためである。`issues/` を開いて確かめるのは、課題の
    数によらず 1 回だけで、すべての課題の文書をその記述子から読む（設計書のある Issue のディレクトリは、その記述子から 1 つずつ開いて確かめる）。ディレクトリは検索権限だけで開くので、一覧を読めない
    ディレクトリの下の文書も読む。差し替えられうる `issues/` の下の文書は読まず、リンク・通常ファイルでない文書は飛ばす。
    """
    folder = design_folder()
    # 名前の番号は 1 文書に 1 回だけ読み、設計書に絞ってからパスの順に並べ、課題ごとの振り分けにも使う
    named = dict(sorted(((f, issues) for f in files if (issues := design_issues(f))), key=lambda item: item[0]))
    wanted = {n: [f for f, issues in named.items() if n in issues] for n in numbers}
    out: dict[int, list[tuple[str, list[str]]]] = {n: [] for n in wanted}
    if not any(wanted.values()):
        return out
    try:
        with worker_paths.open_resolved(Path(root)) as top, worker_paths.open_existing_subdir(top, folder) as wd:
            worker_paths.check_unshared(wd)
            texts = _designs_read(wd, sorted({rel for rels in wanted.values() for rel in rels}))
    except (worker_paths.EntryError, OSError):
        return {n: [] for n in wanted}
    for n, rels in wanted.items():
        out[n] = [(rel, paths) for rel in rels if (text := texts.get(rel)) is not None and (paths := design_rows(text, n))]
    return out


def _designs_read(wd: worker_paths.WorkDir, rels: list[str]) -> dict[str, Optional[str]]:
    """`issues/` の記述子から、設計文書の本文をパスごとに読む。

    Issue のディレクトリは 1 つにつき 1 回だけ開いて確かめ、その中の文書をすべて同じ記述子から読む。同じ設計書を N 件の Issue で
    共有しても、開き直しと祖先の検査を Issue の数だけ繰り返さない（PR 5371 の r1-5）。ディレクトリが無い・リンクなら、その中の
    文書は None。ほかの利用者が差し替えられるディレクトリは、読まずに `EntryError` を上げる（`design_files` が材料にしない）。"""
    by_dir: dict[str, list[str]] = {}
    for rel in rels:
        by_dir.setdefault(posixpath.dirname(rel).rpartition("/")[2], []).append(rel)
    texts: dict[str, Optional[str]] = {}
    for issue_dir, names in by_dir.items():
        try:
            with worker_paths.open_existing_subdir(wd, issue_dir) as sub:
                worker_paths.check_unshared(sub)
                texts.update((rel, _read_design(sub, posixpath.basename(rel))) for rel in names)
        except (FileNotFoundError, worker_paths.EntryUnsafe) as exc:
            if isinstance(exc, worker_paths.EntryUnsafe) and exc.kind not in ("symlink", "other"):
                raise
            texts.update((rel, None) for rel in names)
    return texts


def _read_design(wd: worker_paths.WorkDir, name: str) -> Optional[str]:
    """Issue のディレクトリの記述子から設計文書を UTF-8 で読む。無い・リンク・通常ファイルでない・読めない・UTF-8 でなければ None。"""
    try:
        raw = worker_paths.read_bytes(wd, name)
    except worker_paths.EntryError:  # noqa: NDF401 ファイル: 読めない設計文書は材料にしない（旧い design_files と同じ）
        return None
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:  # noqa: NDF401 ファイル: 読めない設計文書は材料にしない（旧い design_files と同じ）
        return None


def gather(root: Path, numbers: list[int], files: list[str], body_of: Callable[[int], str], docs: Mapping[int, Doc]) -> Gathered:
    """課題ごとの材料と、本文を読めなかった課題を返す。`body_of` は本文を返し、読めなければ `OSError`・`ValueError`。

    `docs` は番号ごとの要求仕様書で、無い番号は要求仕様書なしとして扱う。
    """
    items: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    known = tracked(files)
    bodies: list[tuple[int, str]] = []
    for n in numbers:
        try:
            bodies.append((n, body_of(n)))
        except (OSError, ValueError) as exc:
            gaps.append({"kind": "材料", "name": f"#{n}", "reason": f"課題の本文を読めない: {exc}"})
    # 設計文書の保存先は、本文を読めた課題の分をまとめて 1 回だけ開いて確かめる
    designs = design_files(root, (n for n, _ in bodies), files)
    for n, body in bodies:
        items.append(issue_materials(n, body, known, designs[n], docs.get(n)))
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
