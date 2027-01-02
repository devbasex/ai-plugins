"""導入（`ndf self`）が置いたファイルと uv の導入記録を、リンクをたどらずに確かめる共通の部品（#5214）。

ファイルの中身は、リンクをたどらずに開いた通常のファイルだけを判定のために読み、結果と例外には入れない。
"""

from __future__ import annotations

import os
import stat
import tomllib
from pathlib import Path
from typing import NamedTuple

from ndf.safe_read import read_regular

UV_TOOL = "ndf-cli"
# uv のツールの環境の導入記録（`[tool] entrypoints` の各 `install-path` が uv の置いた実行ファイルのパス）
UV_RECEIPT = "uv-receipt.toml"


class Item(NamedTuple):
    """結果の `items` の 1 行。`action` は `placed`・`removed`・`kept`、`status` では `present`・`absent`。"""

    path: Path
    action: str
    reason: str


class _Read(NamedTuple):
    """通常のファイルとして読んだ中身と、読んだ実体の識別情報（デバイス・inode・大きさ・更新と変更の時刻・リンクの数）。"""

    data: bytes
    ident: tuple[int, ...]


def inode_state(st: os.stat_result) -> tuple[int, ...]:
    """実体の識別情報。最後の要素はハードリンクの数。"""
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink)


NOFOLLOW = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)


def read_nofollow(path: Path | str, dir_fd: int | None = None) -> _Read | None:
    """リンクをたどらずに開き、通常のファイルのときだけ読む。リンク・特殊なファイル・読めないファイルは None（開いた先を読まない）。
    `dir_fd` を渡すと、`path` はそのディレクトリの中の名前。"""
    got = read_regular(path, dir_fd=dir_fd)
    if got is None:
        return None
    data, st = got
    return _Read(data, inode_state(st))


class Entrypoints(NamedTuple):
    """導入記録の `[tool] entrypoints` の (name, install-path) の並びと、記録を読んだ `ndf-cli` のディレクトリの実体
    （デバイス番号と inode 番号）。リンクと突き合わせるときにディレクトリが置き換わっていれば、この記録は使わない。"""

    items: tuple[tuple[str, str], ...]
    env: tuple[int, int]


def uv_entrypoints(tool_dir: Path) -> Entrypoints | None:
    """`<tool_dir>/ndf-cli/uv-receipt.toml` の `[tool] entrypoints` の (name, install-path)。読めない・形が違うときと、
    `name` か `install-path` が文字列でない項目が 1 件でもあるとき（壊れた記録）は None。項目が 0 件の記録は空の並びを返す。
    1 回の判定（予告・uv の直前）ごとに 1 回だけ読み、リンクの突き合わせ（`is_uv_link`）に渡す。"""
    got = _read_receipt(tool_dir)
    if got is None:
        return None
    read, env = got
    try:
        receipt = tomllib.loads(read.data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):  # noqa: NDF401 ファイル: 記録が読めなければ uv のリンクと見なさず残す側へ倒す
        return None
    tool = receipt.get("tool")
    points = tool.get("entrypoints") if isinstance(tool, dict) else None
    if not isinstance(points, list):
        return None
    if not all(isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("install-path"), str) for p in points):
        return None
    return Entrypoints(tuple((point["name"], point["install-path"]) for point in points), env)


def is_uv_link(path: Path, tool_dir: Path, entries: Entrypoints | None) -> bool:
    """uv が置いた `ndf-cli` のツールの実行ファイルへのリンクか。

    リンク先が、呼び出し元が確かめた uv のツールの保存先 `tool_dir` の `ndf-cli/bin/<名前>` で、その環境の導入記録の項目
    （`entries`。`uv_entrypoints` で読んだもの）に、`install-path` がリンク自体のパスで `name` がリンク先の名前の項目があるときだけ
    真。`entries` が None・保存先の外の `ndf-cli` を指すリンク・導入の後に同じ環境の別の実行ファイルへ張り替えたリンクと、
    記録を読んだ後に `ndf-cli` のディレクトリが置き換わった（別の環境・リンクになった）ときは偽（利用者が置いたものとして残す）。
    導入記録は読まない（呼び出し側が 1 回だけ読んで渡す）。
    """
    if entries is None:
        return False
    target = _uv_target(path, tool_dir)
    return target is not None and _uv_recorded(path, target, tool_dir / UV_TOOL, entries)


def _uv_target(path: Path, tool_dir: Path) -> Path | None:
    """`path` が `tool_dir` の `ndf-cli/bin` の中を指すリンクなら、そのリンク先を返す。リンクの確かめは `readlink` の 1 回だけ。"""
    try:
        target = Path(os.path.join(path.parent, os.readlink(path)))
    except OSError:  # noqa: NDF401 ファイル: リンクでない・無いパスは uv のリンクではない
        return None
    env = tool_dir / UV_TOOL
    if target.parent.name != "bin" or os.path.realpath(target.parent.parent) != os.path.realpath(env):
        return None
    return target


def _uv_recorded(path: Path, target: Path, env: Path, entries: Entrypoints) -> bool:
    """`ndf-cli` の環境 `env` が記録を読んだときと同じ実体で、導入記録にリンク `path` とリンク先 `target` の名前の項目があるか。"""
    try:
        now = os.lstat(env)
    except OSError:  # noqa: NDF401 ファイル: 環境が無くなっていれば記録は使えないので、利用者のリンクとして残す側へ倒す
        return False
    # 記録を読んだ後に `ndf-cli` が別の環境（リンクを含む）へ置き換わっていれば、読んだ記録と突き合わせない
    if not stat.S_ISDIR(now.st_mode) or (now.st_dev, now.st_ino) != entries.env:
        return False
    here = os.path.realpath(path.parent)
    return any(
        name == target.name and Path(placed).name == path.name and os.path.realpath(Path(placed).parent) == here
        for name, placed in entries.items
    )


def _read_receipt(tool_dir: Path) -> tuple[_Read, tuple[int, int]] | None:
    """`<tool_dir>/ndf-cli/uv-receipt.toml` を、`ndf-cli` と導入記録のどちらもリンクをたどらずに開いて読む。`tool_dir` は呼び出し元が
    確かめた保存先なのでそのまま開く。`ndf-cli` がリンク・導入記録がリンクか通常のファイルでないときは None（開いた先を読まない）。
    読めたら、中身と、開いた `ndf-cli` のディレクトリの (デバイス番号, inode 番号) を返す。"""
    try:
        top = os.open(tool_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError:  # noqa: NDF401 ファイル: 保存先を開けなければ uv のリンクと見なさず残す側へ倒す
        return None
    try:
        env = os.open(UV_TOOL, NOFOLLOW | getattr(os, "O_DIRECTORY", 0), dir_fd=top)
    except OSError:  # noqa: NDF401 ファイル: ndf-cli がリンク・ディレクトリでないときは開いた先を読まずに残す側へ倒す
        return None
    finally:
        os.close(top)
    try:
        read = read_nofollow(UV_RECEIPT, dir_fd=env)
        st = os.fstat(env)
    except OSError:  # noqa: NDF401 ファイル: 環境の実体を確かめられなければ uv のリンクと見なさず残す側へ倒す
        return None
    finally:
        os.close(env)
    return None if read is None else (read, (st.st_dev, st.st_ino))
