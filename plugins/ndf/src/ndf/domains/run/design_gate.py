"""設計の承認の 1 つの形（#6490）: `## 着手の条件` の行 `decide: 設計の承認: <設計の PR>`。

`ndf run` の工程が満たせなかった条件を本文へ書くときも（`start_conditions.conditions_section`）、`ndf supervisor` の計画が条件を読むときも
（`start_conditions.read_conditions`）、この 1 つの形を読む。人に届く設計の承認は、設計の PR へのリンクを持つこの 1 行だけである。

古い形（承認ゲートの区分 `ndf-gate:1` と、工程の名前 `approve_design`）を書いた行は、設計の PR へのリンクがあれば新しい形に読み替える。
古い形で残った承認待ちの行と、その行で出した質問が、新しい形の行と別の承認として 2 つ出ないようにするためである。
"""

from __future__ import annotations

import re
from typing import Optional

from ndf.adapters.github_pulls import pull_url

NAME = "設計の承認"
# 設計の承認の材料を書く章（#7278）。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
MATERIAL_HEADING = "## ndf run がまとめた設計の承認の材料"
# 設計だけを作る回の AI の指示に足す、受け入れ条件と残りの書き方（#7400）。`design_only` がこの回答から、承認の後に実装が残るかを決める
ANSWERS = (
    "- 受け入れ条件は、1 件ずつ本文の文のまま approval_material の criteria に書く。設計の文書（設計書・画面モック）だけで満たす条件は、満たしたとし、"
    "test にファイルの場所か確かめた方法を書く。設計の承認がまだなことを、満たしていない理由にしない\n"
    "- コードを書かないと満たせない条件は、設計に書いただけでは満たしたと数えず、実装の残りとして unmet に書き、unmet_code を真にする\n"
    "- 承認の後に行う作業（起票・ほかの Issue の本文の直し）は、`check: <環境の名前>: <作業と、済んだことの確かめ方>` の 1 行で unmet に書く。"
    "残りがこの行と設計の承認だけなら、unmet_code は偽にする。設計の承認の行は `ndf run` が足す\n"
)
# 古い形の目印: 承認ゲートの区分と、nd-factory が読む工程の名前
_OLD = re.compile(r"ndf-gate:1(?!\d)|\bapprove_design\b")
# 新しい形の頭（#6670）: 名前の後に括弧書き（`（オーナー）` など）を 1 つ置いてよく、その後は行末・区切り（`:`・`。`・`、`・空白）。
# 「設計の承認の後に…」「設計の承認（オーナー）を受けて…」のような、承認の後にすることを書いた文は当てない（#6597）
_HEAD = re.compile(rf"^{NAME}(?:[（(][^（）()]*[）)])?(?=$|[\s:：。、])")
# 設計の PR: PR の URL を先に探し、無ければ `owner/repo#番号`・`#番号`
_PR = (re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+"), re.compile(r"(?:[\w.-]+/[\w.-]+)?#\d+"))

# Issue の URL の `owner/repo`
_REPO = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/")


def condition(pr: str) -> str:
    """設計の PR `pr` の承認を表す、`## 着手の条件` の行の文（行頭の `- ` を除く）。"""
    return f"decide: {NAME}: {pr}"


# PR の URL（リポジトリと番号）
_PULL = re.compile(r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/pull/(?P<number>\d+)")

# これから出す PR を指す、設計の承認の行の文。PR の URL は、PR のマージの後に `ndf run` が埋める（`start_conditions.with_design_pr`）
THIS_PR = condition("<この設計の PR の URL>")


def pr_of(kind: Optional[str], rest: str) -> Optional[str]:
    """条件の行の種類 `kind`（読めなければ None）と種類の後の文 `rest` が設計の承認なら、設計の PR。当たらなければ None。

    新しい形（`decide: 設計の承認: <PR>`）と古い形（`ndf-gate:1`・`approve_design` を含む `decide:`・`human:` か種類の無い行）を読む。
    設計の PR へのリンクの無い行は、どの承認か決まらないので当てない（そのまま方針の選択か人の作業として読む）。"""
    return pr_in(rest) if asks(kind, rest) else None


def pr_in(text: str) -> Optional[str]:
    """文 `text` が持つ設計の PR（PR の URL を先に探し、無ければ `owner/repo#番号`・`#番号`）。無ければ None。"""
    return next((found[0] for found in (p.search(text) for p in _PR) if found is not None), None)


def asks(kind: Optional[str], rest: str) -> bool:
    """条件の行の種類 `kind` と種類の後の文 `rest` が、設計の PR へのリンクの有無によらず設計の承認を書いた行か（`pr_of` の形）。

    設計の承認を待つか（`criteria_marks.design_pending`）と、承認の質問を作るか（`start_conditions.design_approvals`）は、どちらもこの
    1 つの関数で見分ける（#6670）。`decide: 設計の承認: <PR>` のほか、`decide: 設計の承認（オーナー）。…` のような書き方も当てる。"""
    if kind not in ("decide", "human", None):
        return False
    return (kind == "decide" and _HEAD.match(rest) is not None) or _OLD.search(rest) is not None


def pull_of(url: str) -> Optional[tuple[str, int]]:
    """PR の URL のリポジトリ（owner/repo）と番号。PR の URL でなければ None。"""
    found = _PULL.match(url)
    return None if found is None else (found["repo"], int(found["number"]))


def link_of(pr: str, issue_link: str) -> str:
    """設計の PR `pr`（URL・`owner/repo#番号`・`#番号`）の URL。`#番号` は Issue の URL `issue_link` と同じリポジトリの PR とする。"""
    if pr.startswith("https://"):
        return pr
    repo, _, number = pr.partition("#")
    if not repo:
        found = _REPO.match(issue_link)
        repo = "" if found is None else found[1]
    return pull_url(repo, int(number))
