"""計画を進める耐久ワークフローの写し（`Observe` の結果）の形と、写しへ観測を載せる関数（#3097）。

判断（`ndf.progress.plan.run_decide`）が読む形で、耐久の記録との境界では `Snapshot.as_dict` の辞書にする。どの関数も
DB も DBOS も読まない。判断のモジュールからも同じ名前で読める。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Any, NamedTuple, Optional


@dataclass(frozen=True)
class Snapshot:
    """`Observe` の結果の写し（判断の内側で読む形）。耐久の記録との境界では `as_dict` の辞書（`snapshot` の形）にする。
    項目の並びは辞書のキーの並びと同じで、値は JSON にできるリストのまま持つ。"""

    state: str
    complete: bool
    wakeable: list[Any]
    running: list[Any]
    reported: list[Any]
    # 回答の後の再起動（3346-5）より前のバージョンが記録した写しには無いので、空で補って読む
    answered: list[Any] = field(default_factory=list)
    stalls: list[Any] = field(default_factory=list)
    unknown: list[Any] = field(default_factory=list)
    judged: bool = False
    relaunch: list[Any] = field(default_factory=list)
    stall_requests: list[Any] = field(default_factory=list)
    halts: list[Any] = field(default_factory=list)
    # フェーズの待ちが解けた行（#4050）。待ちを持つ前のバージョンが記録した写しには無いので、空で補って読む
    released: list[Any] = field(default_factory=list)
    # 空いた時間にやることの一覧の（課題, 項目の世代）・一覧の世代・作り直しの待ち（`pending`・`ended`・`overdue`・`detail`）・
    # マシンの空き（#4050 の Task 12）。前のバージョンが記録した写しには無いので、空・0・None・None で補う
    idle: list[Any] = field(default_factory=list)
    listed_seq: int = 0
    relist: Optional[dict[str, Any]] = None
    free: Optional[int] = None
    # 一覧から割り当てて、まだ行を始めていないレーン（#4050 の Task 12）。前のバージョンが記録した写しには無いので、空で補う
    assigned: list[Any] = field(default_factory=list)
    # 再開の指示のある実行中の作業（#4575）。1 件は {lane, row, sid, seq, awaiting, answered_seq, kind}。前のバージョンの写しには無い
    works: list[Any] = field(default_factory=list)
    # 返送の対象のリクエスト（#4304）。1 件は（リクエスト, レーン, レーンの作業, 渡した記録があるか, 受け取った記録があるか,
    # `delivery_failed` が開いているか）。前のバージョンの写しには無い
    deliveries: list[Any] = field(default_factory=list)
    # 触る場所を外す・比較へ戻す作業（#4304 の I6）。1 件は（レーン, 作業, スプリントの ID, 戻すか）。前のバージョンの写しには無い
    merged: list[Any] = field(default_factory=list)
    # 開いている触る場所の重なりの知らせのキー（#4304 の決定 10）。前のバージョンの写しには無い
    overlaps: list[Any] = field(default_factory=list)
    # まとめたリリースの進み（`release_assemble.phase` の `phase`・`batch`・`ready`。#4304 の決定 11）。組み立てないリポジトリと、
    # 前のバージョンの写しには無い（None）
    release: Optional[dict[str, Any]] = None
    # 触る場所の観測を読み直しのたびに打つか（`lane.observation_urgent`。#4295）。前のバージョンの写しには無いので、偽で補う
    urgent: bool = False

    @classmethod
    def of(cls, doc: dict[str, Any]) -> Snapshot:
        """耐久の記録の辞書から写しを作る（知らないキーは読まない）。"""
        return cls(**{f.name: doc[f.name] for f in fields(cls) if f.name in doc})

    def as_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def snapshot(
    state: str,
    complete: bool,
    wakeable: list[tuple[str, str]],
    running: list[tuple[str, str, str]],
    reported: Sequence[str] = (),
    answered: Sequence[tuple[str, str, str, int]] = (),
) -> dict[str, Any]:
    """`Observe` の結果の形（耐久の記録へ書くので JSON にできる値だけにする）。`running` は（レーン, 行, スプリントの ID）、
    `reported` は計画のステートマシンに開いている、起動できなかった知らせのリクエストの起動のキー、`answered` は回答が載った後に next が
    打たれていない実行中の行の（レーン, 行, スプリントの ID, 回答の事象の番号）。止まったレーンは空で、`with_stalls` が、
    開いている止まりの知らせのリクエストは `with_stall_requests` が載せる。"""
    return Snapshot(
        state=state,
        complete=complete,
        wakeable=[list(w) for w in wakeable],
        running=[list(r) for r in running],
        reported=list(reported),
        answered=[list(a) for a in answered],
    ).as_dict()


def with_stalls(
    snap: dict[str, Any],
    stalls: Sequence[Sequence[Any]],
    unknown: Sequence[str] = (),
    judged: bool = True,
    relaunch: Sequence[tuple[str, str, str]] = (),
) -> dict[str, Any]:
    """コピーへ生死の判定を載せる。`stalls` は止まったレーンの（レーン, 知らせのキー, 理由, 最後に動いた時刻, 行, バックグラウンドの作業の数）、
    `unknown` は判定が unknown のレーン、`judged` はこの読み直しで判定したか（判定しなければリクエストを閉じない）、
    `relaunch` は `/goal` を入れ直して再起動できる（アカウントが使える）止まったレーンの（レーン, 行, スプリントの ID）。"""
    judged_part = {"unknown": list(unknown), "judged": judged, "relaunch": [list(r) for r in relaunch]}
    return replace(Snapshot.of(snap), stalls=[list(t) for t in stalls], **judged_part).as_dict()


def with_stall_requests(snap: dict[str, Any], requests: Sequence[tuple[str, str, str]]) -> dict[str, Any]:
    """写しへ、開いている止まりの知らせのリクエストの（リクエストのキー, レーン, 知らせのキー）を載せる（#2585）。"""
    return replace(Snapshot.of(snap), stall_requests=[list(r) for r in requests]).as_dict()


def with_halts(snap: dict[str, Any], halts: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """写しへ、最後の行が終わったのにラッパーが動いているレーンの（レーン, 最後の行）を載せる（#3173）。"""
    return replace(Snapshot.of(snap), halts=[list(h) for h in halts]).as_dict()


def with_progress(snap: dict[str, Any], deliveries: Sequence[Sequence[Any]], overlaps: Sequence[str] = ()) -> dict[str, Any]:
    """写しへ、返送の対象のリクエスト（`deliver.pending` の並び）と、開いている触る場所の重なりの知らせ（`touches_overlap`）の
    キーを載せる（#4304）。"""
    return replace(Snapshot.of(snap), deliveries=[list(d) for d in deliveries], overlaps=list(overlaps)).as_dict()


def with_release(snap: dict[str, Any], release: Optional[dict[str, Any]]) -> dict[str, Any]:
    """写しへ、まとめたリリースの進み（`release_assemble.phase`。組み立てないリポジトリでは None）を載せる（#4304 の決定 11）。"""
    return replace(Snapshot.of(snap), release=None if release is None else dict(release)).as_dict()


def with_merged(snap: dict[str, Any], merged: Sequence[Sequence[Any]]) -> dict[str, Any]:
    """写しへ、触る場所を外す・比較へ戻す作業（`run.merged_rows` の並び。#4304 の I6）を載せる。"""
    return replace(Snapshot.of(snap), merged=[list(m) for m in merged]).as_dict()


def with_released(snap: dict[str, Any], released: Sequence[tuple[str, str, str, int]]) -> dict[str, Any]:
    """写しへ、フェーズの待ちが解けてまだフェーズに入っていない行の（レーン, 行, スプリントの ID, 待ちの事象の番号）を載せる（#4050）。"""
    return replace(Snapshot.of(snap), released=[list(r) for r in released]).as_dict()


def with_urgent(snap: dict[str, Any], urgent: bool) -> dict[str, Any]:
    """写しへ、触る場所の観測を読み直しのたびに打つかを載せる（#4295）。"""
    return replace(Snapshot.of(snap), urgent=urgent).as_dict()


def with_idle(
    snap: dict[str, Any],
    items: Sequence[tuple[int, int]],
    listed_seq: int,
    free: Optional[int],
    relist: Optional[dict[str, Any]] = None,
    assigned: Sequence[str] = (),
) -> dict[str, Any]:
    """写しへ、空いた時間にやることの一覧の（課題, 項目の世代）・一覧の世代・マシンの空き・作り直しの待ち・一覧から割り当てて
    まだ行を始めていないレーンを載せる（#4050 の Task 12）。"""
    snapshot = Snapshot.of(snap)
    got = replace(snapshot, idle=[list(i) for i in items], listed_seq=listed_seq, free=free, relist=relist, assigned=list(assigned))
    return got.as_dict()


class Recovered(NamedTuple):
    """再開の指示（#4575）のある作業を、生死の判定の後に計画とレーンの順番表を 1 回読み直して分類した結果。読むのは耐久
    ワークフロー（`ndf.progress.plan.run`）で、`with_recovery` が写しへ載せる。

    `works` は写しの `works` の並び、`answered` は子の ID → この読みの回答の項目（レーン, 行, 子の ID, 回答の番号。回答の後の
    続きを待たない作業は None）、`ended` は判定の前の読みの対象のうち、この読みで実行中でなくなった作業の子の ID、`lanes` は
    この読みの計画のレーンの順、`state` はこの読みの計画の状態、`wakeable` はこの読みの起動できる未着手の作業の（レーン, 行）
    （計画が実行中でなければ空）。"""

    works: list[dict[str, Any]]
    answered: dict[str, Optional[tuple[Any, ...]]]
    ended: tuple[str, ...]
    lanes: tuple[str, ...]
    state: str
    wakeable: list[tuple[str, str]]


def with_recovery(snap: dict[str, Any], rec: Recovered) -> dict[str, Any]:
    """写しへ、生死の判定の後に読み直した 1 回の読み（`rec`）を載せる（#4575）。

    指示のある作業（`rec.works`）を載せ、判定の間に終わった作業（`rec.ended`）を回答の後・目標の再設定・中止の起動の元の
    並びから除く。回答は `rec.answered` の項目へ差し替え（None なら除き）、まだ無い項目は足して、計画のレーンの順（`rec.lanes`）に
    並べ直す（起動の候補は並びの順に作るので、末尾に足すと回答の後の起動の順が変わる）。計画の状態と起動できる未着手の作業も
    この読みの値にし、分類と候補の選択が同じ計画の状態を使うようにする。ほかの項目は変えない。"""
    got = Snapshot.of(snap)
    ended = set(rec.ended)
    answered = {a[2]: list(a) for a in got.answered if a[2] not in ended}
    for sid, item in rec.answered.items():
        if item is None:
            answered.pop(sid, None)
        else:
            answered[sid] = list(item)
    return replace(
        got,
        works=[dict(w) for w in rec.works],
        answered=sorted(answered.values(), key=lambda a: _lane_order(rec.lanes, a[0])),
        relaunch=[r for r in got.relaunch if r[2] not in ended],
        running=[r for r in got.running if r[2] not in ended],
        state=rec.state,
        wakeable=[list(w) for w in rec.wakeable],
    ).as_dict()


def _lane_order(lanes: tuple[str, ...], name: str) -> int:
    """計画のレーンの順での位置。計画の読みに無いレーンは末尾に置く。"""
    return lanes.index(name) if name in lanes else len(lanes)
