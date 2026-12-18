"""棚卸しの人の判断待ち（承認の要る反映）を `ndf ask` の質問にする・回答を次の棚卸しへ渡す（#6439）。

棚卸しは無人の経路なので、やらない・前倒し・後ろ倒しを反映せずに人の判断待ちとして返す（Skill `backlog-refinement` の決まり）。
1 件ずつ、同じ質問を 2 度出さずに質問にする。承認の回答は、次の棚卸しの起動で `ndf issues rank --approved` へ渡す番号にし、
渡したら受け取りの記録（`ask-applied`）を書いて、その次からは渡さない。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.core import places
from ndf.domains.ask import files, store
from ndf.domains.queue import events
from ndf.domains.queue.decisions import issue_evidence

SOURCE = "ndf-ask:stocktake"
APPROVE, REJECT = "承認する", "反映しない"
OPTIONS = (
    {"label": APPROVE, "changes": "次の棚卸しが、この反映を承認済みとして行う"},
    {"label": REJECT, "changes": "反映しない。Issue は今のまま残り、次の棚卸しがまた判断する"},
)
# 質問の文の先頭の Issue の番号
_ISSUE = re.compile(r"^#(\d+) ")


def _ask_folder(main: str) -> Path:
    return places.resolve("ndf-ask", Path(main))


def _stocktake_asked(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出した棚卸しの質問（取り下げ・回答済みも含む）。"""
    folder = _ask_folder(main)
    found = store.questions(folder, True) if folder.is_dir() else []
    return [q for q in found if q["source"] == SOURCE and q["repo"] == main]


def stocktake_question(row: Mapping[str, Any], link: str) -> dict[str, Any]:
    """人の判断待ち 1 件（Issue・反映の種類・理由）を聞く質問（`ask.schema.json` の `input`）。"""
    what = str(row["action"])
    number = int(row["issue"])
    return {
        "source": SOURCE,
        "question": f"#{number} を{what}にするか",
        "blocked": f"#{number} の{what}は、承認があるまで棚卸しが反映しない",
        "findings": [f"棚卸し（{row['depth']}）の判断: {row['reason']}"],
        "evidence": [issue_evidence(link, "棚卸しが反映を求めた Issue", str(row["reason"]))],
        "options": [dict(o) for o in OPTIONS],
        "recommendation": {"option": APPROVE, "reason": "棚卸しの AI が根拠を読んで求めた。根拠を読み、違えば反映しないを選ぶ"},
    }


def keep_stocktake_question(main: str, row: Mapping[str, Any], link: str) -> bool:
    """質問を状態の保存先に残す。同じ質問がもう出ていれば出さない。出したか。"""
    asked = stocktake_question(row, link)
    if any(q["question"] == asked["question"] and q["state"] == files.WAITING for q in _stocktake_asked(main)):
        return False
    store.keep_question(places.prepare("ndf-ask", Path(main)), asked, Path(main), None)
    return True


def take_approved(main: str) -> list[int]:
    """承認の回答が来て、まだ棚卸しへ渡していない Issue の番号。返した質問には受け取りの記録を書く（次からは返さない）。"""
    folder = _ask_folder(main)
    out = []
    for q in _stocktake_asked(main):
        applied = files.question_file(folder, files.APPLIED, q["id"])
        if q["state"] != files.ANSWERED or applied.exists() or (got := _ISSUE.match(q["question"])) is None:
            continue
        if q["answer"]["option"] == APPROVE:
            out.append(int(got[1]))
        files.publish_record(applied, {"used_by": events.STOCKTAKE, "at": files.now()})
    return sorted(set(out))
