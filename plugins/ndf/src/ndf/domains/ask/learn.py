"""学ぶ問い（区分 `ndf-ask:learn`）: 作っているものの例で観点を予想してもらう、回答が任意の質問（#6736。設計は docs/ndf/detail/beginner-mode.md の「学ぶ問い」）。

- 工程を待たせない: `ndf ask open` は残すだけで、待ちのコマンドも知らせも出さない。会話と `ndf supervisor` は回答待ちに数えない
- 一覧に出さない: `ndf ask list --kind learn` でだけ返す
- 回答は人だけが記録する。`EXPLAIN` と `LATER` は質問を終わらせずに残し、後から回答できる

形は `ask.schema.json` の `learn_input`（出す形）と `learn`（残した形）にある。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core import settings as core_settings
from ndf.core.json_files import write_json
from ndf.domains.ask import files
from ndf.domains.ask.beginner_stage import is_beginner, stage_row

SOURCE = files.LEARN
# `ndf ask list --kind` の値
KIND = "learn"
EXPLAIN, LATER = "説明してほしい", "あとで"
# 回答の代わりに選べる、質問を終わらせない返事
REPLIES = (EXPLAIN, LATER)
HUMAN_ONLY = "学ぶ問いへの回答は人だけが記録する。AI の中で動くコマンドからは受けない（回答を待たずに作業を続ける）"


def open_problem(given: Mapping[str, Any], asked: Sequence[Mapping[str, Any]], cwd: Path, env: Mapping[str, str]) -> Optional[str]:
    """形の合った学ぶ問い `given` を出せない理由。出せるなら None。`asked` は同じリポジトリから出した質問（終わったものも）。"""
    if not is_beginner(stage_row(core_settings.opened_from(cwd, env))):
        return "ビギナーモードの利用者にだけ出す。問わずに作業を続ける"
    for q in asked:
        if files.is_learn(q) and q["state"] != files.RETRACTED and (q["issue"], q["phase"]) == (given["issue"], given["phase"]):
            return f"Issue {given['issue']} のこの場面（{given['phase']}）には {q['id']} を出している。場面ごとに多くて 1 つにする"
    return None


def answer_names(question: Mapping[str, Any]) -> list[str]:
    """回答に選べる名前。"""
    return [*(o["label"] for o in question["options"]), *REPLIES]


def wrong_answer(question: Mapping[str, Any], option: Optional[str], note: Optional[str]) -> Optional[str]:
    """回答の誤り。受けるなら None。"""
    if option is None and (note is None or not note.strip()):
        return "--option か --note を渡す"
    if option is not None and option not in answer_names(question):
        return f"選択肢に無い名前: {option}（選択肢: {'・'.join(answer_names(question))}）"
    return None


def keep_reply(folder: Path, ident: str, value: Mapping[str, Any]) -> None:
    """`REPLIES` の返事を残す。選び直したら新しいもので置き換える。"""
    write_json(files.question_file(folder, files.REPLIED, ident), {**value, "at": files.now()})
