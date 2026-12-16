"""Issue の操作のうち、`ndf run` と `ndf supervisor` が使う起票・追記・依存の追加と削除と、閉じているかの読み取り、着手の条件の書き込みと読み取り、
承認の前にマージしない指定（ラベル `ndf: approve-before-merge` か本文の文）の読み書き。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Optional

from ndf import identity
from ndf.adapters import github
from ndf.domains.run import approval_text, start_conditions

# 承認の前にマージしない指定のラベル（#6300）。付いた Issue は、ndf run が PR を下書きで出し、マージの前に人の承認を待つ。
# 付けるのは人か `ndf supervisor`（`--ask` の要望を判断が読んだとき）。本文に書いた求めは、ラベルが無くても同じに扱う（#6334）
APPROVAL_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: approve-before-merge"


def file_issue(
    hub: github.GitHub, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = lambda _found: True
) -> str:
    """`title` の Issue を作り、URL を返す。`after`（ISO 8601）より後に更新された Issue に同じ題で `reusable` なものがあれば作らずにその URL。"""
    for found in hub.pages(f"/repos/{hub.repo}/issues", {"state": "all", "since": after}):
        if found.get("title") == title and reusable(found):
            return str(found["html_url"])
    return str(hub.rest("POST", f"/repos/{hub.repo}/issues", {"title": title, "body": text})["html_url"])


def append_to_body(hub: github.GitHub, number: int, section: str) -> None:
    """Issue の本文の末尾にセクションを足す。"""
    body = hub.issue_body(number).body
    hub.rest("PATCH", f"/repos/{hub.repo}/issues/{int(number)}", {"body": f"{body}\n\n{section}"})


def add_blocker(hub: github.GitHub, number: int, blocker_id: int) -> None:
    """Issue `number` の blocked by に、id が `blocker_id` の Issue を足す。"""
    hub.rest("POST", f"/repos/{hub.repo}/issues/{int(number)}/dependencies/blocked_by", {"issue_id": int(blocker_id)})


def remove_blocker(hub: github.GitHub, number: int, blocker_id: int) -> None:
    """Issue `number` の blocked by から、id が `blocker_id` の Issue を外す。"""
    hub.rest("DELETE", f"/repos/{hub.repo}/issues/{int(number)}/dependencies/blocked_by/{int(blocker_id)}")


def is_closed(hub: github.GitHub, number: int) -> bool:
    """Issue が閉じているか。"""
    return bool(hub.rest("GET", f"/repos/{hub.repo}/issues/{int(number)}")["state"] == "closed")


def wait_on(hub: github.GitHub, number: int, unmet: Sequence[str]) -> None:
    """満たせなかった受け入れ条件 `unmet` を本文の `## 着手の条件` に書き、条件待ちのラベルを付ける（#6154）。
    ラベルを先に付ける。本文だけが書かれた間に、条件が揃った後の Issue と読まれないためである（`start_conditions.conditions_settled`）。"""
    hub.rest("POST", f"/repos/{hub.repo}/issues/{int(number)}/labels", {"labels": [start_conditions.LABEL]})
    put_in_body(hub, number, start_conditions.HEADING, start_conditions.conditions_section(unmet))


def put_in_body(hub: github.GitHub, number: int, heading: str, section: str) -> None:
    """Issue の本文の見出し `heading` の章を `section` に置き換える。無ければ末尾に足す（同じ章を積まない。#6245）。"""
    body = hub.issue_body(number).body
    hub.rest("PATCH", f"/repos/{hub.repo}/issues/{int(number)}", {"body": start_conditions.put_section(body, section, heading)})


def start_settled(hub: github.GitHub, number: int) -> bool:
    """本文の `## 着手の条件` が揃った後か（条件があり、条件待ちのラベルが外れている。#6154）。"""
    raw = hub.rest("GET", f"/repos/{hub.repo}/issues/{int(number)}")
    return start_conditions.conditions_settled(raw["body"], (label["name"] for label in raw["labels"]))


def approval_required(hub: github.GitHub, number: int) -> Optional[str]:
    """Issue に承認の前にマージしない指定（`APPROVAL_LABEL`。#6300）か、本文にその求め（#6334）があれば、その出どころ
    （ラベルか、当たった本文の文。#6359）。どちらも無ければ None。"""
    raw = hub.rest("GET", f"/repos/{hub.repo}/issues/{int(number)}")
    if APPROVAL_LABEL in {label["name"] for label in raw["labels"]}:
        return f"ラベル `{APPROVAL_LABEL}` による指定"
    line = approval_text.asking_line(raw["body"])
    return None if line is None else f"本文の文「{line}」"


def require_approval(hub: github.GitHub, number: int) -> None:
    """Issue に承認の前にマージしない指定（`APPROVAL_LABEL`）を付ける（#6300）。"""
    hub.rest("POST", f"/repos/{hub.repo}/issues/{int(number)}/labels", {"labels": [APPROVAL_LABEL]})
