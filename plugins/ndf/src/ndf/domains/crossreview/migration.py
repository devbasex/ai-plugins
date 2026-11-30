"""11.0.54 までの状態を新しい保存先へ一度だけ移す（#4850 の決定 13）。

移す元がすべて保持の日数を過ぎた後のバージョンで、このモジュールと `store` の探す区切りを消す。`finish_decide` が `store` を
読むので、判定を使う移行は `store` の外に置き、入り口が状態のロックの下で `store.open_state` の前に呼ぶ。

候補の選び方: 途中の作業（判定待ちか、マージを待つ修正の結果）を持つ候補を先に、その中では最後のラウンドの head がほかのすべての
head を祖先に持つ候補を、そのような候補が無ければ最終更新の新しい候補を選ぶ。今の番号（`current_pr`）は選んだ候補に限らず、
巻き直した番号を持つ候補のうち最終更新の新しいものから引き継ぐ（通常と差分の保存先の片方だけが巻き直しを知ることがある）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import fixgate_decide, rounds_decide, store


class Migrated(NamedTuple):
    """移した元の状態ファイル・コピーした修正の結果ファイル（コピーしなければ None）・足した未解決の指摘の数・注意。"""

    source: Optional[Path]
    fix_result: Optional[Path]
    added: int
    warnings: tuple[str, ...]


def _head(candidate: store.Candidate) -> Optional[str]:
    head = store.last_round(candidate.data).get("head")
    return head if isinstance(head, str) and head else None


def _read_later(g: git.Git, later: Optional[str], earlier: Optional[str]) -> bool:
    """`later` の head が `earlier` の head を祖先に持つか。読んだラウンドの無い候補はどれより前とする。"""
    if earlier is None:
        return True
    if later is None:
        return False
    try:
        return later == earlier or g.is_ancestor(earlier, later)
    except git.GitError:  # noqa: NDF401 外部コマンド: 手元に無いコミットは祖先の関係が無いものとして、最終更新で選ぶ
        return False


def _pick_candidate(g: git.Git, found: list[store.Candidate]) -> store.Candidate:
    busy = [c for c in found if c.data.get(store.PENDING_REVIEW) or store.pending_fix_result(c.path.parent, c.ref)]
    pool = busy if busy else found
    latest = [c for c in pool if all(_read_later(g, _head(c), _head(o)) for o in pool if o is not c)]
    return max(latest if latest else pool, key=lambda c: c.mtime)


def _carried_number(found: list[store.Candidate], origin: int) -> Optional[int]:
    """巻き直した後の今の番号。元の番号と違う `current_pr` を持つ候補のうち、最終更新の新しいものの値。無ければ None。"""
    held = [c for c in found if type(c.data.get(store.CURRENT_KEY)) is int and c.data[store.CURRENT_KEY] != origin]
    return max(held, key=lambda c: c.mtime).data[store.CURRENT_KEY] if held else None


def _mark(row: dict[str, Any]) -> Any:
    """同じ指摘を見分ける値（指摘のキー。キーの無い行は本文）。"""
    return row["key"] if row.get("key") else row.get("text")


def _add_unresolved(data: dict[str, Any], others: list[store.Candidate]) -> int:
    """選ばなかった候補の未解決の指摘のうち、同じキーの行の無いものを足す。足した行の id は後ろに `-m<番号>` を付けて重ねない。"""
    rows = list(store.list_of(data, store.FINDINGS))
    seen = {_mark(row) for row in rows if isinstance(row, dict)}
    added = 0
    for row in (row for other in others for row in store.list_of(other.data, store.FINDINGS)):
        if not isinstance(row, dict) or row.get("outcome") != fin.UNRESOLVED or _mark(row) in seen:
            continue
        seen.add(_mark(row))
        added += 1
        rows.append({**row, "id": f"{row.get('id')}-m{added}"})
    if added:
        data[store.FINDINGS] = rows
    return added


def _copy_fix_result(chosen: store.Candidate, data: dict[str, Any], target: Path, notes: list[str]) -> Optional[Path]:
    """選んだ候補のマージを待つ修正の結果を、最後のラウンドのものと確かめて元の番号の名前でコピーする。コピー先を返す。"""
    source = store.pending_fix_result(chosen.path.parent, chosen.ref)
    if source is None:
        return None
    last = store.last_round(data)
    rounds = len(store.list_of(data, store.ROUNDS))
    try:
        found = store.read_fix_result(source, chosen.ref)
    except (store.FixResultMismatch, store.StateBroken) as exc:
        notes.append(f"修正の結果ファイル {source} は移さない: {exc}")
        return None
    gate = fixgate_decide.require_fix_for_changes(rounds, last.get("verdict"), last.get("fix"), str(source))
    if gate.kind != fixgate_decide.INGEST:
        notes.append(f"修正の結果ファイル {source} は移さない: マージを待つラウンドが無い")
        return None
    path = target / store.FIX_RESULT_NAME.format(pr=chosen.ref.origin_pr)
    store.write_object(path, found)
    return path


def _normalize(data: dict[str, Any], max_rounds: int) -> None:
    pending = data.get(store.PENDING_REVIEW)
    record = pending.get("record") if isinstance(pending, dict) else None
    rounds_decide.normalize_legacy(store.list_of(data, store.ROUNDS), record if isinstance(record, dict) else None, max_rounds)


def migrate_legacy(held: store.Held, layout: store.Layout, pr: int, max_rounds: int) -> Migrated:
    """新しい保存先に状態ファイルの無い PR へ、11.0.54 までの状態を 1 件選んで移す（元は残す）。`max_rounds` は判定待ちの
    ラウンドの種類を決める。状態ファイルを最後に書くので、途中で止まれば次の起動が初めからやり直す。移していなければ
    `source` は None。"""
    notes: list[str] = []
    origin = held.origin_pr
    target = layout.pr_dir(origin)
    ref = store.StateRef(origin, pr, target / store.STATE_NAME.format(pr=origin))
    root = store.plan_work_dirs(layout)
    if root is None or layout.main is None or ref.path.exists():
        return Migrated(None, None, 0, ())
    named = store.legacy_candidates(layout, root.rglob(store.STATE_NAME.format(pr=origin)), notes)
    found = [c for c in named if c.data.get(store.ORIGIN_KEY) == origin]
    if not found:
        return Migrated(None, None, 0, tuple(notes))
    usable = [c for c in found if store.progress_broken(c.data) is None]
    chosen = _pick_candidate(git.Git(layout.main), usable if usable else found)
    data, added, fix_result = dict(chosen.data), 0, None
    # 進みを復元できない内容は、そのまま移して `open_state` に退避させる
    if usable:
        added = _add_unresolved(data, [c for c in usable if c is not chosen])
        _normalize(data, max_rounds)
        fix_result = _copy_fix_result(chosen, data, target, notes)
    current = _carried_number(found if usable else [chosen], origin)
    if current is not None:
        data[store.CURRENT_SEQ] = 1
        if usable:
            data[store.CURRENT_KEY] = current
        store.write_object(layout.alias_path(current), {store.ORIGIN_KEY: origin, store.ALIAS_SEQ: 1})
    store.write_locked(held, ref, data)
    notes.append(
        f"PR #{origin} の 11.0.54 までの状態 {chosen.path} を新しい保存先へ移した（ほかの保存先から足した未解決の指摘 {added} 件）"
    )
    return Migrated(chosen.path, fix_result, added, tuple(notes))
