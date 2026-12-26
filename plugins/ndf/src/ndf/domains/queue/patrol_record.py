"""サブリポジトリの巡回の、前回の時期の記録と排他（#7256）。

同じサブリポジトリを持つ 2 つの計画は、マシンも clone も別のことがあるので、サブリポジトリのリモートの隠れた git ref
`refs/ndf/patrol/<種類>` に 1 つだけ記録を持ち、共有する。1 回の巡回は次の順に進める。

1. `read_patrol` で前回の記録を読み、呼び手が自分の頻度で時期が来たかを決める
2. `claim_patrol` で始めた時刻を書く。読んだ記録がそのまま残っていて、ほかの計画が流していないときだけ通るので、始めるのは 1 つの計画だけになる
3. 終わったら `end_patrol` で、流していることを外す。成功した巡回は、見たコミットも書く

前回の時期は始めた時刻で数える。失敗した巡回も数えるので、2 つの計画が続けてやり直すことは無い。流したまま落ちた巡回は、`claim_patrol` に渡した
時間が過ぎれば、流していないものとして扱う。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from ndf.adapters import git
from ndf.domains.run import lock, ref_notes

PREFIX = f"refs/{ref_notes.NAMESPACE}/patrol/"


@dataclass(frozen=True)
class Record:
    """巡回 1 種類の記録。`sha` は ref が指すコミット、`at` は最後に始めた時刻、`until` は流しているとみなす期限（終わっていれば None）、
    `commit` は最後に成功した巡回が見たコミット（まだ無ければ None）、`machine` は最後に始めたマシン。時刻は UTC の ISO 8601。"""

    sha: str
    at: str
    machine: str
    until: Optional[str] = None
    commit: Optional[str] = None

    def running(self, now: datetime) -> bool:
        return self.until is not None and now < datetime.fromisoformat(self.until)

    def before(self, at: str) -> bool:
        """最後に始めた時刻が `at` より前か。"""
        return datetime.fromisoformat(self.at) < datetime.fromisoformat(at)


def _record_of(note: ref_notes.Note) -> Record:
    try:
        return Record(note.sha, **json.loads(note.text.partition("\n")[2]))
    except (ValueError, TypeError) as exc:
        raise ref_notes.NoteError(f"巡回の記録 {note.sha} を読み取れない: {exc}") from exc


def _fetch_patrols(repo: Path) -> dict[str, ref_notes.Note]:
    main, remote = git.Git(repo).main_and_remote()
    return ref_notes.fetch_notes(git.Git(main), remote, PREFIX)


def read_patrol(repo: Path, kind: str) -> Optional[Record]:
    """リモートにある、種類 `kind` の巡回の記録。まだ巡回していなければ None。読めなければ `NoteError`。"""
    note = _fetch_patrols(repo).get(kind)
    return None if note is None else _record_of(note)


def read_patrols(repo: Path) -> dict[str, Record]:
    """リモートにある巡回の記録のすべて（種類 → 記録）を、1 回の取得で読む。読めなければ `NoteError`。"""
    return {kind: _record_of(note) for kind, note in _fetch_patrols(repo).items()}


def _write_if_unchanged(repo: Path, kind: str, record: Record, expect: str) -> Optional[Record]:
    """ref が `expect`（空なら無いこと）のときだけ `record` を書く。ほかの計画が先に書いていれば None、書けなければ `NoteError`。"""
    main, remote = git.Git(repo).main_and_remote()
    g = git.Git(main)
    body = {k: v for k, v in asdict(record).items() if k != "sha"}
    # 同じ時刻に同じ中身を書くとコミットも同じになり、2 つ目の push も通ってしまうので、書くたびに違う値を題に添える
    sha = ref_notes.commit_note(g, f"{ref_notes.NAMESPACE} patrol {kind} {uuid.uuid4().hex}\n{json.dumps(body)}", None)
    done = ref_notes.push_note(g, remote, PREFIX + kind, sha, expect)
    if done.returncode == 0:
        return replace(record, sha=sha)
    after = read_patrol(repo, kind)
    if (after.sha if after is not None else "") == expect:  # だれも書いていないのに断られた: 権限かネットワークの失敗
        raise ref_notes.NoteError(f"{PREFIX}{kind} を書けない（{(done.stderr or done.stdout).strip()}）")
    return None


def claim_patrol(repo: Path, kind: str, seen: Optional[Record], seconds: float, now: Optional[datetime] = None) -> Optional[Record]:
    """時期が来たと決めた巡回を始めると書き、その記録を返す。`seen` は時期を決めるのに読んだ記録、`seconds` は 1 回の巡回の時間の上限。
    ほかの計画が流しているか、`seen` を読んだ後に始めていれば None（この巡回は始めない）。"""
    now = now or datetime.now(timezone.utc)
    if seen is not None and seen.running(now):
        return None
    commit = None if seen is None else seen.commit
    mine = Record("", now.isoformat(), lock.machine(), (now + timedelta(seconds=seconds)).isoformat(), commit)
    return _write_if_unchanged(repo, kind, mine, "" if seen is None else seen.sha)


def note_patrol(repo: Path, kind: str, seen: Optional[Record], at: str, commit: str) -> Optional[Record]:
    """計画の巡回のほか（版上げの後の測定）で `at` に済み、`commit` まで見たことを書き、その記録を返す。`seen` は直前に読んだ記録。
    ほかの計画が流しているか、`seen` を読んだ後に始めていれば None。"""
    if seen is not None and seen.running(datetime.now(timezone.utc)):
        return None
    return _write_if_unchanged(repo, kind, Record("", at, lock.machine(), None, commit), "" if seen is None else seen.sha)


def end_patrol(repo: Path, kind: str, mine: Record, commit: Optional[str] = None) -> None:
    """`claim_patrol` が返した巡回が終わったと書く。`commit` は成功した巡回が見たコミット（失敗なら None で、前の値を残す）。
    期限が過ぎてほかの計画が始めていれば、その記録を残す。"""
    _write_if_unchanged(repo, kind, replace(mine, until=None, commit=commit or mine.commit), mine.sha)
