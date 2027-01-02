"""承認・却下に回答した人の名前（`--by`）の、受け渡しの形と報告の文（#8248）。

名前は計画と `ndf run` の記録・結果だけに出し、Issue・PR・コミットと、AI へ渡す材料には書かない。
"""

from __future__ import annotations

from typing import NamedTuple, Optional

# 名前を渡す引数
BY_OPTION = "--by"
# 記録の項目: 回答した人の名前（省けば None）・人の最後の回答の文
ANSWERED_BY, LAST_ANSWER = "answered_by", "last_answer"


class Reply(NamedTuple):
    """人の承認の回答: 承認か・却下の理由・回答した人の名前。"""

    approved: bool
    reason: Optional[str] = None
    by: Optional[str] = None


def answerer(by: Optional[str]) -> str:
    """報告に出す、承認・却下に回答した人。"""
    return f"回答した人: {by or '名前なし'}"


def with_answerer(said: str, by: Optional[str]) -> str:
    """人の回答 `said` に、回答した人を添えた文。"""
    return f"{said}（{answerer(by)}）"
