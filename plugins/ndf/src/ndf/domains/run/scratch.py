"""`ndf run` の工程の子へ `TMPDIR` で渡す、専用の一時領域を作って消す（#5970）。

子は SIGKILL で止めるので、子が OS の一時領域に作ったファイルを子自身は消せない。そこで工程ごとに専用の一時領域を作り、工程が終われば丸ごと消す。

- 保存先は OS の一時領域の直下。作業場所の深い所に置くと、その下の UNIX ドメインソケットのパスが長さの上限（100 文字ほど）を超える。
  OS の一時領域のパスが長ければ（macOS の `/var/folders/...` など）`/tmp` に置く
- 作る前に、記録の保存先の `scratch-dirs/<名前>.json` へパス・Issue の番号・オーナーのプロセスを書き、消したら記録も消す。
  オーナーが SIGKILL で落ちても、記録から見つけて消せる（`children.sweep_scratch`）
- 続きを別のプロセスが行うもの（`ndf verify` の待つステップ）は、記録に期限 `until` を書いて残す（`hold_scratch`）。続きは `reopen_scratch` で
  引き継ぎ、期限まで誰も続けなければ落ちた回の分と同じに消す（#7359）
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import process_start
from ndf.adapters.write_gate import SHARED_TMP
from ndf.contracts import limits
from ndf.core import store_relocate
from ndf.core.json_files import write_json
from ndf.domains.run import halt
from ndf.domains.run.record import shown_number
from ndf.process_group import STOP_TREE

FOLDER = "scratch-dirs"
PREFIX = "ndf-"
NAMES = ("TMPDIR", "TMP", "TEMP")
# 一時領域の名前（`create_scratch`）。1 つ目の組は Issue の番号
NAME_RE = re.compile(rf"^{re.escape(PREFIX)}(\d+)-[0-9a-f]{{8}}$")
# 一時領域のパスの長さの上限。UNIX ドメインソケットのパスの上限（Linux 108・macOS 104）まで、子が 40 文字ほど使えるように残す
PATH_LIMIT = 60


class Scratch(NamedTuple):
    """一時領域 `path` と、その記録のファイル `record`。"""

    path: Path
    record: Path
    number: int

    def env(self) -> dict[str, str]:
        """子の環境へ重ねる値。"""
        return dict.fromkeys(NAMES, str(self.path))


# このプロセスが使っている一時領域
_live: set[Scratch] = set()


def create_scratch(folder: Path, number: int) -> Scratch:
    """Issue `number` の一時領域を作り、記録の保存先 `folder` に記録する。"""
    name = f"{PREFIX}{number}-{secrets.token_hex(4)}"
    path = Path(tempfile.gettempdir(), name)
    if len(os.fsencode(path)) > PATH_LIMIT:
        path = SHARED_TMP / name
    made = Scratch(path, folder / FOLDER / f"{name}.json", number)
    _record_owner(made)  # 作る途中で落ちても見つけられるよう、先に書く
    _live.add(made)
    path.mkdir(mode=0o700)
    return made


def _record_owner(made: Scratch, **more: float) -> None:
    """一時領域 `made` の記録を、このプロセスをオーナーにして書く。"""
    pid = os.getpid()
    owner = {"pid": pid, "start": process_start.recorded_start(pid), "host": socket.gethostname()}
    write_json(made.record, {"path": str(made.path), "issue": made.number, **owner, **more})


def hold_scratch(made: Scratch, until: float) -> None:
    """一時領域 `made` を、続きを行うプロセスのために時刻 `until`（`time.time`）まで消さずに残す。"""
    _record_owner(made, until=until)
    _live.discard(made)


def reopen_scratch(folder: Path, number: int) -> Optional[Scratch]:
    """`hold_scratch` で残した Issue `number` の一時領域を、このプロセスのものにして返す。無ければ None。"""
    for record, data in _own_records(folder):
        path = Path(data["path"])
        if data["issue"] == number and "until" in data and path.is_dir():
            made = Scratch(path, record, number)
            _record_owner(made)
            _live.add(made)
            return made
    return None


def close_scratch(made: Scratch) -> None:
    """使い終わった一時領域を消す。止めた直後の子がまだ書いていることがあるので、猶予の間は消し直す。"""
    if not remove_scratch(made, limits.seconds(STOP_TREE)):
        print(
            f"{shown_number(made.record.parent.parent, made.number)} の一時領域 {made.path} を消せない。次の起動で消し直す",
            file=sys.stderr,
            flush=True,
        )
    _live.discard(made)


def live_scratches() -> list[Scratch]:
    """このプロセスが使っている一時領域。"""
    return list(_live)


def remove_scratch(made: Scratch, grace: float = 0.0) -> bool:
    """一時領域を消し、消えたら記録も消して真を返す。消えなければ `grace` の秒まで消し直し、記録を残して偽を返す。"""

    def gone() -> bool:
        shutil.rmtree(made.path, ignore_errors=True)
        if not os.path.lexists(made.path):
            return True
        try:  # 書けないディレクトリ（Go のモジュールのキャッシュなど）の中も消す
            store_relocate.make_writable(made.path)
        except OSError:  # noqa: S110 ファイル: 消えかけ・オーナーの違うものは、消せなければ残る
            pass
        shutil.rmtree(made.path, ignore_errors=True)
        return not os.path.lexists(made.path)

    if not halt.wait_until(gone, time.monotonic() + grace):
        return False
    made.record.unlink(missing_ok=True)
    return True


def abandoned(folder: Path) -> list[Scratch]:
    """記録に残る一時領域のうち、オーナーのプロセスが動いておらず、続きのために残す期限の中にも無いもの。"""
    return [
        Scratch(Path(data["path"]), record, data["issue"])
        for record, data in _own_records(folder)
        if ("until" not in data or data["until"] <= time.time()) and process_start.still_running(data["pid"], data["start"]) is False
    ]


def _own_records(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    """このホストの一時領域の記録のファイルと中身。別のホストの記録は、オーナーが動いているかを確かめられないので含めない。"""
    records = [(record, _scratch_record(record)) for record in sorted((folder / FOLDER).glob(f"{PREFIX}*.json"))]
    return [(record, data) for record, data in records if data is not None and data.get("host") == socket.gethostname()]


def has_record(folder: Path, name: str) -> bool:
    """名前 `name` の一時領域の記録が残るか。残る間は、工程が続いているか、落ちた本体の分をまだ片付けていない。"""
    return (folder / FOLDER / f"{name}.json").exists()


def _scratch_record(record: Path) -> Optional[dict[str, Any]]:
    """一時領域の記録。読めない形と、記録の名前と違うパス（消してはいけないもの）なら None。"""
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
        return data if Path(data["path"]).name == record.stem and {"pid", "start", "issue"} <= data.keys() else None
    except (OSError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 消えかけの記録は読まない
        return None
