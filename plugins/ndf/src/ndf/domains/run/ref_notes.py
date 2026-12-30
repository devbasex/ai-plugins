"""マシンをまたいで共有する短い記録を、リモートの隠れた git ref が指す空のコミットのメッセージとして読み書きする。

Issue などのロック（`lock`。#5926）と、サブリポジトリの巡回の記録（`queue.patrol_record`。#7256）と、依存の巡回の記録
（`queue.dependency_record`。#7705）が使う。書くときは、読んだときのコミットを
ref がまだ指すことを条件にするので、同時に書いても 1 つだけが通る。
"""

from __future__ import annotations

from typing import NamedTuple, Optional

from ndf import identity
from ndf.adapters import git, outward

# 隠れた ref の名前とコミットの作者に使う名前空間
NAMESPACE = identity.FIXED_WORDS["workflow_namespace"]
# コミットを作る名前（利用者の git の設定が無くても作れるようにする）
_WHO = ("-c", f"user.name={NAMESPACE}", "-c", f"user.email={NAMESPACE}@localhost")


class NoteError(Exception):
    """リモートの記録を読めない。"""


class Note(NamedTuple):
    """ref 1 つの、指すコミットとそのメッセージ。"""

    sha: str
    text: str


def commit_note(g: git.Git, message: str, parent: Optional[str]) -> str:
    """`message` を書いた空のコミットを作り、その SHA を返す。"""
    tree = g.run_bytes("mktree", stdin=b"").decode().strip()
    # 長いメッセージは引数の長さの上限を超えるので、標準入力で渡す
    return g.run_bytes(*_WHO, "commit-tree", tree, "-F", "-", *(("-p", parent) if parent else ()), stdin=message.encode()).decode().strip()


def push_note(g: git.Git, remote: str, ref: str, sha: str, expect: str) -> git.Completed:
    """ref が `expect`（空なら無いこと）のときだけ `sha`（空なら消す）にする。git の結果をそのまま返す（断られた理由は標準エラーにある）。
    ref の条件が取り直しを見分けるので、外へ書く前のロックの確かめ（`flow`）は打たない。"""
    with outward.checked_by(None):
        return g.attempt("push", "--quiet", "--no-verify", f"--force-with-lease={ref}:{expect}", remote, f"{sha}:{ref}")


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
    done = g.attempt("fetch", "--quiet", "--prune", "--no-write-fetch-head", remote, f"+{prefix}*:{prefix}*")
    if done.returncode != 0:
        raise NoteError(done.stderr.strip())
    rows = g.ref_rows("%(refname)%00%(objectname)%00%(contents)%00", prefix.rstrip("/"))
    if rows.returncode != 0:
        raise NoteError(rows.stderr.strip())
    parts = rows.stdout.split("\0")
    return {n.strip().removeprefix(prefix): Note(s.strip(), t.strip()) for n, s, t in zip(parts[0::3], parts[1::3], parts[2::3])}
