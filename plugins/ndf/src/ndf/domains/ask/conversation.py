"""設定の値を選ぶ質問（区分 `ndf-ask:setting`）を `AskUserQuestion` で聞いたときの、入力と回答の検証（#7665）。

`ndf ask open` は、返した入力のハッシュと、見せた選択肢の名前から元の名前への対応を、質問に残す。hook（guard `setting-answer`）は、
人へ出た入力がそれと同じ質問の回答だけを読む。AI が文を変えて聞いた質問では、人が何を見て選んだかが残した質問と違うので、記録しない。
hook から読むので、標準ライブラリと `files` だけを使う。
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.domains.ask import files

# 残した質問の項目: 会話で聞く入力のハッシュと、見せた名前 → 元の選択肢の名前
FIELD = "conversation"
# 回答した人の名前の代わりに残す、回答を受けた所
BY = "端末の会話の AskUserQuestion"


def _asked_hash(asked: Any) -> str:
    return hashlib.sha256(json.dumps(asked, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def asked_fields(asking: Mapping[str, Any], labels: Mapping[str, str]) -> dict[str, Any]:
    """`AskUserQuestion` の入力 `asking` で聞く質問に残す項目。"""
    return {FIELD: {"digest": _asked_hash(asking["questions"]), "labels": dict(labels)}}


def find_asked(folder: Path, repo: Path, tool_input: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """メインディレクトリ `repo` から出した終わっていない質問のうち、入力 `tool_input` で聞いたもの。複数なら、最後に出したもの。

    今聞いた質問はいちばん新しいので、フォルダを新しい順に見て、合った所で止める。設定の値を選ぶ質問は出した後に直せないので、
    出したときの記録だけを読む（hook の時間を、残した質問の数で増やさない）。"""
    digest = _asked_hash(tool_input.get("questions"))
    entries = os.scandir(folder) if folder.is_dir() else ()
    for entry in sorted(entries, key=lambda e: e.stat().st_mtime_ns, reverse=True):
        row = files.kept_row(folder, entry.name)
        if FIELD not in row or row[FIELD]["digest"] != digest or row["repo"] != str(repo):
            continue
        if not files.question_file(folder, files.SETTLED, entry.name).exists():
            return row
    return None


def chosen_answer(question: Mapping[str, Any], tool_input: Mapping[str, Any], tool_response: Any) -> Optional[dict[str, Any]]:
    """人の回答。選択肢に無い文は `note` に残す（設定は書けない）。読めなければ None。"""
    answers = tool_response.get("answers") if isinstance(tool_response, dict) else None
    said = answers.get(tool_input["questions"][0]["question"]) if isinstance(answers, dict) else None
    if not isinstance(said, str) or not said.strip():
        return None
    option = question[FIELD]["labels"].get(said)
    return {"option": option, "note": said if option is None else None, "by": BY, "at": files.now()}
