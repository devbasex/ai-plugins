"""版上げ（`ndf run --release`）の進み具合を残し、`ndf run --status` と `ndf supervisor --status` の版上げの行にする（#7043）。

版上げは Issue を持たず `ndf run` の記録に残らない。そこで、版上げのロックを取ってから終わるまで、記録の保存先の `RECORD` に幅・今のステップ・
PR・バージョン・始めた時刻と、進めているプロセス（`pid`・`pid_start`・`host`。Issue の記録と同じ項目）を残す。手で始めたものも、
`ndf supervisor` が始めたものも同じ形で書き、`by_queue` で見分ける。書くのは版上げのロックを持つプロセスだけなので、1 リポジトリに 1 つである。

出し終えたら消す。承認待ち（`waiting`）と失敗（`stopped`）は理由と一緒に残し、次の版上げが書き直す。書いたプロセスが消えた
流している途中の記録は、`lost`（異常終了）として読む。
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf import process_start
from ndf.core.json_files import read_json, write_json
from ndf.domains.run import check_waits, flow, order, queue_slot, record, report

RECORD = "release-progress.json"
# 版上げのステップの id → 人が読む名前。並びは通る順
OPEN_PR, WAIT_CI, WAIT_APPROVAL, MERGE = "open_pr", "wait_ci", "wait_approval", "merge"
PUBLISH, WAIT_DEPLOY, SYNC_BACK = "publish", "wait_deploy", "sync_back"
STEPS = {
    OPEN_PR: "PR を作る",
    WAIT_CI: "CI を待つ",
    WAIT_APPROVAL: "承認を待つ",
    MERGE: "マージ",
    PUBLISH: "公開",
    WAIT_DEPLOY: "デプロイを待つ",
    SYNC_BACK: "開発のブランチへ戻す",
}


@contextmanager
def recording(folder: Path, level: str) -> Iterator[None]:
    """幅 `level` の版上げの間、`folder` に進み具合を残す。出し終えたら消し、承認待ちと失敗は理由と一緒に残す。"""
    pid, at = os.getpid(), record.now()
    me = dict(pid=pid, pid_start=process_start.recorded_start(pid), host=socket.gethostname(), by_queue=queue_slot.ENV in os.environ)
    facts = {"step": OPEN_PR, "pr": None, "version": None, "reason": None, "started_at": at, "updated_at": at}
    write_json(folder / RECORD, {"level": level, "result": flow.RUNNING, **me, **facts})
    try:
        yield
    except Exception as exc:
        approval = getattr(exc, "approval", None)  # `release.ApprovalWaiting` だけが持つ
        if approval is None:
            note_moved(folder, result=flow.STOPPED, reason=str(exc) or repr(exc))
        else:
            note_moved(folder, result=flow.WAITING, step=WAIT_APPROVAL, reason=str(exc), approval=approval)
        raise
    (folder / RECORD).unlink(missing_ok=True)


def note_moved(folder: Path, **changed: Any) -> None:
    """残した進み具合の値（`step`・`pr`・`version` など）を書き換える。"""
    found = read_json(folder / RECORD)
    if found is not None:  # 人が保存先を消しても、版上げは止めない
        write_json(folder / RECORD, {**found, **changed, "updated_at": record.now()})


def _step_name(found: dict[str, Any]) -> str:
    """記録 `found` のステップの、人が読む名前。新しいバージョンの NDF が残した知らないステップは、id のまま。"""
    return STEPS[found["step"]] if found["step"] in STEPS else str(found["step"])


def read(folder: Path) -> Optional[dict[str, Any]]:
    """残した進み具合。流している途中でプロセスが消えていれば `result` を `lost` にし、理由を添える。残していなければ None。"""
    found = read_json(folder / RECORD)
    if found is None or found["result"] != flow.RUNNING:
        return found
    if report.owner_alive(found):
        return {**found, "reason": wait_reason(folder)}
    why = f"版上げのプロセス（{found['pid']}）が、ステップ「{_step_name(found)}」の途中で消えた。ndf run --release {found['level']} で続きから進む"
    return {**found, "result": report.LOST, "reason": why}


def holder_text(folder: Path) -> str:
    """このマシンで版上げを進めているプロセスを、理由の後ろに添える文。進めているものが無ければ空（#7740）。"""
    found = read(folder)
    if found is None or found["result"] != flow.RUNNING:
        return ""
    by = "ndf supervisor が起動" if found["by_queue"] else "手で起動"
    return f"（プロセス {found['pid']}・{found['level']}・ステップ「{_step_name(found)}」・{found['started_at']} に{by}）"


def wait_reason(folder: Path) -> Optional[str]:
    """流している版上げが、マージを断った必須のチェックの終わるのを待っていれば、その理由と待った分（`check_waits`。#6822）。"""
    got = check_waits.checks_waiting(folder, check_waits.RELEASE)
    return None if got is None else order.waiting_text(got, datetime.now(timezone.utc))


def progress_items(folder: Path) -> list[dict[str, Any]]:
    """`ndf run --status` の版上げの行（無ければ空）。使用量は AI を使わないので 0。"""
    found = read(folder)
    if found is None:
        return []
    keys = ("result", "step", "reason", "pr", "version", "started_at", "updated_at", *(("approval",) if "approval" in found else ()))
    return [{"kind": "release", "name": found["level"], **report.NOTHING_USED, **{k: found[k] for k in keys}}]
