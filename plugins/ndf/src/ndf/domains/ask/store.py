"""質問・回答・受け取りを状態の保存先に残す（#5995）。

1 つの質問に 3 つのファイルを持ち、どれも書き終えてから 1 回だけ名前を付け、上書きしない（`files.publish_record`）。

| ファイル | 書く側 |
| --- | --- |
| `question.json` | 質問を出す側 |
| `settled.json` | 回答する側か、取り下げる側。先に書いた 1 つだけが効く |
| `received.json` | 待つ側か、会話を再開したときの hook。先に書いた 1 つだけが、回答を受け取ったことになる |

待つ側は保存先を読み直すだけで、何も持たない。落ちても、起動し直して同じ質問を待てば続きになる。
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import files, shape
from ndf.domains.ask.files import ANSWERED, RETRACTED, SETTLED, TIMEOUT, WAITING

LIMIT = "ask.wait"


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


def ask_folder(main: str | Path) -> Path:
    """リポジトリ `main` から出した質問の保存先。フォルダは作らない。"""
    return places.resolve("ndf-ask", Path(main))


def keep_applied(main: str, ident: str, applied: Mapping[str, Any]) -> None:
    """Issue を変えた結果を残す。以後のサイクルはこの回答を読まない。"""
    files.publish_record(files.question_file(ask_folder(main), files.APPLIED, ident), applied)


def keep_question(folder: Path, question: Mapping[str, Any], repo: Path, session: Optional[str]) -> dict[str, Any]:
    """質問を残して返す。"""
    return files.publish_question(folder, question, shape.shape_version(), repo, session)


def question_of(folder: Path, ident: str) -> Optional[dict[str, Any]]:
    """質問 1 つと今の状態。無ければ None。"""
    return files.question_at(folder, ident) if shape.is_id(ident) else None


def resolve(folder: Path, start: str) -> list[dict[str, Any]]:
    """ID の始めの部分（`files.SHORT` 文字以上。全部の ID も）に当たる質問を、出した順に並べる。終わった質問も探す（#7572）。"""
    names = [n for n in os.listdir(folder) if n.startswith(start)] if shape.is_start(start) else []
    return sorted((q for n in names if (q := question_of(folder, n)) is not None), key=lambda q: q["asked_at"])


def present_question(folder: Path, ident: str) -> dict[str, Any]:
    """在ると分かっている質問 1 つと今の状態。質問は消さないので、呼ぶ側が 1 度確かめれば無くならない。"""
    found = question_of(folder, ident)
    assert found is not None
    return found


def questions(folder: Path, every: bool) -> list[dict[str, Any]]:
    """残した質問を出した順に並べる。`every` が偽なら、回答を待っているものだけで、終わった質問の中身は読まない。"""
    names = os.listdir(folder) if every else files.names_without(folder, SETTLED)
    found = [q for name in names if (q := question_of(folder, name)) is not None]
    # 有無を確かめた後に終わった質問もあるので、状態でも絞る
    return sorted((q for q in found if every or q["state"] == WAITING), key=lambda q: q["asked_at"])


def settle(folder: Path, ident: str, state: str, value: Mapping[str, Any]) -> Settled:
    """回答（`ANSWERED`）か取り下げ（`RETRACTED`）を書く。先に書かれていれば何も変えず、同じ中身かだけを返す。"""
    applied = files.publish_record(files.question_file(folder, SETTLED, ident), {state: {**value, "at": files.now()}})
    question = present_question(folder, ident)
    first = question["answer"] if state == ANSWERED else question["retracted"]
    # 取り下げの理由と回答した人は違ってもよい。回答は中身が同じときだけ同じとみなす
    same = first is not None and (state == RETRACTED or (first["option"], first["note"]) == (value["option"], value["note"]))
    if state == ANSWERED and not applied and not same:  # 計画が、受けなかったことをオーガナイザーへ知らせる（#7633）
        files.keep_refused(folder, ident, value, _refusal(question))
    return Settled(question, applied, same)


def _refusal(question: Mapping[str, Any]) -> str:
    """終わった質問 `question` が、違う回答を受けない理由。"""
    if question["state"] == RETRACTED:
        return f"質問は取り下げ済み。理由: {question['retracted']['reason']}"
    return f"質問は回答済み。前の回答: {files.said(question['answer'])}"


def wait_answer(folder: Path, ident: str) -> Woke:
    """回答か取り下げが来るか、上限の秒を過ぎるまで読み直す。回答を受け取るのは 1 つの質問につき 1 回だけ。"""
    end = time.monotonic() + limits.seconds(LIMIT)
    while True:
        question = present_question(folder, ident)
        if question["state"] == ANSWERED:
            delivered = files.receive(folder, ident)
            return Woke(present_question(folder, ident), ANSWERED, delivered)
        if question["state"] == RETRACTED:
            return Woke(question, RETRACTED, False)
        if (left := end - time.monotonic()) <= 0:
            return Woke(question, TIMEOUT, False)
        time.sleep(min(limits.value(LIMIT, "interval"), left))
