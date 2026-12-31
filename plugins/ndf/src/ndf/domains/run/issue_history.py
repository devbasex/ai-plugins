"""Issue・チケットの題と本文のバージョンの列と、コメント（書いた人・編集した人）の形（#7580）。

`Tracker.authorship`・`Tracker.written_comments` が返す。管理先ごとの応答をここで同じ形にそろえ、検証（`issue_approval`）は管理先の違いを知らない。
人は管理先の利用者 ID で表し、分からない人（退会した人・応答に無い人）は None。改行は LF にそろえる。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, NamedTuple, Optional

from ndf.adapters.redmine import Kind, RedmineError, lf
from ndf.core.tracker import Note, Ticket


class Version(NamedTuple):
    """題か本文の 1 つのバージョン。`text` はそのバージョンの全文で、消されているか、まだ読んでいなければ None。"""

    by: Optional[int]
    name: str
    at: str
    text: Optional[str]


class Authorship(NamedTuple):
    """今の題・本文と、古い順のバージョン（先頭は作成したときのもの）。`settled` は、履歴の最新のバージョンが今の題・本文と合うか。"""

    title: str
    body: str
    titles: tuple[Version, ...]
    bodies: tuple[Version, ...]
    settled: bool

    @property
    def creator(self) -> Optional[int]:
        """Issue を作成した人。"""
        return self.titles[0].by


class ReadHistory(NamedTuple):
    """GitHub から読んだ履歴 `found` と、そのときの Issue の更新の時刻 `updated_at`。"""

    updated_at: str
    found: Authorship

    def is_current(self, row: Mapping[str, Any]) -> bool:
        """REST で読んだ今の Issue `row` が、履歴を読んだときのままか。更新の時刻は秒までなので、題と本文も比べる。"""
        body = "" if row["body"] is None else lf(row["body"])  # REST は本文が無ければ null
        return (row["updated_at"], lf(row["title"]), body) == (self.updated_at, self.found.title, self.found.body)


# 読んだ履歴の覚え: リポジトリ・Issue の番号・バージョンの全文を読んだか → 履歴。プロセスの中だけで持ち、記録には残さない
Histories = dict[tuple[str, int, bool], ReadHistory]


class Comment(NamedTuple):
    """コメント 1 件。`editors` は書いた後に編集した人（編集されていなければ空）、`first` は書いたときの文（分からなければ None）。"""

    id: int
    by: Optional[int]
    name: str
    at: str
    text: str
    editors: tuple[Optional[int], ...]
    first: Optional[str]


def _writer_of(node: Optional[Mapping[str, Any]]) -> tuple[Optional[int], str]:
    return (None, "") if node is None else (node.get("databaseId"), str(node["login"]))


def _kept_text(node: Mapping[str, Any]) -> Optional[str]:
    """バージョンの全文。バージョンが消されているか、読んでいなければ None。"""
    text = node.get("diff")
    return None if text is None or node["deletedAt"] is not None else lf(text)


def from_github(raw: Mapping[str, Any]) -> Authorship:
    """`github_history.read_history` の応答から作る。"""
    author, made = _writer_of(raw["author"]), raw["createdAt"]
    title, body = lf(raw["title"]), lf(raw["body"])
    renames = raw["titles"]
    titles = [Version(*author, made, lf(renames[0]["previousTitle"]) if renames else title)]
    titles += [Version(*_writer_of(r["actor"]), r["createdAt"], lf(r["currentTitle"])) for r in renames]
    bodies = [Version(*_writer_of(e["editor"]), e["editedAt"], _kept_text(e)) for e in reversed(raw["edits"])]
    if not bodies:
        bodies = [Version(*author, made, body)]
    elif bodies[0].at != made:  # 作成したときのバージョンが履歴に無い
        bodies.insert(0, Version(*author, made, None))
    last = bodies[-1]
    fresh = last.text == body if last.text is not None else raw["lastEditedAt"] in (None, last.at)
    return Authorship(title, body, tuple(titles), tuple(bodies), fresh and titles[-1].text == title)


def comment_from_github(raw: Mapping[str, Any]) -> Comment:
    """`github_history.read_comments` の 1 件から作る。編集した人を読み切れなければ、分からない人を 1 人足す。"""
    text = lf(raw["body"])
    kept = (raw["databaseId"], *_writer_of(raw["author"]), raw["createdAt"], text)
    if raw["lastEditedAt"] is None:
        return Comment(*kept, (), text)
    edits, oldest = raw["edits"], raw["oldest"]["nodes"]
    # バージョンの列の最後（いちばん古いバージョン）は書いたときのもので、編集ではない
    editors = [_writer_of(e["editor"])[0] for e in edits["nodes"][: edits["total"] - 1]]
    if not editors or edits["total"] > len(edits["nodes"]):
        editors.append(None)
    return Comment(*kept, tuple(editors), _kept_text(oldest[0]) if oldest else None)


def from_redmine(ticket: Ticket, view: Callable[[str], str]) -> Authorship:
    """読んだチケットから作る。`view` は説明を、NDF が読む本文の形にする関数。"""
    body = view(ticket.description)
    titles = _ticket_versions(ticket, "subject", ticket.subject, str)
    bodies = _ticket_versions(ticket, "description", ticket.description, view)
    return Authorship(ticket.subject, body, titles, bodies, titles[-1].text == ticket.subject and bodies[-1].text == body)


def _ticket_versions(ticket: Ticket, name: str, now: str, view: Callable[[str], str]) -> tuple[Version, ...]:
    """項目 `name` の古い順のバージョン。履歴（`notes` と `journals` は同じ並び）の、変える前と後の値から作る。"""
    changes = [
        (note, row, change)
        for note, row in zip(ticket.notes, ticket.journals, strict=True)
        for change in note.details
        if change["property"] == "attr" and change["name"] == name
    ]
    author = None if ticket.author_id == 0 else ticket.author_id
    made = Version(author, ticket.author_name, ticket.created_on, view(lf(changes[0][2]["old_value"]) if changes else now))
    return (made, *(Version(n.user_id, r["user_name"], str(n.created_on), view(lf(c["new_value"]))) for n, r, c in changes))


def comments_from_redmine(ticket: Ticket) -> list[Comment]:
    """チケットの注記。編集の日時（`updated_on`）を返さない Redmine（6.0 より前）では、編集を見分けられないので `RedmineError`。"""
    rows = [(note, row) for note, row in zip(ticket.notes, ticket.journals, strict=True) if note.text]
    if any(row["updated_on"] is None for _, row in rows):
        raise RedmineError(Kind.bad_body, "注記の編集の日時を返さない Redmine（6.0 より前）なので、注記を書いた後の編集を見分けられない")
    return [_redmine_comment(note, row) for note, row in rows]


def _redmine_comment(note: Note, row: Mapping[str, Any]) -> Comment:
    edited = row["updated_on"] != note.created_on or row["updated_by"] is not None
    # 注記の前の文と、途中で編集した人は残らない。最後に編集した人だけが分かる
    editors, first = ((row["updated_by"],), None) if edited else ((), note.text)
    return Comment(note.id, note.user_id, row["user_name"], str(note.created_on), note.text, editors, first)
