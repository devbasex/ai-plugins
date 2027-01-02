"""`ndf run` の記録: Issue ごとの流れを耐久ワークフロー（DBOS）で流し、記録はその中に残す（#5858）。

記録の DB は `.ndf/run/dbos.sqlite`（WAL）。Issue ごとの実行の ID は `run-issue-<番号>-<回>`。

- 工程は耐久ステップ（`act`）で行い、出力は工程の後の記録（PR の番号・費用・承認の回答・工程の時刻・直した回数）と失敗。
  回復では済んだ工程を流さず、出力から記録を戻す
- 記録を変えるたびに、実行のイベント `data` へ今の記録を書く。読み出し（`--report`・状態・マージの順番）はこれを読む
- 同じコマンドを打つと、途中で落ちた（`PENDING`）実行は同じ ID と記録した入力で流し直す（DBOS が済んだステップを飛ばす）。
  止まり・承認待ちで終えた実行の後は、最後の記録を入力に次の回を始める。`ERROR` で終えた実行は失敗したステップから fork で流し直す
- DBOS の実行者はプロセスごとに分け、起動のときに別のプロセスの途中の実行を拾わない（拾うのは同じコマンドを打ったとき）
- 流し直し（resume・fork）は、プロセスごとのキュー（名前は実行者と同じ）へ入れ、プロセスは自分のキューだけを聞く。
  DBOS の内部のキューはどのプロセスも取り出すため、並行する別の Issue の run が実行を拾い、本体が無く `KeyError` で失敗させていた（#6186）
- 工程の中で記録の DB が混んで（`StoreBusy`）イベントを書けなくても、工程をやり直さずに次の書き込みへ回す（AI を二重に呼ばない。#6293）
- 読むだけの操作は DBOS を起動せず、書き込みの排他も取らない（WAL の読み手は書き手を待たない）
- 実行の記録が壊れたら退避して止まり、`ndf run --rebuild` を打つまで開かない（`durable_rebuild`。#8064）。計画の記録も
  ここから開き、止まる文だけを替える（`launch_for` の `told`。`queue.plan_decisions`。#8065）。確かめの記録は作り直すコマンドが無いので止め続けない
- 開いている間は使用中のロックを共有で持つ（`hold_store`）
- 期間を過ぎて実行を消した Issue（`retention`）は、同じ DB の退避の表 `ARCHIVE` に最後の記録を残し、読み出しはそこから読む
"""

from __future__ import annotations

import copy
import json
import os
import re
import sqlite3
import sys
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, NamedTuple, Optional, Protocol

from ndf.core import durable, durable_calls, durable_locks, durable_rebuild, tracker
from ndf.domains.run import status_signal, upgrade

FILE = "dbos.sqlite"
EVENT = "data"
# DBOS のアプリの名前を決める実行のキーと、実行の ID の頭
RUN_KEY = "run-issues"
PREFIX = "run-issue-"
_ID = re.compile(rf"^{PREFIX}(\d+)-(\d+)$")
# 即時修正の記録の項目（`quickfix`）。この項目のある記録の番号は、Issue でなく PR の番号
QUICK_FIX = "quick_fix"
# 記録の項目: Issue の承認の守りの効き始め。`since` は、守りを入れた時に既に開発中だった実行を初めて扱った時刻で、始めから守る実行なら None
ISSUE_APPROVAL, SINCE = "issue_approval", "since"
# 期間を過ぎて実行を消した Issue の最後の記録を残す表（DBOS の表ではない。`retention`。#5889）
ARCHIVE = "ndf_run_archive"
# 実行の記録が壊れて止まるときの文。`ndf run --rebuild` を打つまで、どのコマンドも同じ文で止まる（#8064）
BROKEN = (
    "実行の記録が壊れていたので退避した: {moved}。引き継ぐものは無く、次の ndf run は GitHub の今の状態から続ける。"
    "失うもの: 使用量の合計、工程の時刻、直した回数、承認の記録（承認はもう一度求める）。"
    "ndf run と ndf supervisor をすべて止めてから、このリポジトリで ndf run --rebuild を打つ"
)


def _broken_text(moved: str) -> str:
    return BROKEN.format(moved=moved)


class Job(Protocol):
    """記録を持つ作業（`flow.Job`）。`save` は記録を変えてイベントへ書き、`restore` は残した記録を読み戻す。"""

    number: int
    folder: Path
    data: dict[str, Any]

    def save(self, **values: Any) -> None: ...

    def restore(self, data: dict[str, Any]) -> None: ...


def shown_number(folder: Path, number: int) -> str:
    """記録の保存先 `folder` の番号を、人が読む文に書く形。Redmine のチケットは `#R<番号>`、GitHub の Issue と即時修正の PR は `#<番号>`（#7145）。"""
    if tracker.redmine_main(folder) is None:
        return f"#{number}"
    found = read(folder, number)
    return f"#{number}" if found is not None and QUICK_FIX in found else tracker.ticket_ref(number)


Body = Callable[[Any], None]
# 流れている実行の ID → 作業と流す本体（耐久ワークフローの中で引く。入力に載せられない外の操作を持つため）
_bodies: dict[str, tuple[Job, Optional[Body]]] = {}
_opened: Optional[Path] = None
# 使用中のロックを持っている記録の保存先と、ロックのファイル
_in_use: Optional[tuple[Path, IO[str]]] = None
# このプロセスが聞く記録の DB のキュー（実行者と同じ名前）。流し直す実行はここへ入れ、ほかのプロセスに拾わせない
_queue: Optional[str] = None
_lock = threading.Lock()
# 工程（`act`）の中か。工程の中の記録の書き込みは混雑で工程を止めない（Issue ごとのスレッドで別々に持つ）
_acting: ContextVar[bool] = ContextVar("ndf_run_acting", default=False)
# 今の工程が前に途中で落ちたときの記録（`interrupted`）
_interrupted: ContextVar[Optional[dict[str, Any]]] = ContextVar("ndf_run_interrupted", default=None)


class Last(NamedTuple):
    """Issue の最後の実行。`turn` は何回目の実行か、`data` はそのイベントの記録（無ければ None）。"""

    workflow_id: str
    status: str
    turn: int
    data: Optional[dict[str, Any]]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def database_url(folder: Path) -> str:
    return durable_locks.sqlite_url(folder / FILE)


def _guarded(folder: Path, told: durable_rebuild.Told = _broken_text) -> AbstractContextManager[None]:
    """`folder` の記録を開く・読む間。壊れていれば退避し、`told` の文で止まる。"""
    return durable_rebuild.guard_record(database_url(folder), told)


def _has_store(folder: Path) -> bool:
    """`folder` に実行の記録の DB があるか。壊れて退避した後なら、空とみなさず `BROKEN` の文で止まる。"""
    durable_rebuild.refuse_marked(database_url(folder), _broken_text)
    return (folder / FILE).is_file()


@contextmanager
def run_reader(folder: Path) -> Iterator[Any]:
    """`folder` の実行の記録を、DBOS を起動せずに扱うクライアント（`durable.records_reader`）。壊れていれば `_guarded` が止める。"""
    with _guarded(folder), durable.records_reader(database_url(folder)) as client:
        yield client


def hold_store(folder: Path, attach: Optional[str] = None) -> None:
    """`folder` の記録の使用中のロックを、`stop_dbos` まで共有で持つ（持っていれば何もしない）。`attach` は動いている画面へ入るコマンド。"""
    global _in_use
    if _in_use is not None and _in_use[0] == folder:
        return
    _release_use()
    _in_use = folder, durable_locks.share_use(folder, attach)


def _release_use() -> None:
    global _in_use
    if _in_use is not None:
        _in_use[1].close()
        _in_use = None


def check_store(folder: Path, told: durable_rebuild.Told = _broken_text) -> None:
    """`folder` の記録を開く前に調べる。壊れていれば退避し、`told` の文で止まる。"""
    durable_rebuild.check_record(database_url(folder), told)
    if (folder / FILE).is_file():  # 検査の間が空いていなくても、先頭の壊れたファイルはここで見つける
        with _guarded(folder, told), closing(sqlite3.connect(folder / FILE, timeout=5)) as conn:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()


def launch_for(folder: Path, told: Optional[durable_rebuild.Told] = _broken_text) -> None:
    """このプロセスで DBOS を `folder` の記録の DB で起動する（起動済みなら何もしない。別の DB なら閉じて起動し直す）。

    記録の DB のキューは、このプロセスのもの（名前は実行者と同じ）だけを聞く。
    `told` は、壊れていて止まるときの文。None（作り直すコマンドの無い、確かめの記録）なら、壊れていても目印を置かず、次の起動は空から始まる。"""
    global _opened, _queue
    with _lock:
        if _opened == folder:
            return
        if _opened is not None:
            stop_dbos()
        folder.mkdir(parents=True, exist_ok=True)
        hold_store(folder)
        if told is not None:
            check_store(folder, told)
        with nullcontext() if told is None else _guarded(folder, told):
            with closing(sqlite3.connect(folder / FILE)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")  # 読み手が書き手を待たない
            executor = f"{durable.run_name(RUN_KEY)}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
            durable.launch(database_url(folder), RUN_KEY, executor=executor, listen=[executor])
        _opened, _queue = folder, executor


def stop_dbos() -> None:
    """起動した DBOS を閉じ（走っている実行が記録を終えるのを待つ）、使用中のロックを放す。起動していなければ、ロックだけを放す。

    このプロセスのキューの行は消す（残った実行は、次の起動が自分のキューへ入れ直す）。"""
    global _opened, _queue
    if _opened is not None:
        queue, _opened, _queue = _queue, None, None
        try:
            durable.DBOS.delete_queue(queue)
        except Exception as exc:  # noqa: BLE001 ファイル: 記録の DB のキューの行は誰も聞かないだけで、閉じるのを止めない
            print(f"記録の DB のキュー {queue} を消せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        durable.shutdown()
    _release_use()


def _issue_and_turn(workflow_id: str) -> Optional[tuple[int, int]]:
    """実行の ID の Issue の番号と回。形が違えば None。"""
    found = _ID.match(workflow_id)
    return (int(found[1]), int(found[2])) if found else None


def _latest_runs(folder: Path, numbers: Optional[Iterable[int]] = None) -> dict[int, Last]:
    """Issue ごとの最後の実行。`numbers` を渡せばその Issue だけ。記録の DB が無ければ空。書き込みの排他を取らない。"""
    prefixes = [PREFIX] if numbers is None else [f"{PREFIX}{n}-" for n in numbers]
    if not prefixes or not _has_store(folder):
        return {}
    with _guarded(folder), durable.status_reader(database_url(folder)) as client:
        latest: dict[int, tuple[int, Any]] = {}
        for row in client.list_workflows(workflow_id_prefix=prefixes, load_input=False, load_output=False):
            got = _issue_and_turn(row.workflow_id)
            if got is not None and (got[0] not in latest or got[1] > latest[got[0]][0]):
                latest[got[0]] = (got[1], row)
        return {
            number: Last(row.workflow_id, row.status, turn, client.get_event(row.workflow_id, EVENT, timeout_seconds=0))
            for number, (turn, row) in latest.items()
        }


def archived(folder: Path, numbers: Optional[Iterable[int]] = None) -> dict[int, dict[str, Any]]:
    """退避した Issue の最後の記録（番号 → 記録。`retention`）。`numbers` を渡せばその Issue だけ。表が無ければ空。"""
    if not _has_store(folder):
        return {}
    wanted = None if numbers is None else set(numbers)
    with _guarded(folder), closing(sqlite3.connect(folder / FILE, timeout=5)) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (ARCHIVE,)).fetchone() is None:
            return {}
        rows = conn.execute(f"SELECT issue, data FROM {ARCHIVE}").fetchall()  # noqa: S608 表の名前は定数
    return {n: json.loads(d) for n, d in rows if wanted is None or n in wanted}


def archive(folder: Path, records: dict[int, dict[str, Any]]) -> None:
    """Issue の最後の記録を退避の表へ書く（同じ Issue は置き換える）。DBOS の実行を消す前に呼ぶ。"""
    with _guarded(folder), closing(sqlite3.connect(folder / FILE, timeout=5)) as conn, conn:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {ARCHIVE} (issue INTEGER PRIMARY KEY, data TEXT NOT NULL, archived_at TEXT NOT NULL)")
        conn.executemany(
            f"INSERT OR REPLACE INTO {ARCHIVE} (issue, data, archived_at) VALUES (?, ?, ?)",  # noqa: S608 表の名前は定数
            [(n, json.dumps(d, ensure_ascii=False), now()) for n, d in records.items()],
        )


def read(folder: Path, number: int) -> Optional[dict[str, Any]]:
    """Issue の今の記録。実行が無ければ退避した記録、それも無ければ None。"""
    got = _latest_runs(folder, [number]).get(number)
    return got.data if got is not None else archived(folder, [number]).get(number)


def read_all(folder: Path, numbers: Optional[Iterable[int]] = None) -> dict[int, dict[str, Any]]:
    """記録のある Issue の今の記録（番号 → 記録）。`numbers` を渡せばその Issue だけ。実行の無い Issue は退避した記録を読む。"""
    wanted = None if numbers is None else sorted(set(numbers))
    found = {**archived(folder, wanted), **{n: got.data for n, got in _latest_runs(folder, wanted).items() if got.data}}
    return dict(sorted(found.items()))


def issue_turns(folder: Path) -> dict[int, list[dict[str, Any]]]:
    """Issue ごとの、回ごとの記録（番号 → 回の順の記録。退避した記録は先頭）。始めから流し直した Issue（`flow.reset_record`）の前の工程も読める。
    後の回の記録は前の回の工程を引き継ぐので、数えるときは重なりを除く（#6642）。"""
    if not _has_store(folder):
        return {}
    found = {number: [data] for number, data in archived(folder).items()}
    with run_reader(folder) as client:
        rows = client.list_workflows(workflow_id_prefix=[PREFIX], load_input=False, load_output=False)
        for (number, _turn), workflow_id in sorted((got, r.workflow_id) for r in rows if (got := _issue_and_turn(r.workflow_id))):
            data = client.get_event(workflow_id, EVENT, timeout_seconds=0)
            if data:
                found.setdefault(number, []).append(data)
    return found


def write_event(data: dict[str, Any]) -> None:
    """耐久ワークフローの中なら、今の記録を実行のイベントへ書く。外（実行を始める前の回答など）では何もしない。

    工程（`act`）の中で記録の DB が混んで書けなければ、工程を止めずに次の書き込みへ回す。イベントは毎回記録の全体を書き、
    工程の出力（`data`）も記録の全体なので、書けなかった分は後の書き込みと工程の出力が残す。
    工程をやり直すと、AI をもう一度呼び、費用も二重に数えるためである（#6293）。
    書けたら、見える状態が変わったときだけ状態の合図を置く（#7710）。"""
    if durable.current_id() is None:
        return
    try:
        durable_calls.set_event(EVENT, data)
    except durable_locks.StoreBusy as exc:
        if not _acting.get():
            raise
        print(f"記録の DB が混んでいて工程の進みを書けない（次の書き込みで書き直す）: {exc}", file=sys.stderr, flush=True)
        return
    status_signal.tell_change(status_signal.RUN, _opened, data)


def interrupted() -> Optional[dict[str, Any]]:
    """今の工程が、前に途中で落ちたときにイベントへ書いていた記録。落ちた工程の流し直しでなければ None。

    回復では、工程は前の工程の出力から始まるので、工程の中の進み（マージした PR など）はここから読む（#6293）。"""
    return _interrupted.get()


def _interrupted_of(folder: Path, name: str) -> Optional[dict[str, Any]]:
    """流れている実行のイベントの記録が、工程 `name` を始めて終えていない所なら、その記録。

    耐久ワークフローの外（実行の ID が無い）では、書いたイベントも無いので読まない（`write_event` と同じ）。"""
    workflow_id = durable.current_id()
    if workflow_id is None:
        return None
    with run_reader(folder) as client:
        found = client.get_event(str(workflow_id), EVENT, timeout_seconds=0)
    if not isinstance(found, dict) or not found["times"]:  # 記録は始めから `times` を持つ（`flow.first_record`）
        return None
    last = found["times"][-1]
    return found if last["step"] == name and last["end"] is None else None


def discard_unfinished(folder: Path, number: int) -> bool:
    """Issue `number` の途中で終わった（`PENDING` など）最後の実行を取り消し、次の実行を最後の記録から新しい回で始めさせる。取り消したか。

    緊急停止で止めた工程を、流し直し（DBOS が済んだステップを飛ばし、落ちた工程の途中の記録を読む）でなく頭からやり直すために使う（#6425）。"""
    launch_for(folder)
    last = _latest_runs(folder, [number]).get(number)
    if last is None or last.status not in durable.WAITING:
        return False
    durable.cancel(last.workflow_id)
    return True


def run_turn(job: Job, body: Optional[Body]) -> None:
    """`job` の続きを耐久ワークフローで流し、終えた記録を `job.data` に戻す。`body` が None なら今の記録を残すだけ。

    途中で落ちた実行は同じ ID と記録した入力で流し直し、`ERROR` で終えた実行は失敗したステップから fork で流し直す。
    どちらもこのプロセスのキューへ入れ、このプロセスが流す。
    ほかは最後の記録（`job.data`）を入力に次の回を始める。実行が例外で終われば、記録を止まりにして返る（例外を上げない）。"""
    launch_for(job.folder)
    last = _latest_runs(job.folder, [job.number]).get(job.number)
    workflow_id = f"{PREFIX}{job.number}-{1 if last is None else last.turn + 1}"
    target = last.workflow_id if last is not None and last.status in durable.WAITING else workflow_id
    _bodies[target] = (job, body)
    try:
        if target != workflow_id:
            job.data = durable_calls.resume_unfinished(target, _queue)
        elif last is not None and last.status == "ERROR" and (failed := durable.failure(last.workflow_id)) is not None:
            job.data = durable.fork(last.workflow_id, failed.function_id or 1, workflow_id, _queue)
        else:
            job.data = durable.start(issue_workflow, workflow_id, job.number, job.data)
    except Exception as exc:  # noqa: BLE001 ファイル: 記録の DB と DBOS のどの失敗でも、止まるのはこの Issue だけにする。次の実行が fork で流し直す
        job.data.update(status="stopped", reason=f"記録の実行が失敗した: {type(exc).__name__}: {exc}")
    finally:
        _bodies.pop(target, None)


@durable.workflow
def issue_workflow(number: int, data: dict[str, Any]) -> dict[str, Any]:
    """1 つの Issue の 1 回の実行。入力は前の回の最後の記録、出力はこの回の最後の記録。"""
    job, body = _bodies[str(durable.current_id())]
    job.restore(copy.deepcopy(data))
    job.save()
    if body is not None:
        body(job)
    return job.data


@durable.step
def act(job: Job, name: str, call: Callable[[], Any]) -> dict[str, Any]:
    """工程 `name` を行う耐久ステップ。始まりと終わりの時刻・通ったか・行った NDF のバージョンを記録の `times` へ足す。

    出力は工程の後の記録（`data`）・工程の値（`value`）・失敗（`error`）。工程の中の記録の書き込みは混雑で止めない（`write_event`）。
    始める前に、同じ工程が途中で落ちたときの記録を読んでおく（`interrupted`。始めの書き込みで上書きされるため）。"""
    token, before = _acting.set(True), _interrupted.set(_interrupted_of(job.folder, name))
    try:
        entry: dict[str, Any] = {"step": name, "start": now(), "end": None, "ok": False, "version": upgrade.OWN_VERSION}
        job.data["times"].append(entry)
        job.save()
        value, error = None, None
        try:
            value = call()
            entry["ok"] = True
        except Exception as exc:  # noqa: BLE001 外部コマンド: 工程の失敗は記録に残し、流れ（flow）が出力から読み戻して扱う
            error = exc
        entry["end"] = now()
        job.save()
        return {"data": job.data, "value": value, "error": error}
    finally:
        _acting.reset(token)
        _interrupted.reset(before)
