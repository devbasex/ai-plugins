"""依存物の共有: worktree の `.venv` を、同じファイルシステムの uv のキャッシュからのリンクで作る（#5008）。

uv は、キャッシュと `.venv` が別のファイルシステムにあるとリンクを張れず、ファイルを複写する（worktree ごとに約 500 MB）。
そこで worktree を作った直後に、worktree と同じファイルシステムのキャッシュを選んで `uv sync --frozen` を 1 回打つ。
キャッシュは、uv の既定の場所が同じファイルシステムならそれを使い、違えば NDF の保存先 `uv-cache` を `UV_CACHE_DIR` で渡す。
どちらも別なら共有しない。共有の失敗は worktree の作成を止めず、テストのコマンドが今と同じに `.venv` を作る。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import limits
from ndf.core import disk_space, places

PREPARED, SKIPPED, FAILED = "prepared", "skipped", "failed"
# `uv.lock` が無い（uv を使わないリポジトリ）ときの理由。警告にしない
NO_LOCK = "uv.lock が無い"
# 上限の設定（`uv sync` の時間切れの秒）
POLICY = "worktree.uv-share"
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
    """設定 `deps.uv_sync_args` の引数。無ければ空。形が違えば `disk_space.FloorInvalid`。"""
    value = disk_space.worktree_setting(cwd, ("deps", "uv_sync_args"), "uv_sync_args")
    return () if value is None else tuple(value)


def _same_fs(worktree_dev: int, path: Path) -> bool:
    try:
        return disk_space.device(path)[1] == worktree_dev
    except OSError:  # noqa: NDF401 ファイル: 読めないキャッシュの場所は別のファイルシステムとみなし、次の候補へ進む
        return False


def _default_cache(worktree: Path, run: Run) -> Optional[Path]:
    """`uv cache dir` の出力のパス。打てない・失敗・空なら None。"""
    try:
        done = run(["uv", "cache", "dir"], cwd=worktree, capture_output=True, text=True, timeout=limits.value(POLICY, "seconds"))
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: uv の既定のキャッシュを求められなければ NDF の保存先を試す
        return None
    out = done.stdout.strip()
    return Path(out) if done.returncode == 0 and out else None


def choose_cache(worktree: Path, run: Run) -> tuple[Optional[Path], bool, str]:
    """使うキャッシュと、`UV_CACHE_DIR` を渡すか、選べない理由。

    uv の既定のキャッシュが worktree と同じファイルシステムなら（そのパス, False, ""）。違えば NDF の保存先 `uv-cache` が
    同じファイルシステムのとき（そのパス, True, ""）。どちらも違うか、保存先を用意できなければ（None, False, 理由）。
    """
    try:
        wt_dev = disk_space.device(worktree)[1]
    except OSError as exc:
        return None, False, f"{worktree} のファイルシステムを読めない: {exc.strerror or type(exc).__name__}"
    default = _default_cache(worktree, run)
    if default is not None and _same_fs(wt_dev, default):
        return default, False, ""
    try:
        ours = places.resolve("uv-cache", worktree)
        if not _same_fs(wt_dev, ours):
            return None, False, f"uv のキャッシュも NDF の保存先 {ours} も worktree と別のファイルシステムにあり、リンクを張れない"
        return places.prepare("uv-cache", worktree), True, ""
    except places.PlaceError as exc:
        return None, False, f"キャッシュの保存先を用意できない: {exc.detail}"


def _stderr_tail(text: str) -> str:
    """標準エラーの末尾（行数は上限の設定 `worktree.uv-share` の `count`）。"""
    return "\n".join(text.rstrip().splitlines()[-limits.value(POLICY, "count") :])


def _fail_cleaning(worktree: Path, detail: str, cache: Optional[Path] = None) -> Shared:
    """作りかけの `.venv` を消して失敗の結果を返す（呼ぶのは、この呼び出しの前に `.venv` が無かったとき）。"""
    shutil.rmtree(worktree / ".venv", ignore_errors=True)
    return Shared(FAILED, detail, cache, worktree)


def share_deps(worktree: Path, run: Run = subprocess.run) -> Shared:
    """worktree の根で `uv sync --frozen` を、同じファイルシステムのキャッシュで打つ。

    作ったばかりの worktree に 1 回だけ打つ。`.venv` が既にあれば触れずに `SKIPPED` を返す。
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
    cache, pass_env, reason = choose_cache(worktree, run)
    if cache is None:
        return Shared(SKIPPED, reason, None, worktree)
    env = {k: v for k, v in os.environ.items() if k != "UV_PROJECT_ENVIRONMENT"}
    if pass_env:
        env["UV_CACHE_DIR"] = str(cache)
    seconds = limits.value(POLICY, "seconds")
    try:
        done = run(["uv", "sync", "--frozen", *args], cwd=worktree, env=env, capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return _fail_cleaning(worktree, f"uv sync が {seconds:g} 秒で終わらなかった", cache)
    except OSError as exc:
        return _fail_cleaning(worktree, f"uv sync を起動できない: {exc.strerror or type(exc).__name__}", cache)
    if done.returncode != 0:
        return _fail_cleaning(worktree, f"uv sync が終了コード {done.returncode} で終わった: {_stderr_tail(done.stderr)}", cache)
    return Shared(PREPARED, f"キャッシュ {cache} からリンクで作った", cache, worktree)
