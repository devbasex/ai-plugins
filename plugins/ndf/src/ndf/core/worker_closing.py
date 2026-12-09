"""push の前の closing keywords の検査（`ndf worker closing-check`。#3129）と、チケット番号の `#<番号>` だけの参照の検査（#5418）。

`ndf.core.worker` から分けた。コミットの件名と本文に closing keywords があれば止める。`--ticket` の番号を `#<番号>` だけの形か
closing keywords の形で書いたコミットと PR の題・本文（`--title`・`--body-file`）も止める。Redmine のチケットを管理する
リポジトリ（`tracker.ref_prefix` が `redmine`）では `--ticket` を必須にし、`（redmine#番号）` の形へ直すよう案内する。
"""

from __future__ import annotations

import argparse
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from ndf.adapters import git, github_pulls
from ndf.contracts import result
from ndf.contracts.exit_codes import OK
from ndf.core import places, tracker

# GitHub の closing keywords（SSOT は `ndf.contracts.closing.CLOSING`。リリース記録の読み取りも同じ形で Issue を集める）
CLOSING = github_pulls.CLOSING
# `git log` の 1 件の区切り（件名と本文に出ない文字）
_RECORD_SEP, _FIELD_SEP = "\x1e", "\x1f"


class ClosingHit(NamedTuple):
    """closing keywords か `#<番号>` だけの参照を持つコミットか PR。`words` は当たった語（`Fix: #12` など）。"""

    sha: str
    subject: str
    words: tuple[str, ...]


def closing_words(text: str) -> tuple[str, ...]:
    """文の中の closing keywords（語と番号）。"""
    return tuple(m.group(0) for m in CLOSING.finditer(text))


def ticket_ref_hits(title: str, body: str, numbers: Collection[int]) -> tuple[str, ...]:
    """PR の題と本文のうち、対象の番号を `#<番号>` だけの形か closing keywords の形で書いた箇所（題だけでも返す）。"""
    return tracker.bare_refs(f"{title}\n{body}", numbers)


def closing_commits(repo: git.Git, base: str, numbers: Collection[int] = ()) -> list[ClosingHit]:
    """`base..HEAD` のコミットのうち、件名か本文に closing keywords を持つもの。git の失敗は `git.GitError`。

    `numbers`（チケット番号）を渡せば、その番号を `#<番号>` だけの形で書いたコミットも返す。"""
    text = repo.run("log", f"--format=%H{_FIELD_SEP}%s{_FIELD_SEP}%b{_RECORD_SEP}", f"{base}..HEAD")
    hits = []
    for record in text.split(_RECORD_SEP):
        fields = record.strip("\n").split(_FIELD_SEP)
        if len(fields) != 3:
            continue
        sha, subject, body = fields
        words = closing_words(f"{subject}\n{body}")
        if numbers:
            words = tuple(dict.fromkeys((*words, *tracker.bare_refs(f"{subject}\n{body}", numbers))))
        if words:
            hits.append(ClosingHit(sha, subject, words))
    return hits


def ref_prefix_of(cwd: Path) -> str:
    """作業場所のメインディレクトリの参照の接頭辞（`tracker.ref_prefix`）。git の作業場所でなければ空（今の `#<番号>` の形）。

    メインディレクトリは `.git` の配置から求め、git を起動しない（`places.layout_main_dir`）。"""
    try:
        return tracker.ref_prefix(places.layout_main_dir(cwd))
    except places.PlaceError:  # noqa: NDF401 ファイル: git の作業場所でない所は管理先を読めないので今の形にする
        return ""


def _items(hits: Sequence[ClosingHit]) -> list[dict[str, Any]]:
    return [{"kind": "closing_commit", "sha": h.sha, "subject": h.subject, "words": list(h.words)} for h in hits]


def _refused_detail(hits: Sequence[ClosingHit], prefix: str) -> str:
    return (
        f"closing keywords か `#番号` だけの参照を持つコミットか PR の題・本文が {len(hits)} 件ある（push しない）。"
        f"件名と本文の語を `… （{prefix}#番号）` の参照の形へ直してから、もう一度実行する: "
        + "; ".join(f"{h.sha[:12]} {h.subject!r} → {', '.join(h.words)}" for h in hits)
    )


def _pr_hits(a: argparse.Namespace) -> list[ClosingHit]:
    """`--title`・`--body-file` の PR の題と本文の当たり（どちらも無ければ空）。本文を読めなければ `OSError`。"""
    if a.title is None and a.body_file is None:
        return []
    title = "" if a.title is None else a.title
    body = Path(a.body_file).read_text(encoding="utf-8") if a.body_file is not None else ""
    words = ticket_ref_hits(title, body, a.ticket)
    return [ClosingHit("", f"PR: {title}", words)] if words else []


def cmd_closing(a: argparse.Namespace, tool: str) -> int:
    """`ndf worker closing-check`。当たりがあれば refused、Redmine のリポジトリで `--ticket` が無ければ invalid で止まる。"""
    prefix = ref_prefix_of(Path(a.cwd))
    if prefix and not a.ticket:
        detail = "Redmine のチケットを管理するリポジトリでは、対象のチケット番号を --ticket <番号> で渡す（繰り返せる）"
        return result.emit(result.stopped(tool, "invalid", detail))
    try:
        hits = closing_commits(git.Git(Path(a.cwd)), a.base, a.ticket) + _pr_hits(a)
    except git.GitError as exc:
        return result.emit(result.stopped(tool, "invalid", f"コミットを読めない: {exc}"))
    except OSError as exc:
        return result.emit(result.stopped(tool, "invalid", f"PR の本文を読めない: {exc}"))
    if not hits:
        return result.emit(result.result(tool, OK, f"{a.base}..HEAD のコミットに closing keywords は無い"))
    return result.emit(result.stopped(tool, "refused", _refused_detail(hits, prefix), items=_items(hits)))


def add_closing(sub: Any, fn: Any) -> None:
    """`closing-check` の引数。`fn` は引数を受けて終了コードを返す関数。"""
    ck = sub.add_parser("closing-check", help="closing keywords を持つコミットがあれば止める")
    ck.add_argument("--base", required=True)
    ck.add_argument("--cwd", default=".")
    # チケット番号（`#<番号>` だけの形も止める）と、PR の題と本文（#5418）
    ck.add_argument("--ticket", type=int, action="append", default=[])
    ck.add_argument("--title")
    ck.add_argument("--body-file")
    ck.set_defaults(fn=fn)
