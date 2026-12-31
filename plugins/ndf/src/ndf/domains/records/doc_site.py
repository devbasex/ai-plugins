"""Markdown の文書のディレクトリを、読みやすい HTML のサイトにする口（`ndf records docs html`。#6172）。

入力のディレクトリの下の `.md`（`include` の gitignore の形のパターンに合うもの。断片のディレクトリ `fragments/` の下は除く）を、
同じ相対パスの `.html` にして出力のディレクトリへ書き、全体の目次（`index.html`）を足す。CI はこの出力を GitHub Pages へ出す。

mermaid の図は、渡したコマンド（mermaid-cli の `mmdc` など）に `-i <元> -o <SVG> -I <図の id>` を足して 1 枚ずつ描き、
SVG をページへ埋め込む。JavaScript を止めても読める。コマンドを渡さなければ図の元をコードブロックのまま残す。
保存先を渡せば、描いた SVG をそこへ残し、図の元・図の id・描くコマンド（バージョンを含む）が同じ図は描かずに使い回す（#7762）。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from html import escape
from itertools import count
from pathlib import Path

import pathspec

from ndf.domains.records import doc_parts
from ndf.domains.records import doc_site_decide as ds

DEFAULT_INCLUDE = ("**/*.md",)
# 図を 1 枚描く上限（秒）。mmdc はブラウザを起動するので、数秒かかる
DIAGRAM_TIMEOUT = 180


class SiteError(Exception):
    """入力のディレクトリが無い・図を描けない。"""


@dataclass(frozen=True)
class Source:
    """変換する文書の集まり。`folder` は入力のディレクトリ、`include` は文書のパターン、`diagrams` は図の描き方。"""

    folder: Path
    include: tuple[str, ...]
    diagrams: Diagrams


def sources(src: Path, include: tuple[str, ...]) -> list[str]:
    """変換する文書（`src` からの相対パス。パスの順）。断片のディレクトリの下は文書でないので除く。"""
    spec = pathspec.GitIgnoreSpec.from_lines(include)
    found = (f.relative_to(src).as_posix() for f in src.rglob("*.md") if f.is_file())
    return sorted(p for p in found if spec.match_file(p) and doc_parts.PARTS not in p.split("/")[:-1])


def _draw(command: tuple[str, ...], page: str, code: str, ident: str) -> str:
    with tempfile.TemporaryDirectory(prefix="ndf-mermaid-") as tmp:
        source, svg = Path(tmp) / "diagram.mmd", Path(tmp) / "diagram.svg"
        source.write_text(code, encoding="utf-8")
        argv = [*command, "-i", str(source), "-o", str(svg), "-I", ident]
        try:
            done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=DIAGRAM_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SiteError(f"{page} の mermaid の図を描けない（{argv[0]}）: {exc}") from exc
        if done.returncode != 0 or not svg.is_file():
            raise SiteError(f"{page} の mermaid の図を描けない（終了コード {done.returncode}）: {done.stderr.strip()[-2000:]}")
        text = svg.read_text(encoding="utf-8")
    # `<?xml ...?>` の行は HTML の中に置けないので、<svg から後だけを埋め込む
    start = text.find("<svg")
    return text[start:] if start >= 0 else text


def _command_version(command: tuple[str, ...]) -> list[str]:
    """描くコマンドのバージョン。コマンドの中の実行ファイルとパスごとに、実体から上へたどって最初に見つかる `package.json` の中身
    （npm で入れた `mmdc` なら mermaid-cli のもの）。コマンドの文字列が同じままバージョンだけが変わったことを見分ける。"""
    contents = []
    for word in command:
        found = shutil.which(word) or (word if "/" in word else "")
        parents = Path(found).resolve().parents if found else ()
        manifest = next((d / "package.json" for d in parents if (d / "package.json").is_file()), None)
        if manifest:
            contents.append(manifest.read_text(encoding="utf-8"))
    return contents


@dataclass
class Diagrams:
    """mermaid の図の描き方と、描いた枚数・使い回した枚数。`command` は図を描くコマンド（無ければ空）、`store` は SVG の保存先（無ければ毎回描く）。"""

    command: tuple[str, ...]
    store: Path | None = None
    drawn: int = 0
    reused: int = 0

    @cached_property
    def _version(self) -> list[str]:
        return _command_version(self.command)

    def svg(self, page: str, code: str, ident: str) -> str:
        if self.store is None:
            return self._draw(page, code, ident)
        key = hashlib.sha256(json.dumps([self.command, self._version, ident, code]).encode()).hexdigest()
        saved = self.store / f"{key}.svg"
        if saved.is_file():
            self.reused += 1
            return saved.read_text(encoding="utf-8")
        text = self._draw(page, code, ident)
        self.store.mkdir(parents=True, exist_ok=True)
        saved.write_text(text, encoding="utf-8")
        return text

    def _draw(self, page: str, code: str, ident: str) -> str:
        text = _draw(self.command, page, code, ident)
        self.drawn += 1
        return text


def _diagram(diagrams: Diagrams, page: str) -> Callable[[str], str]:
    numbers = count(1)

    def draw(code: str) -> str:
        if not diagrams.command:
            return f'<pre class="mermaid-source"><code>{escape(code)}</code></pre>'
        return diagrams.svg(page, code, f"mermaid-{next(numbers)}")

    return draw


def _source_of(root: Path, path: str) -> str:
    """SSOT のパス。断片から組み立てた文書（`docs/<対象>/<文書のパス>.md`）なら断片のディレクトリ、ほかはそのファイル。"""
    parts = path.split("/")
    if len(parts) >= 3 and parts[0] == doc_parts.ROOT:
        folder = "/".join([*parts[:2], doc_parts.PARTS, *parts[2:]]).removesuffix(".md")
        if (root / folder).is_dir():
            return f"{folder}/"
    return path


def _write_page(out: Path, path: str, text: str) -> dict[str, str]:
    target = out / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return {"path": path}


def build_site(root: Path, source: Source, out: Path, stamp: ds.Stamp) -> list[dict[str, str]]:
    """`source` の文書を HTML にして `out` へ書く。書いたファイル（`out` からの相対パス）を返す。`root` はリポジトリの根で、
    SSOT のパスと、入力の外へのリンク（`stamp.source_url` の下）を根からのパスで書くために使う。"""
    if not source.folder.is_dir():
        raise SiteError(f"入力のディレクトリが無い: {source.folder}")
    src, top = source.folder.resolve(), root.resolve()
    prefix = src.relative_to(top).as_posix() if src.is_relative_to(top) else ""
    prefix = "" if prefix == "." else prefix
    paths = sources(src, source.include)
    known = frozenset(paths)
    pages = []
    for path in paths:
        body = ds.render_body(
            (src / path).read_text(encoding="utf-8"),
            lambda href, path=path: ds.rewrite_link(href, path, known, prefix, stamp.source_url),
            _diagram(source.diagrams, path),
        )
        pages.append(ds.Page(path, _source_of(root, f"{prefix}/{path}" if prefix else path), body))
    written = []
    for i, page in enumerate(pages):
        prev = pages[i - 1] if i > 0 else None
        nxt = pages[i + 1] if i + 1 < len(pages) else None
        written.append(_write_page(out, ds.html_path(page.path), ds.page_html(stamp, page, prev, nxt)))
    written.append(_write_page(out, ds.INDEX, ds.index_html(stamp, pages)))
    return written
