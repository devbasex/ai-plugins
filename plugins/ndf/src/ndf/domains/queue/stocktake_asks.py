"""棚卸しの人の判断待ち（承認の要る反映）を `ndf ask` の質問にする・回答を次の棚卸しへ渡す（#6439）。

棚卸しは無人の経路なので、やらない・前倒し・後ろ倒しを反映せずに人の判断待ちとして返す（Skill `backlog-refinement` の決まり）。
人へ問うのは、やらない（Issue を閉じる）と、レフェリーが決められなかった前倒し・後ろ倒しだけである（`referee.settle_stocktake`。#6505）。
反映の種類が決まらない「そのほか」は、承認しても何が起きるかを言えないので質問にしない。
1 件ずつ、同じ質問を 2 度出さずに質問にする。承認の回答は、次の棚卸しの起動で `ndf issues rank --approved` へ渡す番号にし、
渡したら受け取りの記録（`ask-applied`）を書いて、その次からは渡さない。
質問の題は人へ出した後に直せるので、承認を渡す Issue と、同じ質問かどうかは、今の題から読まない（#7824）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import tracker
from ndf.domains.ask import brief, files, intake, store, window
from ndf.domains.ask.summary import HAPPENS_NEXT, PREMISE, PROBLEM, TO_DECIDE
from ndf.domains.queue import events
from ndf.domains.queue.asked_issue import AskedIssue

SOURCE = "ndf-ask:stocktake"
APPROVE, REJECT = "承認する", "反映しない"
# 棚卸しの反映の種類（`stocktake.schema.json` の `action`）。そのほかは反映の中身が決まらない
WONT_DO, EARLIER, LATER, OTHER = "やらない", "前倒し", "後ろ倒し", "そのほか"


class _Treatment(NamedTuple):
    """承認できる反映: 承認した後に次の棚卸しが行うことと、質問の文で Issue の後に続けて許しを聞く言い方。"""

    after: str
    may_we: str


_TREATMENTS = {
    WONT_DO: _Treatment("次の棚卸しが Issue を閉じる", "やらないことにして閉じてよいか"),
    EARLIER: _Treatment("次の棚卸しが Issue を直近のマイルストーンへ移す", "前倒しして直近のマイルストーンへ移してよいか"),
    LATER: _Treatment("次の棚卸しが Issue を直近から次のマイルストーンへ移す", "後ろ倒しして直近から次のマイルストーンへ移してよいか"),
}
# レフェリーが判断待ちに決めたことを Issue に残す行で、判断待ちを指す語
PENDING = "棚卸しの判断待ち"
# 承認できる反映の種類 → 承認した後に次の棚卸しが行うこと
AFTER = {kind: treatment.after for kind, treatment in _TREATMENTS.items()}
# 残した質問の、承認を渡す Issue の番号の項目（`ask.schema.json` の `question`）
ABOUT_ISSUE = "about_issue"
# `ABOUT_ISSUE` の無い前の形の質問の文の先頭の Issue の番号（`#番号` か、Redmine のチケットの `#R番号`・`redmine#番号`・`R#番号`）
_ISSUE = re.compile(rf"^(?:{tracker.TICKET_MARK_FORMS}|#)(\d+) ")


def _stocktake_asked(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出した棚卸しの質問（取り下げ・回答済みも含む）。"""
    folder = store.ask_folder(main)
    found = store.questions(folder, True) if folder.is_dir() else []
    return [q for q in found if q["source"] == SOURCE and q["repo"] == main]


def stocktake_question(row: Mapping[str, Any], link: str, name: str, issue: AskedIssue = AskedIssue()) -> dict[str, Any]:
    """人の判断待ち 1 件（Issue・反映の種類・理由）を聞く質問（`ask.schema.json` の `input`）。`name` は人が読む文に書く Issue の番号（`tracker.shown_ref`）、
    `issue` は対象の Issue の今の題と時刻。"""
    what = str(row["action"])
    if what not in AFTER:
        raise ValueError(f"棚卸しの反映の種類「{what}」は、承認した後に何が起きるかが決まらないので人に問わない")
    named, treatment = brief.issue_named(name, issue.title), _TREATMENTS[what]
    return {
        "source": SOURCE,
        "question": f"残っている Issue の見直しで、{named}を{treatment.may_we}",
        PREMISE: f"残っている Issue に取り組むか、いつ取り組むかを見直す作業（棚卸し）の話。対象は {named}",
        PROBLEM: f"棚卸しは「{what}」がよいと判断した。承認があるまで反映せず、Issue は今のまま残る。理由: {row['reason']}",
        TO_DECIDE: f"{named}を{treatment.may_we}。承認すると、{treatment.after}",
        "findings": [f"棚卸し（{row['depth']}）の判断: {row['reason']}"],
        "evidence": [brief.issue_evidence(link, "棚卸しが反映を求めた Issue", str(row["reason"]))],
        "options": [
            {"label": APPROVE, "changes": f"{treatment.after}（承認済みとして反映する）"},
            {"label": REJECT, "changes": "反映しない。Issue は今のまま残り、次の棚卸しがまた判断する"},
        ],
        "recommendation": {"option": APPROVE, "reason": "棚卸しの AI が根拠を読んで求めた。根拠を読み、違えば反映しないを選ぶ"},
        brief.ASKS_FOR: "approval",
        brief.TARGET: brief.issue_target(name, issue.title, link, issue.updated),
        HAPPENS_NEXT: treatment.after,
    }


def keep_stocktake_question(main: str, row: Mapping[str, Any], link: str, issue: AskedIssue = AskedIssue()) -> bool:
    """質問を状態の保存先に残す。同じ質問がもう回答を待っていれば出さない。出したか。窓口がフロントなら、オーガナイザーの受け付けに置く。"""
    number = int(row["issue"])
    asked = stocktake_question(row, link, tracker.shown_ref(main, number), issue)
    # 人へ出すときと出した後に文は直るので、出したときの質問（`question.json`）の Issue と、承認で起きることで比べる
    folder = store.ask_folder(main)
    waiting = [files.kept_row(folder, q["id"]) for q in _stocktake_asked(main) if q["state"] == files.WAITING]
    if any(_target_issue(kept) == number and kept.get(HAPPENS_NEXT) == asked[HAPPENS_NEXT] for kept in waiting):
        return False
    window.put_question({**asked, ABOUT_ISSUE: number}, Path(main), Path(main), intake=intake.entry(os.environ, number))
    return True


def _target_issue(kept: Mapping[str, Any]) -> Optional[int]:
    """出したときの質問 `kept`（`files.kept_row`）が指す Issue の番号。`ABOUT_ISSUE` の無い前の形では、受け付けの欄か、質問の文の先頭から読む。"""
    if ABOUT_ISSUE in kept:
        return int(kept[ABOUT_ISSUE])
    held = kept.get("intake")
    if held is not None and held["issue"] is not None:
        return int(held["issue"])
    got = _ISSUE.match(kept["question"])
    return None if got is None else int(got[1])


def issues_asked(main: str) -> set[int]:
    """棚卸しの質問が、まだ回答を待っている Issue の番号。"""
    folder = store.ask_folder(main)
    found = [_target_issue(files.kept_row(folder, q["id"])) for q in _stocktake_asked(main) if q["state"] == files.WAITING]
    return {n for n in found if n is not None}


def take_approved(main: str) -> list[int]:
    """承認の回答が来て、まだ棚卸しへ渡していない Issue の番号。返した質問には受け取りの記録を書く（次からは返さない）。"""
    folder = store.ask_folder(main)
    out = []
    for q in _stocktake_asked(main):
        applied = files.question_file(folder, files.APPLIED, q["id"])
        number = _target_issue(files.kept_row(folder, q["id"]))
        if q["state"] != files.ANSWERED or applied.exists() or number is None:
            continue
        if q["answer"]["option"] == APPROVE:
            out.append(number)
        files.publish_record(applied, {"used_by": events.STOCKTAKE, "at": files.now()})
    return sorted(set(out))
