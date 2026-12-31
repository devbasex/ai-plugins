"""設定の質問の表（`contracts/data/setting-questions.json`）の読み手と、キーが属する質問（#7908。設計は issues/7718/design.md）。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ndf import contracts

TABLE = "data/setting-questions.json"
SCHEMA = contracts.schema_path("setting-questions")
# 質問 1 件（スキーマで確かめた辞書）
Question = Mapping[str, Any]
# 名前の前の部分だけでキーを受け持つ行の、末尾の記号
REST = "*"
# 人が値を選んだ質問の ID を渡す、設定を書くコマンドの引数
CHOICE_OPTION = "--choice"


class QuestionError(contracts.ContractError):
    """設定の質問の表が無い・形が違う。"""


@contracts.cached_reader
def question_table() -> dict[str, Question]:
    """質問の ID → 質問（出す順）。"""
    raw = contracts.load_as(TABLE, QuestionError)
    contracts.require_schema(raw, SCHEMA, QuestionError, f"設定の質問の表 {TABLE}")
    return {q["id"]: q for q in raw["questions"]}


def names_of(question: Question) -> list[str]:
    """質問が受け持つキーの名前と、名前の前の部分（末尾が `*`）。"""
    return [*question["values"], *question["ai_keys"]]


def name_covers(name: str, key: str) -> bool:
    """表の名前 `name` が、キー `key` を受け持つか。"""
    return key.startswith(name.removesuffix(REST)) if name.endswith(REST) else key == name


def owning_questions(key: str, rows: Iterable[Question]) -> list[str]:
    """キー `key` が属する質問の ID。いちばん詳しい名前（キーの名前そのもの、次に長い前の部分）の質問に属する。1 件でなければ表の誤り。"""
    found = [(not name.endswith(REST), len(name), q["id"]) for q in rows for name in names_of(q) if name_covers(name, key)]
    best = max((row[:2] for row in found), default=None)
    return [row[2] for row in found if row[:2] == best]
