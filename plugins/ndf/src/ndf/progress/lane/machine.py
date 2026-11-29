"""マシン全体の稼働中のレーンの数の上限（#3097・#2999・#3989）: 同じマシンで稼働中のレーンと名前つきのラッパーを 1 本ずつ数え、上限を超える起動を待たせる。

同時実行の制御は 2 つの層である。セッションの数（このモジュール。稼働中のレーンとラッパーの数）と、重い処理（テストのスロット
`ndf.testing.slots`）。計画とレーンは同時実行の値を持たない（#3989 の決定 1）。

- 数えるのは 2 つの和集合で、同じラッパーは 1 回、起動しようとしているレーン自身のラッパーは数えない（#3989 の決定 3）
  1. マシンの計画の稼働中のレーン（実行中の行を持つ。承認ゲートや質問の回答を待つ行を含む）のラッパー
  2. ラッパーの一覧（`ndf relay ls`）で動いているラッパー（役に依らない。リレーハブが数えるラッパーを含む）
- マシンの計画は、自分の計画・一覧に conductor の役で載る計画・マシンの計画の索引（`<状態の保存先>/parallel/plans/`）の計画の和で、
  1 計画 1 回読む。索引は起動の許可が通ったときに排他の中で書き、耐久ワークフローが終わるときに消す。ラッパーがすべて止まって
  登録簿から消えた計画も、実行中の行を持つ間は索引から見つかる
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
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

import sqlalchemy as sa

from ndf import contracts, identity
from ndf.adapters.git import GitError
from ndf.contracts import limits
from ndf.contracts import named_cap
from ndf.core import durable
from ndf.core import durable_locks as locks
from ndf.progress import command, model, store
from ndf.progress.lane import PlanView, launch, liveness, read_view
from ndf.progress.lane.types import LaneRow, RUNNING

# マシンの上限の設定（`ndf.contracts.named_cap` と同じ値）と、起動の排他を待つ上限の設定
CAP_POLICY = named_cap.POLICY
LOCK_POLICY = "parallel-machine.admit-lock"
# 起動の排他のファイル（状態の保存先からの相対パス。#2999 の決定 4）と、取り直す間隔の秒
LOCK_PATH = Path("parallel") / "admit.lock"
LOCK_POLL_SECONDS = 0.2
# マシンの計画の索引の保存先（状態の保存先からの相対パス。#3989 の決定 3）
INDEX_PATH = Path("parallel") / "plans"
INDEX_VERSION = 1
# 待たせた理由: 上限に当たった・起動の排他を取れなかった・ラッパーの一覧を読めなかった
RULE, LOCK, OBSERVE = launch.MACHINE_LANES, "lock", "observe"
# 計画のステートマシンを読めないときに飛ばす例外
_UNREADABLE = (
    model.Refused,
    durable.StoreStopped,
    sa.exc.SQLAlchemyError,
    contracts.ContractError,
    GitError,
    subprocess.CalledProcessError,
    OSError,
)


@dataclass(frozen=True)
class PlanLanes:
    """1 つの計画のレーン。`key` は計画の所在（ステートマシンの ID か、読めなければ `<作業ディレクトリ>:<計画>`）、
    `lanes` は（ラッパーの名前, 実行中の行を持つか）、`readable` はステートマシンを読めたか。`seats` は（ラッパーの名前, 実行中の行の席
    `<レーンのステートマシンの ID>:<行のキー>`）で、登録簿の席がこれと同じレーンは、上限の判定を経ずに続きの起動（`--seated`）を打てる。"""

    key: str
    lanes: tuple[tuple[str, bool], ...] = ()
    readable: bool = True
    seats: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Count:
    """マシンの数え方の結果。`total` は数えたラッパーの数、`lanes` は数えたラッパー、`unreadable` は読めない計画。

    数えたラッパーは、すでに読んだ一覧と計画から次の 4 つに分けられる。`working` は一覧で動いていて停止状態でないもの、`stalled` は
    一覧で動いているが状態が停止（`stalled`）のもの、`seated` はラッパーが動いていないが登録簿に実行中の行の席が残るもの。残りは、
    ラッパーも席も無く実行中の作業を持つレーンである。"""

    total: int
    lanes: tuple[str, ...]
    unreadable: tuple[str, ...]
    working: tuple[str, ...] = ()
    stalled: tuple[str, ...] = ()
    seated: tuple[str, ...] = ()


class PlanPlace(NamedTuple):
    """マシンの計画の索引の 1 件（計画のステートマシンの ID・作業ディレクトリ・計画の名前）。"""

    plan_id: str
    cwd: str
    plan: str


def entry_key(row: Mapping[str, Any]) -> str:
    """登録簿の行の計画の所在（読めない計画の検証に使う）。"""
    return f"{row['cwd']}:{row['plan']}"


def _conductor(row: Mapping[str, Any]) -> bool:
    return row.get("role") == launch.ROLE and bool(row.get("plan")) and bool(row.get("cwd"))


def count(plans: Sequence[PlanLanes], listed: Mapping[str, Mapping[str, Any]], skip: str) -> Count:
    """稼働中のレーンと動いているラッパーを 1 本ずつ数える。`listed` はラッパーの一覧（名前 → 行）、`skip` は起動しようとしている
    レーンのラッパー（数えない。空なら今動いている分のすべて）。"""
    live = {name for p in plans if p.readable for name, running_row in p.lanes if running_row}
    running = {name for name, row in listed.items() if liveness.wrapper_running(row)}
    seen = (live | running) - {skip}
    unreadable = tuple(sorted({p.key for p in plans if not p.readable}))
    stalled = {name for name in seen & running if listed[name].get("state") == liveness.WRAPPER_STALLED}
    seats = {pair for p in plans if p.readable for pair in p.seats}
    seated = {name for name in seen - running if (name, (listed.get(name) or {}).get("seat")) in seats}
    return Count(
        len(seen), tuple(sorted(seen)), unreadable, tuple(sorted(seen & running - stalled)), tuple(sorted(stalled)), tuple(sorted(seated))
    )


def admit(total: int, cap: int) -> bool:
    """起動してよいか（数えた本数にこの 1 本を足して上限以内）。"""
    return total + 1 <= cap


def waiting(reason: str, got: Optional[Count], cap: Optional[int], own_only: bool = False) -> dict[str, Any]:
    """起動せずに待たせた起動の結果（耐久ワークフローは失敗に数えない）。排他の待ちは数えていないので数と上限が null。

    `own_only` が真（上限に当たり、数えたレーンがどれも自分の計画のもの）なら、本体に `own_only` と対処 `action`（`own_only_action`。
    上限の引き上げが要るなら要る上限の値 `need_cap` も）を載せ、理由に `own_only_detail` の内訳と起動できるようになる条件を足す。
    ほかの計画や手で起動した会話を止めても起動できないことと、待つか・復旧するか・上限を引き上げるかを、オーガナイザーが一覧を
    照合せずに理由の文だけで判断できるようにする（#4575 の決定 6）。本体には名前を載せないので、待ちが変わったかを比べる側は
    本体の値（理由・本数・上限・対処）を使い、内訳の名前の入れ替わりを変化に数えない。"""
    total = got.total if got is not None else None
    body = {"reason": reason, "machine_lanes": total, "cap": cap, "unreadable": list(got.unreadable) if got is not None else []}
    detail = {
        RULE: f"マシンで稼働中のレーンとラッパー {total} 本にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
        LOCK: "マシンの起動の排他を取れないので、次の読み直しまで起動を待つ",
        OBSERVE: f"ラッパーの一覧を読めず、自分の計画の稼働中のレーン {total} 本にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
    }[reason]
    if own_only and reason == RULE:
        action, need = own_only_action(got, cap)
        body.update({"own_only": True, "action": action, **({"need_cap": need} if need is not None else {})})
        detail += own_only_detail(got, cap)
    return {"ok": False, "waiting": body, "detail": detail}


# 待ちが変わったかを比べる値（`wait_values`）。内訳の名前を含む `detail` と、名前を並べる `unreadable` は含めない
WAIT_FIELDS = ("reason", "machine_lanes", "cap", "own_only", "action", "need_cap")


def wait_values(body: Mapping[str, Any]) -> str:
    """待ちの本体（`waiting` の `waiting`）から、待ちが変わったかを比べる値を取り出した JSON の文字列。

    理由・本数・上限・対処が同じなら、内訳に載る名前が入れ替わっても同じ文字列になる。中止した計画の `run.log` へ上限の待ちの行を
    足すかを、前の値と比べて決めるために使う（#4575 の決定 6）。"""
    return json.dumps({k: body.get(k) for k in WAIT_FIELDS}, ensure_ascii=False, sort_keys=True)


# 同じ計画のレーンだけで上限に当たった待ちの対処: 待てば起動できる・停止状態のレーンの復旧が要る・上限の引き上げが要る
WAIT, RECOVER, RAISE_CAP = "wait", "recover", "raise-cap"


def _blocked(got: Count) -> list[str]:
    """数えたレーンのうち、ラッパーも席も無く実行中の作業を持つもの（起動の許可を通るまで枠を占め続ける）。"""
    freed = set(got.working) | set(got.stalled) | set(got.seated)
    return [name for name in got.lanes if name not in freed]


def own_only_action(got: Count, cap: int) -> tuple[str, Optional[int]]:
    """数えたレーンがどれも自分の計画のものだったときの対処と、上限の引き上げが要るなら要る上限の値。

    枠を空けうるのは、作業中のレーン（作業を終えると空ける）と、席が残るレーン（上限の判定を経ずに続きを起動でき、作業を終えると
    空ける）である。停止状態のラッパーは錠を持ったまま枠を占め続けるので、復旧するまで空けない。ラッパーも席も無いレーンの本数に
    このレーンの 1 本を足して上限を超えれば、どれが終えても起動できないので上限の引き上げが要る。それに停止状態のレーンを足して
    超えれば、停止状態のレーンの復旧が要る。どちらでもなければ待てば起動できる。"""
    blocked = len(_blocked(got))
    if not admit(blocked, cap):
        return RAISE_CAP, blocked + 1
    if not admit(blocked + len(got.stalled), cap):
        return RECOVER, None
    return WAIT, None


def own_only_detail(got: Count, cap: int) -> str:
    """数えたレーンがどれも自分の計画のものだったときに、待ちの理由へ足す文。数えたレーンを 4 つに分けた名前と、
    対処（`own_only_action`）を書く。オーガナイザーが一覧を照合せずに、待つか・復旧するか・上限を引き上げるかを決められるようにする。"""
    blocked = _blocked(got)
    lead = (
        f"（数えた {got.total} 本はどれもこの計画のレーン。"
        f"ラッパーが作業中のレーン: {', '.join(got.working) or 'なし'}。"
        f"ラッパーが停止状態で、復旧するまで枠を占めるレーン: {', '.join(got.stalled) or 'なし'}。"
        f"ラッパーは動いていないが席が残り、上限の判定を経ずに再開できるレーン: {', '.join(got.seated) or 'なし'}。"
        f"ラッパーも席も無く実行中の作業を持つレーン: {', '.join(blocked) or 'なし'}。"
    )
    action, need = own_only_action(got, cap)
    if action == RAISE_CAP:
        return (
            lead + f"ほかのレーンが作業を終えても、ラッパーも席も無い {len(blocked)} 本とこのレーンで上限 {cap} を超えるので、"
            f"上限を {need} 以上へ引き上げるまで起動できない）"
        )
    if action == RECOVER:
        return lead + "停止状態のレーンを復旧し、作業を終えると起動できる）"
    ends = "作業中のレーンが作業を終えるか、席が残るレーンを再開して作業を終えると" if got.seated else "作業中のレーンが作業を終えると"
    return lead + ends + "起動できる）"


def over_cap(got: Count, limit: int, observed: bool, own: Collection[str] = ()) -> Optional[dict[str, Any]]:
    """数えた結果 `got` と上限 `limit` から待たせるかを決める。収まれば None、超えれば待たせた起動の結果（`waiting`）。
    `observed` はラッパーの一覧を読めたか（読めなければ待ちの理由を `OBSERVE` にする）。`own` は自分の計画のラッパーの名前で、
    数えたラッパーがすべてそこにあれば、待ちの理由にそのことを載せる（`waiting` の `own_only`）。"""
    if admit(got.total, limit):
        return None
    own_only = bool(got.lanes) and set(got.lanes) <= set(own)
    return waiting(RULE if observed else OBSERVE, got, limit, own_only)


def cap(environ: Optional[Mapping[str, str]] = None, state_dir: Optional[Path] = None) -> int:
    """マシン全体の稼働中の数の上限（`named_cap.read`。判定のたびに読み直す）。壊れた値は `NamedCapError`。"""
    where = identity.load().state_dir if state_dir is None else state_dir
    return named_cap.read(os.environ if environ is None else environ, where).value


# --- 読み取り（ステートマシン・登録簿）と排他 --------------------------------------------------------------


def lanes_of(view: PlanView, rows: Mapping[str, list[LaneRow]]) -> PlanLanes:
    """読んだ計画のレーン（ラッパーの名前・実行中の行を持つか・実行中の行の席）。"""
    lanes = tuple((launch.view_wrapper(view, name), any(r.state == RUNNING for r in rows[name])) for name in view.lanes)
    seats = tuple(
        (launch.view_wrapper(view, name), f"{view.lanes[name].machine_id}:{r.key}")
        for name in view.lanes
        for r in rows[name]
        if r.state == RUNNING
    )
    return PlanLanes(view.machine_id, lanes, seats=seats)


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
            pid = model.machine_id("plan", command.repo_id(cwd, st.root), plan)
            if pid in skip:
                return None
            with store.transaction(st) as conn:
                return lanes_of(*read_view(conn, pid))
    except _UNREADABLE:
        # 読めない計画は、動いているラッパーを 1 本ずつ数えて unreadable に載せる
        return PlanLanes(key, readable=False)


def _index_dir() -> Path:
    return identity.load().state_dir / INDEX_PATH


def _index_file(plan_id: str) -> Path:
    """計画の索引のファイル（計画 ID の / と : を _ にした名前）。"""
    return _index_dir() / f"{plan_id.replace('/', '_').replace(':', '_')}.json"


def index_plan(where: PlanPlace) -> None:
    """マシンの計画の索引に計画の所在を書く（一時ファイルからの改名。同じ中身なら書かない）。書けなければ OSError。"""
    path = _index_file(where.plan_id)
    body = {"version": INDEX_VERSION, "plan_id": where.plan_id, "cwd": where.cwd, "plan": where.plan}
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
    """マシンの計画の索引に載る計画の所在。読めないファイルは飛ばす。"""
    root = _index_dir()
    found = [_read_index(path) for path in sorted(root.glob("*.json"))] if root.is_dir() else []
    return [PlanPlace(str(d["plan_id"]), str(d["cwd"]), str(d["plan"])) for d in found if d is not None]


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


def machine_count(own: PlanLanes, listed: Mapping[str, Mapping[str, Any]], skip: str) -> Count:
    """自分の計画（読んである）と、マシンの計画の稼働中のレーンと、動いているラッパーを数える。"""
    return count(machine_plans(own, listed), listed, skip)


def held_seats(plans: Sequence[PlanLanes], skip: str) -> tuple[str, ...]:
    """数えた計画のうち実行中の行を持つレーンのラッパーの名前（`skip` を除く）。ラッパーの生死は見ない。

    許可の後・ハブの判定の前にラッパーだけが止まっても、ハブはこの名前と自分が見る動いているラッパーの和集合を数えるので、
    その稼働中のレーンを数え落とさない（#3989 の決定 3・7）。"""
    return tuple(sorted({name for p in plans if p.readable for name, running_row in p.lanes if running_row} - {skip}))


def lock_path() -> Path:
    return identity.load().state_dir / LOCK_PATH


class LockBusy(Exception):
    """マシンの起動の排他を上限の秒の間に取れない。"""


@contextlib.contextmanager
def admit_lock(seconds: float, clock: Callable[[], float] = time.monotonic) -> Iterator[None]:
    """マシンの起動の排他。`seconds` の間に取れなければ `LockBusy`。"""
    handle = durable.open_lock_file(lock_path())
    try:
        deadline = clock() + seconds
        while not locks.try_flock(handle, fcntl.LOCK_EX):
            if clock() >= deadline:
                raise LockBusy(f"マシンの起動の排他を {seconds:g} 秒の間に取れない: {lock_path()}")
            time.sleep(LOCK_POLL_SECONDS)
        yield
    finally:
        handle.close()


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


def admitted(
    own: PlanLanes,
    lane_wrapper: str,
    listed: Callable[[], Optional[Mapping[str, Mapping[str, Any]]]],
    go: Callable[[tuple[str, ...]], dict[str, Any]],
    where: PlanPlace,
) -> dict[str, Any]:
    """マシンの起動の排他の中で上限を読んで数え、収まれば計画を索引に書いてから `go`（ラッパーを置き換えて起動する）を打つ。
    収まらなければ待たせる。上限の値が壊れていれば打ち直しても同じなので `final` の失敗にする。

    `go` には、数えた計画のうち実行中の行を持つレーンの名前を、ラッパーの生死にかかわらず渡す（`held_seats`）。リレーハブはそれと
    自分が見る動いているラッパーの和集合を数えて最終の判定をする（許可の後・ハブの判定の前にラッパーだけが止まり、許可を通らない
    起動が空きに入っても、和集合が上限を超えない。#3989 の決定 3・7）。"""
    try:
        with admit_lock(limits.seconds(LOCK_POLICY)):
            try:
                limit = cap()
            except named_cap.NamedCapError as exc:
                return {"ok": False, "final": True, "detail": str(exc)}
            table = listed()
            # 一覧を読めなければ、ほかの計画を数えられないので自分の計画の実行中の行だけで決める
            plans, seen = (machine_plans(own, table), table) if table is not None else ([own], {})
            got = count(plans, seen, lane_wrapper)
            held = over_cap(got, limit, table is not None, [name for name, _ in own.lanes])
            if held is not None:
                return held
            try:
                index_plan(where)
            except OSError as exc:
                return {"ok": False, "detail": f"マシンの計画の索引を書けない: {exc}"}
            return go(held_seats(plans, lane_wrapper))
    except LockBusy:
        return waiting(LOCK, None, None)
