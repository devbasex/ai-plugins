"""`ndf supervisor` が起動した版上げ（`ndf run --release`）を追う: 起動したプロセスの記録と、終わった版上げの結果の読み方（#6010）。

版上げは Issue を持たず、`ndf run` の記録に残らない。そこで標準出力（結果 JSON）・標準エラー・プロセスの番号を `ndf run` の記録の保存先に
書かせ、`ndf supervisor` を起動し直しても続きから読めるようにする。計画には状態（`shape.RELEASE_RUN`）だけを残す。

`ndf supervisor` が起動した `ndf run`（Issue ごと）も、起動の直後にプロセスの番号を同じ保存先へ書く（`run_mark`）。起動の耐久ステップの
結果を記録する前に計画のプロセスが落ちると、再開でステップを流し直すので、動いている 1 本目をこの記録で見つけて 2 本目を起動しない（#6295）。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Optional

from ndf import process_start
from ndf.contracts import result
from ndf.core.json_files import write_json
from ndf.domains.queue.shape import DONE, FAILED, WAITING

STARTED, OUT, ERR = "release-run.json", "release-run.out", "release-run.err"


@contextmanager
def outputs(folder: Path) -> Iterator[tuple[IO[bytes], IO[bytes]]]:
    """起動する版上げの標準出力と標準エラーの書き込み先。前の版上げの分は消える。"""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / OUT).open("wb") as out, (folder / ERR).open("wb") as err:
        yield out, err


def run_mark(number: int) -> str:
    """`ndf supervisor` が起動した Issue `number` の `ndf run` のプロセスの記録の名前。"""
    return f"queue-run-{number}.json"


def note_started(folder: Path, pid: int, name: str = STARTED) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / name, {"pid": pid, "start": process_start.recorded_start(pid)})


def started_alive(folder: Path, name: str = STARTED) -> bool:
    """記録 `name` のプロセス（既定は版上げ）が動いているか。`ndf supervisor` を起動し直した後も、記録の番号と開始時刻で見分ける。"""
    try:
        got = json.loads((folder / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 記録が無ければ、起動していない
        return False
    return got["start"] is not None and process_start.still_running(got["pid"], got["start"]) is not False


def written_last(path: Path) -> str:
    """ファイルの最後の空でない行。無ければ空。"""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:  # noqa: NDF401 ファイル: 起動の前に落ちた版上げは書いていない
        return ""
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


def waiting_by_hand(folder: Path, approval_file: str) -> Optional[dict[str, Any]]:
    """手で打った版上げ（`ndf supervisor` が起動していない `ndf run --release`）が承認ゲートで止まっていれば、その幅と承認の材料（#6475）。

    `approval_file` は版上げが承認を待つ記録の名前。まだ承認していない記録のうち、`ndf supervisor` が起動した版上げの結果（`OUT`）より
    後に書いたものだけを返す。起動した版上げが書いた記録は、その結果（`ended_release`）が先に計画へ写すためである。"""
    path = folder / approval_file
    try:
        held, written = json.loads(path.read_text(encoding="utf-8")), path.stat().st_mtime
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 承認を待つ版上げが無ければ記録も無い
        return None
    if held.get("approved") or "approval" not in held or "level" not in held:  # 前のバージョンの NDF の記録は材料を持たない
        return None
    out = folder / OUT
    if out.is_file() and out.stat().st_mtime >= written:
        return None
    return {"level": held["level"], "approval": held["approval"]}


def ended_release(folder: Path) -> dict[str, Any]:
    """終わった版上げの結果。`state` は承認待ち（`approval` に材料）・失敗（`reason` に理由）・完了のどれか。"""
    try:
        got = json.loads(written_last(folder / OUT))
        status, summary, release = got["status"], got["summary"], got["metrics"].get("release")
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた版上げは結果 JSON を出さない
        return {"state": FAILED, "reason": f"ndf run --release が結果を出さずに終わった: {written_last(folder / ERR) or '標準エラーも空'}"}
    if status == result.OK:
        return {"state": DONE}
    if release is not None and "approval" in release:
        return {"state": WAITING, "approval": release["approval"]}
    return {"state": FAILED, "reason": summary}
