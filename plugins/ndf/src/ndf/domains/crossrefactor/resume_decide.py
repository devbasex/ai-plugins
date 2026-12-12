"""再開の比較・作業場所の合わせ方・記録の組と退避の参照の分類（#4879）。

- 再開で比べるのは、利用者が指定した引数だけ。差分から作った対象範囲は比べず、状態の値を使う
- 最終ゲートの引数（`GATE_KEYS`）は、未完了の状態を続けるときに比べない（今の引数で回すため）
- 記録の組は、この実行の担当か NDF が作ったコミットの範囲 1 つ分（`segments` の要素）
- 退避の参照は、人のコミットを含むか（`other/`）含まないか（`own/`）で分ける。期限で消すのは `own/` だけ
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


# 再開で比べる引数。候補は、パスがプランごとに変わるので中身の SHA-256 で持つ
@dataclass(frozen=True)
class UserArgs:
    """利用者が指定した引数。キーの名前だけをここで持つ（値の型は呼び手の `RunConfig` が持つ）。"""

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
# 比べる値のうち、パスでなく中身の SHA-256 で持つキー（最後のキー。候補のファイル）
CANDIDATES = USER_KEYS[-1]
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

    状態ファイルから読み直した記録と比べられるよう、並びは JSON と同じ list にする。比べない引数は載せない。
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
    """合わせ方と、`STOP` 以外で先に戻すコミット（打ち切られた処理の起点。無ければ None）。"""

    move: Move
    restore: Optional[str] = None


def _workspace_move(facts: Facts) -> Move:
    if facts.in_progress is not None:
        return Move.STOP
    # `running` が無い未コミットの変更は、打ち切られた担当のものではなく人の作業の途中とみなす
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
    return Resume(_workspace_move(facts), facts.running_start)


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

    早送りの行は `merge` が相手側のコミットそのものなので数えない。
    """
    merged = {m["merge"] for m in merges if m["by"] == BY_NDF and m["merge"] != m["commit"]}
    return (frozenset(segment_commits) | merged) - frozenset(human)


def interrupted_commits(commits: Sequence[tuple[str, float]], started: float, ended: Optional[float]) -> frozenset[str]:
    """打ち切られた担当が動いていた間（両端を含む）に作られたコミット。`commits` は (SHA, コミットの時刻)。

    終わりが分からない（`ended` が None）なら、人のコミットを担当のものと取り違えないよう空を返す。
    """
    if ended is None:
        return frozenset()
    return frozenset(sha for sha, at in commits if started <= at <= ended)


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
