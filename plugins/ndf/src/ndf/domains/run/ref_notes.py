"""マシンをまたいで共有する短い記録を、リモートの隠れた git ref が指す空のコミットのメッセージとして読み書きする。

Issue などのロック（`lock`。#5926）と、サブリポジトリの巡回の記録（`queue.patrol_record`。#7256）と、依存の巡回の記録
（`queue.dependency_record`。#7705）と、Issue の受け持ち（`owners`。#7877）が使う。書くときは、読んだときのコミットを
ref がまだ指すことを条件にするので、同時に書いても 1 つだけが通る。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters import git, outward

# 隠れた ref の名前とコミットの作者に使う名前空間
NAMESPACE = identity.FIXED_WORDS["workflow_namespace"]
# コミットを作る名前（利用者の git の設定が無くても作れるようにする）
_WHO = ("-c", f"user.name={NAMESPACE}", "-c", f"user.email={NAMESPACE}@localhost")


class NoteError(Exception):
    """リモートの記録を読めない。"""


class Change(NamedTuple):
    """ref 1 つの書き換え: `expect`（空なら無いこと）のときだけ `sha`（空なら消す）にする。"""

    ref: str
    sha: str
    expect: str


class Note(NamedTuple):
    """ref 1 つの、指すコミットとそのメッセージ。"""

    sha: str
    text: str

    def data(self) -> Any:
        """メッセージの 2 行目から後の JSON の値。JSON でなければ `ValueError`。"""
        return json.loads(self.text.partition("\n")[2])


def commit_note(g: git.Git, message: str, parent: Optional[str]) -> str:
    """`message` を書いた空のコミットを作り、その SHA を返す。"""
    tree = g.run_bytes("mktree", stdin=b"").decode().strip()
    # 長いメッセージは引数の長さの上限を超えるので、標準入力で渡す
    return g.run_bytes(*_WHO, "commit-tree", tree, "-F", "-", *(("-p", parent) if parent else ()), stdin=message.encode()).decode().strip()


def push_note(g: git.Git, remote: str, ref: str, sha: str, expect: str) -> git.Completed:
    """ref が `expect`（空なら無いこと）のときだけ `sha`（空なら消す）にする（`push_changes`）。"""
    return push_changes(g, remote, [Change(ref, sha, expect)], atomic=False)


def push_changes(g: git.Git, remote: str, changes: Sequence[Change], atomic: bool) -> git.Completed:
    """`changes` を 1 回の push で書く。`atomic` なら、1 つでも断られたときにどれも変えない。git の結果をそのまま返す（断られた理由は標準エラーにある）。
    ref の条件が取り直しを見分けるので、外へ書く前のロックの確かめ（`flow`）は打たない。"""
    leases = [f"--force-with-lease={c.ref}:{c.expect}" for c in changes]
    with outward.checked_by(None):
        return g.attempt(
            "push", "--quiet", "--no-verify", *(["--atomic"] if atomic else []), *leases, remote, *(f"{c.sha}:{c.ref}" for c in changes)
        )


def write_unless_moved(g: git.Git, remote: str, ref: str, message: str, expect: str) -> Optional[str]:
    """ref が `expect`（空なら無いこと）のときだけ `message` の記録を書き、その SHA を返す。ほかのマシンが先に書いていれば None、
    書けなければ `NoteError`。"""
    sha = commit_note(g, message, None)
    done = push_note(g, remote, ref, sha, expect)
    if done.returncode == 0:
        return sha
    after = fetch_notes(g, remote, ref).get("")
    if (after.sha if after is not None else "") == expect:  # だれも書いていないのに断られた: 権限かネットワークの失敗
        raise NoteError(f"{ref} を書けない（{(done.stderr or done.stdout).strip()}）")
    return None


def fetch_notes(g: git.Git, remote: str, prefix: str) -> dict[str, Note]:
    """リモートの `prefix`（`/` で終わる）の下の記録を手元の同じ名前へ写し、`prefix` を除いた名前 → 記録で返す。読めなければ `NoteError`。
    `prefix` に ref の名前そのものを渡せば、その 1 つを空の名前で返す。"""
    return fetch_all(g, remote, [prefix])[prefix]


def fetch_one(main: Path, ref: str) -> Optional[Note]:
    """リポジトリ `main` のリモートの ref 1 つ `ref` の記録。無ければ None、読めなければ `NoteError`。"""
    top, remote = git.Git(main).main_and_remote()
    return fetch_notes(git.Git(top), remote, ref).get("")


def fetch_all(g: git.Git, remote: str, prefixes: Sequence[str]) -> dict[str, dict[str, Note]]:
    """`fetch_notes` を、複数の `prefixes` についてリモートへの 1 回の要求で行う（`prefix` → 名前 → 記録）。
    同じリポジトリで並行する読み取りと、手元の ref の更新がぶつかったときだけ、もう一度実行する（#8043）。"""
    done = g.fetch_past_races("--quiet", "--prune", "--no-write-fetch-head", remote, *(f"+{p}*:{p}*" for p in prefixes))
    if done.returncode != 0:
        raise NoteError(done.stderr.strip())
    rows = g.ref_rows("%(refname)%00%(objectname)%00%(contents)%00", *(p.rstrip("/") for p in prefixes))
    if rows.returncode != 0:
        raise NoteError(rows.stderr.strip())
    parts = rows.stdout.split("\0")
    notes = {n.strip(): Note(s.strip(), t.strip()) for n, s, t in zip(parts[0::3], parts[1::3], parts[2::3])}
    return {p: {name.removeprefix(p): note for name, note in notes.items() if name.startswith(p)} for p in prefixes}
