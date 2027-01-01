"""並行開発計画の識別値: 同じリポジトリを開発する計画を、マシンの名前でなく計画ごとに見分ける（#7877）。

識別値は、計画の保存先（`ndf-queue`）に初めて使うときに作る UUID と、メインディレクトリのパスを合わせた短いハッシュである。
同じマシンの別の clone も、同じパスを使う別のコンテナも別の計画になり、再起動とコンテナの作り直しでは、保存先が残る限り変わらない。
リモートの ref に書くので、元のパスは読めない形にする。UUID のファイルは `queue.carry` が別の PC へ運ぶ。
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from pathlib import Path
from typing import NamedTuple, Optional

from ndf import slot_pool
from ndf.core import places
from ndf.core.json_files import read_json
from ndf.domains.run import lock

FILE = "plan-identity.json"
KEY = "uuid"


class Plan(NamedTuple):
    """計画 1 つ。`id` は識別値（16 桁の 16 進）、`machine` は人が読む文に書くマシンの名前（見分けには使わない）。"""

    id: str
    machine: str


def queue_store(main: Path) -> Path:
    """計画の保存先。作らない。"""
    return places.resolve("ndf-queue", main)


def current(main: Path) -> Plan:
    """メインディレクトリ `main` の、このマシンの計画。初めて使うときに UUID を作る。"""
    folder = places.prepare("ndf-queue", main)
    return Plan(hashlib.sha256(f"{_own_uuid(folder / FILE)}\n{main.resolve()}".encode()).hexdigest()[:16], lock.machine())


def _own_uuid(path: Path) -> str:
    found = _read_uuid(path)
    if found is not None:
        return found
    # 同時に初めて使う流れが、先に置かれたファイルを壊れたものと取り違えて消さないよう、排他を取って読み直してから作る
    with slot_pool.lock(path.with_name(f"{path.name}.lock")):
        found = _read_uuid(path)
        if found is None:
            path.unlink(missing_ok=True)  # 書きかけでは置かないので、あるのに読めないのは壊れたファイル
            put_once(path, f'{{"{KEY}": "{uuid.uuid4().hex}"}}\n'.encode())
            found = _read_uuid(path)
    if found is None:
        raise places.PlaceError("precondition", f"計画の識別値 {path} を作れない")
    return found


def _read_uuid(path: Path) -> Optional[str]:
    found = read_json(path)
    return str(found[KEY]) if found is not None and KEY in found else None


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
