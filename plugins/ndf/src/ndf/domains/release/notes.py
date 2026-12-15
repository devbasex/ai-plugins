"""版上げの PR を閉じずに、本文の変更点を含む PR の本文から組み直す（サブコマンド `ndf release-steps notes`。#4882 の決定 4）。

手順（`rebuild`）:

1. PR の head がこのリポジトリの版上げのブランチ（設定の書式）で、PR が開いていて、本文にブロックがあり、版上げのコミットの
   行 `Ndf-Notes` のすべての単位のブロックが本文にそろうことを確かめる（当たらなければ `NotesError`）
2. ブロックの番号の PR の本文を読み直し（`gather.pull_facts`）、組み立てと同じく `notes_decide.build` で組み、各ブロックを伏せ字の
   検査（ブロックの内側は打つ環境に依らない規則）に通した文字列で SHA-256 を求める。書いた本文のブロックはこの値と一致する
3. 置き換えた本文が上限を超えれば `assemble.TooLong`
4. 値が違えば、HEAD と同じ tree の空のコミットに全単位の `Ndf-Notes` の行を書いてブランチを早送りで進める（`_add_commit`）
5. 本文が変われば書く。コミットを足した後に書けなければ `BodyUnwritten`（打ち直すとコミットを足さずに本文だけを書く）

1〜3 の手前で止まれば何も書かない（I2）。振り分けはやり直さない（組み直しは git の作業場所を持たない。決定 4 の代償）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters.github import GitHub, GitHubError, Pull
from ndf.adapters.publish import Publisher
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, gather, names_decide, notes_decide

# 組み直しのコミットの件名
COMMIT_TITLE = "Notes: 変更点を組み直す"


class Rebuilt(NamedTuple):
    """組み直しの結果。`changed` は本文かコミットを変えたか。"""

    changed: bool
    head: str
    notes: tuple[notes_decide.UnitNotes, ...]


class BodyUnwritten(Exception):
    """コミットを足した後に本文を書けなかった。打ち直すと値は同じなので、コミットを足さずに本文だけを書く。"""

    def __init__(self, cause: GitHubError, head: str) -> None:
        super().__init__(f"変更点のコミット {head[:12]} を足したが、本文を書けなかった（打ち直すと本文だけを書く）: {cause}")
        self.head = head


def _require_bump_branch(pull: Pull, strategy: Strategy) -> None:
    """head がこのリポジトリの版上げのブランチでなければ `NotesError`。`_add_commit` はこのリポジトリの同じ名前のブランチを PR の
    head へ進めるので、フォークの PR やほかのブランチでは未レビューのコミットが入る。"""
    if pull.cross_repository:
        raise notes_decide.NotesError(f"#{pull.number} の head はフォークにある（版上げの PR でない）")
    formats = names_decide.formats_of(strategy.section["release"])
    if not formats.is_release_branch(pull.head_ref):
        raise notes_decide.NotesError(
            f"#{pull.number} は版上げの PR でない（head {pull.head_ref}。リリースブランチの書式 {formats.branch} に合わない）"
        )


def _require_all_units(pull: Pull, found: Sequence[notes_decide.Block], recorded: Optional[Mapping[tuple[str, str], str]]) -> None:
    """版上げのコミットに記録された単位のブロックが本文に無ければ `NotesError`。残った単位だけで組むと、欠けた単位の行が無い
    コミットが最新になり、その単位の変更点が記録から落ちる。値の無いコミット（None）は照らさない。"""
    if recorded is None:
        return
    keys = {(b.unit, b.version) for b in found}
    missing = [f"{u} {v}" for u, v in recorded if (u, v) not in keys]
    if missing:
        raise notes_decide.NotesError(
            f"#{pull.number} の本文に、版上げのコミットが持つ変更点のブロック {'、'.join(missing)} が無い（本文を戻してから打つ）"
        )


def _blocks_of(pull: Pull) -> list[notes_decide.Block]:
    """組み直すブロック（同じ単位とバージョンのブロックが複数あれば先頭。`replace_blocks` はすべてを同じブロックへ置き換える）。"""
    if pull.state != "open":
        raise notes_decide.NotesError(f"#{pull.number} は開いていない（{pull.state}）")
    found = notes_decide.blocks(pull.body)
    if not found:
        raise notes_decide.NotesError(f"#{pull.number} の本文に変更点のブロックが無い（組み立て直す）")
    first: dict[tuple[str, str], notes_decide.Block] = {}
    for b in found:
        first.setdefault((b.unit, b.version), b)
    return list(first.values())


def _included_inputs(hub: GitHub, found: Sequence[notes_decide.Block]) -> list[notes_decide.UnitInput]:
    """ブロックの番号の PR の本文を読む。読めない PR があれば `GitHubError`（本文を落とした変更点を組まない。I2）。"""
    numbers = sorted({n for b in found for n in b.pulls})
    fetched = {f.number: f for f in gather.pull_facts(hub, numbers)}
    missing = [n for n in numbers if n not in fetched]
    if missing:
        raise GitHubError(f"含む PR の本文を読めない: {', '.join(f'#{n}' for n in missing)}", 404)
    return [
        notes_decide.UnitInput(b.unit, b.version, tuple(notes_decide.PullBody(n, fetched[n].title, fetched[n].body) for n in b.pulls))
        for b in found
    ]


def rebuild(hub: GitHub, strategy: Strategy, number: int, publisher: Publisher) -> Rebuilt:
    """版上げの PR `number` の変更点を組み直す（モジュールの説明の手順）。"""
    pull = hub.pull(number)
    _require_bump_branch(pull, strategy)
    found = _blocks_of(pull)
    recorded = notes_decide.recorded(hub.compare_commits(pull.base_ref, pull.head_sha), pull.head_sha)
    _require_all_units(pull, found, recorded)
    units = _included_inputs(hub, found)
    got = assemble.compose_notes(units, publisher)
    body = notes_decide.replace_blocks(pull.body, got.notes, notes_decide.unmatched_line(got.unmatched))
    assemble.check_length(body, units)
    want = {(n.unit, n.version): n.sha256 for n in got.notes}
    stale = recorded != want
    head = _add_commit(hub, pull, got.notes) if stale else pull.head_sha
    written = body != pull.body
    if written:
        try:
            publisher.edit_body(number, body, steady=notes_decide.inner_spans)
        except GitHubError as exc:
            if not stale:
                raise
            raise BodyUnwritten(exc, head) from None
    return Rebuilt(stale or written, head, got.notes)


def _add_commit(hub: GitHub, pull: Pull, notes: Sequence[notes_decide.UnitNotes]) -> str:
    """今の HEAD と同じ tree の空のコミットに全単位の `Ndf-Notes` の行を書き、ブランチを早送りで進めて新しい HEAD を返す。
    先に別のコミットが積まれて早送りできなければ `GitHubError`（422）。"""
    commits = f"/repos/{hub.repo}/git/commits"
    tree = hub.rest("GET", f"{commits}/{quote(pull.head_sha, safe='')}")["tree"]["sha"]
    message = f"{COMMIT_TITLE}\n\n{assemble.notes_trailers(notes)}"
    made = hub.rest("POST", commits, {"message": message, "tree": tree, "parents": [pull.head_sha]})
    sha = str(made["sha"])
    hub.rest("PATCH", f"/repos/{hub.repo}/git/refs/heads/{quote(pull.head_ref, safe='/')}", {"sha": sha, "force": False})
    return sha
