"""質問のファイルを読み、受け取りを書く。待つ側（`store`）と hook が共有する（#6001）。

hook のエントリポイントは `ndf.contracts`（jsonschema を読む）を読めないので、ここは標準ライブラリと保存先の表だけを読む。
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths
from ndf.core.json_files import read_json
from ndf.safe_write import publish_new

WAITING, ANSWERED, RETRACTED, TIMEOUT = "waiting", "answered", "retracted", "timeout"
QUESTION, SETTLED, RECEIVED, APPLIED = "ask-question", "ask-settled", "ask-received", "ask-applied"
# オーガナイザーの受け付け（#6518）: 形を直して人へ出した質問・回答か取り下げを Issue に残したマーカー
FORWARDED, NOTED = "ask-forwarded", "ask-noted"
SPENT = "ask-spent"  # 守りの質問（`permit`）の許しを使ったマーカー（#6703）
APPLYING = "ask-applying-lock"  # 1 つの回答で Issue を変える間の排他（#7247）
REPLIED = "ask-replied"  # 学ぶ問い（`learn`）を終わらせない返事（#6736）
# 質問を残した時刻の項目
ASKED_AT = "asked_at"
VERIFICATION = "verification"  # 検証リクエストの `kind`（#6389）
LEARN = "ndf-ask:learn"  # 学ぶ問いの区分（#6736）
HELD, SENT_ON = "held", "forwarded"  # 受け付け（`intake`）の状態: オーガナイザーが捌くのを待つ・人へ出した（#6518）
SHORT = 8  # 短い ID の長さ。人が書き写して指す（#7572）


def is_learn(question: Mapping[str, Any]) -> bool:
    """学ぶ問いか。回答が任意なので、回答待ちにも知らせにも数えない。"""
    return question.get("source") == LEARN


def in_intake(question: Mapping[str, Any]) -> bool:
    """受け付けにあり、まだ人へ出していないか。"""
    found = question.get("intake")
    return found is not None and found["state"] == HELD


def short_id(ident: str) -> str:
    """短い ID。"""
    return ident[:SHORT]


def question_file(folder: Path, row: str, ident: str) -> Path:
    return folder / place_paths.name_in_place(row).replace("<id>", ident)


def publish_record(path: Path, value: Mapping[str, Any]) -> bool:
    return publish_new(path, json.dumps(value, ensure_ascii=False).encode())


def now() -> str:
    return datetime.now(UTC).isoformat()


def publish_question(folder: Path, question: Mapping[str, Any], version: int, repo: Path, session: Optional[str]) -> dict[str, Any]:
    """質問を残して返す。`version` は質問の形（`ask.schema.json`）のバージョン。"""
    ident = uuid.uuid4().hex
    row = {"version": version, "id": ident, **question, "repo": str(repo), "session": session, ASKED_AT: now()}
    path = question_file(folder, QUESTION, ident)
    path.parent.mkdir(mode=0o700)
    publish_record(path, row)
    return viewed(folder, row)


def _read(path: Path) -> dict[str, Any]:
    """ファイルの中身。まだ無ければ空。"""
    found = read_json(path)
    return {} if found is None else found


def viewed(folder: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """残した質問に、今の状態（回答・取り下げ・受け取り）を足す。検証リクエストには、回答で対象の Issue を変えた結果（`issue`）も足す。
    オーガナイザーの受け付けから人へ出した質問は、形を直した項目で置き換え、受け付けの状態を `forwarded` にする（#6518）。"""
    if row.get("intake") is not None and (forwarded := read_json(question_file(folder, FORWARDED, row["id"]))) is not None:
        intake = {**row["intake"], "state": SENT_ON, "language": forwarded["language"], "forwarded_at": forwarded["at"]}
        row = {**row, **forwarded["question"], "intake": intake}
    settled = _read(question_file(folder, SETTLED, row["id"]))
    received = _read(question_file(folder, RECEIVED, row["id"]))
    state = next((s for s in (ANSWERED, RETRACTED) if s in settled), WAITING)
    answer = settled.get(ANSWERED)
    viewed = {**row, "state": state, "answer": answer, "retracted": settled.get(RETRACTED), "delivered_at": received.get("at")}
    if row.get("kind") == VERIFICATION:
        viewed["issue"] = read_json(question_file(folder, APPLIED, row["id"]))
    if is_learn(row):
        viewed["reply"] = read_json(question_file(folder, REPLIED, row["id"]))
    return viewed


def kept_row(folder: Path, ident: str) -> dict[str, Any]:
    """出したときの質問（人へ出すときに直した項目で置き換える前）。在ると分かっている質問だけを渡す。"""
    return _read(question_file(folder, QUESTION, ident))


def question_at(folder: Path, name: str) -> Optional[dict[str, Any]]:
    """保存先の中のフォルダ `name` の質問と今の状態。質問が無ければ None。"""
    row = read_json(question_file(folder, QUESTION, name))
    return None if row is None else viewed(folder, row)


def receive(folder: Path, ident: str) -> bool:
    """回答を受け取ったマーカーを書く。1 つの質問につき、先に書いた 1 回だけが真。"""
    return publish_record(question_file(folder, RECEIVED, ident), {"at": now()})


def said(answer: Mapping[str, Any]) -> str:
    """回答の選択肢の名前と文を 1 行にする。"""
    return " / ".join(v for v in (answer["option"], answer["note"]) if v is not None)


def _questions_without(state_dir: Path, marker: str) -> list[dict[str, Any]]:
    """`marker` のファイルをまだ持たない質問（学ぶ問いを除く）を、出した順に並べる。"""
    folder = state_dir / place_paths.rel("ndf-ask")
    names = os.listdir(folder) if folder.is_dir() else []
    found = [q for n in names if not question_file(folder, marker, n).exists() and (q := question_at(folder, n)) is not None]
    return sorted((q for q in found if not is_learn(q)), key=lambda q: q[ASKED_AT])


def waiting_questions(state_dir: Path, repo: Path) -> list[dict[str, Any]]:
    """メインディレクトリ `repo` のリポジトリから出し、回答を待っている質問（学ぶ問いを除く）を、出した順に並べる（#7576）。"""
    return [q for q in _questions_without(state_dir, SETTLED) if q["repo"] == str(repo) and q["state"] == WAITING]


def unreceived_questions(state_dir: Path, session: str) -> list[dict[str, Any]]:
    """会話 `session` が出し、まだ回答を受け取っていない質問（取り下げたものと学ぶ問いを除く）を、出した順に並べる。"""
    return [q for q in _questions_without(state_dir, RECEIVED) if q["session"] == session and q["state"] != RETRACTED]


def receive_answers(state_dir: Path, session: str) -> list[dict[str, Any]]:
    """会話 `session` がまだ受け取っていない回答を受け取り、その質問を返す。ほかが先に受け取ったものは返さない。"""
    folder = state_dir / place_paths.rel("ndf-ask")
    return [q for q in unreceived_questions(state_dir, session) if q["state"] == ANSWERED and receive(folder, q["id"])]
