"""状態の保存先の JSON の記録を読み書きする（`runner`・`steps`・`queue_run`・`cli` が使う）。

書くときは一時の名前へ書いてから置き換え、読む側に書きかけを見せない。
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any, Optional, Union


def read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):  # noqa: NDF401 ファイル: 無い・書きかけの記録は無いものとして扱う
        return None
    return found if isinstance(found, dict) else None


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def path_by_number(folder: Path, kind: str, number: Union[int, str]) -> Path:
    """記録の保存先 `folder` の、種類 `kind` の番号 `number` の記録のファイル（`<種類>/<番号>.json`）。番号の代わりに名前も渡せる。"""
    return folder / kind / f"{number}.json"


def read_by_number(folder: Path, kind: str, numbers: Collection[int] = ()) -> dict[int, dict[str, Any]]:
    """種類 `kind` の記録を、ファイル名の順に番号ごとに読む。`numbers` を渡せばその番号だけ。書きかけ・壊れたものは読まない。"""
    out: dict[int, dict[str, Any]] = {}
    for path in sorted((folder / kind).glob("*.json")):
        found = read_json(path) if path.stem.isdigit() else None
        if found is not None and (not numbers or int(path.stem) in numbers):
            out[int(path.stem)] = found
    return out


def delete_by_number(folder: Path, kind: str, numbers: Iterable[int]) -> None:
    """種類 `kind` の番号 `numbers` の記録を消す。無いものは飛ばす。"""
    for number in numbers:
        path_by_number(folder, kind, number).unlink(missing_ok=True)


def put_once(path: Path, data: bytes) -> None:
    """`data` のファイルを、まだ無いときだけ置く。同時に作っても、先に置いた 1 つが残る。"""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.link(name, path)
    except FileExistsError:  # noqa: NDF401 ファイル: 別のプロセスが先に作った。それを使う
        return
    finally:
        os.unlink(name)
