"""会話で人が値を指定したときの質問（`setting.question` が `given`）を、AI が手順どおりに書いた形で組む補助。

形は Skill development-workflow の references/project-analysis.md の「会話で人が値を指定したとき」が持つ。
"""

from __future__ import annotations

from typing import Any

from ndf import contracts
from ndf.core.setting_decisions import Value

THIS_VALUE, KEPT = "この値にする", "今のままにする"


def _write(key: str, scope: str, value: Value) -> dict[str, Any]:
    return {"key": key, "scope": scope, **({"value": value.value} if value.set else {"unset": True})}


def given_question(key: str, scope: str, now: Value, wanted: Value) -> dict[str, Any]:
    """キー `key` を、今の値 `now` から頼まれた値 `wanted` に変えるかの質問。"""
    return {
        "target": {"kind": "inline", "place": f"{contracts.contracts_dir() / 'data/setting-questions.json'}:1-3", "title": f"設定 {key}"},
        "premise": f"会話で頼まれた値を、設定 {key} に書く前に確かめる",
        "question": f"設定 {key} を、会話で頼まれた値に変えるか",
        "problem": "止まる作業は無い。回答が来るまでは今の設定のまま進める",
        "to_decide": f"設定 {key} に書く値",
        "findings": ["人が会話で値を頼んだ"],
        "source": "ndf-ask:setting",
        "asks_for": "choice",
        "options": [{"label": THIS_VALUE, "changes": "頼まれた値になる"}, {"label": KEPT, "changes": "今の値のまま変わらない"}],
        "recommendation": {"option": THIS_VALUE, "reason": "使われ方に合うため"},
        "setting": {
            "question": "given",
            "choices": [
                {"option": THIS_VALUE, "writes": [_write(key, scope, wanted)]},
                {"option": KEPT, "writes": [_write(key, scope, now)]},
            ],
        },
        "happens_next": "選んだ値を、AI が 1 回だけ書く",
    }
