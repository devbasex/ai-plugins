"""棚卸しの人の判断待ち（承認の要る反映）を `ndf ask` の質問にする・回答を次の棚卸しへ渡す（#6439）。

棚卸しは無人の経路なので、やらない・前倒し・後ろ倒しを反映せずに人の判断待ちとして返す（Skill `backlog-refinement` の決まり）。
人へ問うのは、やらない（Issue を閉じる）と、レフェリーが決められなかった前倒し・後ろ倒しだけである（`referee.settle_stocktake`。#6505）。
反映の種類が決まらない「そのほか」は、承認しても何が起きるかを言えないので質問にしない。
1 件ずつ、同じ質問を 2 度出さずに質問にする。承認の回答は、次の棚卸しの起動で `ndf issues rank --approved` へ渡す番号にし、
渡したら受け取りの記録（`ask-applied`）を書いて、その次からは渡さない。
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import places, tracker
from ndf.domains.ask import brief, files, intake, store, window
from ndf.domains.queue import events
from ndf.domains.queue.asked_issue import AskedIssue
from ndf.domains.queue.decisions import issue_evidence

SOURCE = "ndf-ask:stocktake"
APPROVE, REJECT = "承認する", "反映しない"
# 棚卸しの反映の種類（`stocktake.schema.json` の `action`）。そのほかは反映の中身が決まらない
WONT_DO, EARLIER, LATER, OTHER = "やらない", "前倒し", "後ろ倒し", "そのほか"
# 承認できる反映の種類 → 承認した後に次の棚卸しが行うこと
AFTER = {
    WONT_DO: "次の棚卸しが Issue を閉じる",
    EARLIER: "次の棚卸しが Issue を直近のマイルストーンへ移す",
    LATER: "次の棚卸しが Issue を直近から次のマイルストーンへ移す",
}
# 質問の文の先頭の Issue の番号（`#番号` か、Redmine のチケットの `#R番号`・`redmine#番号`・`R#番号`）
_ISSUE = re.compile(rf"^(?:{tracker.TICKET_MARK_FORMS}|#)(\d+) ")


def _ask_folder(main: str) -> Path:
    return places.resolve("ndf-ask", Path(main))


def _stocktake_asked(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出した棚卸しの質問（取り下げ・回答済みも含む）。"""
    folder = _ask_folder(main)
    found = store.questions(folder, True) if folder.is_dir() else []
    return [q for q in found if q["source"] == SOURCE and q["repo"] == main]


def stocktake_question(row: Mapping[str, Any], link: str, name: str, issue: AskedIssue = AskedIssue()) -> dict[str, Any]:
    """人の判断待ち 1 件（Issue・反映の種類・理由）を聞く質問（`ask.schema.json` の `input`）。`name` は人が読む文に書く Issue の番号（`tracker.shown_ref`）、
    `issue` は対象の Issue の今の題と時刻。"""
    what = str(row["action"])
    if what not in AFTER:
        raise ValueError(f"棚卸しの反映の種類「{what}」は、承認した後に何が起きるかが決まらないので人に問わない")
    return {
        "source": SOURCE,
        "question": f"{name} を{what}にするか",
        "blocked": f"{name} の{what}は、承認があるまで棚卸しが反映しない",
        "findings": [f"棚卸し（{row['depth']}）の判断: {row['reason']}"],
        "evidence": [issue_evidence(link, "棚卸しが反映を求めた Issue", str(row["reason"]))],
        "options": [
            {"label": APPROVE, "changes": f"{AFTER[what]}（承認済みとして反映する）"},
            {"label": REJECT, "changes": "反映しない。Issue は今のまま残り、次の棚卸しがまた判断する"},
        ],
        "recommendation": {"option": APPROVE, "reason": "棚卸しの AI が根拠を読んで求めた。根拠を読み、違えば反映しないを選ぶ"},
        brief.ASKS_FOR: "approval",
        brief.TARGET: brief.issue_target(name, issue.title, link, issue.updated),
        brief.BACKGROUND: f"残っている Issue を見直す棚卸しで、{brief.issue_named(name, issue.title)}を{what}にすると判断した。理由: {row['reason']}",
        brief.HAPPENS_NEXT: AFTER[what],
    }


def keep_stocktake_question(main: str, row: Mapping[str, Any], link: str, issue: AskedIssue = AskedIssue()) -> bool:
    """質問を状態の保存先に残す。同じ質問がもう回答を待っていれば出さない。出したか。窓口がフロントなら、オーガナイザーの受け付けに置く。"""
    asked = stocktake_question(row, link, tracker.shown_ref(main, int(row["issue"])), issue)
    # 人へ出すとき文は直るので、出したときの文（`question.json`）で比べる（#6518）
    folder = _ask_folder(main)
    waiting = [q for q in _stocktake_asked(main) if q["state"] == files.WAITING]
    if any(files.kept_row(folder, q["id"])["question"] == asked["question"] for q in waiting):
        return False
    window.put_question(asked, Path(main), Path(main), intake=intake.entry(os.environ, int(row["issue"])))
    return True


def _target_issue(question: Mapping[str, Any]) -> Optional[int]:
    """質問が指す Issue の番号。受け付けの欄が持てばそれを、無ければ質問の文の先頭から読む（人へ出すとき文は直る。#6518）。"""
    held = question.get("intake")
    if held is not None and held["issue"] is not None:
        return int(held["issue"])
    got = _ISSUE.match(question["question"])
    return None if got is None else int(got[1])


def take_approved(main: str) -> list[int]:
    """承認の回答が来て、まだ棚卸しへ渡していない Issue の番号。返した質問には受け取りの記録を書く（次からは返さない）。"""
    folder = _ask_folder(main)
    out = []
    for q in _stocktake_asked(main):
        applied = files.question_file(folder, files.APPLIED, q["id"])
        number = _target_issue(q)
        if q["state"] != files.ANSWERED or applied.exists() or number is None:
            continue
        if q["answer"]["option"] == APPROVE:
            out.append(number)
        files.publish_record(applied, {"used_by": events.STOCKTAKE, "at": files.now()})
    return sorted(set(out))
