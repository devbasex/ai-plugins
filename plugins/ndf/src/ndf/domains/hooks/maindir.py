"""メインディレクトリを、git を起動せずに `.git` のファイルから求める（`guards.context_limit` が使う）。

標準ライブラリだけで書く。環境が無いときのエントリポイント（システムの `python3`）も使う。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterator, Optional, Tuple

# git の設定の値の 1 文字（エスケープした文字・二重引用符・その他）
_CONFIG_CHAR = re.compile(r'\\(.)|(")|(.)')


def _repo_root(here: Path) -> Optional[Path]:
    for candidate in (here, *here.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _linked_git_dir(dot: Path) -> Optional[Path]:
    """`gitdir: <X>` のファイルが指す管理ディレクトリの実パス（`X` は `.git` を持つディレクトリから解く）。"""
    try:
        line = dot.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: .git を読めなければメインディレクトリは求められない
        return None
    if not line.startswith("gitdir:"):
        return None
    return Path(os.path.realpath(dot.parent / line[len("gitdir:") :].strip()))


def _config_value(raw: str) -> str:
    """git の設定の値を読む。エスケープを外し、二重引用符の外の `#`・`;` から後ろはコメントとして除く。"""
    out: list[str] = []
    quoted = False
    for found in _CONFIG_CHAR.finditer(raw.strip()):
        escaped, quote, char = found.groups()
        if quote:
            quoted = not quoted
            continue
        if char in ("#", ";") and not quoted:
            break
        out.append(escaped or char)
    return "".join(out).strip()


def _config_lines(text: str) -> Iterator[Tuple[str, str]]:
    """git の config の見出し以外の行を、属するセクションの見出し（最初の見出しより前は空）との組で返す。どちらも前後の空白を除く。"""
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line
        else:
            yield section, line


def _core_worktree(common: Path) -> Optional[Path]:
    """共通ディレクトリの `config` の `core.worktree` が指すディレクトリ（相対の値は共通ディレクトリから解く）。無ければ None。"""
    try:
        text = (common / "config").read_text(encoding="utf-8")
    except OSError:  # noqa: NDF401 ファイル: 設定を読めなければ core.worktree は無い
        return None
    found = None
    for section, line in _config_lines(text):
        key, has_value, value = line.partition("=")
        if section.lower() != "[core]" or not has_value or key.strip().lower() != "worktree":
            continue
        value = _config_value(value)
        found = Path(os.path.realpath(common / value)) if value else None
    return found


def main_dir_of(root: Path) -> Optional[Path]:
    """`.git` を持つ `root` のリポジトリの主 worktree の最上位。git を起動せず、ファイルを読んで求める（求められなければ None）。

    定義は `adapters.git.main_worktree_of` と同じ（git ディレクトリと共通ディレクトリが同じ worktree）。共通の git の
    ディレクトリの親はメインディレクトリとみなさず、候補の `.git` が同じ共通ディレクトリを指すときだけ返す。
    """
    dot = root / ".git"
    if dot.is_dir():
        return root
    gitdir = _linked_git_dir(dot)
    if gitdir is None:
        return None
    try:
        text = (gitdir / "commondir").read_text(encoding="utf-8")
    except FileNotFoundError:  # commondir が無いのは管理ディレクトリを外に保存するメインディレクトリ（--separate-git-dir）
        return root
    except OSError:  # noqa: NDF401 ファイル: commondir を読めなければメインディレクトリは求められない
        return None
    common = Path(os.path.realpath(gitdir / text.strip()))
    configured = _core_worktree(common) if common.name != ".git" else None  # サブモジュールなど
    candidate = configured if configured is not None else common.parent
    found = candidate / ".git"
    if found.is_dir():
        return candidate if Path(os.path.realpath(found)) == common else None
    return candidate if found.is_file() and _linked_git_dir(found) == common else None
