"""閉じた Issue の本文から確認の表を消す部品（#4735 の決定 4。設計（分割）の「閉じるときの表の整理」）。

`ndf loop acceptance prune` と `ndf records close-release` の順 6 が同じ `prune_one` を使う（子の表で、`domains.records` は
`domains.loop` を読めないため、両方が読める release に置く）。

- 対応の記録のコピーと行データ（条件のハッシュ値・区分・手段の集合）が同じ表を消す。コピーが無いか違う表は、識別子
  `<!-- ndf:acceptance-table <値> -->` を付けて Issue のコメントに残してから消す
- 残す表があるときは、投稿の後に本文を読み直し、コピーと同じ表と残した表と文が同じ表を 1 回の更新で消す。その間に変わった表は残す。
  信用する書き手のコメントに同じ識別子と同じ表があれば投稿を省く（打ち直しで重ねない）
- 管理先が Redmine のリポジトリでは、残す表をコメントでなく、そのチケットの種類 `acceptance-table` の注記に残す（`_noted`。#5418）
"""

from __future__ import annotations

import functools
import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters.github import GitHub
from ndf.adapters.publish import Publisher
from ndf.core import issue_body, tracker
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import DIGEST_CHARS
from ndf.domains import tickets
from ndf.domains.release.acceptance_record_decide import AcceptanceMap, TableCopy, copy_rows
from ndf.domains.tickets import read as tickets_read
from ndf.domains.tickets import write as tickets_write

POST_RELEASE = inputs.KINDS[1]


class CopyRow(NamedTuple):
    """対応の記録の `tables` の 1 行（`criterion` は条件のハッシュ値）。表示用の番号と書式は持たない。"""

    criterion: str
    kind: str
    means: str


def table_digest(text: str) -> str:
    """退避するコメントの識別子に使う、表の文の SHA-256 の先頭 `DIGEST_CHARS` 桁。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:DIGEST_CHARS]


def _row_set(rows: Iterable[tuple[str, str, str]]) -> set[tuple[str, str, str]]:
    """（条件のハッシュ値・区分・手段）の集合。リリース後の行の手段は比べない。"""
    return {(version, kind, "" if kind == POST_RELEASE else means) for version, kind, means in rows}


def same_rows(table: inputs.RunTable, copy: Sequence[CopyRow]) -> bool:
    """本文の表の行と対応の記録のコピーの行が、（条件のハッシュ値・区分・手段）の集合として同じか。番号・行の順・書式は比べない。"""
    return _row_set((r.version, r.kind, r.means) for r in table.rows) == _row_set(copy)


def _cut_markdown(lines: Sequence[str], span: tuple[int, int]) -> str:
    """範囲の行を、末尾の空行を除いてつないだ元の文。"""
    found = list(lines[span[0] : span[1]])
    while found and not found[-1].strip():
        found.pop()
    return "\n".join(found)


def table_sources(body: str) -> dict[tuple[str, str], str]:
    """{(実行を指す値, 要求仕様書のパス): 本文から切り出した表の元の Markdown（見出しから、末尾の空行を除く）}。退避する文に使う。"""
    lines = inputs.body_lines(body)
    return {key: _cut_markdown(lines, span) for key, span in inputs.run_table_spans(lines).items()}


def without_tables(
    body: str, same: Mapping[tuple[str, str], Sequence[CopyRow]], saved: Mapping[tuple[str, str], str]
) -> tuple[str, list[tuple[str, str]]]:
    """`same` の組は `same_rows` が真の表を、`saved` の組は元の Markdown（`table_sources`）が同じ表を消した本文と、消せなかった組。

    本文に無い組は消し終えたものとして扱い、消せなかった組に入れない。消すのは組の見出しから次の見出しの前までで、ほかは変えない。"""
    lines = inputs.body_lines(body)
    spans = inputs.run_table_spans(lines)
    tables = inputs.read_tables(body) if same else {}
    drop: list[tuple[int, int]] = []
    left: list[tuple[str, str]] = []
    for key in dict.fromkeys([*same, *saved]):
        span = spans.get(key)
        if span is None:
            continue
        if (key in same and same_rows(tables[key], same[key])) or (key in saved and _cut_markdown(lines, span) == saved[key]):
            drop.append(span)
        else:
            left.append(key)
    removed = {i for start, end in drop for i in range(start, end)}
    return "\n".join(line for i, line in enumerate(lines) if i not in removed), left


# 退避した表のコメントの識別子（値は表の文の `table_digest`）
TABLE_MARK = "<!-- " + identity.FIXED_WORDS["workflow_namespace"] + ":acceptance-table {} -->"
# 1 件の整理の結果（`items` の `result`）
PRUNED, FAILED = "pruned", "failed"

Key = tuple[str, str]
# 残す表（組 → 表の文）を Issue に残し、組ごとの参照を返す処理
TablePoster = Callable[[int, Mapping[Key, str]], dict[Key, str]]
# 残す表を持つ注記の種類（由来のキーの先頭にも使う）
NOTE_KIND = "acceptance-table"


def map_copies(m: AcceptanceMap) -> dict[int, dict[Key, tuple[CopyRow, ...]]]:
    """対応の記録の、Issue ごとの {(実行を指す値, 要求仕様書のパス): コピーの行}。実行を指す値が空の実行は持たない。"""
    out: dict[int, dict[Key, tuple[CopyRow, ...]]] = {}
    for run in m.runs:
        if not run.run:
            continue
        for path in (TableCopy(**t).requirements for t in run.tables):
            rows = tuple(CopyRow(r.criterion, r.kind, r.means) for r in copy_rows(run, path))
            for n in run.issues:
                out.setdefault(n, {})[(run.run, path)] = rows
    return out


def _saved_comment(text: str) -> str:
    return f"{TABLE_MARK.format(table_digest(text))}\n\n{text}\n"


def _posted(hub: GitHub, issue: int, saved: Mapping[Key, str]) -> dict[Key, str]:
    """残す表ごとに、信用する書き手の同じ識別子と同じ表のコメントの URL を探し、無ければ投稿する。{組: コメントの URL}。"""
    comments = hub.comments(issue)
    urls: dict[Key, str] = {}
    for key, text in saved.items():
        mark = TABLE_MARK.format(table_digest(text))
        found = next((c for c in comments if mark in c.body and text in c.body and hub.trusts(c)), None)
        urls[key] = found.url if found is not None else Publisher(hub).comment(issue, _saved_comment(text)).url
    return urls


def _noted(ctx: tickets.TicketsContext, issue: int, saved: Mapping[Key, str]) -> dict[Key, str]:
    """残す表ごとに、チケットの注記に残した参照（`redmine#<番号>#change-<履歴の ID>`）を返す。無ければ注記を書く。

    保存済みと数えるのは、今のキーの利用者が書いた、同じ識別子と同じ表を持つ注記だけである（人が目印を写した注記を取り違えない）。"""
    notes = tickets_read.ticket(ctx, issue).notes
    user = tickets_read.current_user(ctx)
    refs: dict[Key, str] = {}
    for (run, path), text in saved.items():
        origin = f"{NOTE_KIND}:{run}:{path}:{table_digest(text)}"
        ident = tickets_write.ident_of(ctx, str(issue), str(tickets_write.Op.note), origin)
        found = _table_note(notes, user, text, ident)
        if found is None:
            tickets_write.note(ctx, issue, NOTE_KIND, text, origin)
            # 書いた後の読み直しがコピーを置き換えているので、読み直さずに履歴の番号を得る
            notes = tickets_read.read_copy(ctx, issue).notes
            found = _table_note(notes, user, text, ident)
        if found is None:
            raise tracker.WriteError("unknown", f"チケット #{issue} に残した確認の表の注記が見えない", number=issue, ident=ident)
        refs[(run, path)] = f"{tracker.REDMINE}#{issue}#change-{found}"
    return refs


def _table_note(notes: Sequence[tracker.Note], user: int, text: str, ident: str) -> Optional[int]:
    """利用者 `user` の、識別子 `ident` と表 `text` を持つ注記の履歴の番号。無ければ None。"""
    wanted = issue_body.Block(NOTE_KIND, issue_body.with_id_line(text, ident))
    return next((n.id for n in notes if n.user_id == user and issue_body.decode_block(n.text) == wanted), None)


class Place(NamedTuple):
    """表を残す処理と、表を消す本文の保存先。"""

    post: TablePoster
    bodies: issue_body.BodyStore


def table_place(root: Path, hub: GitHub) -> Place:
    """`root` のリポジトリの管理先の、表を残す処理と本文の保存先。"""
    main = tracker.redmine_main(root)
    if main is None:
        return Place(functools.partial(_posted, hub), issue_body.GitHubBodies(hub))
    return Place(functools.partial(_noted, tickets.context_of(main)), issue_body.body_store(main, tickets.ticket_io))


class Pruned(NamedTuple):
    """1 件の整理の結果の項目と、本文を書く間に上書きした履歴（`issue_body.Rewritten.overwritten`）。"""

    item: dict[str, Any]
    overwritten: Optional[tuple[tracker.Overwrite, ...]]


def prune_one(place: Place, locks: issue_body.BodyLocks, issue: int, copies: Mapping[Key, Sequence[CopyRow]]) -> Pruned:
    """Issue 1 件の表の退避と削除。`copies` はその Issue の対応の記録のコピー（`map_copies`）。`place` は残す表と本文の保存先
    （`table_place`）。GitHub と Redmine の失敗はそのまま返す。"""
    saved: dict[Key, str] = {}
    found: list[Key] = []

    def first(body: str) -> str:
        tables, sources = inputs.read_tables(body), table_sources(body)
        found[:] = list(tables)
        saved.clear()
        saved.update({k: sources[k] for k, t in tables.items() if k not in copies or not same_rows(t, copies[k])})
        return body if saved else without_tables(body, copies, {})[0]

    wrote = [issue_body.rewrite(place.bodies, locks, issue, first)]
    urls = place.post(issue, saved) if saved else {}
    left: list[Key] = []
    if saved:

        def second(body: str) -> str:
            new, kept = without_tables(body, copies, saved)
            left[:] = kept
            return new

        wrote.append(issue_body.rewrite(place.bodies, locks, issue, second))
    removed = [k for k in found if k not in left]
    item = {
        "issue": issue,
        "result": PRUNED,
        "removed": [{"run": r, "path": p} for r, p in removed],
        "saved": [{"run": r, "path": p, "url": u} for (r, p), u in urls.items()],
        "left": [{"run": r, "path": p} for r, p in left],
    }
    return Pruned(item, functools.reduce(issue_body.merged_overwrites, (w.overwritten for w in wrote)))
