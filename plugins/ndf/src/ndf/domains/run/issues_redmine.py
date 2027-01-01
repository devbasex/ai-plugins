"""Issue の管理先が Redmine のリポジトリ（`issues.primary: redmine`）の、`ndf run` と `ndf supervisor` のチケットの操作（管理先のアダプター。#6347）。

`issues.GitHubIssues` と同じ名前・同じ役目の口を、既存のチケットの読み書き（`domains/tickets/`。redmine-cli に任せる。#5574）と
棚卸しの Redmine の操作（`backlog/issues_redmine`）で行う。コードと PR は GitHub に置いたまま、チケットだけを Redmine で読み書きする。

GitHub にあって Redmine に無い概念の写し方（#5418 の決定 14 と同じ形。対応先・読み取りだけ・対応先なし）:

| GitHub | Redmine | 扱い |
| --- | --- | --- |
| 本文 | 説明（description） | 対応先。NDF の章は説明の末尾の NDF のまとまり（`core/issue_body.RedmineBodies`）に置き、人の文は書き換えない |
| 閉じる・開き直す | 状態の遷移（`issues.redmine.statuses` の `done`・`reopen`） | 対応先。閉じるときは理由の注記を同じ更新で付ける（`## 進行` に当たる記録） |
| ラベル `ndf: waiting`・`ndf: approve-before-merge` | NDF のまとまりの章 `MARKS` の行 | 対応先。人が付けるときは承認の求めを本文に書く（`approval_text`） |
| ラベル `ndf: operation`（運用の Issue。#7174） | 章 `MARKS` の行 | 対応先。`## 手順` は NDF のまとまりにだけ書き、人の文の同じ章は書き換えない |
| ラベル（範囲の `label:<名前>`） | 章 `MARKS` の行と、トラッカー・優先度の名前 | トラッカー・優先度は読み取りだけ（棚卸しと同じ） |
| マイルストーン | 対象バージョン | 対応先（名前で照らす） |
| ラベル `ndf: running (<マシン>)` | なし | 対応先なし。ロックの SSOT は git の ref で、ラベルは人が見る補助だけだから |
| blocked by（依存） | なし | 対応先なし。関連（relations）は redmine-cli の口が無く、まだ読み書きしない |
| ラベル（NDF が起票した Issue の目印 `ndf: discovered`・`ndf: release-checks`） | 章 `MARKS` の行 | 対応先。一覧は全部の状態のチケットを読み、マーカーで絞る |
| 閉じた理由（「やらない」= not planned） | 状態 `statuses.rejected` | 読み取りだけ。ほかの終了の状態は完了とみなす |
| 起票の本文の `## 着手の条件` | NDF のまとまりの同じ章 | 対応先。NDF が後から書き換える章なので、人の文に置かない |
| 待つ相手が始まったか（`ndf: running` のラベル・閉じる PR） | なし | 対応先なし。閉じたかだけを読む（流している最中かは計画とロックで見る） |
| 担当者（`assignees`） | 担当者（`assigned_to`。1 人） | 対応先。本人を付けるのは、担当者がいないときだけ（#7115）。グループの担当は、本人の担当とみなさない |
| リポジトリの Issue の一覧 | 設定のプロジェクトのうち、抽出条件（`issues.redmine.filter`）に当たるチケット（#7178） | 対応先。番号の名指しと待つ相手は、条件の外でも読む |
| closing keywords（`Closes #<番号>`） | なし | 対応先なし。PR の本文は `Refs #R<番号>` にし、マージの後に `close` で閉じる |
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import redmine
from ndf.core import issue_body, issue_sections, tracker
from ndf.domains.backlog import issues_gh, issues_redmine
from ndf.domains.run import approval_text, criteria_edits, issue_history, leftover, operation, start_conditions
from ndf.domains.run.criteria_edits import Edit
from ndf.domains.run.issues import (
    APPROVAL_LABEL,
    BY_LABEL,
    CLOSED,
    STARTED,
    GitHubIssues,
    Naming,
    Ref,
    ReusedFiling,
    Waiter,
    fact_row,
    referenced_numbers,
)
from ndf.domains.tickets import read, ticket_filter, write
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


def _filed_description(text: str, labels: Sequence[str]) -> str:
    """起票するチケットの説明。本文 `text` の `## 着手の条件` の章とマーカー `labels` は、NDF が後から書き換えられるよう NDF のまとまりに置く。"""
    conditions = start_conditions.conditions_text(text)
    sections = [] if conditions is None else [f"{start_conditions.HEADING}\n\n{conditions}\n"]
    if labels:
        sections.append(_marks_section(labels))
    if not sections:
        return text
    human = start_conditions.drop_section(text, start_conditions.HEADING).rstrip()
    return f"{human}\n\n{issue_body.encode_block(chr(10).join(sections))}"


@dataclass(frozen=True)
class RedmineIssues(ReusedFiling):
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

    def _state_of(self, ticket: tracker.Ticket) -> str:
        """チケットの状態（`issues_gh.STATES` の語）。状態 `statuses.rejected` は「やらない」、ほかの終了の状態は完了とみなす。"""
        if not ticket.is_closed:
            return issues_gh.OPEN
        return issues_gh.NOT_PLANNED if ticket.status_id == self.ctx.cfg.statuses[issues_redmine.REJECTED] else issues_gh.COMPLETED

    def _row(self, ticket: tracker.Ticket) -> dict[str, Any]:
        """チケットを、`ndf supervisor` が読む Issue の一覧の 1 件（GitHub の REST の行と同じキー）にする。"""
        body = issue_body.store_view(ticket.description)
        names = [*marks_of(body), *(n for n in (ticket.tracker_name, ticket.priority_name) if n)]
        version = ticket.fixed_version_name
        return {
            "number": int(ticket.number),
            "title": ticket.subject,
            "body": body,
            **issues_gh.state_fields(self._state_of(ticket)),
            "labels": [{"name": n} for n in names],
            "milestone": None if version is None else {"title": version},
            "user": {"login": ticket.author_name, "id": ticket.author_id},
            "assignees": [] if ticket.assigned_to_id is None else [{"id": ticket.assigned_to_id, "login": ticket.assigned_to_name}],
            "author_association": "MEMBER",
            "html_url": self._url(ticket.number),
            "created_at": ticket.created_on,
            "updated_at": ticket.updated_on,
        }

    # --- 参照 ---

    def link(self, number: int) -> str:
        """チケットの URL。GitHub に書いてよい URL（`issues.redmine.url`）が無ければ `#R<番号>`。"""
        return self._url(number) if self.ctx.cfg.url else tracker.ticket_ref(number)

    def ref(self, number: int) -> str:
        """PR の本文とコミットのメッセージに書く参照で、人が読む文にも使う（`#R<番号>`。GitHub の同じ番号の Issue・PR と取り違えない。#7145）。"""
        return tracker.ticket_ref(number)

    def referenced(self, shown: str) -> bool:
        """`Refs` の参照 `shown` がチケットを指すか（`#R<番号>` と、前に書いた `redmine#<番号>`・`R#<番号>`）。"""
        return tracker.is_ticket_ref(shown)

    # --- 読み取り ---

    def issue(self, number: int) -> dict[str, Any]:
        """AI に渡すチケットの材料（`title`・`body`）。注記は別に渡す（`issue_comments`）。"""
        found = read.ticket(self.ctx, number)
        return {"title": found.subject, "body": issue_body.store_view(found.description)}

    def body(self, number: int) -> str:
        return self._bodies().read(number)

    def _live(self, number: int) -> tracker.Ticket:
        """Redmine から読んだチケット。redmine-cli が無ければ、コピーを使わずに `RedmineError`。"""
        read.client_of(self.ctx)
        return read.ticket(self.ctx, number)

    def authorship(self, number: int, texts: bool) -> issue_history.Authorship:
        """今の題・説明と、だれがいつ書いたかのバージョンの列（#7580）。履歴は 1 回で全文が読めるので `texts` によらない。コピーは使わない。"""
        return issue_history.from_redmine(self._live(number), issue_body.store_view)

    def written_comments(self, number: int) -> list[issue_history.Comment]:
        """注記（書いた人・編集した人・日時）を古い順にすべて（#7580）。編集を見分けられない Redmine（6.0 より前）では `RedmineError`。"""
        return issue_history.comments_from_redmine(self._live(number))

    def is_closed(self, number: int) -> bool:
        """チケットが完了の扱いの状態か。今の状態を読めなければ、前に読んだコピーで決めずに `RedmineError`（#8046）。"""
        return bool(self._live(number).is_closed)

    def reopened_since(self, number: int, since: str) -> bool:
        """時刻 `since`（ISO 8601）より後に、完了の扱いの状態からほかの状態へ変わったか（#8046）。
        どの状態が完了の扱いかは Redmine の状態の一覧で決め、一覧に無い状態があれば `RedmineError`。"""
        changes = issue_history.id_changes(self._live(number), "status_id", since)
        return any(
            read.is_closed_status(self.ctx, number, old) and not read.is_closed_status(self.ctx, number, new) for old, new in changes
        )

    def start_settled(self, number: int, body: Optional[str] = None) -> bool:
        """本文の `## 着手の条件` が揃った後か（条件があり、条件待ちのマーカーが外れている）。
        `body` があれば、条件は今の本文の代わりにそこから読む（承認の検証の基準の本文。#7595）。"""
        now = self.body(number)
        return start_conditions.conditions_settled(now if body is None else body, marks_of(now))

    def is_operation(self, number: int) -> bool:
        """運用の Issue か（マーカー `operation.LABEL`。#7174）。"""
        return operation.LABEL in marks_of(self.body(number))

    def approval_required(self, number: int, body: Optional[str] = None) -> Optional[str]:
        """承認の前にマージしないマーカーか、本文にその求めがあれば、その出どころ（マーカーか、当たった本文の文。#6359）。無ければ None。
        `body` は `start_settled` と同じ。"""
        now = self.body(number)
        if APPROVAL_LABEL in marks_of(now):
            return f"マーカー {BY_LABEL}"
        line = approval_text.asking_line(now if body is None else body, number)
        return None if line is None else f"本文の文「{line}」"

    def closing_numbers(self, body: str) -> list[int]:
        """PR の本文 `body` が、マージの後に閉じるとするチケットの番号。closing keywords の対応先が無いので `Refs #R<番号>` を読み、
        満たせなかった条件を残す PR（閉じない）なら空。"""
        return [] if leftover.read_note(body) is not None else referenced_numbers(body, self.referenced)

    # --- 書き込み ---

    def _writer_id(self) -> Optional[int]:
        return self.my_id()

    def _updated_since(self, after: str) -> Iterable[dict[str, Any]]:
        """探すのは抽出条件で絞らない（条件の外の同じ題は `_usable` が知らせる。#7178）。"""
        found = read.ticket_list(self.ctx, dict(project_id=self.ctx.cfg.project, status_id="*", **redmine.updated_since(after)))
        return map(self._row, found)

    def _usable(self, row: Mapping[str, Any]) -> bool:
        """抽出条件の外のチケットは使うと計画に入らないので、知らせて使わない（#7178）。"""
        if not self.outside_target(row["number"]):
            return True
        print(
            f"{tracker.FILTER_KEY} の外に同じ題のチケット {self.ref(row['number'])} がある。条件の中に起票する",
            file=sys.stderr,
            flush=True,
        )
        return False

    def create(self, title: str, text: str, labels: Sequence[str] = ()) -> dict[str, Any]:
        """チケットを作り、番号と URL（`number`・`html_url`）を返す。`labels` は同じ起票でマーカーとして付ける。
        題と本文が前の起票と同じなら送り直さずにその番号を返し、題だけが同じ（閉じた後の再発など）なら新しく作る。"""
        made = issues_redmine.create_issue(self.ctx, title, _filed_description(text, labels), _keyed_origin(f"{title}\n{text}"))
        number = made.number
        return {"number": int(number), "html_url": self._url(number)}

    def refile(self, number: int, title: str, text: str) -> None:
        """題と人の文（NDF が起票したチケットでは本文の全部）を `title`・`text` に書き直す。NDF のまとまりは残す（#6534）。"""
        issues_redmine.edit_body(self.ctx, number, ticket_filter.filing_text(self.ctx.filter, title, text))
        write.set_attrs(self.ctx, number, {"subject": title})

    def comment(self, number: int, text: str) -> None:
        """注記を足す（GitHub のコメントに当たる）。"""
        write.note(self.ctx, number, "record", issue_body.as_notice(text), _keyed_origin(text))

    def append(self, number: int, section: str) -> None:
        """NDF のまとまりの末尾にセクションを足す。"""
        self._rewrite(number, lambda body: f"{body}\n\n{section}")

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        """NDF のまとまりの見出し `heading` の章を `section` に置き換える。無ければ末尾に足す。"""
        self._rewrite(number, lambda body: start_conditions.put_section(body, section, heading))

    def put_steps(self, number: int, section: str) -> None:
        """NDF のまとまりの `## 手順` の章を `section` に置き換える。無ければ足す。人の文の同じ章は書き換えない（#7174）。"""

        def change(body: str) -> str:
            human, mark, own = body.rpartition(issue_body.SECTIONS_SEPARATOR)
            if not mark:
                return f"{body.rstrip(chr(10))}\n\n{section}" if body.strip() else section
            return human + mark + start_conditions.put_section(own, section, operation.HEADING)

        self._rewrite(number, change)

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None:
        """何もしない。受け入れ条件は人の文（説明の NDF のまとまりの外）にあり、書き換えない。根拠は閉じるときの注記に書く（#6457）。"""

    def revise_criteria(self, number: int, edits: Sequence[Edit], questions: Sequence[str], material: str = "") -> None:
        """直し `edits` の前後の文と、人へ問う `questions` と要求の承認の材料 `material`（#7075）を NDF のまとまりに書く。受け入れ条件の行は人の文にあり、書き換えない（#7034）。
        後の工程の AI は、まとまりの直した後の文を本文と一緒に読む。"""
        if questions:
            self._mark(number, start_conditions.LABEL, True)

        def change(body: str) -> str:
            noted = criteria_edits.with_material(criteria_edits.with_notes(body, edits), material)
            return criteria_edits.with_questions(noted, questions)

        self._rewrite(number, change)

    def close(self, number: int, note: str) -> None:
        """チケットを終了の状態（`statuses.done`）にし、`note` を同じ更新の注記に書く。閉じていれば送らない。"""
        issues_redmine.close_with_comment(self.ctx, number, issue_body.as_notice(note), issues_redmine.DONE, _keyed_origin(note))

    def close_with_note(self, number: int, note: str) -> None:
        """`close` と同じ（閉じるときは、いつも理由を注記に書く）。"""
        self.close(number, note)

    def turn_away(self, number: int, note: str) -> None:
        """チケットを却下の状態（`statuses.rejected`）にし、理由 `note` を同じ更新の注記に書く（#7643）。"""
        issues_redmine.close_with_comment(self.ctx, number, issue_body.as_notice(note), issues_redmine.REJECTED, _keyed_origin(note))

    def reopen(self, number: int) -> bool:
        """閉じていれば開き直す（`statuses.reopen`）。開き直したか。"""
        if not self.is_closed(number):
            return False
        note = "ndf supervisor が開き直した"
        write.set_status(self.ctx, number, "reopen", _keyed_origin(note), issue_body.as_notice(note))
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

    def naming_issues(self, number: int) -> list[Naming]:
        """チケット `number` の本文が挙げるチケット（承認を引き継ぐ元の候補。#7253）。相互参照が無いので、分けた側の本文から探す。
        書けるのはプロジェクトのメンバーだけなので、作者は確かめない。"""
        named = {int(n) for n in re.findall(rf"{tracker.TICKET_MARK_FORMS}(\d+)", self.body(number))} - {number}
        forms = {self._url(number), *(f"{mark}{number}" for mark in ("#R", "redmine#", "R#"))}
        return [Naming(self.ref(n), body, forms) for n, body in sorted(self._bodies().read_many(named).items()) if body]

    def waiters(self, number: int) -> list[Waiter]:
        """本文の `after: #番号` でチケット `number` を待つ、このリポジトリの対象の開いたチケット。blocked by は対応先が無い。"""
        me = (None, number)
        return [
            Waiter(None, r["number"], by_body=True)
            for r in self._list({"status_id": "open"})
            if me in start_conditions.after_refs(r["body"], None)
        ]

    def wait_also(self, waiter: Waiter, numbers: Sequence[int]) -> None:
        """`waiter` の `## 着手の条件` に、チケット `numbers` を待つ `after:` を足す。もう待っているものは足さない。"""
        start_conditions.add_afters(self, waiter.number, None, [f"{start_conditions.AFTER}: #{n}" for n in numbers])

    def share_parent(self, number: int, others: Sequence[int]) -> None:
        """チケット `number` に親チケットがあれば、`others` も同じ親の子にする。"""
        parent = issues_redmine.parent_of(self.ctx, number)
        if parent is None:
            return
        for n in others:
            issues_redmine.set_parent(self.ctx, n, parent, issues_redmine.parent_of(self.ctx, n))

    # --- `ndf supervisor` の一覧 ---

    def _list(self, query: Mapping[str, str]) -> list[dict[str, Any]]:
        return self._sorted_rows(read.target_tickets(self.ctx, query))

    def _sorted_rows(self, found: Sequence[tracker.Ticket]) -> list[dict[str, Any]]:
        return [self._row(t) for t in sorted(found, key=lambda t: int(t.number))]

    def open_rows(self) -> list[dict[str, Any]]:
        """このリポジトリの対象の開いたチケットの一覧。抽出条件に当たるチケットが 1 件も無ければ `ConfigError`（`read.open_targets`）。"""
        return self._sorted_rows(read.open_targets(self.ctx))

    def changed_rows(self, since: str) -> list[dict[str, Any]]:
        """`since` の後に変わった、このリポジトリの対象のチケット（閉じたものも含む）。"""
        return self._list({"status_id": "*", **redmine.updated_since(since)})

    @property
    def target_filter(self) -> Optional[ticket_filter.TicketFilter]:
        """対象のチケットの抽出条件（`issues.redmine.filter`）。無ければ None（#7178）。"""
        return self.ctx.filter

    def left_target(self, numbers: Collection[int], since: str) -> set[int]:
        """対象だったチケット `numbers` のうち、`since` の後に変わって抽出条件から外れたもの。"""
        return read.left_targets(self.ctx, numbers, since)

    def outside_target(self, number: int) -> bool:
        """チケットが抽出条件の外か。"""
        return number not in read.targets_among(self.ctx, [number])

    def waiting_rows(self) -> list[dict[str, Any]]:
        """条件待ちのマーカーの付いた開いたチケット（一覧の行）。"""
        return [r for r in self._list({"status_id": "open"}) if start_conditions.LABEL in marks_of(r["body"])]

    def labeled_rows(self, name: str) -> list[dict[str, Any]]:
        """マーカー `name` の付いたチケット（開いたものも閉じたものも。一覧の行）。"""
        return [r for r in self._list({"status_id": "*"}) if name in marks_of(r["body"])]

    def rows_of(self, numbers: Sequence[int]) -> dict[int, dict[str, Any]]:
        """番号 → チケットの一覧の行。読めない番号は入らない。"""
        return {int(t.number): self._row(t) for query in read.number_queries(numbers) for t in read.ticket_list(self.ctx, query)}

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

    def hold_states(self, refs: Sequence[tuple[str, int]]) -> dict[tuple[str, int], dict[str, bool]]:
        """人の要望で待つ相手が、閉じているか・始まっているか。コードのリポジトリを指す相手はチケットの開閉で、ほかのリポジトリの Issue は
        GitHub で読む。チケットの「始まった」は閉じたかだけで決める（ラベルと閉じる PR の対応先が無い）。"""
        own = [ref for ref in refs if ref[0] == self.repo]
        others = [ref for ref in refs if ref[0] != self.repo]
        found = self.code.hold_states(others) if others else {}
        closed = read.closed_states(self.ctx, [n for _, n in own]).closed
        return {**found, **{ref: {CLOSED: closed[ref[1]], STARTED: closed[ref[1]]} for ref in own if ref[1] in closed}}

    def issue_facts(self, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """チケットごとの題と閉じているか。blocked by は対応先が無いので空。無い番号は入らない。"""
        facts = []
        for number in numbers:
            try:
                found = read.ticket(self.ctx, number)
            except redmine.RedmineError as exc:
                if exc.kind != redmine.Kind.not_found:
                    raise
                continue  # 消えたチケットか、チケットでない番号のブランチ。1 件のために残りを読めなくしない（#7857）
            facts.append(fact_row(int(found.number), found.subject, bool(found.is_closed)))
        return facts

    def updated_at(self, number: int) -> str:
        """チケットが最後に変わった時刻。"""
        return str(read.ticket(self.ctx, number).updated_on)

    def trust_source(self) -> None:
        """作成者と書き込み権限を確かめる口は無い（対応先なし。チケットを書けるのはプロジェクトのメンバーだけ）。"""
        return None

    def my_id(self) -> Optional[int]:
        """チケットの担当者と照らす本人（API キーの利用者）の ID。利用者を読む権限か口が無ければ None（#7113）。"""
        return read.known_user(self.ctx)

    def my_login(self) -> str:
        """`my_id` の利用者のログイン名（#7643）。"""
        return read.client_of(self.ctx).current_login()

    def assignees(self, number: int) -> list[dict[str, Any]]:
        """チケットの担当者（`id` と、`login` に名前）。1 人かグループで、いなければ空（#7115）。"""
        return list(self._row(read.ticket(self.ctx, number))["assignees"])

    def assign_me(self, number: int) -> None:
        """チケットの担当者を本人にする。付けられなければ理由を標準エラーへ出す（#7115）。"""
        write.assign_self(self.ctx, number)

    def set_milestone(self, number: int, name: str) -> None:
        """題 `name` の対象バージョンを割り当てる（同じ名前が 2 つあれば `AmbiguousVersion`）。"""
        pick = issues_redmine.resolve_version(issues_redmine.versions(self.ctx), name, read.project_id(self.ctx))
        issues_redmine.set_version(self.ctx, number, pick.id)

    def add_label(self, number: int, name: str) -> None:
        """ラベルの代わりに、章 `MARKS` に `name` を足す。"""
        self._mark(number, name, True)
