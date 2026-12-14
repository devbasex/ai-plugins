"""質問・回答・受け取りを状態の保存先に残す（#5995）。

1 つの質問に 3 つのファイルを持ち、どれも書き終えてから 1 回だけ名前を付け、上書きしない（`places.publish_new`）。

| ファイル | 書く側 |
| --- | --- |
| `question.json` | 質問を出す側 |
| `settled.json` | 回答する側か、取り下げる側。先に書いた 1 つだけが効く |
| `received.json` | 待つ側。書けた 1 つの待ちだけが、回答を受け取ったことになる |

待つ側は保存先を読み直すだけで、何も持たない。落ちても、起動し直して同じ質問を待てば続きになる。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts, internal, limits
from ndf.core import places
from ndf.core.plan.files import read_json
from ndf.domains.ask import shape

LIMIT = "ask.wait"
WAITING, ANSWERED, RETRACTED, TIMEOUT = "waiting", "answered", "retracted", "timeout"
QUESTION, SETTLED, RECEIVED = "ask-question", "ask-settled", "ask-received"


class Settled(NamedTuple):
    """回答か取り下げの結果。`applied` はこの呼び出しで効いたか、`same` は先に効いたものが同じ中身か。"""

    question: dict[str, Any]
    applied: bool
    same: bool


class Woke(NamedTuple):
    """待ちの終わり。`delivered` はこの待ちが回答を受け取ったか。"""

    question: dict[str, Any]
    why: str
    delivered: bool


def _path(folder: Path, row: str, ident: str) -> Path:
    return folder / str(facts.row("ndf-files", row)["path"]).replace("<id>", ident)


def _publish(path: Path, value: Mapping[str, Any]) -> bool:
    return places.publish_new(path, json.dumps(value, ensure_ascii=False).encode())


def _read(path: Path) -> dict[str, Any]:
    """ファイルの中身。まだ無ければ空。"""
    found = read_json(path)
    return {} if found is None else found


def _now() -> str:
    return internal.stamp(time.time())


def keep_question(folder: Path, question: Mapping[str, Any], repo: Path, session: Optional[str]) -> dict[str, Any]:
    """質問を残して返す。"""
    ident = uuid.uuid4().hex
    row = {"version": shape.shape_version(), "id": ident, **question, "repo": str(repo), "session": session, "asked_at": _now()}
    path = _path(folder, QUESTION, ident)
    path.parent.mkdir(mode=0o700)
    _publish(path, row)
    return _viewed(folder, row)


def _viewed(folder: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """残した質問に、今の状態（回答・取り下げ・受け取り）を足す。"""
    settled = _read(_path(folder, SETTLED, row["id"]))
    received = _read(_path(folder, RECEIVED, row["id"]))
    state = next((s for s in (ANSWERED, RETRACTED) if s in settled), WAITING)
    answer = settled.get(ANSWERED)
    return {**row, "state": state, "answer": answer, "retracted": settled.get(RETRACTED), "delivered_at": received.get("at")}


def question_of(folder: Path, ident: str) -> Optional[dict[str, Any]]:
    """質問 1 つと今の状態。無ければ None。"""
    row = read_json(_path(folder, QUESTION, ident)) if shape.is_id(ident) else None
    return None if row is None else _viewed(folder, row)


def _present_question(folder: Path, ident: str) -> dict[str, Any]:
    """在ると分かっている質問 1 つと今の状態。質問は消さないので、呼ぶ側が 1 度確かめれば無くならない。"""
    found = question_of(folder, ident)
    assert found is not None
    return found


def questions(folder: Path, every: bool) -> list[dict[str, Any]]:
    """残した質問を出した順に並べる。`every` が偽なら、回答を待っているものだけ。"""
    found = [q for name in os.listdir(folder) if (q := question_of(folder, name)) is not None]
    return sorted((q for q in found if every or q["state"] == WAITING), key=lambda q: q["asked_at"])


def settle(folder: Path, ident: str, state: str, value: Mapping[str, Any]) -> Settled:
    """回答（`ANSWERED`）か取り下げ（`RETRACTED`）を書く。先に書かれていれば何も変えず、同じ中身かだけを返す。"""
    applied = _publish(_path(folder, SETTLED, ident), {state: {**value, "at": _now()}})
    question = _present_question(folder, ident)
    first = question["answer"] if state == ANSWERED else question["retracted"]
    # 取り下げの理由と回答した人は違ってもよい。回答は中身が同じときだけ同じとみなす
    same = first is not None and (state == RETRACTED or (first["option"], first["note"]) == (value["option"], value["note"]))
    return Settled(question, applied, same)


def wait_answer(folder: Path, ident: str) -> Woke:
    """回答か取り下げが来るか、上限の秒を過ぎるまで読み直す。回答を受け取るのは 1 つの質問につき 1 回だけ。"""
    end = time.monotonic() + limits.seconds(LIMIT)
    while True:
        question = _present_question(folder, ident)
        if question["state"] == ANSWERED:
            delivered = _publish(_path(folder, RECEIVED, ident), {"at": _now()})
            return Woke(_present_question(folder, ident), ANSWERED, delivered)
        if question["state"] == RETRACTED:
            return Woke(question, RETRACTED, False)
        if (left := end - time.monotonic()) <= 0:
            return Woke(question, TIMEOUT, False)
        time.sleep(min(limits.value(LIMIT, "interval"), left))
