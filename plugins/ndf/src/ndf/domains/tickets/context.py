"""Redmine のチケットの読み書き（#5418）の文脈 `TicketsContext` と、それを作る `context_of`。

状態ディレクトリ・設定・メインディレクトリと、プロジェクトの設定の検査の範囲をまとめる。`read.py`・`write.py` と、パッケージの
`__init__.py` が読む。ここでは git を起動しない（検査の範囲は `.git` の中のファイルを読んで求める）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

from ndf import identity
from ndf.adapters import git_layout
from ndf.core import places, tracker


@dataclass(frozen=True)
class TicketsContext:
    """チケットの読み書きに要る値。

    - `main`: メインディレクトリ
    - `cfg`: `issues.redmine` の設定と環境変数 `REDMINE_URL`
    - `state`: `tickets/<所有者>/<リポジトリ>/`（書き込みの記録・下書き・コピーを置く。リポジトリの外）
    - `scan_roots`: 設定の検査でたどる根の並び。`upward_dirs`: 設定だけを読む作業ディレクトリから上のディレクトリの並び
    - `user_dirs`: 利用者の設定の保存先（読まない）
    - `transport`: テストが渡す httpx の転送（実際のサーバーへは接続しない）
    """

    main: Path
    cfg: tracker.RedmineConfig
    state: Path
    scan_roots: tuple[Path, ...] = ()
    upward_dirs: tuple[Path, ...] = ()
    user_dirs: tuple[Path, ...] = ()
    transport: Optional[httpx.BaseTransport] = None

    @property
    def endpoint_id(self) -> Optional[str]:
        """接続先の識別子（`REDMINE_URL` が無ければ `None`）。コピーと書き込みの記録を接続先ごとに分ける。"""
        return None if self.cfg.endpoint is None else tracker.endpoint_of(tracker.endpoint_key(self.cfg.endpoint))


def _worktree_roots(main: Path) -> list[Path]:
    """共通管理ディレクトリの `worktrees/*/gitdir` に書かれた worktree の根。読めない `gitdir` は飛ばす。"""
    layout = git_layout.layout_of(main)
    if layout is None:
        return []
    found: list[Path] = []
    admin_root = layout.common / "worktrees"
    try:
        admins = sorted(p for p in admin_root.iterdir() if p.is_dir())
    except OSError:  # worktree が無い（`worktrees/` が無い）リポジトリでは登録済みの worktree が無い
        return []
    for admin in admins:
        text = _read_gitdir_value(admin / "gitdir")
        if text:
            found.append(Path(os.path.normpath(admin / text)).parent)
    return found


def _read_gitdir_value(path: Path) -> str:
    """ファイルの本文の前後の空白を除いた値。読めなければ空文字（検査の範囲に入れない）。"""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: 読めない gitdir は検査の範囲に入れない
        return ""


def _work_root(cwd: Path) -> Path:
    """`cwd` から上へたどり、`.git`（ファイルかディレクトリ）を持つ最初のディレクトリ。無ければ `cwd`。"""
    for candidate in (cwd, *cwd.parents):
        if os.path.lexists(candidate / ".git"):
            return candidate
    return cwd


def _under_any(path: Path, roots: list[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)


def scan_roots_of(main: Path, cwd: Path) -> tuple[Path, ...]:
    """検査でたどる根: メインディレクトリ・登録済みのworktree・今のworktree（先の根の下にあるものは重ねない）。"""
    roots: list[Path] = [main]
    for extra in (*_worktree_roots(main), _work_root(cwd)):
        if not _under_any(extra, roots):
            roots.append(extra)
    return tuple(roots)


def user_config_dirs(env: Mapping[str, str]) -> tuple[Path, ...]:
    """利用者の設定の保存先（`~/.claude`・`CLAUDE_CONFIG_DIR`・`~/.codex`・`CODEX_HOME`）。"""
    home = Path(env.get("HOME") or Path.home())
    found = [home / ".claude", home / ".codex"]
    found.append(identity.claude_config_root(env))
    codex_home = env.get("_".join(("CODEX", "HOME")))
    if codex_home:
        found.append(Path(codex_home))
    return tuple(Path(os.path.realpath(p)) for p in found)


def tickets_state_dir(main: Path) -> Path:
    """`tickets/<所有者>/<リポジトリ>/`。GitHub のリモートが無ければ、リポジトリの識別のハッシュを 1 要素にする。"""
    base = places.file_path("tickets-root", main)
    repo, github = places.repo_ids(main)
    if github is not None:
        owner, _, name = github.partition("/")
        return base / owner / name
    return base / "_" / tracker.endpoint_of(repo)


def context_of(
    main: Path,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    state: Optional[Path] = None,
    transport: Optional[httpx.BaseTransport] = None,
) -> TicketsContext:
    """文脈を作る。`cwd` を省けば呼んだプロセスの作業ディレクトリ、`env` を省けば `os.environ`、`state` を省けば保存先の表から求める。"""
    env = os.environ if env is None else env
    here = (Path.cwd() if cwd is None else cwd).absolute()
    cfg = tracker.redmine_config(main, env)
    upward = (here, *here.parents)
    return TicketsContext(
        main=main,
        cfg=cfg,
        state=tickets_state_dir(main) if state is None else state,
        scan_roots=scan_roots_of(main, here),
        upward_dirs=tuple(upward),
        user_dirs=user_config_dirs(env),
        transport=transport,
    )
