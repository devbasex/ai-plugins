"""依存物の共有: worktree の `.venv` を、同じファイルシステムの uv のキャッシュからのリンクで作る（#5008）。

uv は、キャッシュと `.venv` が別のファイルシステムにあるとリンクを張れず、ファイルを複写する（worktree ごとに約 500 MB）。
そこで worktree を作った直後に、worktree と同じファイルシステムのキャッシュを選んで `uv sync --frozen` を 1 回打つ。
キャッシュは、uv の既定の場所が同じファイルシステムならそれを使い、違えば NDF の保存先 `uv-cache` を `UV_CACHE_DIR` で渡す。
どちらも別なら共有しない。共有の失敗は worktree の作成を止めず、テストのコマンドが今と同じに `.venv` を作る。

worktree の中身（PR の head のことがある）を評価する前の準備なので、ビルドを起動しない（`--no-build`・`--no-install-local`）。
入れるのはロックファイルにある公開済みの wheel だけで、プロジェクト自身と手元のパスの依存はテストのコマンドが入れる。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import limits
from ndf.core import disk_space, places

PREPARED, SKIPPED, FAILED = "prepared", "skipped", "failed"
# `uv.lock` が無い（uv を使わないリポジトリ）ときの理由。警告にしない
NO_LOCK = "uv.lock が無い"
# 上限の設定（照会と同期に合わせて当てる秒）
POLICY = "worktree.uv-share"
# ビルドを起動しない指定。worktree の中身のビルド処理（プロジェクト自身・手元のパスの依存・sdist）を、準備の段階で動かさない
NO_BUILD = ("--no-build", "--no-install-local")
Run = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Shared:
    """共有の結果。`result` は `PREPARED`・`SKIPPED`・`FAILED`、`detail` は利用者が読む理由、`cache` は使ったキャッシュ。"""

    result: str
    detail: str
    cache: Optional[Path] = None
    worktree: Optional[Path] = None

    def item(self) -> dict[str, Any]:
        """結果 JSON の `items` の `kind: uv_share`。"""
        return {
            "kind": "uv_share",
            "name": "" if self.worktree is None else str(self.worktree),
            "result": self.result,
            "detail": self.detail,
        }

    def warning(self) -> Optional[str]:
        """警告の文。用意した・`uv.lock` が無いときは None。"""
        if self.result == FAILED:
            return f"依存物の共有に失敗した（テストのコマンドが .venv を作る）: {self.detail}"
        if self.result == SKIPPED and self.detail != NO_LOCK:
            return f"依存物の共有を行わなかった: {self.detail}"
        return None


def sync_args(cwd: Path) -> tuple[str, ...]:
    """設定 `deps.uv_sync_args` の引数（extras と groups の選択だけ）。無ければ空。形が違えば `disk_space.FloorInvalid`。"""
    value = disk_space.worktree_setting(cwd, ("deps", "uv_sync_args"), "uv_sync_args")
    return () if value is None else tuple(value)


def _same_fs(worktree_dev: int, path: Path) -> bool:
    try:
        return disk_space.device(path)[1] == worktree_dev
    except OSError:  # noqa: NDF401 ファイル: 読めないキャッシュの場所は別のファイルシステムとみなし、次の候補へ進む
        return False


def _left(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _default_cache(worktree: Path, run: Run, deadline: float) -> Optional[Path]:
    """`uv cache dir` の出力のパス。打てない・失敗・空・時間切れなら None。"""
    try:
        done = run(["uv", "cache", "dir"], cwd=worktree, capture_output=True, text=True, timeout=_left(deadline))
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: uv の既定のキャッシュを求められなければ NDF の保存先を試す
        return None
    out = done.stdout.strip()
    return Path(out) if done.returncode == 0 and out else None


def choose_cache(worktree: Path, run: Run, deadline: Optional[float] = None) -> tuple[Optional[Path], bool, str]:
    """使うキャッシュと、`UV_CACHE_DIR` を渡すか、選べない理由。

    uv の既定のキャッシュが worktree と同じファイルシステムなら（そのパス, False, ""）。違えば NDF の保存先 `uv-cache` が
    同じファイルシステムのとき（そのパス, True, ""）。どちらも違うか、保存先を用意できなければ（None, False, 理由）。
    `deadline`（`time.monotonic()` の値）は共有の全体の期限で、無ければ今から上限の設定の秒。
    保存先は前のバージョンの記録の移し替えをせずに求め、作る（キャッシュは記録を読み書きしない）。
    """
    if deadline is None:
        deadline = time.monotonic() + limits.value(POLICY, "seconds")
    try:
        wt_dev = disk_space.device(worktree)[1]
    except OSError as exc:
        return None, False, f"{worktree} のファイルシステムを読めない: {exc.strerror or type(exc).__name__}"
    default = _default_cache(worktree, run, deadline)
    if default is not None and _same_fs(wt_dev, default):
        return default, False, ""
    try:
        ours = places.resolve("uv-cache", worktree, migrate=False)
        if not _same_fs(wt_dev, ours):
            return None, False, f"uv のキャッシュも NDF の保存先 {ours} も worktree と別のファイルシステムにあり、リンクを張れない"
        return places.prepare("uv-cache", worktree, migrate=False), True, ""
    except places.PlaceError as exc:
        return None, False, f"キャッシュの保存先を用意できない: {exc.detail}"


def _package_entries(venv: Path) -> list[Path]:
    """`.venv` の site-packages の直下で、入ったパッケージの項目。uv が作るもの（`*.dist-info`・`*.pth`・`_virtualenv*`）は除く。"""
    sites = [*sorted(venv.glob("lib/python*/site-packages")), venv / "Lib" / "site-packages"]
    return [
        top
        for site in sites
        if site.is_dir()
        for top in sorted(site.iterdir())
        if not (top.name.endswith((".dist-info", ".pth")) or top.name.startswith("_virtualenv") or top.name == "__pycache__")
    ]


def _installed_file(venv: Path) -> Optional[Path]:
    """`.venv` に入ったパッケージのファイルを 1 つ。無ければ None。"""
    for top in _package_entries(venv):
        candidates = [top] if top.is_symlink() or not top.is_dir() else sorted(top.rglob("*"))
        found = next((c for c in candidates if "__pycache__" not in c.parts and (c.is_symlink() or c.is_file())), None)
        if found is not None:
            return found
    return None


def linked(venv: Path) -> bool:
    """`.venv` のファイルがキャッシュからのリンク（ハードリンクかシンボリックリンク）か。入ったファイルが無ければ真。

    uv の `link-mode` は利用者の設定（`UV_LINK_MODE`・uv の設定ファイル）に従うので、複写で入ったかを結果から確かめる。
    macOS の既定はコピーオンライトの複製（`clone`）で、リンク数では複写と見分けられないので真とみなす。
    """
    found = _installed_file(venv)
    if found is None or found.is_symlink() or found.stat().st_nlink > 1:
        return True
    return sys.platform == "darwin"


def _venv_id(path: Path) -> Optional[tuple[int, int]]:
    try:
        st = path.lstat()
    except OSError:  # noqa: NDF401 ファイル: 無い・読めない `.venv` は、この呼び出しが作ったものと確かめられない
        return None
    return st.st_dev, st.st_ino


def _fail_cleaning(worktree: Path, detail: str, made: tuple[int, int], cache: Optional[Path] = None) -> Shared:
    """この呼び出しが作った `.venv`（装置番号と inode が `made` のまま）だけを消し、失敗の結果を返す。"""
    venv = worktree / ".venv"
    if not venv.is_symlink() and _venv_id(venv) == made:
        shutil.rmtree(venv, ignore_errors=True)
    return Shared(FAILED, detail, cache, worktree)


def share_deps(worktree: Path, run: Run = subprocess.run) -> Shared:
    """worktree の根で `uv sync --frozen` を、同じファイルシステムのキャッシュで打つ。

    作ったばかりの worktree に 1 回だけ打つ。`.venv` が既にあれば触れずに `SKIPPED` を返す。
    `.venv` は打つ前にこの呼び出しが空で作り、失敗のときはそれと同じディレクトリのときだけ消す。
    """
    if not (worktree / "uv.lock").is_file():
        return Shared(SKIPPED, NO_LOCK, None, worktree)
    if shutil.which("uv") is None:
        return Shared(SKIPPED, "uv が見つからない", None, worktree)
    if (worktree / ".venv").exists():
        return Shared(SKIPPED, ".venv が既にある", None, worktree)
    try:
        args = sync_args(worktree)
    except disk_space.FloorInvalid as exc:
        return Shared(FAILED, str(exc), None, worktree)
    seconds = limits.value(POLICY, "seconds")
    deadline = time.monotonic() + seconds
    cache, pass_env, reason = choose_cache(worktree, run, deadline)
    if cache is None:
        return Shared(SKIPPED, reason, None, worktree)
    venv = worktree / ".venv"
    try:
        venv.mkdir()
    except FileExistsError:
        return Shared(SKIPPED, ".venv が既にある", None, worktree)
    except OSError as exc:
        return Shared(FAILED, f".venv を作れない: {exc.strerror or type(exc).__name__}", cache, worktree)
    made = _venv_id(venv)
    if made is None:
        return Shared(FAILED, ".venv を作った後に読めない", cache, worktree)
    return _sync(worktree, run, args, (cache, pass_env), (made, deadline))


def _sync(worktree: Path, run: Run, args: tuple[str, ...], chosen: tuple[Path, bool], owned: tuple[tuple[int, int], float]) -> Shared:
    """`uv sync` を打ち、結果を `Shared` にする。`chosen` は（キャッシュ, `UV_CACHE_DIR` を渡すか）、`owned` は（作った `.venv` の装置番号と inode, 期限）。

    同期先は `--project` で worktree に固定し、`UV_PROJECT_ENVIRONMENT` を外して `<worktree>/.venv` にする。
    """
    (cache, pass_env), (made, deadline) = chosen, owned
    venv = worktree / ".venv"
    env = {k: v for k, v in os.environ.items() if k != "UV_PROJECT_ENVIRONMENT"}
    if pass_env:
        env["UV_CACHE_DIR"] = str(cache)
    cmd = ["uv", "sync", "--frozen", "--project", str(worktree), *NO_BUILD, *args]
    shown = " ".join(cmd)
    seconds = limits.value(POLICY, "seconds")
    try:
        # 標準エラーは読まない。uv は入力の URL（認証情報を含みうる）をエラーに再掲するため、結果と警告に載せない
        done = run(cmd, cwd=worktree, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_left(deadline))
    except subprocess.TimeoutExpired:
        return _fail_cleaning(worktree, f"依存物の共有が {seconds:g} 秒で終わらなかった", made, cache)
    except OSError as exc:
        return _fail_cleaning(worktree, f"uv sync を起動できない: {exc.strerror or type(exc).__name__}", made, cache)
    if done.returncode != 0:
        detail = f"{shown} が終了コード {done.returncode} で終わった（原因は worktree の根で同じコマンドを打って確かめる）"
        return _fail_cleaning(worktree, detail, made, cache)
    if not linked(venv):
        return Shared(
            SKIPPED,
            f"入ったファイルのリンク数が 1 で、キャッシュ {cache} と共有していない（uv の link-mode が copy か clone。.venv はそのまま使える）",
            cache,
            worktree,
        )
    return Shared(PREPARED, f"キャッシュ {cache} からリンクで作った", cache, worktree)
