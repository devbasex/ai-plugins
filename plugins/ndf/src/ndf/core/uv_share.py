"""worktree の依存物の共有（#5008）: worktree を作った直後に、worktree と同じファイルシステムの uv のキャッシュで
`uv sync --frozen` を打つ。

uv はキャッシュから `.venv` へファイルをリンク（clone かハードリンク）するが、キャッシュが別のファイルシステムにあると
複写になり、worktree ごとに約 500 MB を使う。同じファイルシステムのキャッシュを使えば、2 つ目以降の worktree の `.venv` は
ほとんど空きを減らさない。

- キャッシュは、uv の既定（`uv cache dir`）が worktree と同じファイルシステムならそれを使い（利用者の uv の設定を変えない）、
  違えばメインディレクトリの `.ndf/var/uv-cache`（保存先 `uv-cache`）を `UV_CACHE_DIR` で渡す。どちらも違えば打たない
- `uv sync` の後ろへ足す引数は `.ndf/worktree.json` の `deps.uv_sync_args`（テストのコマンドと同じ extras を渡す）
- 共有の失敗は worktree の作成を止めない（結果は `failed` で、作りかけの `.venv` を消す。テストのコマンドが今と同じに作る）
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
# 失敗の理由に載せる uv sync の標準エラーの末尾の行数
ERROR_TAIL = 20
SHARE_LIMITS = "worktree.uv-share"

Run = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Shared:
    """共有の結果。`result` は `prepared`・`skipped`・`failed`。"""

    worktree: Path
    result: str
    detail: str
    cache: Optional[Path] = None
    # 警告にしない見送り（`uv.lock` が無い）
    quiet: bool = False

    def item(self) -> dict[str, Any]:
        return {"kind": "uv_share", "name": str(self.worktree), "result": self.result, "detail": self.detail}

    def warning(self) -> Optional[str]:
        if self.result == PREPARED or self.quiet:
            return None
        return f"worktree の依存物を共有できない（{self.result}）: {self.detail}"


def sync_args(cwd: Path) -> tuple[str, ...]:
    """設定 `deps.uv_sync_args` の引数（無ければ空）。形が違えば `disk_space.FloorInvalid`。"""
    got = disk_space.worktree_setting(cwd, ("deps", "uv_sync_args"), "uv_sync_args")
    return () if got is None else tuple(got)


def _dev(path: Path) -> int:
    return os.stat(disk_space.existing_parent(path)).st_dev


def choose_cache(worktree: Path, run: Run) -> tuple[Optional[Path], bool, str]:
    """使うキャッシュと、`UV_CACHE_DIR` を渡すか、選べない理由。"""
    want = _dev(worktree)
    try:
        done = run(["uv", "cache", "dir"], cwd=str(worktree), capture_output=True, text=True, check=False)
        default = Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None
    except OSError:
        default = None
    if default is not None and _dev(default) == want:
        return default, False, ""
    try:
        own = places.prepare("uv-cache", worktree)
    except (places.PlaceError, OSError) as exc:
        return None, False, f"NDF の uv のキャッシュを用意できない: {exc}"
    if _dev(own) == want:
        return own, True, ""
    return None, False, f"uv のキャッシュ（{default}・{own}）が worktree と別のファイルシステムにあり、リンクできない"


def sync_venv(worktree: Path, run: Run = subprocess.run) -> Shared:
    """worktree の根で `uv sync --frozen <設定の引数>` を、同じファイルシステムのキャッシュで打つ。"""
    if not (worktree / "uv.lock").is_file():
        return Shared(worktree, SKIPPED, "uv.lock が無い", quiet=True)
    if shutil.which("uv") is None:
        return Shared(worktree, SKIPPED, "uv が無い")
    try:
        extra = sync_args(worktree)
    except disk_space.FloorInvalid as exc:
        return Shared(worktree, FAILED, str(exc))
    cache, pass_cache, why = choose_cache(worktree, run)
    if cache is None:
        return Shared(worktree, SKIPPED, why)
    env = {k: v for k, v in os.environ.items() if k != "UV_PROJECT_ENVIRONMENT"}
    if pass_cache:
        env["UV_CACHE_DIR"] = str(cache)
    try:
        done = run(
            ["uv", "sync", "--frozen", *extra],
            cwd=str(worktree),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=limits.seconds(SHARE_LIMITS),
        )
        failed = None if done.returncode == 0 else f"uv sync が {done.returncode} で終わった: {_error_tail(done.stderr)}"
    except subprocess.TimeoutExpired:
        failed = f"uv sync が上限の {limits.seconds(SHARE_LIMITS):g} 秒を過ぎても終わらない"
    except OSError as exc:
        failed = f"uv sync を起動できない: {exc}"
    if failed is not None:
        shutil.rmtree(worktree / ".venv", ignore_errors=True)
        return Shared(worktree, FAILED, failed, cache)
    return Shared(worktree, PREPARED, f"uv のキャッシュ {cache} から .venv を作った", cache)


def _error_tail(text: str) -> str:
    """標準エラーの末尾の `ERROR_TAIL` 行。"""
    return "\n".join(text.strip().splitlines()[-ERROR_TAIL:])
