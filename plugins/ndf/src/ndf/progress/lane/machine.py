"""マシン全体の稼働中のレーンの数の上限（#3097・#2999・#3989）: 同じマシンで稼働中のレーンと名前つきのラッパーを 1 本ずつ数え、上限を超える起動を待たせる。

同時実行の制御は 2 つの層である。セッションの数（このモジュール。稼働中のレーンとラッパーの数）と、重い処理（テストのスロット
`ndf.testing.slots`）。計画とレーンは同時実行の値を持たない（#3989 の決定 1）。

- 数えるのは 2 つの和集合で、同じラッパーは 1 回、起動しようとしているレーン自身のラッパーは数えない（#3989 の決定 3）
  1. マシンの計画の稼働中のレーン（実行中の行を持つ。承認ゲートや質問の回答を待つ行を含む）のラッパー
  2. ラッパーの一覧（`ndf relay ls`）で動いているラッパー（役に依らない。リレーハブが数えるラッパーを含む）
- マシンの計画は、自分の計画・一覧に conductor の役で載る計画・マシンの計画の索引（`<状態の保存先>/parallel/plans/`）の計画の和で、
  1 計画 1 回読む。索引は起動の許可が通ったときに排他の中で書き、耐久ワークフローが終わるときに消す。ラッパーがすべて止まって
  登録簿から消えた計画も、実行中の行を持つ間は索引から見つかる
- 索引はバージョン 2 で、チェックアウトの保存先と、認証情報を除いた DB の接続先も持つ（#4044）。計画を持たない側（`ndf lanes seats`）は
  `machine_seats` で索引の計画だけを Git を起動せず読み取り専用で読み、実行中の行を持つレーンの名前を作る。バージョン 1 の索引は
  起動の許可が今のとおり数え、`machine_seats` は開かずに件数だけを返す。次の起動の許可がバージョン 2 に書き直す
- 待機レーン（計画の記録から `waits.standby_of` が判定する、待ちだけのレーン。`PlanLanes.standby`）は稼働中の数にも稼働中のレーンとして
  数えず、ラッパーが動いていても引く。`Count.total` が稼働中の数、`Count.alive`（`total` に待機レーンの数を足した値）が残りうる claude の
  数である。`machine-lanes` は稼働中の数で、行を始める起動に限り `machine-total`（残りうる数が上限 × 倍率 `parallel-machine.standby`）も
  判定する（#5151）
- ステートマシンを読めない計画は `unreadable` に載せる（そのラッパーは一覧で動いていれば 2 で数える）
- 数えてから起動するまでを、マシンの起動の排他（`<状態の保存先>/parallel/admit.lock`）の中で行う。起動の排他を
  `parallel-machine.admit-lock` の秒の間に取れなければ、その読み直しでは起動せずに待たせる
- ラッパーの一覧を読めなければ、ほかの計画を数えられないので、自分の計画の実行中の行だけで決める
- 上限は判定のたびに `ndf.contracts.named_cap.read`（マシンの設定 → `NDF_RELAY_MAX_NAMED` → 上限の設定）で読む。リレーハブと同じ値である

`count`・`admit`・`waiting`・`over_cap` は純粋な関数で、DB もプロセスも読まない。
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent import futures
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypeVar

import sqlalchemy as sa

from ndf import contracts, identity
from ndf.adapters.git import GitError
from ndf.contracts import limits
from ndf.contracts import named_cap
from ndf.core import disk_space, durable, places
from ndf.core import durable_locks as locks
from ndf.progress import command, model, store
from ndf.progress.lane import PlanSide, PlanView, launch, liveness, read_view, waits
from ndf.progress.lane.types import APPROVAL_WAIT, PHASE_WAIT, LaneRow, RUNNING

# マシンの上限の設定（`ndf.contracts.named_cap` と同じ値）と、起動の排他を待つ上限の設定（排他は `ndf.core.durable_locks`）
CAP_POLICY = named_cap.POLICY
LOCK_POLICY = "parallel-machine.admit-lock"
# マシンの計画の索引の保存先（状態の保存先からの相対パス。#3989 の決定 3）
INDEX_PATH = Path("parallel") / "plans"
INDEX_VERSION = 2
T = TypeVar("T")
# 待たせた理由: 上限に当たった・起動の排他を取れなかった・ラッパーの一覧を読めなかった
RULE, LOCK, OBSERVE, TOTAL = launch.MACHINE_LANES, "lock", "observe", "machine-total"
# ディスクの空きが下限を下回って待たせた理由（#5008）
DISK = "disk"
# 稼働上限で待たせた理由（排他の待ち `LOCK` は含まない）
CAP_WAITS = (RULE, OBSERVE, TOTAL)
# 残りうる数の上限の倍率の設定（項目 `factor`）
STANDBY_POLICY = "parallel-machine.standby"
# 計画のステートマシンを読めないときに飛ばす例外
_UNREADABLE = (
    model.Refused,
    durable.StoreStopped,
    sa.exc.SQLAlchemyError,
    contracts.ContractError,
    GitError,
    places.PlaceError,
    subprocess.CalledProcessError,
    OSError,
)
UNREADABLE = _UNREADABLE


@dataclass(frozen=True)
class PlanLanes:
    """1 つの計画のレーン。`key` は計画の所在（ステートマシンの ID か、読めなければ `<作業ディレクトリ>:<計画>`）、
    `lanes` は（ラッパーの名前, 実行中の行を持つか）、`readable` はステートマシンを読めたか、`standby` は待機レーンの
    （ラッパーの名前, 理由。承認の待ちを持てば `approval`、ほかは `phase`）で、`waits` から作る。`waits` は待機レーンの（ラッパーの名前,
    覆われていない待ちの（理由, キー）の並び）で、1 回の待機の判定から作る。`ndf lanes status` は判定し直さずこれを表示する（#5151）。"""

    key: str
    lanes: tuple[tuple[str, bool], ...] = ()
    readable: bool = True
    waits: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()

    @property
    def standby(self) -> tuple[tuple[str, str], ...]:
        return tuple((w, APPROVAL_WAIT if any(reason == APPROVAL_WAIT for reason, _ in ws) else PHASE_WAIT) for w, ws in self.waits)


@dataclass(frozen=True)
class Count:
    """マシンの数え方の結果。`total` は待機レーンを引いた稼働中の数、`lanes` は数えたラッパー、`unreadable` は読めない計画、
    `standby` は待機レーンのラッパーの名前。`alive` は稼働中の数に待機レーンの数を足した、残りうる claude の数。"""

    total: int
    lanes: tuple[str, ...]
    unreadable: tuple[str, ...]
    standby: tuple[str, ...] = ()

    @property
    def alive(self) -> int:
        return self.total + len(self.standby)


class PlanPlace(NamedTuple):
    """マシンの計画の索引の 1 件（計画のステートマシンの ID・作業ディレクトリ・計画の名前）。

    バージョン 2 の索引は、チェックアウトの保存先 `store_root` と、DB の接続先 `db`（`store.index_url` の `{"url", "exact"}`。
    認証情報を持たない）も持つ（#4044）。バージョン 1 の索引ではどちらも None。"""

    plan_id: str
    cwd: str
    plan: str
    store_root: Optional[str] = None
    db: Optional[Mapping[str, Any]] = None

    @property
    def located(self) -> bool:
        """保存先と接続先がそろうか（バージョン 2 の索引）。そろわなければ開かない。"""
        return self.store_root is not None and self.db is not None


def indexed_place(spec: Mapping[str, Any]) -> PlanPlace:
    """計画の起動の値から、マシンの計画の索引に書く所在（バージョン 2。保存先と認証情報を除いた接続先を持つ。#4044）。

    耐久ワークフローのプロセスの中で呼ぶので、相対の SQLite の URL は DB を開いたときと同じ作業ディレクトリから解ける。"""
    return PlanPlace(spec["plan_id"], spec["cwd"], spec["plan"], spec["root"], store.index_url(spec["url"]))


class Seated(NamedTuple):
    """索引の計画から作ったレーンの名前（#4044）。`names` は実行中の行を持つレーンのラッパーの名前、`unreadable` は読めない
    計画の所在（`<作業ディレクトリ>:<計画の名前>`）、`legacy` はバージョン 1 の索引の計画の件数（開かずに unreadable に載る）。
    `standby` は待機レーンの（ラッパーの名前, 理由）で、`ndf lanes seats` の項目に理由を載せる（#5151）。"""

    names: tuple[str, ...]
    unreadable: tuple[str, ...]
    legacy: int
    standby: tuple[tuple[str, str], ...] = ()


def entry_key(row: Mapping[str, Any]) -> str:
    """登録簿の行の計画の所在（読めない計画の検証に使う）。"""
    return f"{row['cwd']}:{row['plan']}"


def _conductor(row: Mapping[str, Any]) -> bool:
    return row.get("role") == launch.ROLE and bool(row.get("plan")) and bool(row.get("cwd"))


def count(plans: Sequence[PlanLanes], listed: Mapping[str, Mapping[str, Any]], skip: str) -> Count:
    """稼働中のレーンと動いているラッパーを 1 本ずつ数える。`listed` はラッパーの一覧（名前 → 行）、`skip` は起動しようとしている
    レーンのラッパー（数えない。空なら今動いている分のすべて）。読めた計画の待機レーンは、実行中の行も動いているラッパーも稼働中の
    数から引き、`standby` に載せる（ラッパーが消えていても載る。読めない計画のレーンは待機と読まない。`skip` は待機にも数えない）。"""
    standby = set(standby_seats(plans, skip))
    live = set(held_seats(plans, skip))
    running = {name for name, row in listed.items() if liveness.wrapper_running(row)}
    seen = (live | running) - {skip} - standby
    unreadable = tuple(sorted({p.key for p in plans if not p.readable}))
    return Count(len(seen), tuple(sorted(seen)), unreadable, tuple(sorted(standby)))


def admit(total: int, cap: int) -> bool:
    """起動してよいか（数えた本数にこの 1 本を足して上限以内）。"""
    return total + 1 <= cap


def waiting(reason: str, got: Optional[Count], cap: Optional[int]) -> dict[str, Any]:
    """起動せずに待たせた起動の結果（耐久ワークフローは失敗に数えない）。排他の待ちは数えていないので数と上限が null。
    `machine-total` の待ちは、`machine_lanes` が稼働中の数、`cap` が残りうる数の上限（上限 × 倍率）で、`standby`（待機の数）と `total`（残りうる数）も持つ。"""
    total = got.total if got is not None else None
    body = {"reason": reason, "machine_lanes": total, "cap": cap, "unreadable": list(got.unreadable) if got is not None else []}
    if reason == TOTAL and got is not None:
        body.update({"standby": len(got.standby), "total": got.alive})
    detail = {
        RULE: f"マシンで稼働中のレーンとラッパー {total} 本にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
        LOCK: "マシンの起動の排他を取れないので、次の読み直しまで起動を待つ",
        OBSERVE: f"ラッパーの一覧を読めず、自分の計画の稼働中のレーン {total} 本にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
        TOTAL: f"稼働中と待機中のレーン {body.get('total')} 本（待機 {body.get('standby')} 本）にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
    }[reason]
    return {"ok": False, "waiting": body, "detail": detail}


def disk_waiting(low: Sequence[disk_space.Reading], detail: str) -> dict[str, Any]:
    """ディスクの空きが下限を下回って起動せずに待たせた結果（#5008）。耐久ワークフローは失敗に数えず、`disk_low` で知らせる。"""
    disks = [{"name": str(r.path), "free_gib": round(r.free_gib, 1), "floor_gib": round(r.floor_gib, 1)} for r in low]
    return {"ok": False, "waiting": {"reason": DISK, "disks": disks}, "detail": detail}


def over_cap(got: Count, limit: int, observed: bool, total_limit: Optional[int] = None) -> Optional[dict[str, Any]]:
    """数えた結果 `got` と上限 `limit` から待たせるかを決める。収まれば None、超えれば待たせた起動の結果（`waiting`）。
    稼働中の数で `machine-lanes` を判定し、`total_limit` があれば続けて残りうる数で `machine-total` を判定する（稼働中で超えるなら
    `machine-lanes` が先）。`observed` はラッパーの一覧を読めたか（読めなければ `machine-lanes` の待ちの理由を `OBSERVE` にする）。"""
    if not admit(got.total, limit):
        return waiting(RULE if observed else OBSERVE, got, limit)
    if total_limit is not None and not admit(got.alive, total_limit):
        return waiting(TOTAL, got, total_limit)
    return None


def total_cap(limit: int) -> int:
    """残りうる claude の数の上限（上限 × 倍率 `parallel-machine.standby` の `factor`）。小数点以下は切り捨てる。値が壊れていれば `LimitsError`。"""
    return int(limit * limits.value(STANDBY_POLICY, "factor"))


def cap(environ: Optional[Mapping[str, str]] = None, state_dir: Optional[Path] = None) -> int:
    """マシン全体の稼働中の数の上限（`named_cap.read`。判定のたびに読み直す）。壊れた値は `NamedCapError`。"""
    where = identity.load().state_dir if state_dir is None else state_dir
    return named_cap.read(os.environ if environ is None else environ, where).value


# --- 読み取り（ステートマシン・登録簿）と排他 --------------------------------------------------------------


def lanes_of(view: PlanView, rows: Mapping[str, list[LaneRow]]) -> PlanLanes:
    """読んだ計画のレーン（ラッパーの名前・実行中の行を持つか）と待機レーン。待機の判定は `waits.standby_of` の 1 回で、
    覆われていない待ちを持つレーンを `PlanLanes.standby`（ラッパーの名前, 理由）と `waits` に載せる（#5151）。理由は承認の待ちを持てば
    `approval`、ほかは `phase`。予約で待ちがすべて覆われたレーンは待機に載らず、稼働中と数える。"""
    names = {name: launch.view_wrapper(view, name) for name in view.lanes}
    lanes = tuple((names[name], any(r.state == RUNNING for r in rows[name])) for name in view.lanes)
    found = {names[name]: waits.standby_of(view, rows, name).waits for name in view.lanes}
    held = tuple((w, tuple((x.reason, x.key) for x in ws)) for w, ws in found.items() if ws)
    return PlanLanes(view.machine_id, lanes, True, held)


def discover(listed: Mapping[str, Mapping[str, Any]]) -> list[tuple[Path, str]]:
    """登録簿に conductor の役で載る計画の（作業ディレクトリ, 計画の名前）。同じ組は 1 つにする。"""
    found = {(str(row["cwd"]), str(row["plan"])) for row in listed.values() if _conductor(row)}
    return [(Path(cwd), plan) for cwd, plan in sorted(found)]


def read_lanes(cwd: Path, plan: str, skip: Collection[str] = ()) -> Optional[PlanLanes]:
    """作業ディレクトリ `cwd` のチェックアウトのステートマシンから計画 `plan` のレーンを読む。計画のステートマシンの ID が `skip` に
    あれば、ステートマシンを読まずに None（呼び手が読んである）。読めなければ `readable` が偽の行。"""
    key = f"{cwd}:{plan}"
    try:
        root = command.store_root_of(cwd)
        url = store.default_url(root)
        path = store.sqlite_path(url)
        if path is not None and not path.exists():
            # ステートマシンの DB が無いチェックアウトの計画は読めない（DB を作らない）
            return PlanLanes(key, readable=False)
        with store.open_store(url, root) as st:
            pid = model.machine_id("plan", command.repo_id(cwd), plan)
            if pid in skip:
                return None
            with store.transaction(st) as conn:
                return lanes_of(*read_view(conn, pid))
    except _UNREADABLE:
        # 読めない計画は、動いているラッパーを 1 本ずつ数えて unreadable に載せる
        return PlanLanes(key, readable=False)


class PeerSource(NamedTuple):
    """ほかの計画 1 件を開く所在と、その DB の接続先と保存先。"""

    place: PlanPlace
    url: str
    root: Path


def peer_sources(own_id: str, places: Iterable[tuple[str, str]]) -> list[PeerSource]:
    """（作業ディレクトリ, 計画の名前）の並びから、自分を除くほかの計画の開き先を作る（同じ計画は 1 つ）。DB は開かない。

    保存先やリポジトリの識別を求められない所在は、計画の ID が分からないので飛ばす。
    """
    found: dict[str, PeerSource] = {}
    for cwd, plan in places:
        try:
            root = command.store_root_of(Path(cwd))
            url = store.default_url(root)
            pid = model.machine_id("plan", command.repo_id(Path(cwd)), plan)
        except _UNREADABLE:  # noqa: S112 ファイル: 無くなったチェックアウトの所在は、読む相手が無いので飛ばす
            continue
        if pid != own_id and pid not in found:
            found[pid] = PeerSource(PlanPlace(pid, str(cwd), plan), url, root)
    return list(found.values())


def read_peer(source: PeerSource, deadline: float) -> PlanSide:
    """ほかの計画の畳み込みと、更新を見分ける事象の番号を締め切りの中で読む。DB を作らず、保存先のロックは読み終えたら放す（#4295）。"""

    def body(conn: Any) -> PlanSide:
        view, rows = read_view(conn, source.place.plan_id)
        ids = (view.machine_id, *(spec.machine_id for spec in view.lanes.values()))
        return PlanSide(view, rows, seqs={mid: store.last_seq(conn, mid) for mid in ids})

    return _read_within(source, deadline, body)


def _read_within(source: PeerSource, deadline: float, body: Callable[[Any], T], read_only: bool = False) -> T:
    """ほかの計画の DB を `keep=False` で開き、`body(conn)` を締め切りの中で動かす（`read_peer` と `read_indexed` の共通の読み）。

    `read_only` なら DB を読み取り専用で開き、書き込み中の接続と戻しの終わりを待たない（索引の計画の読み。#4044）。"""
    with store.open_existing(source.url, source.root, deadline=deadline, keep=False, read_only=read_only) as st:
        return store.run_within(st, body, deadline)


def _index_dir() -> Path:
    return identity.load().state_dir / INDEX_PATH


def _index_file(plan_id: str) -> Path:
    """計画の索引のファイル（計画 ID の / と : を _ にした名前）。"""
    return _index_dir() / f"{plan_id.replace('/', '_').replace(':', '_')}.json"


def index_plan(where: PlanPlace) -> None:
    """マシンの計画の索引に計画の所在を書く（一時ファイルからの改名。同じ中身なら書かない）。書けなければ OSError。"""
    path = _index_file(where.plan_id)
    body = {
        "version": INDEX_VERSION,
        "plan_id": where.plan_id,
        "cwd": where.cwd,
        "plan": where.plan,
        "store_root": where.store_root,
        "db": None if where.db is None else dict(where.db),
    }
    if _read_index(path) == body:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(body, fh, ensure_ascii=False)
    os.replace(tmp, path)


def unindex_plan(plan_id: str) -> None:
    """マシンの計画の索引から計画を消す（無くてもよい）。"""
    _index_file(plan_id).unlink(missing_ok=True)


def indexed() -> list[PlanPlace]:
    """マシンの計画の索引に載る計画の所在。読めないファイルは飛ばす。バージョン 1 の索引と、形の違う保存先・接続先は None で読む。"""
    root = _index_dir()
    found = [_read_index(path) for path in sorted(root.glob("*.json"))] if root.is_dir() else []
    return [_place_of(d) for d in found if d is not None]


def _place_of(data: Mapping[str, Any]) -> PlanPlace:
    store_root = data.get("store_root")
    db = data.get("db")
    url, exact = (db.get("url"), db.get("exact")) if isinstance(db, dict) else (None, None)
    # 読む先のスキーマを確定できないという索引の記録は、読む側が開かないよう残す（PR 5137 の r5-4。`store.indexed_url`）
    pinned = {"schema_pinned": False} if isinstance(db, dict) and db.get("schema_pinned") is False else {}
    return PlanPlace(
        str(data["plan_id"]),
        str(data["cwd"]),
        str(data["plan"]),
        store_root if isinstance(store_root, str) else None,
        {"url": url, "exact": exact, **pinned} if isinstance(url, str) and isinstance(exact, bool) else None,
    )


def _read_index(path: Path) -> Optional[dict[str, Any]]:
    """索引のファイル 1 本。無い・読めない・形が違えば None（異常終了の残りは数えない・書き直す）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・壊れた索引は読めないとして呼び手が飛ばす
        return None
    ok = isinstance(data, dict) and all(isinstance(data.get(k), str) for k in ("plan_id", "cwd", "plan"))
    return data if ok else None


def machine_plans(own: PlanLanes, listed: Mapping[str, Mapping[str, Any]], places: Optional[Sequence[PlanPlace]] = None) -> list[PlanLanes]:
    """自分の計画（読んである）と、登録簿の conductor の行の計画と、索引の計画のレーン。1 計画 1 回読む。

    同じ計画が別の作業ディレクトリ（別の worktree から再開した計画の、旧い登録簿の行と索引）に載っても、計画のステートマシンの ID を
    解いた段階で読んだ計画を飛ばすので、ステートマシンは 1 回だけ読む。索引の行は ID を持つので、読んだ計画なら所在も解かない。
    レーンに依らないので、レーンごとに数える呼び手はこれを 1 回だけ読んで `count` へ渡す。`places` を省けば索引を読む。
    """
    known = {(p.cwd, p.plan): p.plan_id for p in (indexed() if places is None else places)}
    found = {(str(cwd), plan) for cwd, plan in discover(listed)} | set(known)
    seen = {own.key}
    out = [own]
    for cwd, plan in sorted(found):
        if known.get((cwd, plan)) in seen:
            continue
        got = read_lanes(Path(cwd), plan, seen)
        if got is not None and got.key not in seen:
            seen.add(got.key)
            out.append(got)
    return out


def read_indexed(place: PlanPlace, environ: Mapping[str, str] = os.environ, until: Optional[float] = None) -> PlanLanes:
    """索引の 1 件の計画を、Git を起動せず、索引の保存先と接続先の DB を読み取り専用で読む（#4044）。

    バージョン 1 の索引（保存先か接続先が無い）と、接続先を解けない計画は開かない。読めなければ `readable` が偽の行で、キーは
    `read_lanes` と同じ `<作業ディレクトリ>:<計画の名前>`。呼んだ側の `NDF_PROGRESS_DB`（`store.default_url`）は使わない。
    締め切りは触る場所の判定がほかの計画 1 件に使う予算（`store.budget`）で、呼び出し全体の締め切り `until` があれば早いほう。
    届けば読めない計画にする。畳み込みだけを読み、更新を見分ける事象の番号（`read_peer` の `seqs`）は読まない。"""
    key = f"{place.cwd}:{place.plan}"
    try:
        found = _indexed_source(place, environ, until)
        if found is None:
            return PlanLanes(key, readable=False)
        source, deadline = found
        return _read_within(source, deadline, lambda conn: lanes_of(*read_view(conn, place.plan_id)), read_only=True)
    except _UNREADABLE:
        # 読めない計画は呼び手が unreadable に載せる（DB もファイルも作らない）
        return PlanLanes(key, readable=False)


def _indexed_source(place: PlanPlace, environ: Mapping[str, str], until: Optional[float]) -> Optional[tuple[PeerSource, float]]:
    """索引の 1 件を開く先と締め切り。保存先か接続先が無い・接続先を解けない・締め切りを過ぎたなら None（開かない）。"""
    if not place.located:
        return None
    assert place.store_root is not None and place.db is not None
    url = store.indexed_url(place.db, environ)
    if url is None:
        return None
    now = time.monotonic()
    deadline = now + store.budget(url, limits.value(store.TOUCHES, "peer_wait"))
    if until is not None:
        deadline = min(deadline, until)
    if deadline <= now:
        return None
    return PeerSource(place, url, Path(place.store_root)), deadline


def machine_seats(listed: Mapping[str, Mapping[str, Any]], until: Optional[float] = None) -> Seated:
    """索引の計画を 1 計画 1 回読み、実行中の行を持つレーンのラッパーの名前を作る（#4044。`ndf lanes seats` が使う）。

    計画どうしの読みは独立なので、`parallel-run.touches` の `count` 件まで同時に読む。接続を待つ計画があっても、ほかの計画の
    読みは先に進む。`until`（`time.monotonic()` の絶対時刻）があれば、どの計画もそれまでに読み終えなければ読めない計画にする。
    自分の計画が無いので除く名前は無い。登録簿の conductor の行にだけ載る計画は、計画の ID を解くのに Git が要るので読まずに
    `unreadable` に載せる。バージョン 1 の索引の計画は開かずに `unreadable` に載せ、`legacy` に数える。"""
    places = indexed()
    first: dict[str, PlanPlace] = {}
    for place in places:
        first.setdefault(place.plan_id, place)
    plans: list[PlanLanes] = []
    if first:
        width = min(int(limits.value(store.TOUCHES, "count")), len(first))
        with futures.ThreadPoolExecutor(max_workers=width) as pool:
            plans = list(pool.map(lambda p: read_indexed(p, os.environ, until), first.values()))
    known = {(p.cwd, p.plan) for p in places}
    outside = {f"{cwd}:{plan}" for cwd, plan in discover(listed) if (str(cwd), plan) not in known}
    unreadable = {p.key for p in plans if not p.readable} | outside
    legacy = sum(1 for p in places if not p.located)
    standby = tuple(sorted({pair for p in plans if p.readable for pair in p.standby}))
    return Seated(held_seats(plans, ""), tuple(sorted(unreadable)), legacy, standby)


def machine_count(own: PlanLanes, listed: Mapping[str, Mapping[str, Any]], skip: str) -> Count:
    """自分の計画（読んである）と、マシンの計画の稼働中のレーンと、動いているラッパーを数える。"""
    return count(machine_plans(own, listed), listed, skip)


def held_seats(plans: Sequence[PlanLanes], skip: str) -> tuple[str, ...]:
    """数えた計画のうち実行中の行を持つレーンのラッパーの名前（`skip` を除く）。ラッパーの生死は見ない。

    許可の後・ハブの判定の前にラッパーだけが止まっても、ハブはこの名前と自分が見る動いているラッパーの和集合を数えるので、
    その稼働中のレーンを数え落とさない（#3989 の決定 3・7）。"""
    return tuple(sorted({name for p in plans if p.readable for name, running_row in p.lanes if running_row} - {skip}))


def standby_seats(plans: Sequence[PlanLanes], skip: str) -> tuple[str, ...]:
    """数えた計画のうち待機レーンのラッパーの名前（`skip` を除く）。読めない計画のレーンは待機と読まない。許可とハブへ同じ値を渡す。"""
    return tuple(sorted({name for p in plans if p.readable for name, _ in p.standby} - {skip}))


def lock_path() -> Path:
    return locks.admit_lock_path(identity.load().state_dir)


@contextlib.contextmanager
def _admit_lock() -> Iterator[None]:
    """マシンの起動の排他を `parallel-machine.admit-lock` の秒の間取る。取れなければ `locks.AdmitBusy`。"""
    with locks.admit_lock(lock_path(), limits.seconds(LOCK_POLICY)):
        yield


def lock_free() -> bool:
    """マシンの起動の排他を待たずに 1 回だけ取り、取れたらすぐ放して真を返す（`ndf lanes status` が待ちの理由を読む）。"""
    try:
        handle = durable.open_lock_file(lock_path())
    except OSError:  # noqa: NDF401 ファイル: 開けない排他は取れないとして待ちの理由を lock にする
        return False
    try:
        return locks.try_flock(handle, fcntl.LOCK_EX)
    finally:
        handle.close()


def _counted(
    own: PlanLanes, lane_wrapper: str, listed: Callable[[], Optional[Mapping[str, Mapping[str, Any]]]]
) -> tuple[Sequence[PlanLanes], Count, bool]:
    """排他の中の数え上げ（`admitted` と `recounted` が共有する）。計画のレーンと、数えた結果と、一覧を読めたか。
    一覧を読めなければ、ほかの計画を数えられないので自分の計画の実行中の行だけで決める。"""
    table = listed()
    plans, seen = (machine_plans(own, table), table) if table is not None else ([own], {})
    return plans, count(plans, seen, lane_wrapper), table is not None


Go = Callable[[tuple[str, ...], tuple[str, ...]], dict[str, Any]]


def admitted(
    own: PlanLanes,
    lane_wrapper: str,
    listed: Callable[[], Optional[Mapping[str, Mapping[str, Any]]]],
    go: Go,
    where: PlanPlace,
    starts: bool = True,
) -> dict[str, Any]:
    """マシンの起動の排他の中で上限を読んで数え、収まれば計画を索引に書いてから `go`（ラッパーを置き換えて起動する）を打つ。
    収まらなければ待たせる。上限の値と倍率が壊れていれば再び実行しても同じなので `final` の失敗にする。

    `starts` は行を始める起動で、真のときだけ残りうる数の上限（`machine-total`）も判定する。待機を出る手と続きの起動は偽で呼ぶ。

    `go(held, standby)` には、数えた計画のうち実行中の行を持つレーンの名前を、ラッパーの生死にかかわらず `held`（`held_seats`）で、
    待機レーンの名前を `standby`（`count` が作った `Count.standby`。`held` の部分集合）で渡す。リレーハブは `held` と自分が見る動いているラッパーの
    和集合から `standby` を引いて最終の判定をする（許可の後・ハブの判定の前にラッパーだけが止まり、許可を通らない起動が空きに入っても、
    和集合が上限を超えない。#3989 の決定 3・7）。"""
    try:
        with _admit_lock():
            try:
                limit = cap()
                total_limit = total_cap(limit) if starts else None
            except (named_cap.NamedCapError, limits.LimitsError) as exc:
                return {"ok": False, "final": True, "detail": str(exc)}
            plans, got, observed = _counted(own, lane_wrapper, listed)
            held = over_cap(got, limit, observed, total_limit)
            if held is not None:
                return held
            try:
                index_plan(where)
            except OSError as exc:
                return {"ok": False, "detail": f"マシンの計画の索引を書けない: {exc}"}
            return go(held_seats(plans, lane_wrapper), got.standby)
    except locks.AdmitBusy:
        return waiting(LOCK, None, None)


def recounted(
    own: PlanLanes,
    lane_wrapper: str,
    listed: Callable[[], Optional[Mapping[str, Mapping[str, Any]]]],
    go: Go,
) -> dict[str, Any]:
    """引き継いだ予約の再実行。`admitted` と同じ起動の排他の中で同じ数え上げをして、上限の判定と索引の書き込みをせずに
    `go(held, standby)` を排他を持ったまま呼ぶ。予約したレーンは待ちが覆われていて稼働中に数えられ、空きを取り直さない。"""
    try:
        with _admit_lock():
            plans, got, _ = _counted(own, lane_wrapper, listed)
            return go(held_seats(plans, lane_wrapper), got.standby)
    except locks.AdmitBusy:
        return waiting(LOCK, None, None)
