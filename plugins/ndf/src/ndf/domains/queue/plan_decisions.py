"""人が決めたことのファイル（`plan-decisions.json`）: 計画の記録が壊れても、Issue の管理先から作り直せないものだけを引き継ぐ（#8046・#8065）。

計画の記録が正で、このファイルは写しである。計画を書き出すたびに（`plan._publish`）比べ、変わったときだけ、所有者だけが読める一時の名前へ
書いてから置き換える。書けなくても周は止めず、理由を `ndf supervisor --status` に出し、次の書き出しでもう一度試す。

- 引き継ぐもの: リポジトリの一覧（外している途中のものを除く）と、リポジトリごとの `CARRIED`
- 文だけを出すもの: まだ扱っていない要望と、リポジトリごとの `TOLD_ONLY`。済んでいるかもしれないので、もう一度は行わない

記録が壊れるか、DB だけが無くなったら（`refuse_lost`）、`ndf supervisor --rebuild` を打つまで同じ文で止まる。打った後の最初の周が、空の計画へ
引き継ぐものを入れて始める（`restore_plan`）。PostgreSQL の URL では何もしない。

計画の項目を足したら、失うと困るかを決めて `CARRIED`・`TOLD_ONLY` か、`tests/domains/run_queue/test_queue_rebuild.py` の一覧に入れる。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import run_log
from ndf.core import durable_rebuild, tracker
from ndf.core.durable_locks import RebuildNeeded, sqlite_path
from ndf.domains.queue.shape import ANSWERS, HOLDS, NAMED, REBUILT, RELEASE_ANSWER, RELEASE_STOP, new_entry
from ndf.domains.run import record

FILE = "plan-decisions.json"
# リポジトリごとの、引き継ぐ項目と、文だけを出す項目
CARRIED = (HOLDS, RELEASE_STOP, NAMED)
TOLD_ONLY = (ANSWERS, RELEASE_ANSWER)
LOST = "並び順、使用量の合計、失敗の回数"


class Unreadable(RebuildNeeded):
    """人が決めたことのファイルを読めない。人がファイルを除けるまで、引き継ぐものを捨てて進めない。"""


def _decisions_path(folder: Path) -> Optional[Path]:
    """ファイルの場所。計画の記録が SQLite でなければ None。"""
    return None if sqlite_path(record.database_url(folder)) is None else folder / FILE


def save_decisions(folder: Path, state: Mapping[str, Any]) -> Optional[str]:
    """計画 `state` の人が決めたことを、前と変わっていれば書く。書けなければ理由を返す。"""
    path = _decisions_path(folder)
    if path is None:
        return None
    kept = run_log.redact(_taken_from(state))  # 記録の DB と同じく、秘密を伏せて書く
    try:
        if not _same_as_written(path, kept):
            _put_private(path, {"at": record.now(), **kept})
    except OSError as exc:
        return f"{path}: {exc}"
    return None


def _taken_from(state: Mapping[str, Any]) -> dict[str, Any]:
    repos = {
        main: {
            key: value for key, value in {**new_entry(), **entry}.items() if key in {*CARRIED, *TOLD_ONLY}
        }  # 前の形の計画には無い項目がある
        for main, entry in state["repos"].items()
        if not entry["leaving"]
    }
    return {"repos": repos, "wishes": state["wishes"]}


def _same_as_written(path: Path, kept: Mapping[str, Any]) -> bool:
    """今のファイルの中身が、書いた時刻のほかは `kept` と同じか。"""
    try:
        found = read_kept(path)
    except Unreadable:  # noqa: NDF401 ファイル: 計画の記録が正なので、読めない写しは書き直す
        return False
    return path.exists() and {**found, "at": None} == {**kept, "at": None}


def _put_private(path: Path, value: Mapping[str, Any]) -> None:
    """一時の名前へ書いてから置き換える。途中で落ちても、前のファイルの中身がそのまま残る。"""
    tmp = path.with_name(f"{FILE}.tmp")
    tmp.unlink(missing_ok=True)  # 前に落ちた書きかけの権限を引き継がない
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def read_kept(path: Path) -> dict[str, Any]:
    """ファイルの中身。無ければ引き継ぐものの無い中身（`at` が None）、読めないか形が違えば `Unreadable`。"""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        datetime.fromisoformat(found["at"])
        whole = isinstance(found["wishes"], list) and all({*CARRIED, *TOLD_ONLY} <= row.keys() for row in found["repos"].values())
    except FileNotFoundError:
        return {"at": None, "repos": {}, "wishes": []}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Unreadable(_unreadable_text(path, f"{type(exc).__name__}: {exc}"), (path,)) from exc
    if not whole:
        raise Unreadable(_unreadable_text(path, "項目が足りない"), (path,))
    return dict(found)


def _unreadable_text(path: Path, why: str) -> str:
    return (
        f"人が決めたことのファイル {path} を読めない（{why}）。直すか、別の場所へ移してから ndf supervisor --rebuild をもう一度打つ。"
        "移すと、引き継ぐもの無しで作り直す"
    )


# --- 止まる -------------------------------------------------------------------------------


def refuse_lost(folder: Path) -> None:
    """計画の記録が壊れて退避した後か、DB だけが無ければ、空の計画とみなさず `RebuildNeeded`。作り直しを許した後は通す。"""
    refuse_moved_plan(folder)
    if is_db_gone(folder):
        raise RebuildNeeded(plan_lost_text(folder, None))


def refuse_moved_plan(folder: Path) -> None:
    """計画の記録が壊れて退避した後で、作り直しを許していなければ `RebuildNeeded`。"""
    durable_rebuild.refuse_marked(record.database_url(folder), lambda moved: plan_lost_text(folder, moved))


def is_db_gone(folder: Path) -> bool:
    """人が決めたことのファイルがあるのに、計画の記録の DB だけが無いか。作り直しを許した後は偽。"""
    path, db = _decisions_path(folder), folder / record.FILE
    if path is None or not path.exists() or (db.is_file() and db.stat().st_size):
        return False
    return not durable_rebuild.is_allowed(record.database_url(folder))


@contextmanager
def guard_plan(folder: Path) -> Iterator[None]:
    """`folder` の計画の記録を開く・読む間。失っていれば始めず、読む途中で壊れていると分かれば退避し、`plan_lost_text` の文で止まる。"""
    refuse_lost(folder)
    with durable_rebuild.guard_record(record.database_url(folder), lambda moved: plan_lost_text(folder, moved)):
        yield


def plan_lost_text(folder: Path, moved: Optional[str]) -> str:
    """計画の記録を失って止まるときの文。`moved` は退避した先で、None なら DB だけが無い。"""
    what = f"計画の記録が壊れていたので退避した: {moved}" if moved else f"計画の記録 {folder / record.FILE} が無い"
    try:
        kept = _carried_text(read_kept(folder / FILE))
    except Unreadable as exc:
        kept = f"確かめられない。{exc}"
    return (
        f"{what}。引き継げるもの: {kept}。残りは GitHub か Redmine の今の状態から作り直す。失うもの: {LOST}。"
        "直前に送った要望と回答は、ファイルに入っていないことがあるので、作り直した後にもう一度送る。"
        "ndf run と ndf supervisor を止めてから、ndf supervisor --rebuild を打つ"
    )


def carried_counts(found: Mapping[str, Any]) -> dict[str, int]:
    """引き継ぐものの件数。"""
    rows = found["repos"].values()
    return {
        "repos": len(rows),
        HOLDS: sum(len({h["issue"] for h in row[HOLDS]}) for row in rows),
        RELEASE_STOP: sum(row[RELEASE_STOP] is not None for row in rows),
        NAMED: sum(len(row[NAMED]) for row in rows),
    }


def _carried_text(found: Mapping[str, Any]) -> str:
    if found["at"] is None:
        return f"無し（{FILE} が無い）"
    at = datetime.fromisoformat(found["at"]).astimezone()
    return f"{carried_names(found)}（{at:%Y-%m-%d %H:%M} に書いた）"


def carried_names(found: Mapping[str, Any]) -> str:
    """引き継ぐものの種類と件数を並べた文。"""
    got = carried_counts(found)
    return (
        f"リポジトリ {got['repos']} 件、待たせている Issue {got[HOLDS]} 件、「まだ出さない」の回答 {got[RELEASE_STOP]} 件、"
        f"名指しした Issue {got[NAMED]} 件"
    )


# --- 作り直す -----------------------------------------------------------------------------


def untaken_texts(found: Mapping[str, Any]) -> list[str]:
    """引き継がない要望と回答の文。"""
    said = [f"{w['repo']} への要望: {w['text']}" for w in found["wishes"]]
    for main, row in found["repos"].items():
        for answer in row[ANSWERS]:
            reason = f"（{answer['reason']}）" if answer["reason"] else ""
            said.append(
                f"{main} の {tracker.shown_ref(main, answer['issue'])} への回答: {'承認' if answer['approved'] else '却下'}{reason}"
            )
        if row[RELEASE_ANSWER] is not None:
            said.append(f"{main} のバージョンを出すかへの回答: {row[RELEASE_ANSWER]} を出す")
    return said


def gone_repos(found: Mapping[str, Any]) -> list[str]:
    """ディレクトリが無くなったので、計画へ入れられないリポジトリ。"""
    return [main for main in found["repos"] if not Path(main).is_dir()]


def restore_plan(folder: Path, state: dict[str, Any]) -> None:
    """作り直しを許した後の初めの計画 `state` へ、引き継ぐものを入れる。許していなければ（初めて使うとき）何もしない。"""
    if not durable_rebuild.is_allowed(record.database_url(folder)):
        return
    found = read_kept(folder / FILE)
    gone = gone_repos(found)
    for main, row in found["repos"].items():
        if main not in gone:
            state["repos"][main] = {**new_entry(), **{key: row[key] for key in CARRIED}}
    for entry in state["repos"].values():
        entry[REBUILT] = True


def finish_rebuild(folder: Path) -> None:
    """作り直した計画を書いた後に、作り直しを許した目印を消す。"""
    url = record.database_url(folder)
    if durable_rebuild.is_allowed(url):
        durable_rebuild.clear_mark(url)
