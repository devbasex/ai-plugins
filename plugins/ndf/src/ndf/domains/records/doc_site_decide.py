"""Markdown の文書を、目次と図つきの HTML のページにする（純粋な関数。#6172）。

Markdown の解析と HTML への変換は markdown-it-py（CommonMark に GFM の表と打ち消し線）が行う。ここでは解析したトークンに、
見出しのアンカー（GitHub と同じ形）・相対のリンクの付け替え・mermaid の図（描いた SVG）を差し込み、ページの外側
（見出しの帯・左の固定の目次・全体の目次と前後への移動）で包む。JavaScript は使わない。
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from html import escape

from markdown_it import MarkdownIt
from markdown_it.token import Token

# 左の目次に並べる見出しの深さ
TOC_LEVELS = (2, 3)
HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")
MERMAID = "mermaid"
INDEX = "index.html"
# 付け替えない参照（スキームつきの URL・根からのパス・同じページの中のアンカー）
_ABSOLUTE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|/|#)")
_NOT_SLUG = re.compile(r"[^\w\- ]")
_MARKDOWN = MarkdownIt().enable(["table", "strikethrough"])  # 既定の設定が CommonMark

STYLE = """
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,"Segoe UI","Hiragino Sans","Noto Sans JP",sans-serif;line-height:1.7;color:#1f2328}
header.band{background:#0b3d63;color:#fff;padding:14px 24px}
header.band h1{margin:0;font-size:1.5em}
header.band .meta{font-size:.85em;opacity:.9}
header.band a{color:#cde6ff}
.kind{display:inline-block;background:#fff;color:#0b3d63;border-radius:4px;padding:0 8px;margin-right:8px;font-weight:bold}
.layout{display:flex;align-items:flex-start}
nav.toc{position:sticky;top:0;flex:0 0 260px;max-height:100vh;overflow-y:auto;padding:16px;border-right:1px solid #d0d7de;
font-size:.9em;background:#f6f8fa}
nav.toc ul{list-style:none;padding-left:0;margin:0}
nav.toc li.h3{padding-left:1em}
nav.toc a{color:#0969da;text-decoration:none}
main{flex:1;min-width:0;padding:16px 32px;max-width:1100px}
table{border-collapse:collapse;margin:1em 0;display:block;overflow-x:auto}
th,td{border:1px solid #d0d7de;padding:6px 12px;vertical-align:top}
th{background:#0b3d63;color:#fff}
tr:nth-child(even) td{background:#f6f8fa}
pre{background:#f6f8fa;padding:12px;overflow-x:auto}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.9em}
figure.diagram{margin:1em 0;overflow-x:auto}
figure.diagram svg{max-width:100%;height:auto}
.pager{display:flex;justify-content:space-between;gap:16px;border-top:1px solid #d0d7de;margin-top:32px;padding-top:12px}
@media (max-width:800px){.layout{display:block}nav.toc{position:static;max-height:none;border-right:0}}
"""


@dataclass(frozen=True)
class Heading:
    level: int
    anchor: str
    text: str


@dataclass(frozen=True)
class Body:
    """変換した本文。`title` は最初の h1 の文（無ければ空）。"""

    html: str
    title: str
    headings: tuple[Heading, ...]


@dataclass(frozen=True)
class Page:
    """1 本の文書。`path` は入力のディレクトリからの相対パス（`.md`）、`source` は SSOT のパス（リポジトリの根から）。"""

    path: str
    source: str
    body: Body

    @property
    def label(self) -> str:
        return self.body.title if self.body.title else self.path


@dataclass(frozen=True)
class Stamp:
    """どのページにも出す値。`version` はコミットなどのバージョン、`source_url` は SSOT のパスの前に付ける URL（無ければ空）。"""

    site: str
    version: str
    source_url: str


def html_path(path: str) -> str:
    """文書のパス（`.md`）→ ページのパス（`.html`）。"""
    return f"{path.removesuffix('.md')}.html"


def doc_kind(path: str) -> str:
    """見出しの帯に出す文書の種類（親のディレクトリ。入力のディレクトリの直下ならファイル名の語幹）。"""
    folder = posixpath.dirname(path)
    return folder if folder else posixpath.splitext(path)[0]


def strip_front_matter(text: str) -> str:
    """先頭の YAML の frontmatter（`---` で囲んだ行）を除いた本文。閉じていなければそのまま。"""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    return text if end is None else "".join(lines[end + 1 :])


def heading_anchor(text: str, seen: Counter[str]) -> str:
    """GitHub と同じ形の見出しのアンカー（小文字・記号を除く・空白をハイフン）。重なれば `-1`・`-2` を足す。"""
    base = _NOT_SLUG.sub("", text.strip().lower()).replace(" ", "-")
    n = seen[base]
    seen[base] += 1
    return f"{base}-{n}" if n else base


def _href_from(target: str, page: str) -> str:
    folder = posixpath.dirname(page)
    return posixpath.relpath(target, folder) if folder else target


def rewrite_link(href: str, page: str, pages: frozenset[str], prefix: str, source_url: str) -> str:
    """相対のリンクを付け替える。文書へのリンクはページの間のリンク、入力の外か文書でないファイルへのリンクは
    `source_url`（無ければそのまま）。`prefix` は入力のディレクトリのリポジトリの根からのパス（根なら空）。"""
    if not href or _ABSOLUTE.match(href):
        return href
    path, mark, fragment = href.partition("#")
    target = posixpath.normpath(posixpath.join(posixpath.dirname(page), path))
    if target in pages:
        return f"{_href_from(html_path(target), page)}{mark}{fragment}"
    in_repo = posixpath.normpath(posixpath.join(prefix, target))
    if not source_url or in_repo.startswith(".."):
        return href
    return f"{source_url.rstrip('/')}/{in_repo}{mark}{fragment}"


def _inline_text(token: Token) -> str:
    children = [] if token.children is None else token.children
    return "".join(c.content for c in children if c.type in ("text", "code_inline"))


def _relink_inline(token: Token, link: Callable[[str], str]) -> None:
    children = [] if token.children is None else token.children
    for child in children:
        href = child.attrGet("href")
        if child.type == "link_open" and isinstance(href, str):
            child.attrSet("href", link(href))


def render_body(text: str, link: Callable[[str], str], diagram: Callable[[str], str]) -> Body:
    """Markdown の本文を HTML にする。`link` は相対のリンクの付け替え、`diagram` は mermaid の図の元 → SVG。"""
    tokens = _MARKDOWN.parse(strip_front_matter(text))
    seen: Counter[str] = Counter()
    headings: list[Heading] = []
    for i, token in enumerate(tokens):
        if token.nesting == 1 and token.tag in HEADING_TAGS:
            words = _inline_text(tokens[i + 1])
            anchor = heading_anchor(words, seen)
            token.attrSet("id", anchor)
            headings.append(Heading(int(token.tag[1]), anchor, words))
        elif token.type == "inline":
            _relink_inline(token, link)
        elif token.type == "fence" and token.info.strip().partition(" ")[0] == MERMAID:
            token.type = "html_block"
            token.content = f'<figure class="diagram">{diagram(token.content)}</figure>\n'
    title = next((h.text for h in headings if h.level == 1), "")
    return Body(_MARKDOWN.renderer.render(tokens, _MARKDOWN.options, {}), title, tuple(headings))


def _toc(headings: Sequence[Heading]) -> str:
    rows = (f'<li class="h{h.level}"><a href="#{escape(h.anchor)}">{escape(h.text)}</a></li>' for h in headings if h.level in TOC_LEVELS)
    return f"<ul>{''.join(rows)}</ul>"


def _link_to(page: str, other: Page | None, label: str) -> str:
    if other is None:
        return "<span></span>"
    return f'<a href="{escape(_href_from(html_path(other.path), page))}">{label}: {escape(other.label)}</a>'


def _version_note(stamp: Stamp) -> str:
    return f" ・バージョン: {escape(stamp.version)}" if stamp.version else ""


def _page_frame(title: str, band: str, nav: str, main: str) -> str:
    return (
        '<!doctype html>\n<html lang="ja">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n<body>\n"
        f'<header class="band">{band}</header>\n<div class="layout">\n<nav class="toc">{nav}</nav>\n'
        f"<main>\n{main}</main>\n</div>\n</body>\n</html>\n"
    )


def page_html(stamp: Stamp, page: Page, prev: Page | None, nxt: Page | None) -> str:
    """1 本の文書のページ。見出しの帯（題・種類・SSOT のパスとバージョン）・左の目次・本文・前後と全体の目次への移動。"""
    index = _href_from(INDEX, page.path)
    source = escape(page.source)
    if stamp.source_url:
        source = f'<a href="{escape(stamp.source_url.rstrip("/"))}/{source}">{source}</a>'
    band = (
        f'<div class="meta"><a href="{escape(index)}">{escape(stamp.site)}</a></div>'
        f'<h1><span class="kind">{escape(doc_kind(page.path))}</span>{escape(page.label)}</h1>'
        f'<div class="meta">SSOT: {source}{_version_note(stamp)}</div>'
    )
    nav = f'<p><a href="{escape(index)}">全体の目次</a></p>{_toc(page.body.headings)}'
    pager = f'<div class="pager">{_link_to(page.path, prev, "前")}{_link_to(page.path, nxt, "次")}</div>'
    return _page_frame(f"{page.label} - {stamp.site}", band, nav, page.body.html + pager)


def index_html(stamp: Stamp, pages: Sequence[Page]) -> str:
    """全体の目次のページ。文書をディレクトリごとにパスの順で並べる。"""
    groups: dict[str, list[Page]] = {}
    for page in pages:
        groups.setdefault(posixpath.dirname(page.path), []).append(page)
    names = {folder: folder if folder else "/" for folder in groups}
    sections = []
    for folder, members in groups.items():
        rows = "".join(
            f'<li><a href="{escape(html_path(p.path))}">{escape(p.label)}</a> <code>{escape(p.path)}</code></li>' for p in members
        )
        sections.append(f'<h2 id="{escape(names[folder])}">{escape(names[folder])}</h2><ul>{rows}</ul>')
    nav = "<ul>" + "".join(f'<li><a href="#{escape(n)}">{escape(n)}</a></li>' for n in names.values()) + "</ul>"
    band = f'<h1>{escape(stamp.site)}</h1><div class="meta">文書 {len(pages)} 本{_version_note(stamp)}</div>'
    return _page_frame(stamp.site, band, nav, "".join(sections))
