"""再開の比較・作業場所の合わせ方・記録の組と退避の参照の分類（#4879）。

- 再開で比べるのは、利用者が指定した引数だけ。差分から作った対象範囲は比べず、状態の値を使う
- 最終ゲートの引数（`GATE_KEYS`）は、未完了の状態を続けるときに比べない（今の引数で回すため）
- 記録の組は、この実行の担当か NDF が作ったコミットの範囲 1 つ分（`segments` の要素）
- 退避の参照は、この実行が作ったと記録で分かるコミットだけか（`own/`）、そうでないものを含むか（`other/`）で分ける。期限で消すのは
  `own/` だけ。打ち切られた担当のコミットと未コミットの変更は、人のものと見分ける記録が無いので `other/` に入る
- 前のバージョンの状態（引数を並び `args` で持つ）は、比べる前に `migrate_state` で今の形へ移す
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Optional

from ndf import identity
from ndf.domains.crossrefactor import items_decide


# 再開で比べる引数。候補は、パスがプランごとに変わるので中身の SHA-256 で持つ
@dataclass(frozen=True)
class UserArgs:
    """利用者が指定した引数。キーの名前だけをここで持つ（値の型は呼び手の `RunConfig` が持つ）。

    `base` は、呼び手が `worktree.base_branch` で先頭の `<リモート>/` を除いた値（`main` と `origin/main` を同じ値で比べる）。
    """

    branch: str
    base: str
    scope: Sequence[str]
    symbols: Sequence[str]
    participants: Sequence[str]
    max_fix: int
    budget: int
    candidates: str


@dataclass(frozen=True)
class GateArgs:
    """最終ゲートの引数。"""

    required: Sequence[str]
    ci_test: Sequence[str]
    local_test: bool


@dataclass(frozen=True)
class Segment:
    """記録の組。`kind` は `item`・`final-fix`・`lint-fix`・`flaky-fix`・`revert`。"""

    kind: str
    item: Optional[str]
    start: str
    end: str
    reverted: bool = False


USER_KEYS = tuple(f.name for f in fields(UserArgs))
GATE_KEYS = tuple(f.name for f in fields(GateArgs))

# 退避の参照の名前（`<REF_PREFIX>pr<PR>/<own|other>/<時刻>`）
REF_PREFIX = f"refs/{identity.FINAL_NAME}/refactor/"
# 記録の `by`: NDF が作ったマージ
BY_NDF = identity.FINAL_NAME
# `CANDIDATES`（候補のファイル）は、パスでなく中身の SHA-256 で持つ
BRANCH, BASE, SCOPE, SYMBOLS, PARTICIPANTS, MAX_FIX, BUDGET, CANDIDATES = USER_KEYS
REQUIRED, CI_TEST, LOCAL_TEST = GATE_KEYS
STAMP = "%Y%m%dT%H%M%S%fZ"
STAMP_PATTERN = re.compile(r"\d{8}T\d{12}Z")


class Owner(StrEnum):
    OWN = "own"
    OTHER = "other"


class Action(StrEnum):
    DELETE = "delete"
    KEEP = "keep"


def rerun_identity(values: Mapping[str, Any]) -> dict[str, Any]:
    """再開で比べる値。`values` は引数の値で、`scope` は利用者が指定した並び、`candidates` はファイルの中身を渡す。

    `base` は `worktree.base_branch` を当てた値を渡す（この関数はリモートの名前を知らない）。状態ファイルから読み直した記録と
    比べられるよう、並びは JSON と同じ list にする。比べない引数は載せない。
    """
    out = {k: list(values[k]) if isinstance(values[k], (tuple, list)) else values[k] for k in (*USER_KEYS, *GATE_KEYS)}
    text = out[CANDIDATES]
    out[CANDIDATES] = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""
    return out


def rerun_mismatches(saved: Mapping[str, Any], current: Mapping[str, Any], *, finished: bool) -> tuple[str, ...]:
    """記録と今で違うキーの名前。`finished` は完了の記録と比べるか（偽なら最終ゲートの引数を比べない）。"""
    keys = (*USER_KEYS, *GATE_KEYS) if finished else USER_KEYS
    return tuple(k for k in keys if k not in saved or saved[k] != current[k])


def done_args(identity: Mapping[str, Any]) -> list[str]:
    """完了の記録の再利用（`finished_decide.finished`）へ渡す並び。キーの順に `キー=JSON` で並べる。"""
    return [f"{k}={json.dumps(identity[k], ensure_ascii=False, sort_keys=True)}" for k in sorted(identity)]


def _legacy_flag(key: str) -> str:
    return f"--{key.replace('_', '-')}"


# 前のバージョンの引数の並び（`[base, *scope, フラグ, 値, ...]`）のフラグと、今の比べる値のキー
LEGACY_FLAGS = {_legacy_flag(k): k for k in (REQUIRED, CI_TEST, LOCAL_TEST, SYMBOLS, PARTICIPANTS, MAX_FIX)}
LEGACY_FLAGS.update({"--budget-minutes": BUDGET, "--candidates-sha256": CANDIDATES})


def legacy_identity(args: Sequence[str], *, branch: str, base: str, scope_given: bool) -> dict[str, Any]:
    """前のバージョンの引数の並び `args` から作る、`rerun_identity` と同じ形の値。`base` は正規化した値。

    前のバージョンの `scope` は、起動の側が差分から作ったものか利用者の指定かを区別できない。今回 `--scope` を省いたなら
    （`scope_given` が偽）、差分から作ったものとみなして空にする。並びに無いフラグのキーは載せず、比べたときに違いとして出す。
    """
    found: dict[str, list[str]] = {SCOPE: []}
    values = found[SCOPE]
    for word in args[1:]:
        if word in LEGACY_FLAGS:
            values = found.setdefault(LEGACY_FLAGS[word], [])
        else:
            values.append(word)
    out: dict[str, Any] = {REQUIRED: [], CI_TEST: [], CANDIDATES: "", **found, BRANCH: branch, BASE: base, LOCAL_TEST: LOCAL_TEST in found}
    if not scope_given:
        out[SCOPE] = []
    if CANDIDATES in found:
        out[CANDIDATES] = found[CANDIDATES][0]
    out.update({key: int(found[key][0]) for key in (MAX_FIX, BUDGET) if key in found})
    return out


def migrate_state(state: Mapping[str, Any], *, base: str, scope_given: bool, head: Optional[str]) -> dict[str, Any]:
    """前のバージョンの状態を今の形へ移したもの。今の形の状態はそのまま返す。

    `base` は記録の `base` を正規化した値、`head` は作業場所の HEAD（作業場所が無ければ None）。開始時の先頭は、手元の経路の
    載せ直しの先（`onto`）、無ければ最初に始めた項目の起点、それも無ければ `head` にする。始めて終えていない項目があれば、
    その起点を `running` に入れる。`segments` は作らない（前のバージョンは、この実行が作ったコミットを記録していない）。
    """
    out = dict(state)
    if "done" in out and "args" in out["done"]:
        done = dict(out["done"])
        args = done.pop("args")
        out["done"] = dict(done, identity=legacy_identity(args, branch=out[BRANCH], base=base, scope_given=scope_given))
    if "args" not in out:
        return out
    out.update(identity=legacy_identity(out.pop("args"), branch=out[BRANCH], base=base, scope_given=scope_given))
    items = out["items"] if "items" in out else []
    starts = [out["onto"]] if "onto" in out else [i["start"] for i in items if "start" in i]
    start_head = starts[0] if starts else head
    if start_head is not None:
        out["start_head"] = start_head
    current = items_decide.next_open(items)
    if current is not None and "start" in current:
        out["running"] = {"phase": "migrated", "start": current["start"]}
    return out


class Move(StrEnum):
    """作業場所の合わせ方。"""

    STOP = "stop"
    REVERT = "revert"
    MERGE = "merge"
    CONTINUE = "continue"
    DISCARD = "discard"


@dataclass(frozen=True)
class Facts:
    """作業場所と状態の事実。

    `in_progress` は解き終えていない git の操作の名前（`MERGE_HEAD` など）、`dirty` は追跡ファイルの未コミットの変更の有無、
    `running_start` は状態の `running.start`。`reverting`・`merging` は状態にその記録があるか。`start_is_ancestor` は
    `start_head` があって PR の先頭の祖先か、`merged_before_start` は `start_head` が無いまま `merges` に行があるか。
    """

    in_progress: Optional[str]
    dirty: bool
    running_start: Optional[str]
    reverting: bool
    merging: bool
    start_is_ancestor: bool
    merged_before_start: bool


@dataclass(frozen=True)
class Resume:
    """合わせ方と、`STOP` 以外で先に戻すコミット（打ち切られた処理の起点。無ければ None）。

    `save_changes` が真なら、戻す前に未コミットの変更を退避の参照へ保存する。保存できなければ、戻さずに止める。
    """

    move: Move
    restore: Optional[str] = None
    save_changes: bool = False


def _workspace_move(facts: Facts) -> Move:
    if facts.in_progress is not None:
        return Move.STOP
    # `running` が無い未コミットの変更は、打ち切られた担当のものではなく人の作業の途中とみなす。`running` があっても、停止の後に
    # 人が足した変更を含みうるので、戻す前に保存させる（`Resume.save_changes`）
    if facts.dirty and facts.running_start is None:
        return Move.STOP
    if facts.reverting:
        return Move.REVERT
    if facts.merging:
        return Move.MERGE
    if facts.start_is_ancestor or facts.merged_before_start:
        return Move.CONTINUE
    return Move.DISCARD


def decide_workspace(facts: Facts) -> Resume:
    """作業場所の合わせ方。上から順に当て、最初に当たった条件で決める。"""
    move = _workspace_move(facts)
    return Resume(move, facts.running_start, save_changes=facts.dirty and move is not Move.STOP)


def add_segment(segments: Sequence[Mapping[str, Any]], kind: str, item: Optional[str], start: str, end: str) -> list[dict[str, Any]]:
    """記録の組を足した並び。コミットが増えていなければ（`start == end`）足さない。"""
    out = [dict(s) for s in segments]
    if start != end:
        out.append(asdict(Segment(kind, item, start, end)))
    return out


def kept_segments(segments: Sequence[Mapping[str, Any]], reachable: Collection[str]) -> list[dict[str, Any]]:
    """終点が `reachable`（作業場所の HEAD から辿れるコミット）にある組。"""
    return [dict(s) for s in segments if s["end"] in reachable]


def segment_own_commits(segment_commits: Collection[str], merges: Sequence[Mapping[str, Any]], human: Collection[str]) -> frozenset[str]:
    """記録の組のコミットと NDF が作ったマージのコミットから、人のコミット（`human`）を除いたもの。

    打ち切られた担当のコミットは記録の組に無いので、含まない。時刻だけでは、停止の直後に人が作ったコミットと区別できない。
    早送りの行は `merge` が相手側のコミットそのものなので数えない。
    """
    merged = {m["merge"] for m in merges if m["by"] == BY_NDF and m["merge"] != m["commit"]}
    return (frozenset(segment_commits) | merged) - frozenset(human)


def ref_name(pr: int, unreached: Sequence[str], own: Collection[str], stamp: str) -> str:
    """退避の参照の名前。PR に届いていないコミット（`unreached`）に `own` でないものがあれば `other/` に置く。"""
    owner = Owner.OWN if all(c in own for c in unreached) else Owner.OTHER
    return f"{REF_PREFIX}pr{pr}/{owner}/{stamp}"


def _saved_at(stamp: str) -> Optional[float]:
    if not STAMP_PATTERN.fullmatch(stamp):
        return None
    return datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc).timestamp()


def ref_action(name: str, contained: bool, now: float, keep: float) -> Action:
    """退避の参照を消すか残すか。`contained` は、参照のコミットがすべて PR の先頭かリモートの追跡参照に含まれるか。

    含まれない `own/` は、名前の時刻から `keep` 秒を過ぎたら消す。`other/` と時刻を読めない参照は残す。
    """
    if contained:
        return Action.DELETE
    *_, owner, stamp = name.split("/")
    saved = _saved_at(stamp) if owner == Owner.OWN else None
    return Action.DELETE if saved is not None and now - saved > keep else Action.KEEP
