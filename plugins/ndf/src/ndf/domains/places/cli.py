"""サブコマンド `ndf places`: 保存先の名前を受けて、その保存先の絶対パスを返す（#4243）。

    ndf places path <名前> [--prepare] [--cwd <ディレクトリ>]

手順書の AI と外部のコマンドが、パスを自分で組まずに受け取る。名前は保存先の表 `locations` の id。`--prepare` は、
フォルダを作り、追跡しないものは無視させてからパスを返す（`core.places.prepare`）。結果は 1 行の結果 JSON で、
`outputs` に `id` と `path` を持つ（形は contracts/schemas/io/places.result.schema.json）。

終了コード: 0 = 返した / 2 = 保存先の表に無い名前（種類 `invalid`）/ 3 = 保存先を求められないか用意できない
（種類 `precondition`）。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from ndf import cli
from ndf.contracts import result
from ndf.core import places

TOOL = cli.tool_of(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="NDF が作るファイルの保存先を扱う")
    sub = p.add_subparsers(dest="command", required=True)
    path = sub.add_parser("path", help="保存先の絶対パスを返す")
    path.add_argument("name", help="保存先の名前（保存先の表 locations の id）")
    path.add_argument("--prepare", action="store_true", help="フォルダを作り、追跡しないものは無視させてから返す")
    path.add_argument("--cwd", default=".", help="保存先を数え始める作業ディレクトリ")
    return p


def _with_paths(error: places.PlaceError) -> str:
    """停止の文。関わったパスのうち、文に無いものを足す（`cause` はパスの欄を持たない）。"""
    unnamed = [str(path) for path in error.paths if str(path) not in error.detail]
    return f"{error.detail}（関わるパス: {'・'.join(unnamed)}）" if unnamed else error.detail


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    find = places.prepare if args.prepare else places.resolve
    try:
        path = find(args.name, Path(args.cwd))
    except places.PlaceError as exc:
        return result.emit(result.stopped(TOOL, exc.kind, _with_paths(exc)))
    outputs = {"id": args.name, "path": str(path)}
    return result.emit(result.result(TOOL, result.OK, f"{args.name} の保存先: {path}", outputs=outputs))
