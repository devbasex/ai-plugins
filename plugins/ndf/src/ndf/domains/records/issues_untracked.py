"""追跡していない旧い形の文書とステージした追加の移行（#5300 の決定 3。詳細設計の issues_cmd の migrate。Task 9）。

`HEAD` に無い文書は利用者のまだコミットしていないデータなので、人の承認を得てから移す。`propose` の一覧の行には、worktreeのバージョンと
インデックスのバージョンのそれぞれについて、元の SHA-256 と、移動の組で相対リンクを直した後の SHA-256（`before`・`after`・`index_before`・
`index_after`）を載せる（`proposal_rows`）。`migrate` は、承認済みの一覧の行を実際の移動の組で求め直した値と照らし、すべて合う
行だけを移す（`approved_moves`）。合わない行は `rewrite_changed` で残し、次の計画で聞き直す。移すときはバージョンごとに今の中身を照らし、
インデックスはリンクを直した blob を新しいパスへ入れ、worktreeは上書きしない名前の変更で移してからリンクを直す（`move_approved`）。
もう一度実行しても、バージョンごとに「移し終えた」「未着手」を中身から見分けて残りだけを行う。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import markdown
from ndf.adapters.git import SURROGATE, Git, main_worktree_of, repo_roots
from ndf.domains.records import issues_decide, issues_refs
from ndf.domains.records.issues_decide import MovedFile, UntrackedMove
from ndf.domains.records.issues_files import file_bytes
from ndf.domains.records.issues_migrate_record import load_migrate_record
from ndf.domains.records.issues_replace import replace_verified
from ndf.domains.records.issues_scan import scan

Pair = tuple[str, str]
REWRITE_CHANGED = "rewrite_changed"
# worktreeの 1 ファイルを上書きしない名前の変更で移す関数（移し元, 移し先, 承認したバージョンの SHA-256 → 移せなかった理由。移せば None）。
# 移す直前と移した後に、ファイルが承認したバージョンのままかを照らす
MoveFile = Callable[[str, str, Optional[str]], Optional[str]]
# 移したファイルを旧いパスへ戻す関数（移し元, 移し先, 移し先の今のバージョンの SHA-256, 旧いパスに置く本文 → 戻せば真）。移し先がそのバージョンの
# ままのときだけ戻す。本文が None なら移し先のファイルをそのまま戻し、本文があれば移し先のファイルの代わりにその本文を旧いパスに置く
MoveBack = Callable[[str, str, Optional[str], Optional[bytes]], bool]
# 利用者のインデックスを、読んだときのままなら置き換える関数（インデックスのパス, 読んだ中身, 新しい中身）
Publish = Callable[[Path, bytes, bytes], None]


@dataclasses.dataclass(frozen=True)
class Writers:
    """移す処理が書き込みに使う関数。インデックスを置く `publish` と、worktree のファイルを移す `move_file`・戻す `move_back`。"""

    publish: Publish
    move_file: MoveFile
    move_back: MoveBack


def _body_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _staged_entries(git: Git, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
    """利用者のインデックスの `paths` のステージ 0 のエントリの パス → （モード, blob）。"""
    if not paths:
        return {}
    raw = git.run_bytes("ls-files", "-s", "-z", "--", *(f":(literal){p}" for p in paths))
    out: dict[str, tuple[str, str]] = {}
    for rec in raw.split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            mode, sha, stage = meta.decode().split(" ")
            if stage == "0":
                out[os.fsdecode(path)] = (mode, sha)
    return out


def _existing(git: Git) -> frozenset[str]:
    """リンクの指し先として解決できる、作業場所のファイル（インデックスと、無視しない追跡していないファイル）。"""
    raw = git.run_bytes("ls-files", "-z", "--cached", "-o", "--exclude-standard")
    return frozenset(os.fsdecode(p) for p in raw.split(b"\0") if p)


def _linked_bodies(bodies: Mapping[Pair, bytes], pairs: Sequence[Pair], known: frozenset[str]) -> dict[str, bytes]:
    """移す文書の 移し元 → リンクを直した後の本文。Markdown でない文書と、直すリンクの無い文書は元の本文のまま。"""
    docs = {t: body.decode("utf-8", SURROGATE) for (s, t), body in bodies.items() if s.endswith(".md")}
    changed = issues_decide.link_rewrites(docs, pairs, known, code_lines=markdown.code_lines)
    return {s: changed[t].encode("utf-8", SURROGATE) if t in changed else body for (s, t), body in bodies.items()}


def line_changes(before: Optional[bytes], after: Optional[bytes]) -> Optional[list[dict[str, Any]]]:
    """承認する人に見せる、書き換えで変わるリンク先（行の番号は 1 始まり。書き換える前と後のリンク先のパス）。書き換えが無ければ空、
    バージョンが無ければ None。

    リンクの書き換えは行の中だけを変えるので、前と後の行を同じ番号どうしで比べる。行の全文とリンク先のクエリ・アンカーは載せない
    （同じ行の無関係な本文や、クエリの認証情報を、承認の一覧と出力へ写さない）。"""
    if before is None or after is None:
        return None
    a = before.decode("utf-8", "replace").splitlines()
    b = after.decode("utf-8", "replace").splitlines()
    return [
        {"line": i + 1, "before": old, "after": new}
        for i, (x, y) in enumerate(zip(a, b))
        if x != y
        for old, new in issues_decide.changed_links(x, y)
    ]


def versions(
    root: Path, git: Git, moving: Sequence[Pair], others: Sequence[Pair], history: Sequence[tuple[str, str, str]]
) -> dict[str, dict[str, Any]]:
    """`moving` の各組の、バージョンごとの元とリンクを直した後の SHA-256 と、直した後の本文（`body`・`index_body`）と、インデックスの元の
    エントリ（`index_mode`・`index_blob`）。

    リンクを直す移動の組は、前の移行で移したファイル（移し元のパスに今ファイルが無いもの）・`others`（同じ実行でコミットで移す組）・
    `moving` である。`propose` と `migrate` が同じ組から同じ値を求めるので、承認の後に組が変われば値が変わって照らして合わなくなる。"""
    existing = _existing(git)
    gone = [(s, t) for s, t, _ in history if s not in existing]
    pairs = [*gone, *others, *moving]
    known = existing | {s for s, _ in gone}
    index = _staged_entries(git, [s for s, _ in moving])
    staged = [s for s, _ in moving if s in index]
    got = git.blobs(*(index[s][1] for s in staged)) if staged else []
    index_bodies = {s: b for s, b in zip(staged, got) if b is not None}
    tree_bodies = {s: b for s, _ in moving if (b := file_bytes(root, s)) is not None}
    tree_after = _linked_bodies({(s, t): tree_bodies[s] for s, t in moving if s in tree_bodies}, pairs, known)
    index_after = _linked_bodies({(s, t): index_bodies[s] for s, t in moving if s in index_bodies}, pairs, known)
    out: dict[str, dict[str, Any]] = {}
    for s, t in moving:
        body, staged_body = tree_after.get(s), index_after.get(s)
        out[s] = {
            "path": s,
            "target": t,
            "before": _body_sha(tree_bodies[s]) if s in tree_bodies else None,
            "after": _body_sha(body) if body is not None else None,
            "index_before": _body_sha(index_bodies[s]) if s in index_bodies else None,
            "index_after": _body_sha(staged_body) if staged_body is not None else None,
            "changes": line_changes(tree_bodies.get(s), body),
            "index_changes": line_changes(index_bodies.get(s), staged_body),
            "body": body,
            "before_body": tree_bodies[s] if s in tree_bodies and body != tree_bodies[s] else None,
            "index_body": staged_body,
            "index_mode": index[s][0] if s in index_bodies else None,
            "index_blob": index[s][1] if s in index_bodies else None,
        }
    return out


def verified_moves(
    root: Path, git: Git, head: str, history: Sequence[tuple[str, str, str]], present_paths: frozenset[str]
) -> list[MovedFile]:
    """前の移行で移したファイルのうち、移し先の今の中身（`HEAD` にあればそのバージョン、無ければworktree）が移し終えたときと同じもの。"""
    if not history:
        return []
    got = git.blobs(*(f"{head}:{t}" for _, t, _ in history))
    present: dict[str, str] = {}
    for (_, t, _), body in zip(history, got):
        body = body if body is not None else file_bytes(root, t)
        if body is not None:
            present[t] = _body_sha(body)
    return issues_decide.verified_history(history, present, present_paths)


def _source_row(root: Path, git: Git, head: str, moved: Mapping[str, str]) -> list[dict[str, Any]]:
    """`propose` の移行の一覧に足す、追跡していない用語集の SSOT の行（移し先は無い。書き換える前と後の SHA-256）。"""
    got = issues_refs.untracked_source_rewrite(root, git, head, moved)
    if got is None:
        return []
    path, before, after = got
    row = {"path": path, "target": None, "before": _body_sha(before), "after": _body_sha(after)}
    return [{**row, "index_before": None, "index_after": None, "changes": issues_refs.source_changes(before, after), "index_changes": None}]


def approved_source(
    root: Path, git: Git, head: str, history: Sequence[tuple[str, str, str]], lists: Callable[[], Sequence[Sequence[Mapping[str, Any]]]]
) -> Optional[tuple[str, str, bytes, Mapping[str, Any]]]:
    """追跡していない用語集の SSOT を直す書き換えのうち、承認済みの行と合うもの（パス, 今の中身の SHA-256, 後の中身, 承認の行）。

    移し終えて中身が同じと確かめた参照だけを直す。最も新しい承認の行の書き換える前と後の SHA-256 が、今の中身と今求めた中身の
    両方に合うときだけ返す。承認の一覧（`lists`）は、直す参照があるときだけ読む。"""
    existing = _existing(git)
    moved = {m.source: m.target for m in verified_moves(root, git, head, history, existing)}
    got = issues_refs.untracked_source_rewrite(root, git, head, moved)
    if got is None:
        return None
    path, before, after = got
    row = next((r for rows in reversed(lists()) for r in rows if r.get("path") == path), None)
    if row is None or (row.get("before"), row.get("after")) != (_body_sha(before), _body_sha(after)):
        return None
    return path, _body_sha(before), after, row


def proposal_rows(
    root: Path, git: Git, awaiting: Sequence[Pair], ready: Sequence[Pair], history: Sequence[tuple[str, str, str]]
) -> list[dict[str, Any]]:
    """`propose` の移行の一覧の行（`path`・`target` とバージョンごとの SHA-256）。承認待ちの文書がすべて移るものとしてリンクを直す。"""
    got = versions(root, git, awaiting, ready, history)
    return [{k: got[s][k] for k in ("path", "target", *issues_decide.ROW_VERSIONS, *_CHANGES)} for s, _ in awaiting]


# 一覧の行に載せる、書き換えで変わる箇所（worktree のバージョンとインデックスのバージョン）
_CHANGES = ("changes", "index_changes")


def _moves_of(git: Git, found: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]], *, write: bool) -> list[UntrackedMove]:
    """求め直した値（`versions` の 1 件）と承認の行の組から移す組を作る。直した後の本文の blob は、git の 1 回の起動でまとめて求める。

    リンクを直す worktree のバージョンは、直す前の本文も同じ起動で書く（依存先が移らずに止めるとき、直し終えたバージョンを移行前のバージョンへ戻すため）。
    `write` のときだけ本文をオブジェクトとして書く（もう一度実行しても同じ本文を書けるように、移す前に書く。`--dry-run` では書かない）。"""
    keys = ("body", "index_body", "before_body")
    bodies = [v[k] for v, _ in found for k in keys if v[k] is not None]
    blobs = iter(issues_refs.blob_ids(git, bodies, write=write))
    out = []
    for v, row in found:
        after_blob, index_after_blob, before_blob = (next(blobs) if v[k] is not None else None for k in keys)
        out.append(
            UntrackedMove(
                v["path"],
                v["target"],
                before=v["before"],
                after=v["after"],
                after_blob=after_blob,
                index_before=v["index_before"],
                index_after=v["index_after"],
                index_blob=v["index_blob"],
                index_after_blob=index_after_blob,
                index_mode=v["index_mode"],
                list_id=row.get("list_id"),
                list_sha256=row.get("list_sha256"),
                row=row.get("row"),
                before_blob=before_blob,
            )
        )
    return out


@dataclasses.dataclass(frozen=True)
class Awaiting:
    """承認待ちの文書（旧いパス → 移し先）と、リンクを直す組を求める元（同じ実行でコミットで移す組 `ready`・前の移行の記録 `history`）。"""

    targets: Mapping[str, str]
    ready: Sequence[Pair]
    history: Sequence[tuple[str, str, str]]


def approved_moves(
    root: Path, git: Git, lists: Sequence[Sequence[Mapping[str, Any]]], pending: Awaiting, *, write: bool
) -> tuple[list[UntrackedMove], list[dict[str, Any]]]:
    """承認済みの一覧（承認の順）の行のうち、今も承認待ちの文書で、バージョンごとの値が実際の移動の組で求め直した値と同じものを移す組にする。

    新しい承認の一覧から見る（同じ文書は最も新しい承認の行で決める）。1 つの一覧の中で照らして合わなかった行は移さないので、その行を
    除いた組で残りの行を求め直し、すべて合うまで繰り返す（移さない文書へのリンクを直した本文を承認と取り違えない）。落ちた行は
    `rewrite_changed` で返す。`write` のときだけ直した後の本文を Git のオブジェクトとして書く（`--dry-run` では書かない）。"""
    awaiting, ready, history = pending.targets, pending.ready, pending.history
    found: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    left: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rows in reversed(lists):
        wanted = {
            r["path"]: r for r in rows if r.get("path") in awaiting and r["path"] not in seen and r.get("target") == awaiting[r["path"]]
        }
        seen |= set(wanted)
        keep, got = set(wanted), {}
        while keep:
            got = versions(root, git, [(p, awaiting[p]) for p in sorted(keep)], ready, history)
            bad = {p for p in keep if not issues_decide.untracked_row_holds(wanted[p], got[p])}
            if not bad:
                break
            keep -= bad
            left += [{"path": p, "target": awaiting[p], "reason": REWRITE_CHANGED} for p in sorted(bad)]
        found += [(got[p], wanted[p]) for p in sorted(keep)]
    return _moves_of(git, found, write=write), left


# --- 移す（`apply_moves` のworktreeの段階から呼ぶ） ----------------------------------------------------


def _index_progress(m: UntrackedMove, entries: Mapping[str, tuple[str, str]]) -> Optional[str]:
    """インデックスのバージョンの進み具合（`todo`・`done`）。承認と違う状態なら None。

    blob に加えてモードも記録の `index_mode` と照らす（中断の間に利用者が変えた実行の権限を、再開や戻しで元に戻さない）。"""
    src, dst = entries.get(m.source), entries.get(m.target)
    if m.index_before is None:
        return "done" if src is None and dst is None else None
    if src == (m.index_mode, m.index_blob) and dst is None:
        return "todo"
    if src is None and dst == (m.index_mode, m.index_after_blob):
        return "done"
    return None


def _tree_progress(root: Path, m: UntrackedMove) -> Optional[str]:
    """worktreeのバージョンの進み具合（`todo`・`rewrite`・`done`）。承認と違う状態なら None。"""
    src_there, dst_there = os.path.lexists(root / m.source), os.path.lexists(root / m.target)
    if m.before is None:
        return "done" if not src_there and not dst_there else None
    src, dst = file_bytes(root, m.source), file_bytes(root, m.target)
    if src is not None and _body_sha(src) == m.before and not dst_there:
        return "todo"
    if src_there or dst is None:
        return None
    if _body_sha(dst) == m.after:
        return "done"
    return "rewrite" if _body_sha(dst) == m.before else None


def _entry_lines(todo: Sequence[UntrackedMove], *, back: bool) -> bytes:
    """インデックスの行。移す（`back` が偽）なら移し元を消して移し先にリンクを直した blob を、戻すなら逆を、同じモードで入れる。"""
    if not todo:
        return b""
    zero = "0" * len(str(todo[0].index_blob))
    gone = [m.target if back else m.source for m in todo]
    info = b"".join(f"0 {zero}\t{p}\0".encode() for p in gone)
    put = [(m.source, m.index_blob) if back else (m.target, m.index_after_blob) for m in todo]
    return info + b"".join(f"{m.index_mode} {blob}\t{p}\0".encode() for m, (p, blob) in zip(todo, put))


def revert_entries(git: Git, failed: Sequence[UntrackedMove], publish: Publish) -> None:
    """worktree を移せなかった組のインデックスを、移し先が移したときのモードと blob のままで移し元が無いときだけ、元のパスへ戻す。"""
    staged = [m for m in failed if m.index_before is not None]
    if not staged:
        return
    with issues_refs.index_snapshot(git) as snap:
        entries = snap.entries([p for m in staged for p in (m.source, m.target)])
        back = [
            m
            for m in staged
            if m.source not in entries and m.target in entries and entries[m.target] == (m.index_mode, m.index_after_blob, "0")
        ]
        if back:
            snap.apply(_entry_lines(back, back=True), publish)


@dataclasses.dataclass(frozen=True)
class Outcome:
    """承認済みの組を移した結果。`moved` は移し終えた組、`left` は移さなかった行、`pending` は途中のまま次の実行で続ける組
    （移せなかった組に依存するリンクの書き換えを、旧いパスへ戻せずに止めた組と、それが依存しうる移せなかった組）。"""

    moved: list[UntrackedMove]
    left: list[dict[str, Any]]
    pending: list[UntrackedMove]


def move_approved(root: Path, git: Git, moves: Sequence[UntrackedMove], writers: Writers, *, held: Sequence[UntrackedMove] = ()) -> Outcome:
    """承認済みの組を、インデックス、worktreeの順に移す。`held` は同じ記録の組のうち、承認を確かめられず移さない組。

    どちらかのバージョンを変える前に、両方のバージョンの今の状態を照らし、承認と違うバージョンが 1 つでもある組はどちらも動かさずに
    `rewrite_changed` で返す。インデックスは 1 回だけ読んだ写しで照らし、同じ写しへ書いて読んだときのままのときだけ置く。
    worktree のファイルを移せなかった（移し先が塞がった・別のファイルシステムなど）組は、付け替えたインデックスを元のパスへ戻す
    （ステージしたバージョンだけが新しいパスへ移り、手元のバージョンが旧いパスに残ることを防ぐ）。

    承認したリンクの書き換えは、組がすべて移る前提で求めた。そこで、移らない組（承認と違う状態・承認を確かめられない `held`・
    移せなかった組）があれば、どちらかのバージョンの本文（前の実行がリンクを直し終えたバージョンも含む）に移らない組を指すリンクがある組だけを
    移さず、前の実行が移していればバージョンごとに旧いパスへ戻す（`_stop_dependents`）。前の実行がリンクを直し終えた組は、承認した移行前の
    バージョンを旧いパスに置いて戻す（`_Back`）。移し先で編集されたなどで戻せない組は、移し終えたとせず続きで移し直す組（`pending`）に残す。移す前に分かる組は、何も動かす前に止める。移らない組を指さない組は、そのまま移す。
    worktreeから消したステージした追加は、worktreeにファイルを作らない。"""
    with issues_refs.index_snapshot(git) as snap:
        raw = snap.entries([p for m in moves for p in (m.source, m.target)])
        entries = {p: (mode, sha) for p, (mode, sha, stage) in raw.items() if stage == "0"}
        states = {m.source: (_index_progress(m, entries), _tree_progress(root, m)) for m in moves}
        left = [{"path": m.source, "target": m.target, "reason": REWRITE_CHANGED} for m in moves if None in states[m.source]]
        ok = [m for m in moves if None not in states[m.source]]
        blocked = [*held, *(m for m in moves if None in states[m.source])]
        reader = _Bodies(root, git, moves, held)
        back = _Back(git, states, writers.move_back)
        undone, stuck = _stop_closure(ok, states, back, set(), reader, blocked) if blocked else ([], [])
        ok = [m for m in ok if m not in undone and m not in stuck]
        info = _entry_lines([m for m in ok if states[m.source][0] == "todo"], back=False)
        if info:
            snap.apply(info, writers.publish)
    failed, renamed = _move_worktree_files([m for m in ok if states[m.source][1] == "todo"], writers.move_file, left)
    if failed:
        rest = [m for m in ok if m not in failed]
        blocked += failed
        more_undone, more_stuck = _stop_closure(rest, states, back, renamed, reader, [*blocked, *undone, *stuck])
        ok = [m for m in rest if m not in more_undone and m not in more_stuck]
        undone += more_undone
        stuck += more_stuck
    left += [{"path": m.source, "target": m.target, "reason": REWRITE_CHANGED} for m in (*undone, *stuck)]
    # 戻せない組が残るときは、それが指す移らなかった組（承認を確かめられない組も含む）も記録に残し、次の実行でも依存先が
    # 移っていないと分かるようにする
    pending = [*stuck, *blocked, *undone] if stuck else []
    rewriting = [m for m in ok if states[m.source][1] in ("todo", "rewrite") and m.after != m.before]
    moved = _rewrite_links(root, git, ok, rewriting, left)
    revert_entries(git, [*failed, *undone], writers.publish)
    return Outcome(moved, left, pending)


def _move_worktree_files(
    todo: Sequence[UntrackedMove], move_file: MoveFile, left: list[dict[str, Any]]
) -> tuple[list[UntrackedMove], set[str]]:
    """worktree のファイルを移し、（移せなかった組, 移した組の移し元）を返す。移せなかった行は `left` へ足す。"""
    failed: list[UntrackedMove] = []
    renamed: set[str] = set()
    for m in todo:
        # 移す直前に承認した中身のままかを照らし、移した後の中身も照らす（`move_file`）
        reason = move_file(m.source, m.target, m.before)
        if reason is None:
            renamed.add(m.source)
            continue
        left.append({"path": m.source, "target": m.target, "reason": reason})
        failed.append(m)
    return failed, renamed


def _rewrite_links(
    root: Path, git: Git, ok: Sequence[UntrackedMove], rewriting: Sequence[UntrackedMove], left: list[dict[str, Any]]
) -> list[UntrackedMove]:
    """移した組のうち `rewriting` の移し先をリンクを直した後の本文へ置き換え、移し終えた組を返す。照らして違う組は `left` へ足す。"""
    got = git.blobs(*(str(m.after_blob) for m in rewriting)) if rewriting else []
    bodies = dict(zip((m.source for m in rewriting), got))
    moved: list[UntrackedMove] = []
    for m in ok:
        if m in rewriting:
            body = bodies.get(m.source)
            if body is None:
                raise OSError(f"リンクを直した後の {m.target} の本文（{m.after_blob}）を読めない")
            if not replace_verified(root, m.target, m.before, body):
                left.append({"path": m.source, "target": m.target, "reason": REWRITE_CHANGED})
                continue
        moved.append(m)
    return moved


class _Back:
    """止める組の worktree のバージョンを旧いパスへ戻す。前の実行がリンクを直し終えたバージョン（`done` で直す前と後が違う）は、移し先が直した後の
    バージョンのままのときだけ、記録の直す前の本文（`before_blob`）を旧いパスに置き、移し先のバージョンを消す（`move_back` に本文を渡す）。

    書き戻しと名前の復元は、移し先のバージョンを退避してから照らし、旧いパスへ直す前の本文を置く 1 つの手順で行う（途中で止まっても、
    次の実行が退避の記録から続ける）。旧いパスが塞がって戻せなければ、移し先には直した後のバージョン（新しいパスを基準にした本文）が
    そのまま残る。直す前の本文は、戻す組が決まった時点で、戻す組の分を git の 1 回の起動でまとめて読む。"""

    def __init__(self, git: Git, states: Mapping[str, tuple[Optional[str], Optional[str]]], move_back: MoveBack) -> None:
        self._git, self._states, self._move_back = git, states, move_back

    def _rewritten(self, m: UntrackedMove) -> bool:
        return self._states[m.source][1] == "done" and m.after != m.before

    def __call__(self, ms: Sequence[UntrackedMove]) -> set[str]:
        """`ms` を戻し、戻せた組の移し元のパスを返す。"""
        want = [m for m in ms if self._rewritten(m) and m.before_blob is not None]
        got = self._git.blobs(*(str(m.before_blob) for m in want)) if want else []
        bodies = dict(zip((m.source for m in want), got))
        back: set[str] = set()
        for m in ms:
            if self._rewritten(m):
                body = bodies.get(m.source)
                if body is None or _body_sha(body) != m.before or not self._move_back(m.source, m.target, m.after, body):
                    continue
            elif not self._move_back(m.source, m.target, m.before, None):
                continue
            back.add(m.source)
        return back


def _stop_dependents(
    stopping: Sequence[UntrackedMove],
    states: Mapping[str, tuple[Optional[str], Optional[str]]],
    move_back: Callable[[Sequence[UntrackedMove]], set[str]],
    renamed: set[str],
) -> tuple[list[UntrackedMove], list[UntrackedMove]]:
    """移らない組に依存する組（`stopping`）を止める。（止めた組, 戻せなかった組）を返す。

    worktree のバージョンは、移した（この実行で移した `renamed`・前の実行が移した）ファイルを旧いパスへ戻す（`move_back`。`_Back`）。前の実行が
    両方のバージョンを移し終えた組（リンクを書き換えない組は、依存先の移動に失敗して戻す前に止まっても、名前と中身だけは移し終えた状態に
    なる）も戻し、リンクを直し終えた組は承認した移行前のバージョンを旧いパスに置いて戻す。戻す組はまとめて `move_back` へ渡す。まだ移して
    いなければ何もしない。インデックスのバージョンは呼び手が `revert_entries` で戻す。worktree のバージョンを戻せない組（移し先で編集された・
    差し替えられた・旧いパスが塞がった）は完了扱いにせず、続きで移し直す組として返す。止めた組は、次の実行で移す組を求め直して
    承認を聞き直す。"""

    def moved_tree(m: UntrackedMove) -> bool:
        tree_state = states[m.source][1]
        return m.before is not None and (tree_state in ("rewrite", "done") or (tree_state == "todo" and m.source in renamed))

    def unmoved_tree(m: UntrackedMove) -> bool:
        return m.before is None or (states[m.source][1] == "todo" and m.source not in renamed)

    moving = [m for m in stopping if moved_tree(m)]
    returned = move_back(moving) if moving else set()
    undone = [m for m in stopping if unmoved_tree(m) or m.source in returned]
    stuck = [m for m in stopping if m not in undone]
    return undone, stuck


class _Bodies:
    """組の両方のバージョンの本文が指すリンク先を、組ごとに 1 回だけ読んで取り出す。インデックスのバージョンの blob は、最初に必要なときに 1 回の
    git の起動ですべての組の分をまとめて読み、同じ実行の中で使い回す。

    リンク先は、バージョンごとに、その本文を置いた場所を起点に解決し、移行が書き換えた先（組の新しいパス）は組の旧いパスへ戻して返す。
    worktree のバージョンは、承認した書き換える前のバージョン（SHA-256 が `before`）なら旧いパスを、リンクを直した後のバージョン（`after`）なら新しいパスを
    起点にする（直した後のバージョンは、移らない組も移る前提で新しいパスを指す）。どちらでもないバージョンは読めないバージョンとして扱う。`also` は同じ記録の
    移さない組で、指す先を旧いパスへ戻すためだけに使う。"""

    def __init__(self, root: Path, git: Git, moves: Sequence[UntrackedMove], also: Sequence[UntrackedMove] = ()) -> None:
        self._root, self._git, self._moves = root, git, moves
        self._index: Optional[dict[str, Optional[bytes]]] = None
        self._targets: dict[str, Optional[set[str]]] = {}
        self._old = {m.target: m.source for m in (*moves, *also)}

    def _bodies(self, m: UntrackedMove) -> list[tuple[str, Optional[bytes]]]:
        """（起点のパス, 本文）の並び。worktree のバージョンは今ある場所（旧いパスか、前の実行が移した新しいパス）から読み、中身で起点を
        決める。インデックスのバージョンは記録の元の blob から読み、旧いパスを起点にする。"""
        bodies: list[tuple[str, Optional[bytes]]] = []
        if m.before is not None:
            tree = file_bytes(self._root, m.source)
            if tree is None:
                tree = file_bytes(self._root, m.target)
            sha = _body_sha(tree) if tree is not None else None
            if sha == m.before:
                bodies.append((m.source, tree))
            elif sha is not None and sha == m.after:
                bodies.append((m.target, tree))
            else:
                bodies.append((m.source, None))
        if m.index_blob is not None:
            if self._index is None:
                staged = [u for u in self._moves if u.index_blob is not None]
                self._index = dict(zip((u.source for u in staged), self._git.blobs(*(str(u.index_blob) for u in staged))))
            bodies.append((m.source, self._index.get(m.source)))
        return bodies

    def targets(self, m: UntrackedMove) -> Optional[set[str]]:
        """組のどちらかのバージョンの本文が指すパス（組の新しいパスは旧いパスへ戻す）。読めないバージョンがあれば None（どれにも依存するものとする）。"""
        if m.source not in self._targets:
            found: Optional[set[str]] = set()
            for base, body in self._bodies(m):
                if body is None:
                    found = None
                    break
                found |= {self._old[t] if t in self._old else t for t in issues_decide.link_targets(base, body.decode("utf-8", SURROGATE))}
            self._targets[m.source] = found
        return self._targets[m.source]


def _stop_closure(
    candidates: Sequence[UntrackedMove],
    states: Mapping[str, tuple[Optional[str], Optional[str]]],
    move_back: Callable[[Sequence[UntrackedMove]], set[str]],
    renamed: set[str],
    reader: _Bodies,
    blocked: Sequence[UntrackedMove],
) -> tuple[list[UntrackedMove], list[UntrackedMove]]:
    """移らない組を指す組と、止めた組を指す組を、移らない組から逆向きにたどって求め、まとめて止める。（止めた組, 戻せなかった組）を返す。

    本文は組ごとに 1 回だけ読んでリンク先を取り出し（`_Bodies.targets`）、リンク先 → 指す組の逆引きを作ってからたどる。本文が
    変わらない組（同じ Issue のディレクトリへ移る文書どうしのリンク）も数える。読めないバージョンのある組は、移らない組が 1 つでもあれば止める。"""
    pointed: defaultdict[str, list[UntrackedMove]] = defaultdict(list)
    unknown: list[UntrackedMove] = []
    for m in candidates:
        found = reader.targets(m)
        if found is None:
            unknown.append(m)
            continue
        for t in found:
            pointed[t].append(m)
    queue = [m.source for m in blocked]
    stopping: list[UntrackedMove] = list(unknown) if queue else []
    seen = {m.source for m in stopping}
    queue += list(seen)
    while queue:
        for m in pointed[queue.pop()]:
            if m.source not in seen:
                seen.add(m.source)
                stopping.append(m)
                queue.append(m.source)
    return _stop_dependents(stopping, states, move_back, renamed)


def _fully_moved(root: Path, m: UntrackedMove, entries: Mapping[str, tuple[str, str]]) -> bool:
    """両方のバージョンを移し終えた組か（インデックスのバージョンと worktree のバージョンを同じ判定で確かめる。移し先に別のファイルを作られていれば偽）。"""
    return (_index_progress(m, entries), _tree_progress(root, m)) == ("done", "done")


def settle_denied(
    root: Path, git: Git, denied: Sequence[UntrackedMove], writers: Writers
) -> tuple[list[UntrackedMove], list[UntrackedMove]]:
    """承認を確かめられない組を片付け、（両方のバージョンを移し終えた組, 戻せずに途中のまま残す組）を返す。

    前の承認で移し終えた組は、承認が後で取り消されても片方のバージョンだけを戻さない。移し終えていない組は、両方のバージョンを
    そろえて旧いパスへ戻す。worktree のバージョンを移していれば（名前だけ変えた・リンクも直した）、先に旧いパスへ戻し（`_Back`）、
    戻せた組と worktree のバージョンを移していない組だけ、インデックスを元のパスへ戻す。worktree のバージョンを戻せない組（旧いパスが
    塞がった・移し先で編集された）は、インデックスも動かさずに返し、呼び手が移行の記録に残して次の実行で続ける（ステージしたバージョン
    だけが旧いパスへ戻り、手元のバージョンが新しいパスに残ることを防ぐ）。完了の判定と戻しは、1 回だけ読んだインデックスの写しで行う。"""
    if not denied:
        return [], []
    with issues_refs.index_snapshot(git) as snap:
        raw = snap.entries([p for m in denied for p in (m.source, m.target)])
        entries = {p: (mode, sha) for p, (mode, sha, stage) in raw.items() if stage == "0"}
        settled = [m for m in denied if _fully_moved(root, m, entries)]
        rest = [m for m in denied if m not in settled]
        trees = {m.source: _tree_progress(root, m) for m in rest}
        moved_tree = [m for m in rest if m.before is not None and trees[m.source] in ("rewrite", "done")]
        returned = (
            _Back(git, {m.source: (None, trees[m.source]) for m in moved_tree}, writers.move_back)(moved_tree) if moved_tree else set()
        )
        stuck = [m for m in moved_tree if m.source not in returned]
        back = [
            m
            for m in rest
            if m not in stuck
            and m.index_before is not None
            and m.source not in raw
            and raw.get(m.target) == (m.index_mode, m.index_after_blob, "0")
        ]
        if back:
            snap.apply(_entry_lines(back, back=True), writers.publish)
    return settled, stuck


def still_moved(
    root: Path, moves: Sequence[UntrackedMove], staged: Mapping[str, tuple[str, str]], present: frozenset[str]
) -> list[UntrackedMove]:
    """前の実行が移した組のうち、今も移し終えたままの組。

    移し元が作業場所（`HEAD`・インデックス・worktree の `present`）に無く、両方のバージョンが移し終えた状態（`_fully_moved`。移す処理と同じ判定）の
    組だけを、参照を直すコミットの段階へ引き渡す（中断の間に移し元を作り直した・移し先を消した・編集した・移し先に別の文書を作った
    組のリンクを書き換えない）。インデックスは走査の結果（`staged`）を使い、git を起動し直さない。"""
    return [m for m in moves if m.source not in present and _fully_moved(root, m, staged)]


# --- `propose` の行 ------------------------------------------------------------------------------------


def _head_commit(git: Git) -> str:
    return git.run("rev-parse", "HEAD").strip()


def untracked_rows(root: Path) -> list[dict[str, Any]]:
    """`propose --operation migrate` の行。承認待ちの文書（追跡していないファイルとステージした追加）の、バージョンごとの元とリンクを
    直した後の SHA-256。リンクは、同じ実行でコミットで移す組と前の移行の記録の組と、承認待ちの文書がすべて移るものとして直す。
    追跡していない用語集の SSOT の参照が同じ組で変わるときは、その行も足す。"""
    root = root.resolve()
    git = Git(root)
    head = _head_commit(git)
    record = load_migrate_record(root)
    in_main = main_worktree_of(root) == repo_roots(root).top
    found = scan(root, head=head)
    plan = issues_decide.migration_plan(
        found.files,
        in_main=in_main,
        unmovable=record.unmovable if record else {},
        occupied=found.occupied,
        links=found.links,
        irregular=found.irregular,
    )
    awaiting = [(r["path"], r["target"]) for r in plan.awaiting]
    ready = [(m.source, m.target) for m in plan.ready]
    history = record.history if record else ()
    verified = verified_moves(root, git, head, history, found.occupied | {f.path for f in found.files})
    moved = {**{v.source: v.target for v in verified}, **dict(ready), **dict(awaiting)}
    return [*proposal_rows(root, git, awaiting, ready, history), *_source_row(root, git, head, moved)]


def settings_row(root: Path) -> Optional[dict[str, Any]]:
    """`propose --operation settings` の行。書き換えるバージョン（`HEAD` にあれば `HEAD` のバージョン、無ければworktreeのファイル）の、書き換える前と
    後の SHA-256 と、変わる対象パスの glob（`changes`）。旧い形の glob が無ければ None。"""
    root = root.resolve()
    git = Git(root)
    head = _head_commit(git)
    rel = issues_refs.settings_rel_of(root)
    at_head = git.blobs(f"{head}:{rel}")[0]
    data = at_head if at_head is not None else file_bytes(root, rel)
    after = issues_refs.renewed(data) if data is not None else None
    if data is None or after is None:
        return None
    return {
        "path": rel,
        "before": hashlib.sha256(data).hexdigest(),
        "after": hashlib.sha256(after).hexdigest(),
        "changes": _glob_changes(data, after),
    }


def _glob_changes(before: bytes, after: bytes) -> list[dict[str, Any]]:
    """設定の対象パス（`check.paths`）の書き換えで変わる glob（承認する人に見せる。書き換える前と後）。"""
    old = json.loads(before)["check"]["paths"]
    new = json.loads(after)["check"]["paths"]
    return [{"before": a, "after": b} for a, b in zip(old, new) if a != b]
