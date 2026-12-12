"""依存物の共有: worktree の `.venv` を、同じファイルシステムの uv のキャッシュからのリンクで作る（#5008）。

uv は、キャッシュと `.venv` が別のファイルシステムにあるとリンクを張れず、ファイルを複写する（worktree ごとに約 500 MB）。
そこで worktree を作った直後に、worktree と同じファイルシステムのキャッシュを選んで `uv sync --frozen` を 1 回打つ。
キャッシュは、uv の既定の場所が同じファイルシステムならそれを使い、違えば NDF の保存先 `uv-cache` を `UV_CACHE_DIR` で渡す。
どちらも別なら共有しない。共有の失敗は worktree の作成を止めず、テストのコマンドが今と同じに `.venv` を作る。

worktree の中身（PR の head のことがある）を評価する前の準備なので、ビルドを起動しない（`--no-build`・`--no-install-local`）。
入れるのはロックファイルにある公開済みの wheel だけで、プロジェクト自身と手元のパスの依存はテストのコマンドが入れる。
Python も worktree の中身に選ばせない。`.python-version` はバージョンの指定のときだけ `--python` で渡し、パスなどは見送る。
Python の取得（取得元は worktree の uv の設定で変えられる）も止める（`--no-python-downloads`）。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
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
# Python を worktree の中身に選ばせない指定。取得元（`python-install-mirror`）は worktree の uv の設定で変えられる
NO_PYTHON_DOWNLOADS = "--no-python-downloads"
# `.python-version` のうち、バージョンの指定（uv の実装名を付けてよい）だけを受ける。パス・実行ファイルの名前（`python3` など）は受けない
_VERSION = re.compile(r"(?:(?:cpython|pypy|graalpy)[@-]?)?\d+(?:\.\d+){0,2}(?:(?:a|b|rc)\d+)?t?")
Run = Callable[..., subprocess.CompletedProcess[str]]


class Expired(Exception):
    """共有の時間の上限を、キャッシュの照会で使い切った。"""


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
    """`uv cache dir` の出力のパス。打てない・失敗・空なら None。時間の上限を使い切れば `Expired`。"""
    try:
        done = run(["uv", "cache", "dir"], cwd=worktree, capture_output=True, text=True, timeout=_left(deadline))
    except subprocess.TimeoutExpired as exc:
        raise Expired from exc
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: uv の既定のキャッシュを求められなければ NDF の保存先を試す
        return None
    if _left(deadline) <= 0:
        raise Expired
    out = done.stdout.strip()
    return Path(out) if done.returncode == 0 and out else None


def choose_cache(worktree: Path, run: Run, deadline: Optional[float] = None) -> tuple[Optional[Path], bool, str]:
    """使うキャッシュと、`UV_CACHE_DIR` を渡すか、選べない理由。

    uv の既定のキャッシュが worktree と同じファイルシステムなら（そのパス, False, ""）。違えば NDF の保存先 `uv-cache` が
    同じファイルシステムのとき（そのパス, True, ""）。どちらも違うか、保存先を用意できなければ（None, False, 理由）。
    `deadline`（`time.monotonic()` の値）は共有の全体の期限で、無ければ今から上限の設定の秒。照会で使い切れば `Expired`。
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
    """`.venv` に入ったパッケージのファイルを 1 つ。最初に見つけた時点で探索をやめる。無ければ None。"""
    for top in _package_entries(venv):
        candidates = iter([top]) if top.is_symlink() or not top.is_dir() else top.rglob("*")
        found = next((c for c in candidates if "__pycache__" not in c.parts and (c.is_symlink() or c.is_file())), None)
        if found is not None:
            return found
    return None


def _config_link_mode(path: Path, table: tuple[str, ...]) -> Optional[str]:
    try:
        data: Any = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):  # noqa: NDF401 ファイル: 無い・読めない設定は link-mode を決めない
        return None
    for key in table:
        data = data.get(key) if isinstance(data, dict) else None
    value = data.get("link-mode") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def link_mode(worktree: Path) -> str:
    """uv が使う `link-mode`。環境変数・worktree の `uv.toml`・利用者の設定・システムの設定の順で、無ければ uv の既定。

    `pyproject.toml` の `[tool.uv]` は読まない。そこで `copy` を選んだときは既定（`clone`）とみなし、共有は確かめられない扱いになる。
    """
    if os.environ.get("UV_LINK_MODE"):
        return os.environ["UV_LINK_MODE"]
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    sources = (
        (worktree / "uv.toml", ()),
        (config_home / "uv" / "uv.toml", ()),
        (Path("/etc/uv/uv.toml"), ()),
    )
    for path, table in sources:
        mode = _config_link_mode(path, table)
        if mode is not None:
            return mode
    return "hardlink" if sys.platform == "win32" else "clone"


def linked(venv: Path, mode: str) -> Optional[bool]:
    """`.venv` のファイルがキャッシュと共有しているか。確かめられなければ None。

    ハードリンク・シンボリックリンクなら真（入ったファイルが無いときも真）。`mode` が `copy` なら偽。
    リンク数が 1 のとき、`hardlink`・`symlink` なら uv が複写に切り替えたので偽、`clone`（コピーオンライトの複製）は
    リンク数では複写と見分けられないので None。
    """
    found = _installed_file(venv)
    if found is None or found.is_symlink() or found.stat().st_nlink > 1:
        return True
    if mode in ("copy", "hardlink", "symlink"):
        return False
    return None


def python_request(worktree: Path) -> tuple[Optional[str], str]:
    """`uv sync` に `--python` で渡すバージョンの指定と、見送る理由。

    利用者が `UV_PYTHON` で選んでいれば、uv はそれを `.python-version` より先に使うので何も渡さない。
    `.python-version` が無い・空なら何も渡さない（uv は `requires-python` から選ぶ）。
    バージョンの指定でない（パス・実行ファイルの名前・シンボリックリンク）なら、指定を返さず理由を返す。
    """
    if os.environ.get("UV_PYTHON"):
        return None, ""
    path = worktree / ".python-version"
    if not path.exists() and not path.is_symlink():
        return None, ""
    refused = ".python-version がバージョンの指定でないため、worktree の中身が選ぶ Python を準備で起動しない"
    if path.is_symlink() or not path.is_file():
        return None, refused
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None, refused
    first = next((line.strip() for line in lines if line.strip() and not line.strip().startswith("#")), None)
    if first is None:
        return None, ""
    return (first, "") if _VERSION.fullmatch(first) else (None, refused)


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


def _before_query(worktree: Path) -> tuple[Optional[Shared], tuple[str, ...]]:
    """キャッシュを照会する前の確かめ。打たないなら（その結果, ()）、打つなら（None, 足す引数）。"""
    if not (worktree / "uv.lock").is_file():
        return Shared(SKIPPED, NO_LOCK, None, worktree), ()
    if shutil.which("uv") is None:
        return Shared(SKIPPED, "uv が見つからない", None, worktree), ()
    if (worktree / ".venv").exists():
        return Shared(SKIPPED, ".venv が既にある", None, worktree), ()
    try:
        args = sync_args(worktree)
    except disk_space.FloorInvalid as exc:
        return Shared(FAILED, str(exc), None, worktree), ()
    python, refused = python_request(worktree)
    if refused:
        return Shared(SKIPPED, refused, None, worktree), ()
    return None, args if python is None else ("--python", python, *args)


def share_deps(worktree: Path, run: Run = subprocess.run) -> Shared:
    """worktree の根で `uv sync --frozen` を、同じファイルシステムのキャッシュで打つ。

    作ったばかりの worktree に 1 回だけ打つ。`.venv` が既にあれば触れずに `SKIPPED` を返す。
    `.venv` は打つ前にこの呼び出しが空で作り、失敗のときはそれと同じディレクトリのときだけ消す。
    """
    stopped, args = _before_query(worktree)
    if stopped is not None:
        return stopped
    seconds = limits.value(POLICY, "seconds")
    deadline = time.monotonic() + seconds
    try:
        cache, pass_env, reason = choose_cache(worktree, run, deadline)
    except Expired:
        return Shared(SKIPPED, f"uv のキャッシュの照会で時間の上限 {seconds:g} 秒を使い切った", None, worktree)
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

    同期先は `--project` で worktree に固定し、環境は `UV_PROJECT_ENVIRONMENT` に作った `.venv` の絶対パスを渡して固定する
    （worktree が上位のワークスペースの中にあっても、上位の `.venv` を書き換えない）。同期先を変える環境変数は引き継がない。
    """
    (cache, pass_env), (made, deadline) = chosen, owned
    venv = worktree / ".venv"
    # 同期先を変える環境変数は引き継がない。同期先は引数と `UV_PROJECT_ENVIRONMENT`（作った `.venv` の絶対パス）で固定する
    dropped = {"UV_PROJECT_ENVIRONMENT", "UV_PROJECT", "UV_WORKING_DIR", "VIRTUAL_ENV", "UV_DRY_RUN"}
    env = {k: v for k, v in os.environ.items() if k not in dropped}
    env["UV_PROJECT_ENVIRONMENT"] = str(venv.absolute())
    if pass_env:
        env["UV_CACHE_DIR"] = str(cache)
    cmd = ["uv", "sync", "--frozen", "--project", str(worktree), *NO_BUILD, NO_PYTHON_DOWNLOADS, *args]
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
    mode = link_mode(worktree)
    shared = linked(venv, mode)
    if shared is False:
        return Shared(
            SKIPPED,
            f"uv がファイルを複写で入れ、キャッシュ {cache} と共有していない（uv の link-mode は {mode}。.venv はそのまま使える）",
            cache,
            worktree,
        )
    if shared is None:
        return Shared(
            PREPARED,
            f"キャッシュ {cache} から link-mode {mode} で作った（コピーオンライトの共有はリンク数で確かめられない）",
            cache,
            worktree,
        )
    return Shared(PREPARED, f"キャッシュ {cache} からリンクで作った", cache, worktree)
