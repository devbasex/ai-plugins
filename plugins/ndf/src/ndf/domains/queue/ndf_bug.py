"""`ndf supervisor` が利用先で見つけた NDF 自身の不具合の起票（#5897）。

止まりの原因が NDF のコードにあると `ndf run` の止まりの記録（`stops.NDF_FAULT`）から確かめられたときだけ、NDF のリポジトリ（公開）へ
起票し、開いている同じ題か同じ原因（`cause_line`）の Issue があれば追記する（#6075）。環境の値を外し、起票元のリポジトリを本文の先頭と
ラベルに残し、止まった Issue の blocked by に足す（`report_ndf`。#5897）。材料には起票元のラベルのある Issue（`foreign`）を載せる。
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters import github, publish
from ndf.domains.queue.scope import is_issue
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.trackers import Tracker

# NDF 自身の不具合を起票するリポジトリ（公開。#5897）
NDF_REPO = "devbasex/ai-plugins"
# 起票元のラベルの接頭辞。後ろに起票したリポジトリ（owner/name）を付ける
FROM_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: from "
# GitHub のラベルの名前の長さの上限の字数
LABEL_MAX = 50
# 起票の本文で、利用先のメインディレクトリのパスに置き換える文
MAIN_TEXT = "（利用先のリポジトリ）"


class Bug(NamedTuple):
    """起票する NDF の不具合。`fault` は止まりの記録（`stops.fault_note` の値）、題と本文は判断の AI の回答。"""

    fault: Mapping[str, Any]
    title: str
    text: str


def from_label(repo: str) -> str:
    """起票元のラベル（`ndf: from <リポジトリ>`）。"""
    return f"{FROM_LABEL}{repo}"[:LABEL_MAX]


def filed_from(labels: Sequence[str]) -> Optional[str]:
    """起票元のラベルから、起票したリポジトリ。ラベルが無ければ None。"""
    return next((label[len(FROM_LABEL) :] for label in labels if label.startswith(FROM_LABEL)), None)


def cause_line(fault: Mapping[str, Any]) -> str:
    """止まりの記録 `fault`（`stops.fault_note` の値）の原因を表す、本文の 1 行。同じ原因の Issue をこの行で見分ける。"""
    return f"原因の場所: `{fault['where']}`（{fault['error']}）"


def ndf_bug_body(repo: str, source: int, cause: str, text: str) -> str:
    """NDF の不具合の Issue の本文。起票元と原因の行（`cause_line`）を先頭（材料に載る `BODY` 字の中）に置く。"""
    return f"起票元: {repo}（{repo}#{source} がこの不具合で止まった。直すまで blocked by で待たせる）\n{cause}\n\n{text}\n"


def _same_bug(ndf: GitHubIssues, title: str, cause: str) -> Optional[dict[str, Any]]:
    """NDF のリポジトリの開いた Issue のうち本人が作成したもので、原因の行が同じもの、無ければ題が同じもの。どちらも無ければ None。
    検索は起票したばかりの Issue をまだ返さないことがあるので、一覧を読む。"""
    found = [i for i in ndf.open_rows() if is_issue(i) and ndf.is_mine(i)]
    same_cause = (i for i in found if i["body"] is not None and cause in i["body"].splitlines())
    return next(same_cause, None) or next((i for i in found if i["title"] == title), None)


def publishable(hub: github.GitHub, mains: Iterable[str], *texts: str, assume_public: bool = False) -> list[str]:
    """別のリポジトリ `hub` へ書く、判断の AI の文から、利用先の環境の値（メインディレクトリ `mains`・ホーム・メール・手元のアカウントと
    ホスト名・秘密の環境変数の値・公開でないリポジトリへの参照）を落とす（`publish.Publisher.guarded`）。書き先が公開でなければ、落とすのは
    メインディレクトリと秘密だけ。`assume_public` なら、書き先の公開範囲を読まずに公開とみなす。"""
    paths = sorted(mains, key=len, reverse=True)  # 別のメインディレクトリの中にあるものを先に置き換える
    cleaned = []
    for text in texts:
        for path in paths:
            text = text.replace(path, MAIN_TEXT)
        cleaned.append(text)
    writer = publish.Publisher(hub, accounts=publish.local_accounts() | {socket.gethostname()})
    safe, _dropped = writer.guarded(*cleaned, assume_public=assume_public)
    return safe


def report_bug(source_issues: Tracker, hub: github.GitHub, main: str, source: int, bug: Bug) -> int:
    """止まりの記録で確かめた NDF の不具合 `bug` を、NDF のリポジトリ（公開。`hub`）へ起票し、番号を返す。
    同じ題か同じ原因の開いた Issue があれば、起票せず本文に追記する。

    題と本文から利用先の環境の値を落とし（`publishable`）、起票元のリポジトリを本文の先頭とラベル（`from_label`）に残す。
    止まった利用先の Issue の管理先（`source_issues`）の Issue `source` の blocked by に起票した Issue を足し、直しが閉じるまで流さない（#5897）。
    管理先が blocked by を持たなければ（Redmine）足さない。"""
    repo = source_issues.repo
    safe_title, safe_text = publishable(hub, [main], bug.title, bug.text, assume_public=True)
    cause = cause_line(bug.fault)
    body = ndf_bug_body(repo, source, cause, safe_text)
    ndf = GitHubIssues.of(hub)
    found = _same_bug(ndf, safe_title, cause)
    if found is None:
        found = ndf.create(safe_title, body, [from_label(repo)])
    else:
        number = int(found["number"])
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        ndf.append(number, f"## 再発（{now}）\n\n{body}")
        ndf.add_label(number, from_label(repo))
    try:
        source_issues.add_blocker(source, found["id"])
    except github.GitHubError as exc:  # 依存が足せなくても起票は残す。止まった Issue はこの判断ではキューへ戻さない
        print(f"#{source} の blocked by に {hub.repo}#{found['number']} を足せない: {exc}", file=sys.stderr, flush=True)
    return int(found["number"])
