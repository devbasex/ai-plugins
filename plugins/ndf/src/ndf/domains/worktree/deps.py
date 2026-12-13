"""worktree の依存の用意（設定の `deps` セクション）。

`deps` は共有設定（`.ndf/worktree.json`）からだけ読む（個人設定の `deps` は重ねない）。手順は次の順に行う。

- `copy_from_main`: メインディレクトリの同じパスをハードリンクで複製する（できなければ実体を複製する）
- `copy_as_real`: 実体を複製する（worktree の側で書き換えるもの）
- `run`: worktree の根で `sh -c` で打つ

用意の後に、git の状態が変わっていないこと（依存物は git が無視するパスに置く）と、ハードリンクで複製したファイルが
その場で書き換えられていないこと（メインディレクトリの同じファイルも変わる）を確かめる。

用意したマーカーは worktree の `.ndf/tmp/ndf-deps`（保存先の表の行 `ndf-tmp`）に、今の HEAD と設定の中身の要約を書く。
マーカーとそのフォルダがリンクなら、たどって読み書きせずに `DepsError` にする。`if_unprepared` では
マーカーが今のものと同じなら何もしない。マーカーが別の HEAD・設定のもの（前に用意した worktree）なら、既にある複製の複製先は
そのまま使い、無い複製先の複製と `run` だけをやり直す。前の位置（`<worktree の git ディレクトリ>/ndf-deps`）の
マーカーだけがある worktree も前に用意したものとして同じに扱う（前のマーカーは有るかを見るだけで、書かず移さない）。
"""

from __future__ import annotations

import filecmp
import hashlib
import os
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ndf.adapters.git import Completed, Git
from ndf.core import places
from ndf.domains.worktree import container, ndf_settings, repo

# 設定のセクションと、その中の手順の名前（行う順）
SECTION = ndf_settings.DEPS
# 複製の手順（ハードリンクで複製する `LINK_STEP` と、実体を複製する手順）と、コマンドを打つ手順
LINK_STEP = "copy_from_main"
COPY_STEPS = (LINK_STEP, "copy_as_real")
RUN_STEP = "run"
STEPS = (*COPY_STEPS, RUN_STEP)
# マーカーのファイルの名前（保存先の表の行 `ndf-tmp` の下）
MARK = "ndf-deps"
# 失敗の後に返す出力の末尾の行数
TAIL_LINES = 20


class DepsError(Exception):
    """設定の `deps` セクションの形が違う（手順を 1 つも行わない）。"""


@dataclass
class Prepared:
    """用意の結果。`failed` は失敗した手順（成功なら空）、`log` は手順の出力と失敗の理由。"""

    steps: int = 0
    skipped: bool = False
    failed: str = ""
    log: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def tail(self) -> list[str]:
        return self.log[-TAIL_LINES:]


def safe_relative(rel: str) -> bool:
    """worktree の中を指す相対パスか（絶対パス・`..` を含む・`~` で始まるものは外を指しうる）。"""
    parts = Path(rel).parts
    return bool(rel) and not rel.startswith(("/", "~")) and ".." not in parts and rel not in (".",)


OUTSIDE = "outside"
SYMLINK = "symlink"
REAL_OUTSIDE = "real_outside"
MISSING = "file_missing"


def check_file_under(base: Path, rel: str) -> tuple[str, Optional[str]]:
    """`base` 配下の定義ファイル `rel` を検査し、`(実体の絶対パス, 問題)` を返す。問題が無ければ `None`。

    問題は見る順に `OUTSIDE`（字面が外）・`SYMLINK`・`REAL_OUTSIDE`（実体が外）・`MISSING`（ファイルが無い）。
    実体のパスは `OUTSIDE`・`SYMLINK` のときは空文字列。
    """
    if not safe_relative(rel):
        return "", OUTSIDE
    full = base / rel
    if full.is_symlink():
        return "", SYMLINK
    real = os.path.realpath(full)
    if not real.startswith(os.path.realpath(base) + os.sep):
        return real, REAL_OUTSIDE
    if not full.is_file():
        return real, MISSING
    return real, None


def read_steps(decl: Optional[ndf_settings.NdfSettings]) -> dict[str, list[str]]:
    """`deps` セクションの手順。設定・セクションが無ければ空。形が違えば `DepsError`。"""
    if decl is None or SECTION not in decl.raw:
        return {}
    section = decl.section(SECTION)
    if section is None:
        raise DepsError(f"{SECTION} が object でない")
    out: dict[str, list[str]] = {}
    for key in STEPS:
        value = section[key] if key in section else []
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise DepsError(f"{SECTION}.{key} が文字列の配列でない")
        out[key] = value
    return out


def mark_key(worktree: Git, main_dir: Path) -> str:
    """マーカーの中身: 今の HEAD と設定の中身の要約。どちらかが変わればマーカーは効かない。"""
    head = worktree.run("rev-parse", "HEAD").strip()
    shared = ndf_settings.shared_file(main_dir)
    digest = hashlib.sha256(shared.read_bytes()).hexdigest()[:16] if shared.is_file() else "none"
    return f"head={head} decl={digest}"


def mark_file(worktree: Git) -> Path:
    """マーカーのファイル（フォルダを用意する）。求められないか、保存先の途中がリンクなら `DepsError`。

    保存先は worktree の中で、ブランチの中身がリンクを置ける。たどると worktree の外のファイルを書き換えうる。
    """
    cwd = worktree.workdir()
    try:
        folder = places.resolve("ndf-tmp", cwd)
        _refuse_links(folder.parent, folder, folder / MARK)
        return places.prepare("ndf-tmp", cwd) / MARK
    except places.PlaceError as exc:
        raise DepsError(f"マーカーの保存先を用意できない: {exc}") from exc


def _has_old_mark(worktree: Git) -> bool:
    """前の位置（worktree の git ディレクトリ）のマーカーがあるか。あれば複製先は前の用意が作ったものである。"""
    return (places.git_dir(worktree.workdir()) / MARK).is_file()


def _refuse_links(*paths: Path) -> None:
    for path in paths:
        if path.is_symlink():
            raise DepsError(f"マーカーの保存先がシンボリックリンクなので書かない: {path}")


def _same_tree(src: Path, dest: Path) -> bool:
    """2 つのディレクトリの中身（名前の並びとファイルの中身）が、下の階層まで同じか。"""
    cmp = filecmp.dircmp(src, dest)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(src, dest, cmp.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(_same_tree(src / name, dest / name) for name in cmp.common_dirs)


def _same(src: Path, dest: Path) -> bool:
    if src.is_file() and dest.is_file():
        return filecmp.cmp(src, dest, shallow=False)
    return src.is_dir() and dest.is_dir() and _same_tree(src, dest)


def _outside(top: Path, dest: Path) -> bool:
    """複製先の親を実体へ解決すると worktree の外を指すか（親の symlink を通じて外へ書かない）。"""
    root = os.path.realpath(top)
    parent = os.path.realpath(dest.parent)
    return parent != root and not parent.startswith(root + os.sep)


def _same_entity(src: Path, dest: Path) -> bool:
    """複製元と複製先が同じ実体を指すか（メインディレクトリで打つと、消すと元が失われる）。"""
    if os.path.realpath(src) == os.path.realpath(dest):
        return True
    # ディレクトリはハードリンクで共有されないので、同じ実体なら同じディレクトリである（ファイルのハードリンクは複製の手段）
    return src.is_dir() and dest.is_dir() and os.path.samefile(src, dest)


def _same_link(src: Path, dest: Path) -> bool:
    """複製元と複製先がどちらも symlink で、同じ先を指すか（前の用意で複製し終えたもの）。"""
    return src.is_symlink() and dest.is_symlink() and os.readlink(src) == os.readlink(dest)


def _copy_tree(src: Path, dest: Path, link: bool) -> None:
    try:
        shutil.copytree(src, dest, symlinks=True, copy_function=os.link if link else shutil.copy2)
    except (OSError, shutil.Error):  # ハードリンクを張れない（別のファイルシステム）なら実体を複製し直す
        if not link:
            raise
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(src, dest, symlinks=True)


def _copy_file(src: Path, dest: Path, link: bool) -> None:
    if link:
        try:
            os.link(src, dest)
            return
        except OSError as exc:  # ハードリンクを張れないときは実体を複製する
            if dest.exists():
                raise exc
    shutil.copy2(src, dest, follow_symlinks=False)


def _copy(src: Path, dest: Path, link: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir() and not src.is_symlink():
        _copy_tree(src, dest, link)
    else:
        _copy_file(src, dest, link)


# 既にある複製先をそのまま使う（複製しない）ことを表す `_existing_dest` の戻り値
_KEEP_DEST = object()


def _existing_dest(src: Path, dest: Path, rel: str, kind: str, redo: bool) -> object:
    """既にある複製先の扱い。`None` は複製へ進む（実体の複製は古い複製先を消してから）、文字列は失敗の理由、`_KEEP_DEST` はそのまま使う。

    複製先そのものが symlink なら複製しない（複製はリンクをたどって、リンクが指す worktree の外のファイルへ書く）。
    複製元と同じ先を指す symlink（前の用意の複製）は、呼ぶ側の `copy_step` が先に済みとして扱う。
    """
    if dest.is_symlink():
        return f"複製先が symlink を指す（たどって書かない）: {rel}"
    if not dest.exists():
        return None
    if redo:
        return _KEEP_DEST
    if not _same(src, dest):
        return f"worktree の側で書き換えられている: {rel}"
    if kind == LINK_STEP:
        return _KEEP_DEST
    shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
    return None


def copy_step(main_dir: Path, top: Path, rel: str, kind: str, redo: bool) -> Optional[str]:
    """複製の 1 件。失敗の理由（成功なら `None`）。"""
    if not safe_relative(rel):
        return f"{rel} は worktree の外を指す"
    src, dest = main_dir / rel, top / rel
    if not src.exists():
        return f"複製元が無い: {src}"
    if _outside(top, dest):
        return f"{rel} は実体をたどると worktree の外を指す"
    if _same_link(src, dest):  # 前の用意で複製した symlink（複製は symlink を symlink のまま写す）
        return None
    if _same_entity(src, dest):
        return f"複製元と複製先が同じ実体を指す: {rel}"
    existing = _existing_dest(src, dest, rel, kind, redo)
    if existing is _KEEP_DEST:
        return None
    if isinstance(existing, str):
        return existing
    try:
        _copy(src, dest, link=kind == LINK_STEP)
    except (OSError, shutil.Error) as exc:  # 複製の失敗は手順の失敗として返す
        return f"複製できない: {rel}: {exc}"
    return None


# `run` のコマンドを打つ関数（コマンド・作業ディレクトリ）。`prepare` が環境を重ねて作る
Sh = Callable[[str, Path], Completed]


def _rewritten(top: Path, rels: list[str], since: float) -> list[str]:
    """ハードリンクで複製し、用意の中で書き換えられたファイル（先頭の `TAIL_LINES` 件）。"""
    found: list[str] = []
    for rel in rels:
        base = top / rel
        paths = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file() and not p.is_symlink()]
        found += [str(p) for p in paths if p.stat().st_nlink > 1 and p.stat().st_mtime > since]
    return found[:TAIL_LINES]


def _run_step(sh: Sh, top: Path, command: str, out: Prepared) -> bool:
    done = sh(command, top)
    out.log += (done.stdout + done.stderr).splitlines()
    return done.returncode == 0


def _do_steps(main_dir: Path, top: Path, steps: dict[str, list[str]], redo: bool, out: Prepared, sh: Sh) -> None:
    for kind in COPY_STEPS:
        for i, rel in enumerate(steps[kind]):
            why = copy_step(main_dir, top, rel, kind, redo)
            if why is not None:
                out.failed, out.log = f"{kind}[{i}] {rel}", [*out.log, why]
                return
    for i, command in enumerate(steps[RUN_STEP]):
        if not _run_step(sh, top, command, out):
            out.failed = f"{RUN_STEP}[{i}] {command}"
            return


def _verify(wt: Git, top: Path, steps: dict[str, list[str]], before: str, since: float, out: Prepared) -> None:
    rewritten = _rewritten(top, steps[LINK_STEP], since)
    if rewritten:
        out.failed = "copy_from_main の書き換え"
        out.log += ["ハードリンクで複製したファイルが用意の中で書き換えられた（メインディレクトリの同じファイルも変わった）。"
                    "書き換えるパスは copy_as_real に置く:", *rewritten]  # fmt: skip
        return
    after = wt.run("status", "--porcelain")
    if after != before:
        out.failed = "git の状態"
        out.log += [
            "用意の前後で git の状態が変わった。依存物は git が無視するパスに置く:",
            *sorted(set(after.splitlines()) - set(before.splitlines())),
        ]


def prepare(
    worktree: Path, if_unprepared: bool = False, shell: Optional[container.Shell] = None, env: Optional[Mapping[str, str]] = None
) -> Prepared:
    """依存を用意する。設定・`deps` セクションが無ければ何もしない。形が違えば `DepsError`、git の失敗は `GitError`。

    `env` は `run` のコマンドの環境へ重ねる値（`ndf run` の作業場所の `COMPOSE_PROJECT_NAME`。#5862）。

    `worktree` が worktree の下のディレクトリでも、worktree の根へ複製する。
    """
    loc = repo.locate(Git(worktree))
    worktree, main_dir = loc.top, loc.main_dir
    wt = Git(worktree)
    started = time.monotonic()
    marker, key = mark_file(wt), mark_key(wt, main_dir)
    previous = marker.read_text(encoding="utf-8").strip() if marker.is_file() else None
    if if_unprepared and previous == key:
        return Prepared(skipped=True)
    steps = read_steps(ndf_settings.load(main_dir))
    out = Prepared(steps=sum(len(v) for v in steps.values()))
    if out.steps == 0:
        return out
    redo = if_unprepared and (previous is not None or _has_old_mark(wt))
    marker.unlink(missing_ok=True)
    before, since = wt.run("status", "--porcelain"), time.time()
    shell = shell if shell is not None else container.Shell()
    _do_steps(main_dir, worktree, steps, redo, out, lambda command, top: shell.sh(command, top, env))
    if not out.failed:
        _verify(wt, worktree, steps, before, since, out)
    if not out.failed:  # `run` がフォルダを消すかリンクに替えうるので、書く直前に用意し直す
        mark_file(wt).write_text(key + "\n", encoding="utf-8")
    out.seconds = round(time.monotonic() - started, 1)
    return out


def summary(got: Prepared) -> dict[str, Any]:
    """結果の metrics。"""
    return {"steps": got.steps, "skipped": got.skipped, "seconds": got.seconds}
