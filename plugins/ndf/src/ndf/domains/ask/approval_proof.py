"""承認の証拠: nd-factory のミッションのセッションで、`ndf` のコマンドで打たれた承認を、本人の回答の証拠と照らす（#7162）。

証拠は、本人がフロントで回答したときに nd ランタイムが root で書き、中の利用者（AI を含む）は読むだけである。形は nd-factory の
`docs/nd-factory/detail/ndf-contract.md` の「承認の証拠」が決める。照らすのは保存先に `mode` のファイルがある所だけで、
無い所（開発のセッションと nd-factory の外）では何も断らない。保存先は環境変数で変えられない（AI が外せるため）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.core.json_files import read_json
from ndf.domains.ask import issue_ask, permit

PLACE = Path("/opt/nd-session/approvals")
# 証拠の `kind`。本番へのマージとリリースの承認は `release`、`ndf ask` の質問は設計の承認・要求の承認・取り返しのつかない操作
RELEASE, QUESTION_KINDS = "release", ("design", "requirement", "irreversible")
# 人だけが回答する決めること（設計の承認・要求の承認・リリースの承認・取り返しのつかない操作）の、`decide:` の行の文に含まれる語（#6518）。`CONDITION` は質問の `decide` が行の文を持つ項目
GATE_WORDS = ("設計の承認", "要求の承認", "リリースの承認", permit.IRREVERSIBLE)
CONDITION = "condition"
# 承認を受けない理由の文に書く、リリースの承認の対象の名前
RELEASE_NAME = "リリース"
# 取り返しのつかない操作の承認を求める区分（Skill `development-workflow` の asking.md の「区分」）。Issue の承認も、流した後に漏れた情報は戻せないので同じに扱う（#7643）
_IRREVERSIBLE_SOURCE = re.compile(rf"ndf-ask:(irreversible|redline:.+)|{re.escape(issue_ask.SOURCE)}")


def demanded() -> bool:
    """この所で証拠を求めるか（`mode` のファイルがあるか）。"""
    return (PLACE / "mode").exists()


def _proof_at(path: Path) -> Optional[dict[str, Any]]:
    """証拠 1 件。無い・読めない・知らないバージョンなら None。"""
    found = read_json(path)
    return found if found is not None and found.get("version") == 1 else None


def _is_for(proof: Mapping[str, Any], repo: str, issue: Optional[int], head: Optional[str]) -> bool:
    """証拠が、この承認（リポジトリ・Issue・承認の材料の先頭）のものか。PR は、本人が読んだものと決まらないので比べない（証拠の形の決まり）。"""
    if head is None or (proof["kind"], proof["issue"], proof["head"]) != (RELEASE, issue, head):
        return False
    return bool(proof["repository"].lower() == repo.lower())


def approval_refusal(repo: str, issue: Optional[int], head: Optional[str], name: str) -> Optional[str]:
    """本番へのマージかリリースの承認を受けない理由。受けるなら None。`issue` は版上げなら None、`head` は承認の材料の先頭（材料に無ければ None）、
    `name` は理由の文に書く対象の名前（Issue の番号は、呼び手が管理先の書き方にする）。

    同じ先頭へ何度か回答していれば、最後の回答だけを数える（承認の後の却下を、前の承認で打ち消させない）。"""
    if not demanded():
        return None
    found = [p for path in PLACE.glob("*.json") if (p := _proof_at(path)) is not None and _is_for(p, repo, issue, head)]
    last = max(found, key=lambda p: datetime.fromisoformat(p["answered_at"]), default=None)
    if last is not None and last["answer"] == "approved":
        return None
    return f"{name} の先頭 {str(head)[:12]} を本人が承認した証拠が無いので、承認を受けない（本人がフロントで回答するのを待つ）"


def needs_proof(question: Mapping[str, Any]) -> bool:
    """回答に証拠が要る質問か。設計の承認・要求の承認・取り返しのつかない操作だけに求める。
    戻し方（`reversible`）を持つ質問には、nd ランタイムが証拠を書かないので求めない（証拠の形の決まり）。"""
    return demanded() and question.get("reversible") is None and is_human_only(question)


def asks_irreversible(question: Mapping[str, Any]) -> bool:
    """取り返しのつかない操作の許しを求める質問か。守りの質問は、操作の種類によらず当たる（#7578）。"""
    if permit.holds_operation(question) or _IRREVERSIBLE_SOURCE.fullmatch(question["source"]) is not None:
        return True
    return "decide" in question and permit.IRREVERSIBLE in question["decide"][CONDITION]


def is_human_only(question: Mapping[str, Any]) -> bool:
    """人だけが回答する承認の質問か。受け付けの質問は置いたときの `gate` で、ほかは決めることの行・守りの質問の操作の種類・区分で決める。"""
    if (held := question.get("intake")) is not None:
        return bool(held["gate"])
    if (decided := question.get("decide")) is not None:
        return any(word in decided[CONDITION] for word in GATE_WORDS)
    if question["source"] == permit.SOURCE:
        return permit.is_irreversible(question)
    return _IRREVERSIBLE_SOURCE.fullmatch(question["source"]) is not None


def question_refusal(question: Mapping[str, Any], option: Optional[str]) -> Optional[str]:
    """設計の承認・要求の承認・取り返しのつかない操作の質問への回答 `option`（文だけなら None）を受けない理由。受けるなら None。"""
    if not needs_proof(question):
        return None
    proof = _proof_at(PLACE / f"{question['id']}.json")
    if proof is not None and proof["request_id"] == question["id"] and proof["kind"] in QUESTION_KINDS and proof["answer"] == option:
        return None
    return f"質問 {question['id']} に本人がこの選択肢で回答した証拠が無いので、回答を受けない（本人がフロントで選択肢を選ぶのを待つ）"
