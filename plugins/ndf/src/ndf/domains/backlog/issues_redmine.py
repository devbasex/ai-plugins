"""Redmine のチケットの棚卸し向けの読み書き（`issues_gh` と同じ役目の関数を、Redmine の語で行う。#5418 の決定 9・14）。

- 読み取りは `domains/tickets/read.py` の `open_targets`・`target_tickets`・`version_list`・`ticket` だけ、書き込みは `write.py` の関数だけを使う
- 一覧はこのリポジトリの対象だけ（`read.target_tickets`。抽出条件が無ければ設定のプロジェクトだけで、`include_subprojects` が偽なら、`read.ticket_list` が `subproject_id=!*` を付けてサブプロジェクトを含めない）
- 棚卸しの形では、マイルストーンは対象バージョンの名前、ラベルはトラッカーと優先度の名前（名前で分類する）
- 対象バージョンは名前でなく ID と所有するプロジェクトで持つ（同じ名前のバージョンが共有で 2 つ見えることがある）
- 対応先の無い操作は関数を置かず、`UNSUPPORTED` に理由を持たせる。呼び出し側が行わずに報告へ出す
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Optional

from ndf.core import issue_body
from ndf.core.issue_body import Written
from ndf.core.tracker import Ticket, WriteResult
from ndf.domains.tickets import read, write
from ndf.domains.tickets.context import TicketsContext

# 棚卸しの語の操作 → 行わない理由（決定 14 の「対応先なし」と「読み取りだけ」の行）
UNSUPPORTED: dict[str, str] = {
    "rank_table": "順位の表（マイルストーンの説明）は Redmine に対応先が無い。順位は棚卸しの報告に出す",
    "milestone_create": "対象バージョンの作成と順序の変更は行わない（既にあるバージョンの割り当てだけ行う）",
    "labels": "種類・重要度のラベルは、トラッカー・優先度として読むだけで付け替えない（利用先の分類を棚卸しが書き換えない）",
    "title": "チケットの題の変更は行わない（棚卸しが書くのは本文・対象バージョン・親チケット・状態・注記だけ）",
}
_ORIGIN = "backlog"
REJECTED, DONE = "rejected", "done"
# 結果の JSON で、行わなかった操作の一覧を持つキー（`not_done` の要素）
NOT_DONE = "not_done"


def not_done(operation: str, reason: Optional[str] = None, **extra: Any) -> dict[str, Any]:
    """行わなかった操作 1 件。理由を省けば `UNSUPPORTED` の理由を使う。"""
    return dict(operation=operation, reason=UNSUPPORTED[operation] if reason is None else reason, **extra)


class Version(NamedTuple):
    """対象バージョン。`project_id` は所有するプロジェクト（共有されたバージョンは設定のプロジェクトと違う）。"""

    id: int
    name: str
    project_id: Optional[int]
    sharing: Optional[str] = None
    status: Optional[str] = None


class AmbiguousVersion(Exception):
    """名前から 1 つのバージョンに決められない（同じ名前が 2 つ以上、または無い）。`candidates` は候補（無ければ空）。"""

    def __init__(self, name: str, candidates: Sequence[Version]) -> None:
        shown = "・".join(f"ID {c.id}（所有: プロジェクト {c.project_id}）" for c in candidates)
        super().__init__(
            f"対象バージョン {name!r} が{'複数ある: ' + shown if candidates else '見つからない'}（変えない。名前か ID を指定し直す）"
        )
        self.name = name
        self.candidates = tuple(candidates)


def _id_name_of(ticket: Ticket, key: str) -> Optional[dict[str, Any]]:
    """`<key>_id` と `<key>_name` を持つ値（ID も名前も無ければ `None`）。"""
    ident, name = ticket.raw[f"{key}_id"], ticket.raw[f"{key}_name"]
    return None if ident is None and name is None else dict(id=ident, name=name)


def _name_of(ticket: Ticket, key: str) -> Optional[str]:
    """`<key>_name` の値（無ければ `None`）。"""
    found = _id_name_of(ticket, key)
    return None if found is None else found["name"]


def _human_body(description: str) -> str:
    """棚卸しが読み書きする本文。NDF のまとまりを除いた人が書いた部分（まとまりの前の文と後ろの文）。"""
    split = issue_body.split_body(description)
    return split.before + split.after


def _backlog_state(ticket: Ticket) -> str:
    """チケットの状態を棚卸しの語（`open`・`closed`）にする。"""
    return "closed" if ticket.is_closed else "open"


def _as_issue(ticket: Ticket) -> dict[str, Any]:
    """`Ticket` を棚卸しの形にする。マイルストーンは対象バージョンの名前、ラベルはトラッカーと優先度の名前。"""
    tracker, priority, version = (_id_name_of(ticket, k) for k in ("tracker", "priority", "fixed_version"))
    return dict(
        number=int(ticket.number),
        title=ticket.subject,
        body=_human_body(ticket.description),
        state=_backlog_state(ticket),
        milestone=None if version is None else version["name"],
        labels=[x["name"] for x in (tracker, priority) if x is not None and x["name"] is not None],
        created_at=ticket.created_on,
        updated_at=ticket.updated_on,
        parent=ticket.parent_id,
        tracker=tracker,
        priority=priority,
        fixed_version=version,
        holders=[] if ticket.assigned_to_id is None else [ticket.assigned_to_id],
    )


def open_issues(ctx: TicketsContext) -> list[dict[str, Any]]:
    """このリポジトリの対象の開いたチケットを番号の順にすべて読む。"""
    return sorted((_as_issue(t) for t in read.open_targets(ctx)), key=lambda i: i["number"])


def closed_since(ctx: TicketsContext, since: str) -> list[dict[str, Any]]:
    """`since`（ISO 8601）以降に閉じた、このリポジトリの対象のチケットの番号と対象バージョンの名前。"""
    found = read.target_tickets(ctx, dict(status_id="closed", closed_on=f">={since}"))
    return [
        dict(number=int(t.number), milestone=_name_of(t, "fixed_version"))
        for t in found
        if t.closed_on is not None and t.closed_on >= since
    ]


def issue(ctx: TicketsContext, n: int) -> dict[str, Any]:
    """1 件を棚卸しの形で読む。"""
    return _as_issue(read.ticket(ctx, n))


def human_part(body: str) -> str:
    """`issue_body.store_view` の形の本文 `body` のうち、人が書いた部分（棚卸しが読み書きする本文）。"""
    return body.partition(f"\n{issue_body.SECTIONS_SEPARATOR}\n")[0]


def ticket_links(ctx: TicketsContext, n: int) -> dict[str, Any]:
    """子のチケットの番号（閉じたものも）と、閉じた時刻。"""
    params = dict(project_id=str(read.project_id(ctx)), status_id="*", parent_id=str(n))
    return dict(children=sorted(int(t.number) for t in read.ticket_list(ctx, params)), closed_at=read.ticket(ctx, n).closed_on)


def search_tickets(ctx: TicketsContext, words: str, most: int) -> tuple[list[dict[str, Any]], bool]:
    """`words` で探したチケット（閉じたものも）の番号・題・状態の先頭の `most` 件と、当たりをすべて返せたか。"""
    found = read.search_all(ctx, words)
    rows = [{"number": r["number"], "title": r["title"], "state": "closed" if r["closed"] else "open"} for r in found.results[:most]]
    return rows, found.complete and len(found.results) <= most


def issue_state(ctx: TicketsContext, n: int) -> str:
    """チケットの状態（`open`・`closed`）。"""
    return _backlog_state(read.ticket(ctx, n))


def parent_of(ctx: TicketsContext, n: int) -> Optional[int]:
    """親チケットの番号（無ければ `None`）。"""
    return read.ticket(ctx, n).parent_id


# チケットの担当者と照らす本人（`issues_gh.my_id` と同じ役目）
my_id = read.known_user


# --- 対象バージョン ---


def versions(ctx: TicketsContext) -> list[Version]:
    """設定のプロジェクトで使える対象バージョン（共有されたバージョンを含む）。"""
    return [Version(**v) for v in read.version_list(ctx)]


def resolve_version(candidates: Sequence[Version], name: str, project_id: int) -> Version:
    """名前から 1 つのバージョンに決める。決められなければ `AmbiguousVersion`（変えずに、候補を報告に出す）。

    設定のプロジェクトが所有するものが 1 つならそれ、所有するものが無く共有されたものが 1 つならそれ。2 つ以上・無いときは決めない。
    """
    same = [v for v in candidates if v.name == name]
    own = [v for v in same if v.project_id == project_id]
    pool = own if own else same
    if len(pool) != 1:
        raise AmbiguousVersion(name, pool)
    return pool[0]


def set_version(ctx: TicketsContext, n: int, version: Optional[int]) -> WriteResult:
    """対象バージョンを変える（`None` で外す）。今と同じなら送らない。"""
    return write.set_attrs(ctx, n, {"fixed_version_id": version})


def set_parent(ctx: TicketsContext, n: int, parent: Optional[int], current: Optional[int] = None) -> WriteResult:
    """親チケットを変える（`None` で外す）。`current`（今の親）と同じなら何もしない。"""
    if parent == current and current is not None:
        return WriteResult(n, sent=False, skipped="same")
    return write.set_attrs(ctx, n, {"parent_issue_id": parent})


# --- 起票・クローズ・本文の訂正 ---


def create_issue(ctx: TicketsContext, title: str, body: str, origin: str = _ORIGIN) -> WriteResult:
    """設定のプロジェクトへ起票し、本人を担当者に付ける（#7114）。結果の `number` が番号。"""
    made = write.create(ctx, dict(subject=title, description=body), origin)
    if made.sent:  # 前に起票したチケットの担当者は変えない
        write.assign_self(ctx, made.number)
    return made


def close_with_comment(ctx: TicketsContext, n: int, body: str, which: str = REJECTED, origin: str = _ORIGIN) -> WriteResult:
    """理由の注記と状態の変更を 1 回の更新で送る。既に閉じていれば送らない。`which` は `rejected`（既定）か `done`。"""
    closed = read.ticket(ctx, n).is_closed
    return write.set_status(ctx, n, which, f"{origin}:{n}", notes=None if closed else body)


def close_as_done(ctx: TicketsContext, n: int, body: str) -> WriteResult:
    """解消した Issue を閉じる（`done`）。証拠を注記に書く。"""
    return close_with_comment(ctx, n, body, DONE, "settle")


@dataclass
class _HumanText:
    """`issue_body.rewrite` の保存先。人が書いた部分だけを読み書きし、NDF のセクションは `write.edit_human` が元の位置へ戻す。"""

    ctx: TicketsContext
    since: dict[int, int] = field(default_factory=dict)
    last: Optional[WriteResult] = None

    def read(self, number: int) -> str:
        found = read.ticket(self.ctx, number)
        self.since[number] = found.last_journal_id
        return _human_body(found.description)

    def write(self, number: int, body: str) -> Written:
        self.last = write.edit_human(self.ctx, number, body, self.since[number])
        return Written(body, self.last.overwritten)


def edit_body(ctx: TicketsContext, n: int, human_text: str) -> WriteResult:
    """本文の訂正。人が書いた部分を `human_text` に置き換え、NDF のセクションはそのまま残して送る（`gh issue edit --body` に当たる）。

    進捗記録の更新と同じ番号ごとのロック（`BodyLocks`）の中で読んで書く。読んでから書くまでに人が本文を変えていれば、書かずに
    `WriteError("conflict")`。画面での人の編集との重なりは、結果の `overwritten` に出る。今と同じ本文なら送らない。
    """
    store = _HumanText(ctx)
    issue_body.rewrite(store, issue_body.BodyLocks(ctx.main), n, lambda _: human_text)
    return store.last if store.last is not None else WriteResult(n, sent=False, skipped="same")
