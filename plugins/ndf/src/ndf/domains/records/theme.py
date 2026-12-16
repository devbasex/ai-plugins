"""テーマの文書（theme.md）を集めて読む口（#6296）。形は `contracts/domains/theme.json`、判断は `theme_decide`。

渡したパスがファイルならその 1 本を、ディレクトリなら下の theme.md をすべて読む。`.` で始まるディレクトリ（`.git` など）の
下は探さない。パスはリポジトリの根からの相対で返す。
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from ndf.adapters import markdown
from ndf.contracts import facts
from ndf.domains.records import theme_decide as td

# テーマの文書の形の表
THEME = "theme"


def shape() -> td.Form:
    return td.form(facts.rows(THEME))


def read(path: str, text: str, form: td.Form) -> td.Theme:
    """theme.md の本文 `text` を、頭書きを除いた行の見出しで読む。"""
    return td.read_theme(path, text, markdown.atx_headings("\n".join(td.lines_without_head(text))), form)


def _theme_files(target: Path, name: str) -> list[Path]:
    if target.is_file():
        return [target]
    if not target.is_dir():
        raise OSError(f"ファイルもディレクトリも無い: {target}")
    return [p for p in target.rglob(name) if p.is_file() and not any(part.startswith(".") for part in p.relative_to(target).parts[:-1])]


def _shown(root: Path, path: Path) -> str:
    resolved = path.resolve()
    return resolved.relative_to(root.resolve()).as_posix() if resolved.is_relative_to(root.resolve()) else str(path)


def check(root: Path, targets: Iterable[Path]) -> list[td.Theme]:
    """`targets` の theme.md を読み、重なった ID に先のパスを添えてパスの順に返す。読めなければ `OSError`。"""
    form = shape()
    found = {p.resolve(): p for t in targets for p in _theme_files(t, form.file)}
    return td.mark_duplicates([read(_shown(root, p), p.read_text(encoding="utf-8"), form) for p in found.values()])
