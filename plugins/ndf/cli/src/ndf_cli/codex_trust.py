"""Codex のプロジェクトのルートと信頼の判定（#5214）。

Codex 0.173.0 と同じ順（そのディレクトリ → ルート → Git のリポジトリ）で `[projects."<パス>"]` の `trust_level` を引く。
linked worktree は、元のリポジトリへの登録を確かめてから元のリポジトリの信頼を引く。
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any


def project_of(cwd: Path, markers: Sequence[str] = (".git",)) -> Path:
    """`cwd` から上へたどって、最初に `markers` のどれかを持つディレクトリ。無ければ `cwd`。"""
    for directory in (cwd, *cwd.parents):
        if any((directory / marker).exists() for marker in markers):
            return directory
    return cwd


def trust_map(layers: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """プロジェクトを外した層（優先の高い順）の `[projects."<パス>"]` の `trust_level` を、項目ごとに上の層を優先して重ねる。"""
    trust: dict[str, str] = {}
    for layer in reversed(layers):
        projects = layer.get("projects")
        for key, entry in projects.items() if isinstance(projects, dict) else ():
            if isinstance(entry, dict) and isinstance(entry.get("trust_level"), str):
                trust[key] = entry["trust_level"]
    return trust


def nearest_git(start: Path) -> Path | None:
    """`start` から上へたどって、最初に `.git` を持つディレクトリ。無ければ None。"""
    return next((d for d in (start, *start.parents) if (d / ".git").exists()), None)


# Git の記録のファイルを読む上限（Codex 0.173.0 の MAX_GIT_METADATA_FILE_BYTES と同じ）
_MAX_GIT_METADATA = 64 * 1024


def _git_metadata(path: Path) -> str | None:
    """Git の記録の中身（前後の空白を除く）。Codex と同じく、リンクでない通常のファイルで上限以内のときだけ読む。ほかは None。

    調べたファイルと読むファイルを同じにするため、リンクをたどらず（`O_NOFOLLOW`）、FIFO などで待たずに（`O_NONBLOCK`）開き、
    開いたファイル記述子の種別と大きさを確かめてから読む。
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:  # noqa: NDF401 ファイル: 開けない記録（リンクを含む）は、Codex と同じく、信頼を引く先を決めない扱いにする
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_GIT_METADATA:
                return None
            data = handle.read(_MAX_GIT_METADATA + 1)
    except OSError:  # noqa: NDF401 ファイル: 読めない記録は、Codex と同じく、信頼を引く先を決めない扱いにする
        return None
    text = data.strip()
    return os.fsdecode(text) if text and len(data) <= _MAX_GIT_METADATA else None


def _gitdir_of(dot_git: Path) -> Path | None:
    """`.git` のファイルの `gitdir:` が指すディレクトリ（相対ならファイルの場所から）。読めない・形が違えば None。"""
    text = _git_metadata(dot_git)
    if text is None or not text.startswith("gitdir:"):
        return None
    target = text.removeprefix("gitdir:").strip()
    return dot_git.parent / target if target else None


def _main_checkout(checkout: Path) -> Path | None:
    """linked worktree `checkout` が元のリポジトリに登録されていると確かめられれば、元のリポジトリのディレクトリ。

    Codex 0.173.0 の `resolve_root_git_project_for_trust` に倣い、worktree の記録（`worktrees/<名前>/gitdir`・`commondir`）が
    この `checkout` と共有のディレクトリを指し、元のリポジトリの `.git` が同じ共有のディレクトリであることを確かめる。
    """
    try:
        gitdir = _gitdir_of(checkout / ".git")
        if gitdir is None or not gitdir.is_dir() or gitdir.is_symlink():
            return None
        canonical = gitdir.resolve()
        if canonical.parent.name != "worktrees":
            return None
        common = canonical.parent.parent
        registered = _git_metadata(canonical / "gitdir")
        linked_common = _git_metadata(canonical / "commondir")
        if registered is None or linked_common is None:
            return None
        dot_git = canonical / registered
        if dot_git.name != ".git" or dot_git.parent.resolve() != checkout.resolve() or (canonical / linked_common).resolve() != common:
            return None
        main_root = gitdir.parent.parent.parent
        main_dot_git = main_root / ".git"
        main_git = main_dot_git if main_dot_git.is_dir() else _gitdir_of(main_dot_git)
        return main_root if main_git is not None and main_git.resolve() == common else None
    except OSError:  # noqa: NDF401 ファイル: たどれない worktree は、Codex と同じく、元のリポジトリの信頼を引かない
        return None


def git_trust_root(first: Path | None) -> Path | None:
    """信頼を引く Git のリポジトリ。ふつうのチェックアウトはそのディレクトリ、linked worktree は登録を確かめた元のリポジトリ。

    `first` は作業ディレクトリから上へたどった最初の `.git` を持つディレクトリ。`HEAD` の無い `.git` のディレクトリは飛ばして上へたどる。
    """
    candidate = first
    while candidate is not None and (candidate / ".git").is_dir() and not (candidate / ".git" / "HEAD").exists():
        candidate = nearest_git(candidate.parent) if candidate.parent != candidate else None
    if candidate is None:
        return None
    return candidate if (candidate / ".git").is_dir() else _main_checkout(candidate)


def trust_of(place: Path, trust: Mapping[str, str]) -> bool | None:
    """`place` の信頼の値。Codex と同じく、実体のパスを別名（与えられたままのパス）より先に引く。項目が無ければ None。"""
    for key in dict.fromkeys((str(place.resolve()), str(place))):
        if key in trust:
            return trust[key] == "trusted"
    return None


def trusted(directory: Path, root: Path, repo: Callable[[], Path | None], trust: Mapping[str, str]) -> bool:
    """Codex と同じ順（そのディレクトリ → ルート → Git のリポジトリ）で最初の信頼の値。`repo` は前の 2 つで決まらないときだけ呼ぶ。"""
    for place in (directory, root):
        found = trust_of(place, trust)
        if found is not None:
            return found
    git_root = repo()
    return git_root is not None and trust_of(git_root, trust) is True
