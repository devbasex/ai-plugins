"""`ndf queue` が利用先で見つけた NDF 自身の不具合の起票（#5897）。

止まりが NDF の不具合なら NDF のリポジトリ（公開）へ起票し、同じ題があれば追記する。環境の値を外し、起票元のリポジトリを本文の先頭と
ラベルに残し、止まった Issue の blocked by に足す（`report_ndf`。#5897）。材料には起票元のラベルのある Issue（`foreign`）を載せる。
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Optional

from ndf import identity
from ndf.adapters import github, publish
from ndf.domains.run import issues

# NDF 自身の不具合を起票するリポジトリ（公開。#5897）
NDF_REPO = "devbasex/ai-plugins"
# 起票元のラベルの接頭辞。後ろに起票したリポジトリ（owner/name）を付ける
FROM_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: from "
# GitHub のラベルの名前の長さの上限の字数
LABEL_MAX = 50
# 起票の本文で、利用先のメインディレクトリのパスに置き換える文
MAIN_TEXT = "（利用先のリポジトリ）"


def from_label(repo: str) -> str:
    """起票元のラベル（`ndf: from <リポジトリ>`）。"""
    return f"{FROM_LABEL}{repo}"[:LABEL_MAX]


def filed_from(labels: Sequence[str]) -> Optional[str]:
    """起票元のラベルから、起票したリポジトリ。ラベルが無ければ None。"""
    return next((label[len(FROM_LABEL) :] for label in labels if label.startswith(FROM_LABEL)), None)


def ndf_bug_body(repo: str, source: int, text: str) -> str:
    """NDF の不具合の Issue の本文。起票元を先頭（材料に載る `BODY` 字の中）に置く。"""
    return f"起票元: {repo}（{repo}#{source} がこの不具合で止まった。直すまで blocked by で待たせる）\n\n{text}\n"


def _same_bug(hub: github.GitHub, title: str) -> Optional[dict[str, Any]]:
    """NDF のリポジトリの開いた Issue のうち、題が同じもの（同じ形の不具合）。無ければ None。"""
    words = title.replace('"', " ")
    query = f'repo:{hub.repo} is:issue is:open in:title "{words}"'
    found = hub.rest("GET", "/search/issues", params={"q": query, "per_page": 100})["items"]
    return next((i for i in found if i["title"] == title), None)


def _publishable(hub: github.GitHub, main: str, *texts: str) -> list[str]:
    """公開のリポジトリへ書く文から、利用先の環境の値（メインディレクトリ・ホーム・メール・手元のアカウントとホスト名・
    秘密の環境変数の値・公開でないリポジトリへの参照）を落とす（`publish.Publisher.guarded`）。"""
    writer = publish.Publisher(hub, accounts=publish.local_accounts() | {socket.gethostname()})
    safe, _dropped = writer.guarded(*(t.replace(main, MAIN_TEXT) for t in texts), assume_public=True)
    return safe


def report_bug(source_hub: github.GitHub, hub: github.GitHub, main: str, source: int, title: str, text: str) -> int:
    """止まりが NDF の不具合なら、NDF のリポジトリ（公開。`hub`）へ起票し、番号を返す。同じ題の開いた Issue があれば本文に追記する。

    題と本文から利用先の環境の値を落とし（`_publishable`）、起票元のリポジトリを本文の先頭とラベル（`from_label`）に残す。
    止まった利用先（`source_hub`）の Issue `source` の blocked by に起票した Issue を足し、直しが閉じるまで流さない（#5897）。"""
    repo = source_hub.repo
    safe_title, safe_text = _publishable(hub, main, title, text)
    body = ndf_bug_body(repo, source, safe_text)
    found = _same_bug(hub, safe_title)
    if found is None:
        found = hub.rest("POST", f"/repos/{hub.repo}/issues", {"title": safe_title, "body": body, "labels": [from_label(repo)]})
    else:
        number = int(found["number"])
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        issues.append_to_body(hub, number, f"## 再発（{now}）\n\n{body}")
        hub.rest("POST", f"/repos/{hub.repo}/issues/{number}/labels", {"labels": [from_label(repo)]})
    try:
        source_hub.rest("POST", f"/repos/{repo}/issues/{int(source)}/dependencies/blocked_by", {"issue_id": int(found["id"])})
    except github.GitHubError as exc:  # 依存が足せなくても起票は残す。止まった Issue はこの判断では待ち行列へ戻さない
        print(f"#{source} の blocked by に {hub.repo}#{found['number']} を足せない: {exc}", file=sys.stderr, flush=True)
    return int(found["number"])
