"""質問のファイルを読み、受け取りを書く。待つ側（`store`）と hook が共有する（#6001）。

hook のエントリポイントは `ndf.contracts`（jsonschema を読む）を読めないので、ここは標準ライブラリと保存先の表だけを読む。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths
from ndf.core.json_files import read_json
from ndf.safe_write import publish_new

WAITING, ANSWERED, RETRACTED, TIMEOUT = "waiting", "answered", "retracted", "timeout"
QUESTION, SETTLED, RECEIVED, APPLIED = "ask-question", "ask-settled", "ask-received", "ask-applied"
VERIFICATION = "verification"  # 検証リクエストの `kind`（#6389）


def question_file(folder: Path, row: str, ident: str) -> Path:
    return folder / place_paths.name_in_place(row).replace("<id>", ident)


def publish_record(path: Path, value: Mapping[str, Any]) -> bool:
    return publish_new(path, json.dumps(value, ensure_ascii=False).encode())


def now() -> str:
    return datetime.now(UTC).isoformat()


def _read(path: Path) -> dict[str, Any]:
    """ファイルの中身。まだ無ければ空。"""
    found = read_json(path)
    return {} if found is None else found


def viewed(folder: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """残した質問に、今の状態（回答・取り下げ・受け取り）を足す。検証リクエストには、回答で対象の Issue を変えた結果（`issue`）も足す。"""
    settled = _read(question_file(folder, SETTLED, row["id"]))
    received = _read(question_file(folder, RECEIVED, row["id"]))
    state = next((s for s in (ANSWERED, RETRACTED) if s in settled), WAITING)
    answer = settled.get(ANSWERED)
    viewed = {**row, "state": state, "answer": answer, "retracted": settled.get(RETRACTED), "delivered_at": received.get("at")}
    if row.get("kind") == VERIFICATION:
        viewed["issue"] = read_json(question_file(folder, APPLIED, row["id"]))
    return viewed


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


def unreceived_questions(state_dir: Path, session: str) -> list[dict[str, Any]]:
    """会話 `session` が出し、まだ回答を受け取っていない質問（取り下げたものを除く）を、出した順に並べる。"""
    folder = state_dir / place_paths.rel("ndf-ask")
    names = os.listdir(folder) if folder.is_dir() else []
    found = [q for n in names if not question_file(folder, RECEIVED, n).exists() and (q := question_at(folder, n)) is not None]
    return sorted((q for q in found if q["session"] == session and q["state"] != RETRACTED), key=lambda q: q["asked_at"])


def receive_answers(state_dir: Path, session: str) -> list[dict[str, Any]]:
    """会話 `session` がまだ受け取っていない回答を受け取り、その質問を返す。ほかが先に受け取ったものは返さない。"""
    folder = state_dir / place_paths.rel("ndf-ask")
    return [q for q in unreceived_questions(state_dir, session) if q["state"] == ANSWERED and receive(folder, q["id"])]
