"""文書の巡回（`doc_patrol_run`。#7224）が読む目次と、AI を呼ばずに見つける食い違い。

目次は利用者向けの文書の一覧を持つ JSON で、形は `contracts/schemas/doc-catalog.schema.json` が決める。1 つの目次に複数のリポジトリの行を
持てるので、ここでは見ているリポジトリの行だけを扱う。外部の資料の行（`external`）は扱わない。

| 見つけるもの | 直す所 |
| --- | --- |
| 目次にあるのに無い文書・目次に載っていない文書（目次の `include` に当たるもの） | 目次 |
| 文書の切れたリンクと画像（リポジトリの中を相対のパスで指すもの） | 文書 |

断片から組み立てる文書と用語集の文書（`records.assembled.paths_at`）は、追跡していなくてもあるとみなす（#7424）。

文書の説明するコード（行の `covers`）が文書より後に大きく変わったかも測る（`stale_lines`）。変わっても文書が合っていることは多いので、
食い違いとはせず、AI に読ませる手がかりにする。
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Collection, Iterable, Sequence
from typing import Any, NamedTuple
from urllib.parse import unquote

from markdown_it import MarkdownIt

from ndf import contracts
from ndf.adapters.git import Git
from ndf.domains.release.record_decide import glob_matches
from ndf.domains.run import debt

SCHEMA = contracts.schema_path("doc-catalog")
# 調べないリンク: URL・ページの中の見出し・`/` で始まるもの（画面の URL のことがあり、リポジトリのファイルと決められない）
_NOT_FILE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|/|#|$)")
_LINK_ATTRS = {"link_open": "href", "image": "src"}


class Document(NamedTuple):
    """目次の行のうち、見ているリポジトリの文書。"""

    title: str
    summary: str
    path: str
    covers: tuple[str, ...]


class Catalog(NamedTuple):
    """目次。`documents` と `include` は見ているリポジトリの分だけ。`shown` は人に見せる目次の場所。"""

    repository: str
    path: str
    documents: tuple[Document, ...]
    include: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]

    @property
    def shown(self) -> str:
        return f"{self.repository} の {self.path}"

    def holds(self, path: str) -> bool:
        """`path` が、目次に載っているか、載せる範囲に当たる文書か。"""
        return any(d.path == path for d in self.documents) or self.included(path)

    def included(self, path: str) -> bool:
        """`path` が目次に載せる範囲（`include`）に当たるか。"""
        return any(_any_glob(paths, path) and not _any_glob(exclude, path) for paths, exclude in self.include)


class Finding(NamedTuple):
    """直す所 1 つ。`what` は受け入れ条件の 1 行、`ground` は根拠、`in_catalog` は直すのが目次か。"""

    what: str
    ground: str
    in_catalog: bool = False


def _any_glob(patterns: Iterable[str], path: str) -> bool:
    return any(glob_matches(pattern, path) for pattern in patterns)


def read_catalog(text: str, repository: str, path: str, repo: str) -> Catalog:
    """目次の本文 `text` から、リポジトリ `repo` の分を読む。`repository`・`path` は目次のある所。形の誤りは `ContractError`。"""
    raw = json.loads(text)
    contracts.require_schema(raw, SCHEMA, contracts.ContractError, path)

    def own(repository: str = repository, **_row: Any) -> bool:
        return repository.lower() == repo.lower()

    documents = tuple(
        Document(row["title"], row["summary"], row["path"], tuple(row["covers"]) if "covers" in row else ())
        for row in raw["documents"]
        if "external" not in row and own(**row)
    )
    include = tuple(
        (tuple(row["paths"]), tuple(row["exclude"]) if "exclude" in row else ())
        for row in (raw["include"] if "include" in raw else [])
        if own(**row)
    )
    return Catalog(repository, path, documents, include)


def catalog_findings(catalog: Catalog, files: Sequence[str], built: Collection[str]) -> list[Finding]:
    """目次と、リポジトリの追跡ファイル `files`・組み立てる文書 `built` の食い違い。"""
    present, listed = {*files, *built}, {d.path for d in catalog.documents}
    missing = [
        Finding(
            f"目次の「{d.title}」の行が、今ある文書を指すか、消えている（`{d.path}` が無い）",
            f"目次の「{d.title}」が指す `{d.path}` が無い",
            True,
        )
        for d in catalog.documents
        if d.path not in present
    ]
    unlisted = [
        Finding(
            f"`{path}` が目次に載っているか、目次の `include` の `exclude` で外れている",
            f"`{path}` は目次の `include` に当たるが、目次に行が無い",
            True,
        )
        for path in files
        if path not in listed and catalog.included(path)
    ]
    return missing + unlisted


def broken_links(text: str, path: str, places: Collection[str]) -> list[str]:
    """文書 `path` の本文 `text` のリンクと画像のうち、`places`（ファイルとディレクトリ）に無いものを指すリンク先（書いたまま。重複なし）。
    リポジトリの外へ出る相対のリンク（GitHub の Issue の画面など）は調べない。"""
    out = []
    for token in (child for block in MarkdownIt().parse(text) for child in (block.children or ())):  # noqa: NDF501 ファイル: 子の無い token は None を持つ
        href = str(token.attrGet(_LINK_ATTRS[token.type])) if token.type in _LINK_ATTRS else ""
        if _NOT_FILE.match(href):
            continue
        inside = unquote(re.split(r"[?#]", href, maxsplit=1)[0])
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), inside))
        if inside and not target.startswith("..") and target not in places:
            out.append(href)
    return list(dict.fromkeys(out))


def link_findings(repo_git: Git, head: str, catalog: Catalog, files: Sequence[str], built: Collection[str]) -> list[Finding]:
    """目次の文書の切れたリンク。組み立てる文書 `built` は、追跡していなくてもあるとみなす。本文は 1 回の git でまとめて読む。"""
    tracked = set(files)
    paths = [d.path for d in catalog.documents if d.path in tracked and d.path.lower().endswith(".md")]
    present = {*tracked, *built}
    places = {".", *present, *(folder for f in present for folder in _folders(f))}
    out = []
    for path, blob in zip(paths, repo_git.blobs(*(f"{head}:{p}" for p in paths)), strict=True):
        text = "" if blob is None else blob.decode("utf-8", errors="replace")
        out += [
            Finding(f"`{path}` のリンク `{href}` が、今ある所を指している", f"`{path}` のリンク `{href}` の指す所が無い")
            for href in broken_links(text, path, places)
        ]
    return out


def _folders(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


def stale_lines(repo_git: Git, head: str, document: Document) -> int:
    """文書を最後に直したコミットから `head` までに、文書の説明するコードが変わった行数（追加と削除の和）。`covers` が無いか文書が無ければ 0。"""
    if not document.covers:
        return 0
    written = repo_git.run("log", "-1", "--format=%H", head, "--", f":(literal){document.path}").strip()
    if not written:
        return 0
    return sum(plus + minus for plus, minus in debt.numstat(repo_git, written, head, "--", *(f":(glob){c}" for c in document.covers)))
