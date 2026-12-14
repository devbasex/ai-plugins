"""`ndf queue` が起動した版上げ（`ndf run --release`）を追う: 起動したプロセスの記録と、終わった版上げの結果の読み方（#6010）。

版上げは Issue を持たず、`ndf run` の記録に残らない。そこで標準出力（結果 JSON）・標準エラー・プロセスの番号を `ndf run` の記録の保存先に
書かせ、`ndf queue` を起動し直しても続きから読めるようにする。計画には状態（`shape.RELEASE_RUN`）だけを残す。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from ndf import process_start
from ndf.contracts import result
from ndf.core.plan.files import write_json
from ndf.domains.queue.shape import DONE, FAILED, WAITING

STARTED, OUT, ERR = "release-run.json", "release-run.out", "release-run.err"


@contextmanager
def outputs(folder: Path) -> Iterator[tuple[IO[bytes], IO[bytes]]]:
    """起動する版上げの標準出力と標準エラーの書き込み先。前の版上げの分は消える。"""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / OUT).open("wb") as out, (folder / ERR).open("wb") as err:
        yield out, err


def note_started(folder: Path, pid: int) -> None:
    write_json(folder / STARTED, {"pid": pid, "start": process_start.recorded_start(pid)})


def still_releasing(folder: Path) -> bool:
    """起動した版上げが動いているか。`ndf queue` を起動し直した後も、記録の番号と開始時刻で見分ける。"""
    try:
        got = json.loads((folder / STARTED).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 記録が無ければ、版上げを起動していない
        return False
    return got["start"] is not None and process_start.still_running(got["pid"], got["start"]) is not False


def _written_last(path: Path) -> str:
    """ファイルの最後の空でない行。無ければ空。"""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:  # noqa: NDF401 ファイル: 起動の前に落ちた版上げは書いていない
        return ""
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


def ended_release(folder: Path) -> dict[str, Any]:
    """終わった版上げの結果。`state` は承認待ち（`approval` に材料）・失敗（`reason` に理由）・完了のどれか。"""
    try:
        got = json.loads(_written_last(folder / OUT))
        status, summary, release = got["status"], got["summary"], got["metrics"].get("release")
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた版上げは結果 JSON を出さない
        return {"state": FAILED, "reason": f"ndf run --release が結果を出さずに終わった: {_written_last(folder / ERR) or '標準エラーも空'}"}
    if status == result.OK:
        return {"state": DONE}
    if release is not None and "approval" in release:
        return {"state": WAITING, "approval": release["approval"]}
    return {"state": FAILED, "reason": summary}
