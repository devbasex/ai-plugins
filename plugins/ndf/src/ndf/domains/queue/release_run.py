"""`ndf supervisor` が起動した版上げ（`ndf run --release`）を追う: 起動したプロセスの記録と、終わった版上げの結果の読み方（#6010）。

版上げは Issue を持たず、`ndf run` の記録に残らない。そこで標準出力（結果 JSON）・標準エラー・プロセスの番号を `ndf run` の記録の保存先に
書かせ、`ndf supervisor` を起動し直しても続きから読めるようにする。計画には状態（`shape.RELEASE_RUN`）だけを残す。

やり直す回数を使い切った一時的な失敗（停止理由 `transient`）で終わった版上げは、上限の設定 `queue.release-transient` の間隔を置いて、
その回数まで人の要望なしに流し直す（`next_retry`・`retry_waiting`。#6622）。回数を使い切れば、ほかの失敗と同じく失敗として残す。

`ndf supervisor` が起動した `ndf run`（Issue ごと）も、起動の直後にプロセスの番号を同じ保存先へ書く（`run_mark`）。起動の耐久ステップの
結果を記録する前に計画のプロセスが落ちると、再開でステップを流し直すので、動いている 1 本目をこの記録で見つけて 2 本目を起動しない（#6295）。
記録には起動した時刻も残し、流し直した `ndf run` を前の実行の古い記録で固まっていると読まないようにする（`started_at`。#6756）。
Issue ごとの `ndf run` の標準エラーも同じ保存先の `queue-run-<番号>.err` に、前の回の分に足して残す（`run_errors`）。プロセスが
例外かシグナルで終わった理由を、流し直した後も読めるようにする（#6983）。
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any, Optional

import psutil

from ndf import process_start
from ndf.contracts import causes, limits, result
from ndf.core.json_files import read_json, write_json
from ndf.domains.queue.shape import BUSY, DONE, FAILED, WAITING
from ndf.domains.run import lock

STARTED, OUT, ERR = "release-run.json", "release-run.out", "release-run.err"
# 終わった版上げの結果の、一時的な失敗のフラグ（停止理由の種類と同じ名前。#6622）
TRANSIENT = "transient"
# 一時的な失敗で終わった版上げを、人の要望なしに流し直す回数と間隔の秒の、上限の設定の名前（#6622）
RETRY_LIMIT = "queue.release-transient"


@contextmanager
def outputs(folder: Path) -> Iterator[tuple[IO[bytes], IO[bytes]]]:
    """起動する版上げの標準出力と標準エラーの書き込み先。前の版上げの分は消える。"""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / OUT).open("wb") as out, (folder / ERR).open("wb") as err:
        yield out, err


def run_mark(number: int) -> str:
    """`ndf supervisor` が起動した Issue `number` の `ndf run` のプロセスの記録の名前。"""
    return f"queue-run-{number}.json"


@contextmanager
def run_errors(folder: Path, number: int) -> Iterator[IO[bytes]]:
    """`ndf supervisor` が起動する Issue `number` の `ndf run` の標準エラーの書き込み先。前の回の分に足す（#6983）。"""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"queue-run-{number}.err").open("ab") as err:
        yield err


def note_started(folder: Path, pid: int, name: str = STARTED) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_json(folder / name, {"pid": pid, "start": process_start.recorded_start(pid), "at": at})


def started_at(folder: Path, name: str = STARTED) -> Optional[datetime]:
    """記録 `name` のプロセスを起動した時刻（#6756）。起動した時刻の無い前のバージョンの記録は、動いているプロセスの開始の時刻で数える。
    記録が無い・読めない、または開始の時刻を照会できなければ None。"""
    try:
        got = json.loads((folder / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 記録が無ければ、起動した時刻も無い
        return None
    if got.get("at"):
        return datetime.fromisoformat(got["at"])
    try:
        return datetime.fromtimestamp(psutil.Process(got["pid"]).create_time(), timezone.utc)
    except psutil.Error:  # noqa: NDF401 外部コマンド: 終わったプロセスは開始の時刻を持たない
        return None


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


def held_head(folder: Path, approval_file: str) -> Optional[str]:
    """版上げが承認を待つ記録（名前は `approval_file`）の、先頭のコミット。PR を作らない形では、出すコミット。記録が無ければ None。"""
    held = read_json(folder / approval_file)
    return None if held is None else held.get("head") or held.get("commit")


def ended_release(folder: Path) -> dict[str, Any]:
    """終わった版上げの結果。`state` は承認待ち（`approval` に材料）・失敗（`reason` に理由）・完了のどれか。
    完了の版上げが負債の Issue（リファクタリング・外す時機を過ぎたフィーチャートグル）を起票していれば、`filed` にその URL を並べる（#6683・#6710）。
    やり直す回数を使い切った一時的な失敗（停止理由 `transient`）は、失敗に `TRANSIENT` を立てる（#6622）。
    ほかのマシンか同じマシンの別のプロセスが版上げのロックを持っていて始めなかったものは、失敗でなく `BUSY`（`reason` に理由）にする（#6648）。"""
    try:
        got = json.loads(written_last(folder / OUT))
        status, summary, release = got["status"], got["summary"], got["metrics"].get("release")
        # cause は任意の項目（承認ゲートの停止などは持たない）なので、無ければ種類も無い
        kind = causes.kind_of(got.get("cause")) if status == result.STOPPED else None
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた版上げは結果 JSON を出さない
        return {"state": FAILED, "reason": f"ndf run --release が結果を出さずに終わった: {written_last(folder / ERR) or '標準エラーも空'}"}
    if status == result.OK:
        return {"state": DONE, **_debt_filed(release)}
    if release is not None and lock.BUSY in release:
        return {"state": BUSY, "reason": f"版上げを始めない: {release[lock.BUSY]}。ロックが外れたら判断し直す"}
    if release is not None and "approval" in release:
        return {"state": WAITING, "approval": release["approval"]}
    return {"state": FAILED, "reason": summary, **({TRANSIENT: True} if kind == TRANSIENT else {})}


def _debt_filed(release: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """完了の版上げが起票した負債の Issue の URL（`filed`）。負債を超えなかった・測れなかった版上げは起票しない。"""
    if release is None or "debt" not in release:
        return {}
    debt = release["debt"]
    urls = [debt.get("issue"), *(row["issue"] for row in debt["flags"])] if "flags" in debt else [debt.get("issue")]
    found = [url for url in urls if url]
    return {"filed": found} if found else {}


def next_retry(retried: Optional[Mapping[str, Any]], reason: str, now: datetime) -> Optional[dict[str, Any]]:
    """一時的な失敗（理由 `reason`）で終わった版上げを流し直す値（回数・次に起動してよい時刻・理由）。`retried` は前の流し直しの値（無ければ None）。
    流し直した回数が上限の設定の回数に達していれば None（流し直さない）。"""
    count = 1 + (int(retried["count"]) if retried else 0)
    if count > int(limits.value(RETRY_LIMIT, "attempts")):
        return None
    at = now + timedelta(seconds=limits.value(RETRY_LIMIT, "interval"))
    return {"count": count, "at": at.isoformat(), "reason": reason}


def retry_waiting(retried: Optional[Mapping[str, Any]], now: datetime) -> bool:
    """流し直す版上げが、まだ起動してよい時刻の前か。"""
    return retried is not None and now < datetime.fromisoformat(str(retried["at"]))
