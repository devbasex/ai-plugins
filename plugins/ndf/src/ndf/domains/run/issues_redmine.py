"""Issue の管理先が Redmine のリポジトリ（`issues.primary: redmine`）の、`ndf run` と `ndf supervisor` のチケットの操作（管理先のアダプター。#6347）。

`issues.GitHubIssues` と同じ名前・同じ役目の口を、既存のチケットの読み書き（`domains/tickets/`。redmine-cli に任せる。#5574）と
棚卸しの Redmine の操作（`backlog/issues_redmine`）で行う。コードと PR は GitHub に置いたまま、チケットだけを Redmine で読み書きする。

GitHub にあって Redmine に無い概念の写し方（#5418 の決定 14 と同じ形。対応先・読み取りだけ・対応先なし）:

| GitHub | Redmine | 扱い |
| --- | --- | --- |
| 本文 | 説明（description） | 対応先。NDF の章は説明の末尾の NDF のまとまり（`core/issue_body.RedmineBodies`）に置き、人の文は書き換えない |
| 閉じる・開き直す | 状態の遷移（`issues.redmine.statuses` の `done`・`reopen`） | 対応先。閉じるときは理由の注記を同じ更新で付ける（`## 進行` に当たる記録） |
| ラベル `ndf: waiting`・`ndf: approve-before-merge` | NDF のまとまりの章 `MARKS` の行 | 対応先。人が付けるときは承認の求めを本文に書く（`approval_text`） |
| ラベル（範囲の `label:<名前>`） | 章 `MARKS` の行と、トラッカー・優先度の名前 | トラッカー・優先度は読み取りだけ（棚卸しと同じ） |
| マイルストーン | 対象バージョン | 対応先（名前で照らす） |
| ラベル `ndf: running (<マシン>)` | なし | 対応先なし。ロックの SSOT は git の ref で、ラベルは人が見る補助だけだから |
| blocked by（依存） | なし | 対応先なし。関連（relations）は redmine-cli の口が無く、まだ読み書きしない |
| `ndf: go`（作成者の絞り） | なし | 対応先なし。チケットを書けるのはプロジェクトのメンバーだけなので、作成者で絞らない |
| closing keywords（`Closes #<番号>`） | なし | 対応先なし。PR の本文は `Refs redmine#<番号>` にし、マージの後に `close` で閉じる |
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.core import issue_body, issue_sections, tracker
from ndf.domains.backlog import issues_redmine
from ndf.domains.run import approval_text, start_conditions
from ndf.domains.run.issues import APPROVAL_LABEL, BY_LABEL, GitHubIssues, Ref, fact_row
from ndf.domains.tickets import read, write
from ndf.domains.tickets.context import TicketsContext

# GitHub のラベルの代わりに、NDF のまとまりに置く章（1 行に 1 つの名前）
MARKS = "## ndf のマーカー"
# 起票と状態の変更の由来の接頭辞（書き込みの記録で `backlog` と分ける）
_ORIGIN = "run"


def _keyed_origin(text: str) -> str:
    """書き込みの由来。チケットの書き込みは由来ごとに 1 回だけ送るので（`tickets.write`）、中身（題・注記）の要約を添えて別の書き込みと分ける。"""
    return f"{_ORIGIN}:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}"


def marks_of(body: Optional[str]) -> list[str]:
    """本文の章 `MARKS` の名前。章が無ければ空。"""
    found = start_conditions.section_text(body, MARKS)
    return [] if found is None else [line[2:].strip() for line in found.splitlines() if line.startswith("- ") and line[2:].strip()]


def _marks_section(names: Sequence[str]) -> str:
    return f"{MARKS}\n\n" + "".join(f"- {name}\n" for name in names) if names else ""


@dataclass(frozen=True)
class RedmineIssues:
    """Redmine を Issue の管理先にするリポジトリのチケットの操作。`ctx` はチケットの読み書きの文脈、`main` はメインディレクトリ、
    `code` はコードのリポジトリの Issue の操作（ほかのリポジトリの Issue と検索の件数の条件を読む）。"""

    ctx: TicketsContext
    io: issue_body.TicketIO
    main: Path
    code: GitHubIssues
    # closing keywords の対応先が無いので、マージでは閉じず、`close` で閉じる
    closes_on_merge = False

    @property
    def repo(self) -> str:
        """コードのリポジトリ（`<所有者>/<リポジトリ>`）。"""
        return self.code.repo

    def _url(self, number: int) -> str:
        base = self.ctx.cfg.url or self.ctx.cfg.endpoint or tracker.REDMINE
        return f"{base}/issues/{int(number)}"

    def _bodies(self) -> issue_body.RedmineBodies:
        return issue_body.RedmineBodies(self.io)

    def _rewrite(self, number: int, change: Callable[[str], str]) -> None:
        issue_body.rewrite(self._bodies(), issue_body.BodyLocks(self.main), number, change)

    def _row(self, ticket: tracker.Ticket) -> dict[str, Any]:
        """チケットを、`ndf supervisor` が読む Issue の一覧の 1 件（GitHub の REST の行と同じキー）にする。"""
        body = issue_body.store_view(ticket.description)
        names = [*marks_of(body), *(n for n in (ticket.tracker_name, ticket.priority_name) if n)]
        version = ticket.fixed_version_name
        return {
            "number": int(ticket.number),
            "title": ticket.subject,
            "body": body,
            "state": "closed" if ticket.is_closed else "open",
            "labels": [{"name": n} for n in names],
            "milestone": None if version is None else {"title": version},
            "user": {"login": ticket.author_name, "id": ticket.author_id},
            "author_association": "MEMBER",
            "html_url": self._url(ticket.number),
            "created_at": ticket.created_on,
            "updated_at": ticket.updated_on,
        }

    # --- 参照 ---

    def link(self, number: int) -> str:
        """チケットの URL。GitHub に書いてよい URL（`issues.redmine.url`）が無ければ `redmine#<番号>`。"""
        return self._url(number) if self.ctx.cfg.url else tracker.github_ref(number)

    def ref(self, number: int) -> str:
        """PR の本文とコミットのメッセージに書く参照（`redmine#<番号>`。GitHub の同じ番号の Issue と取り違えない）。"""
        return tracker.github_ref(number)

    # --- 読み取り ---

    def issue(self, number: int) -> dict[str, Any]:
        """AI に渡すチケットの材料（`title`・`body`）。注記（履歴）は渡さない。"""
        found = read.ticket(self.ctx, number)
        return {"title": found.subject, "body": issue_body.store_view(found.description)}

    def body(self, number: int) -> str:
        return self._bodies().read(number)

    def is_closed(self, number: int) -> bool:
        return bool(read.ticket(self.ctx, number).is_closed)

    def start_settled(self, number: int) -> bool:
        """本文の `## 着手の条件` が揃った後か（条件があり、条件待ちのマーカーが外れている）。"""
        body = self.body(number)
        return start_conditions.conditions_settled(body, marks_of(body))

    def approval_required(self, number: int) -> Optional[str]:
        """承認の前にマージしないマーカーか、本文にその求めがあれば、その出どころ（マーカーか、当たった本文の文。#6359）。無ければ None。"""
        body = self.body(number)
        if APPROVAL_LABEL in marks_of(body):
            return f"マーカー {BY_LABEL}"
        line = approval_text.asking_line(body, number)
        return None if line is None else f"本文の文「{line}」"

    # --- 書き込み ---

    def file(self, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = lambda _found: True) -> str:
        """`title` のチケットを作り、URL を返す。`after` より後に更新されたチケットに同じ題で `reusable` なものがあれば作らずにその URL。"""
        for found in read.ticket_list(self.ctx, dict(project_id=self.ctx.cfg.project, status_id="*", updated_on=f">={after}")):
            row = self._row(found)
            if row["title"] == title and reusable(row):
                return str(row["html_url"])
        return self._url(issues_redmine.create_issue(self.ctx, title, text, _keyed_origin(title)).number)

    def refile(self, number: int, title: str, text: str) -> None:
        """題と人の文（NDF が起票したチケットでは本文の全部）を `title`・`text` に書き直す。NDF のまとまりは残す（#6534）。"""
        issues_redmine.edit_body(self.ctx, number, text)
        write.set_attrs(self.ctx, number, {"subject": title})

    def comment(self, number: int, text: str) -> None:
        """注記を足す（GitHub のコメントに当たる）。"""
        write.note(self.ctx, number, "record", text, _keyed_origin(text))

    def append(self, number: int, section: str) -> None:
        """NDF のまとまりの末尾にセクションを足す。"""
        self._rewrite(number, lambda body: f"{body}\n\n{section}")

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        """NDF のまとまりの見出し `heading` の章を `section` に置き換える。無ければ末尾に足す。"""
        self._rewrite(number, lambda body: start_conditions.put_section(body, section, heading))

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None:
        """何もしない。受け入れ条件は人の文（説明の NDF のまとまりの外）にあり、書き換えない。根拠は閉じるときの注記に書く（#6457）。"""

    def close(self, number: int, note: str) -> None:
        """チケットを終了の状態（`statuses.done`）にし、`note` を同じ更新の注記に書く。閉じていれば送らない。"""
        issues_redmine.close_with_comment(self.ctx, number, note, issues_redmine.DONE, _keyed_origin(note))

    def reopen(self, number: int) -> bool:
        """閉じていれば開き直す（`statuses.reopen`）。開き直したか。"""
        if not self.is_closed(number):
            return False
        note = "ndf supervisor が開き直した"
        write.set_status(self.ctx, number, "reopen", _keyed_origin(note), note)
        return True

    def _mark(self, number: int, name: str, on: bool) -> None:
        def change(body: str) -> str:
            now = marks_of(body)
            if (name in now) == on:
                return body
            names = [*now, name] if on else [n for n in now if n != name]
            if not names:
                return start_conditions.drop_section(body, MARKS)
            return start_conditions.put_section(body, _marks_section(names), MARKS)

        self._rewrite(number, change)

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        """満たせなかった受け入れ条件を `## 着手の条件` に書き、条件待ちのマーカーを付ける。マーカーを先に付ける（`GitHubIssues.wait_on` と同じ理由）。"""
        self._mark(number, start_conditions.LABEL, True)
        self.put_in_body(number, start_conditions.HEADING, start_conditions.conditions_section(unmet))

    def unlabel_waiting(self, number: int) -> None:
        self._mark(number, start_conditions.LABEL, False)

    def require_approval(self, number: int) -> None:
        self._mark(number, APPROVAL_LABEL, True)

    def add_criterion(self, number: int, text: str) -> None:
        """NDF のまとまりの末尾に `## 受け入れ条件` の章を足す。人の文の中の同じ章は書き換えない（#6587）。"""
        self.append(number, f"{issue_sections.HEADING}\n\n- [ ] {text}\n")

    def mark_running(self, number: int, who: str, on: bool) -> None:
        """対応先なし（ロックの SSOT は git の ref）。"""

    def issue_id(self, number: int, repo: Optional[str] = None) -> int:
        """チケットの番号。関連はまだ読み書きしないので、`repo` は使わない。"""
        return int(number)

    def add_blocker(self, number: int, blocker_id: int) -> None:
        """対応先なし（チケットの関連はまだ読み書きしない）。"""

    def remove_blocker(self, number: int, blocker_id: int) -> None:
        """対応先なし。"""

    # --- `ndf supervisor` の一覧 ---

    def _list(self, query: Mapping[str, str]) -> list[dict[str, Any]]:
        found = read.ticket_list(self.ctx, dict(query, project_id=self.ctx.cfg.project))
        return [self._row(t) for t in sorted(found, key=lambda t: int(t.number))]

    def open_rows(self) -> list[dict[str, Any]]:
        """設定のプロジェクトの開いたチケットの一覧。"""
        return self._list({"status_id": "open"})

    def changed_rows(self, since: str) -> list[dict[str, Any]]:
        """`since` の後に変わったチケット（閉じたものも含む）。"""
        return self._list({"status_id": "*", "updated_on": f">={since}"})

    def waiting_rows(self) -> list[dict[str, Any]]:
        """条件待ちのマーカーの付いた開いたチケット（一覧の行）。"""
        return [r for r in self.open_rows() if start_conditions.LABEL in marks_of(r["body"])]

    def condition_states(self, refs: Sequence[Ref], queries: Sequence[str]) -> tuple[dict[Ref, bool], dict[str, int]]:
        """同じリポジトリの名指し（`#<番号>`）はチケットの開閉で、ほかのリポジトリの Issue と検索の件数は GitHub で読む。"""
        own = [ref for ref in refs if ref[0] is None]
        others = [ref for ref in refs if ref[0] is not None]
        closed: dict[Ref, bool] = {}
        counts: dict[str, int] = {}
        if others or queries:
            closed, counts = self.code.condition_states(others, queries)
        states = read.closed_states(self.ctx, [n for _, n in own])
        closed.update({ref: states.closed[ref[1]] for ref in own if ref[1] in states.closed})
        return closed, counts

    def issue_facts(self, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """チケットごとの題と閉じているか。blocked by は対応先が無いので空。"""
        found = [read.ticket(self.ctx, n) for n in numbers]
        return [fact_row(int(t.number), t.subject, bool(t.is_closed)) for t in found]

    def trust_source(self) -> None:
        """作成者と書き込み権限を確かめる口は無い（対応先なし。チケットを書けるのはプロジェクトのメンバーだけ）。"""
        return None

    def set_milestone(self, number: int, name: str) -> None:
        """題 `name` の対象バージョンを割り当てる（同じ名前が 2 つあれば `AmbiguousVersion`）。"""
        pick = issues_redmine.resolve_version(issues_redmine.versions(self.ctx), name, read.project_id(self.ctx))
        issues_redmine.set_version(self.ctx, number, pick.id)

    def add_label(self, number: int, name: str) -> None:
        """ラベルの代わりに、章 `MARKS` に `name` を足す。"""
        self._mark(number, name, True)
