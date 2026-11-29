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

`count`・`admit`・`waiting`・`own_only_split`・`own_only_detail`・`over_cap` は純粋な関数で、DB もプロセスも読まない。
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
from ndf.progress.lane.types import CANCELLED, LaneRow, RUNNING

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
    `<レーンのステートマシンの ID>:<行のキー>`）で、登録簿の席がこれと同じレーンは、上限の判定を経ずに続きの起動（`--seated`）を打てる。
    `plan` は計画の名前（席を書く前のバージョンの登録簿の行と突き合わせる）、`due` は耐久ワークフローが続きの起動を打つ（打ち直す）
    レーンのラッパーの名前。起動を決める側（`run_decide.continuing`）が決めた値を `lanes_of` が受け取って写し、ここでは決めない。
    `cancelled` は計画が中止されているか。`spent` は続きの起動を使い切ったレーンのラッパーの名前で、続きの入力がまだ届いていない。
    中止した計画では、その `ndf lanes run` が終わるまで中止を打ち直さない。起動を決める側（`run_decide.exhausted`。起動の手の
    `Launch.spent`）が `RunState.failed` から決めた値を写す。`final` は `spent` のうち、打ち直しても起動できない失敗（`RunState.final`）で
    止まったレーンのラッパーの名前で、リクエストを閉じても打ち直されない（`Launch.final` を写す）。`names` は（ラッパーの名前, 計画上の
    レーンの名前）で、ラッパーの名前の読める部分が切り詰められても、理由の文から `ndf lanes status` の行を探せるようにする。
    `keys` は `spent` のレーンの（ラッパーの名前, 使い切った起動のキー, その起動の「起動に失敗した」のリクエストの ID）で、開いた
    リクエストがあればその ID、無ければ閉じた最後のリクエストの ID、どちらも無ければ（まだ書いていなければ）空文字列。同じレーンに
    古い `/goal` と今の next の失敗のリクエストが並んでも、閉じる対象と理由を読む対象を理由の文だけで特定できるようにする（`Launch.keys`
    を写す）。`closed` は、`keys` の ID のうち既に閉じたリクエストの ID で、理由の文が閉じたリクエストの読み方を案内するのに使う。"""

    key: str
    lanes: tuple[tuple[str, bool], ...] = ()
    readable: bool = True
    seats: tuple[tuple[str, str], ...] = ()
    plan: str = ""
    due: tuple[str, ...] = ()
    cancelled: bool = False
    spent: tuple[str, ...] = ()
    final: tuple[str, ...] = ()
    names: tuple[tuple[str, str], ...] = ()
    keys: tuple[tuple[str, str, str], ...] = ()
    closed: tuple[str, ...] = ()


@dataclass(frozen=True)
class Count:
    """マシンの数え方の結果。`total` は数えたラッパーの数、`lanes` は数えたラッパー、`unreadable` は読めない計画。`running` は
    数えたラッパーのうち一覧で動いているもので、上限に当たったときの内訳（`own_only_split`）が稼働の判定をし直さずに使う。集合のまま
    持ち、名前を並べるのは内訳を利用者に示すときだけにする（上限に収まる判定や集計では並べない）。"""

    total: int
    lanes: tuple[str, ...]
    unreadable: tuple[str, ...]
    running: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Split:
    """同じ計画のレーンだけで上限に当たったときの、数えたレーンの内訳と対処（`own_only_split` が 1 回だけ求める）。

    内訳は、ほかの起動の許可を経ずに稼働中の数を減らせるか・オーガナイザーの操作が要るかで分ける。上から順に当て、先に当たった
    ものに入れる。
    - `spent`: 中止した計画で、中止の起動が打ち直しの回数を使い切った。ラッパーの稼働や席の有無によらず、その `ndf lanes run` が
      終わるまで中止を打ち直さず、中止した計画は再開もできないので、起動の許可が要るレーンと同じに上限の引き上げの本数に数える
    - `foreign`: 続きの起動が予定されているか使い切ったが、登録簿に別の作業の席が残る。リレーハブは `no-seat` を添えずに
      断るので、起動の許可を通した打ち直しへ進まず、上限を変えても解けない。登録の食い違いを解く必要がある。中止の起動を使い切った
      レーンは `spent` にも載せる（打ち直さないことと別の席が残ることは別の事実なので、両方を理由に書く）。`spent` にも `clash_final` にも
      無い分（`held`）は、食い違いを解くまで枠を占め続けるので、要る上限に数える。`clash_final` は、席を戻しても枠が空かないので、
      `held` でなく起動の許可が要る本数に数える。実行中か区切りで止めた計画で続きの起動を使い切ったレーンも、続きの入力が
      届いていないので、ラッパーが動いていても作業中に数えずここに入れる
    - `reopen`: 実行中か区切りで止めた計画で続きの起動を使い切り、登録簿に別の席が残らない。オーガナイザーが「起動に失敗した」の
      リクエストを閉じるまで耐久ワークフローは打ち直さないので、ラッパーが動いていても作業中に数えない。席が残れば、閉じた後の
      打ち直しは上限の判定を経ずに通るので、復旧と同じにオーガナイザーの操作が要るレーンに数える。席が無ければ、打ち直しも起動の
      許可を通るので、起動の許可が要る本数に数える。登録簿の席を直した `foreign` のレーンもここへ移るので、席の有無と打ち直せるかを
      別に分けたことになる。打ち直しても起動できない失敗（`RunState.final`）で止まったレーンは、閉じても打ち直されないので入れない
    - `final`: 実行中か区切りで止めた計画で、続きの起動が打ち直しても起動できない失敗で止まり、登録簿に別の席が残らない。リクエストを
      閉じても打ち直されず、この版では原因を除いても起動し直せない（再開の指示は `ndf lanes start` が実行中の計画に指示を書く版から）。
      そのため、席の有無によらず枠を占め続けるレーンとして、起動の許可が要るレーンと同じに上限の引き上げの本数に数える
    - `working`: ラッパーが作業中（動いていて停止状態でなく、下の `blocked` でない）。作業を終えると稼働中の数が減る
    - `blocked`: ラッパーは動いていて停止状態でないが、席が無く、続きの起動（中止・回答の後の next など）が予定されている。その入力を
      受け取るには起動の許可を通してラッパーを置き換える必要があり、置き換えるまで自力では作業を終えないので、起動の許可が要る
    - `due`: ラッパーが動いていないか停止状態で、席が残り、続きの起動が予定されている。リレーハブは席を確かめるときにラッパーの稼働を見ずに
      置き換えるので、耐久ワークフローが起動して作業を終えると稼働中の数が減る
    - `idle`: ラッパーは動いていないが席が残り、続きの起動が予定されていない。再開するまで稼働中に数え続ける
    - `stalled`: ラッパーが停止状態で席が残り、続きの起動が予定されていない。復旧すれば上限の判定を経ずに続きを起動でき、作業を
      終えると稼働中の数が減る
    - `stuck`: ラッパーが停止状態で席が無く、実行中の行を持つ。復旧にも起動の許可が要る
    - `bare`: ラッパーも有効な席も無い。起動の許可を通るまで稼働中に数え続ける
    - `stray`: ラッパーが停止状態で、実行中の行を持たない（前の行を終え、次の行が未着手）。ラッパーを止めるだけで稼働中の数が減り、
      起動の許可は要らない

    `free` は起動に要る、稼働中の数を減らす本数、`action` は対処、`need_cap` は上限の引き上げが要るとき（`raise-cap`）と、登録の
    食い違いを解くか上限を引き上げるかが要るとき（`resolve-seat`）の要る上限の値。
    `cancelled` と `plan` は、計画が中止されているかと計画の名前で、理由の文の案内に使う。`held` は `foreign` のうち `spent` にも
    `clash_final` にも無い本数（食い違いを解けば枠を空けうるレーン）、`clash` は続きの起動を使い切ったうえで `foreign` にも載るレーン（中止した計画では `spent` と `foreign` の両方に載るレーン）で、
    分類のときに 1 回だけ求め、理由の文と待ちの本体が使い回す。`seated_reopen` は `reopen` のうち席が残るレーンで、いまの上限のまま
    リクエストを閉じれば稼働中の数を減らせるのはこれだけである（席の無い `reopen` は閉じた後の打ち直しも起動の許可で待つ）。`labels` は
    `foreign`・`reopen`・`final` のレーンの（ラッパーの名前, 計画上のレーンの名前）で、運用担当へ引き継ぐ作業や閉じるリクエストを
    `ndf lanes status` の計画上のレーンの名前から探すのに使う。`keys` は `reopen`・`final`・`clash` のレーンの（ラッパーの名前,
    使い切った起動のキー, リクエストの ID か空文字列）で、閉じるリクエストと理由を読むリクエストを特定するのに使う。`closed` は、その
    うち既に閉じたリクエストの ID（`PlanLanes.closed` を写す）。`clash_final` は実行中か区切りで止めた計画の `clash` のうち、打ち直しても
    起動できない失敗で止まったレーンで、席を戻しても `final` へ移るだけで枠は空かないので、起動の許可が要る本数に数える。"""

    working: tuple[str, ...]
    due: tuple[str, ...]
    idle: tuple[str, ...]
    stalled: tuple[str, ...]
    stuck: tuple[str, ...]
    bare: tuple[str, ...]
    free: int
    action: str
    need_cap: Optional[int] = None
    stray: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()
    cancelled: bool = False
    plan: str = ""
    spent: tuple[str, ...] = ()
    foreign: tuple[str, ...] = ()
    held: int = 0
    clash: tuple[str, ...] = ()
    reopen: tuple[str, ...] = ()
    final: tuple[str, ...] = ()
    seated_reopen: tuple[str, ...] = ()
    labels: tuple[tuple[str, str], ...] = ()
    clash_final: tuple[str, ...] = ()
    keys: tuple[tuple[str, str, str], ...] = ()
    closed: tuple[str, ...] = ()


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
    レーンのラッパー（数えない。空なら今動いている分のすべて）。内訳は求めない（上限に当たったときだけ `own_only_split` が求める）。"""
    live = {name for p in plans if p.readable for name, running_row in p.lanes if running_row}
    running = {name for name, row in listed.items() if liveness.wrapper_running(row)}
    seen = (live | running) - {skip}
    unreadable = tuple(sorted({p.key for p in plans if not p.readable}))
    return Count(len(seen), tuple(sorted(seen)), unreadable, frozenset(running & seen))


def admit(total: int, cap: int) -> bool:
    """起動してよいか（数えた本数にこの 1 本を足して上限以内）。"""
    return total + 1 <= cap


def waiting(reason: str, got: Optional[Count], cap: Optional[int], parts: Optional[Split] = None) -> dict[str, Any]:
    """起動せずに待たせた起動の結果（耐久ワークフローは失敗に数えない）。排他の待ちは数えていないので数と上限が null。

    `parts`（上限に当たり、数えたレーンがどれも自分の計画のものだったときの内訳と対処。`own_only_split`）があれば、本体に `own_only` と
    対処 `action`（上限の引き上げか登録の食い違いの解消が要るなら要る上限の値 `need_cap` も）を載せ、理由に内訳と、起動に要る減らす本数と、起動できる
    ようになる条件を足す（`own_only_detail`）。ほかの計画や手で起動した会話を止めても起動できないことと、待つか・復旧か再開をするか・上限を
    引き上げるかを、オーガナイザーが一覧を突き合わせずに理由の文だけで判断できるようにする（#4575 の決定 6）。本体には名前を載せない
    ので、待ちが変わったかを比べる側は本体の値（理由・本数・上限・対処）を使い、内訳の名前の入れ替わりを変化に数えない。
    登録簿に別の席が残る本数 `foreign_lanes` と中止の起動を使い切った本数 `spent_lanes`、続きの起動を使い切ったうえで別の席も残る
    本数 `clash_lanes` も本体に載せる。対処と要る上限が同じでも、これらが変われば、食い違いを解いたときに足りる上限や、打ち直す前に
    要る手順の案内が変わるためである。前の 2 つの本数が同じでも、両方に載るレーンの本数が変われば案内が変わるので、重なりの本数を
    別に載せる（レーンの名前は比べない）。"""
    total = got.total if got is not None else None
    body = {"reason": reason, "machine_lanes": total, "cap": cap, "unreadable": list(got.unreadable) if got is not None else []}
    detail = {
        RULE: f"マシンで稼働中のレーンとラッパー {total} 本にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
        LOCK: "マシンの起動の排他を取れないので、次の読み直しまで起動を待つ",
        OBSERVE: f"ラッパーの一覧を読めず、自分の計画の稼働中のレーン {total} 本にこのレーンを足すと上限 {cap} を超えるので起動を待つ",
    }[reason]
    if parts is not None and reason == RULE and got is not None:
        need = {"need_cap": parts.need_cap} if parts.need_cap is not None else {}
        body.update(
            {
                "own_only": True,
                "action": parts.action,
                **need,
                "foreign_lanes": len(parts.foreign),
                "spent_lanes": len(parts.spent),
                "clash_lanes": len(parts.clash),
            }
        )
        detail += own_only_detail(parts, got.total, cap)
    return {"ok": False, "waiting": body, "detail": detail}


# 待ちが変わったかを比べる値（`wait_values`）。内訳の名前を含む `detail` と、名前を並べる `unreadable` は含めない
WAIT_FIELDS = ("reason", "machine_lanes", "cap", "own_only", "action", "need_cap", "foreign_lanes", "spent_lanes", "clash_lanes")


def wait_values(body: Mapping[str, Any]) -> str:
    """待ちの本体（`waiting` の `waiting`）から、待ちが変わったかを比べる値を取り出した JSON の文字列。

    理由・本数・上限・対処と、別の席が残る本数・中止の起動を使い切った本数・その両方に載る本数が同じなら、内訳に載る名前が入れ替わっても
    同じ文字列になる。中止した計画の `run.log` へ上限の待ちの行を
    足すかを、前の値と比べて決めるために使う（#4575 の決定 6）。"""
    return json.dumps({k: body.get(k) for k in WAIT_FIELDS}, ensure_ascii=False, sort_keys=True)


# 同じ計画のレーンだけで上限に当たった待ちの対処: 待てば起動できる・停止状態のレーンの復旧か席が残るレーンの再開が要る・上限の
# 引き上げが要る・登録の食い違いを解くか上限を引き上げる必要がある
WAIT, RECOVER, RAISE_CAP, RESOLVE_SEAT = "wait", "recover", "raise-cap", "resolve-seat"


def own_only_split(got: Count, cap: int, own: PlanLanes, listed: Mapping[str, Mapping[str, Any]]) -> Split:
    """数えたレーン（どれも自分の計画 `own` のもの）の内訳と対処。席は自分の計画の実行中の行とだけ突き合わせる。

    起動の許可を要するのは、停止状態で席が無く実行中の行を持つレーン・ラッパーも有効な席も無いレーン・動いているが席が無く続きの起動の
    入力を受け取るには置き換えが要るレーンと、このレーンである。中止した計画で中止の起動を使い切ったレーンも、その `ndf lanes run` の
    間は打ち直されないので、ラッパーの稼働や席の有無によらず同じに数える。この本数が上限を超えれば、ほかのレーンがすべて作業を
    終えても、これらのレーンどうしが互いの起動を塞ぐので、上限をその本数へ引き上げるまで起動できない。実行中の行を持たない停止状態の
    ラッパーは、止めるだけで稼働中の数が減るので、許可を要する本数に数えない。登録簿に別の作業の席が残るレーンは、上限を変えても
    続きの起動が席の確かめで断られ、食い違いを解くまで枠を占め続ける。実行中か区切りで止めた計画で続きの起動を使い切ったレーンも、
    続きの入力が届いていないので、別の席が残るかを確かめる。別の席が残らなければ（登録を直した後を含む）、「起動に失敗した」の
    リクエストを閉じるまで打ち直されないレーン（`reopen`）に入れ、作業中に数えない。そのうち席が無いレーンは、閉じた後の打ち直しも
    起動の許可を通るので、許可を要する本数に数える。打ち直しても起動できない失敗で止まったレーン（`final`）は、リクエストを閉じても
    打ち直されず、この版では原因を除いても起動し直せないので `reopen` と分け、席の有無によらず許可を要する本数に数える。別の席も
    残る `final`（`clash_final`）も、席を戻した後に `final` へ移るだけで枠は空かないので、許可を要する本数に数え、別の席が残るレーン
    の本数（`held`）には数えない。許可を要する本数が上限以内でも、別の席が残るレーンを足すと超えるなら、
    登録の食い違いを解くか、上限を足した本数へ引き上げるまで起動できない（`resolve-seat`）。許可を要する本数が上限を超えるときの
    要る上限にも、これを足す。どちらも超えなければ、起動に要る減らす本数（数えた本数 + 1 − 上限）を、許可を経ずに稼働中の数を
    減らせるレーンで必ず賄える。作業中のレーンと続きの起動が予定されたレーンだけで足りれば待てばよい。足りなければ、停止状態のレーンの
    復旧か、作業の無いラッパーの停止か、席が残るレーンの再開が要る。ラッパーの稼働は `count` が判定した `got.running` を使い、一覧の
    行を判定し直さない。"""
    counted = set(got.lanes)
    scheduled = set(own.due)
    rowful = {name for name, running_row in own.lanes if running_row}
    has_seat = {name for name, seat in own.seats if name in counted and named_cap.seated(listed.get(name), seat, launch.ROLE, own.plan)}
    used_up = counted & set(own.spent)
    # 中止を打ち直さないのは中止した計画だけ。実行中の計画で使い切った続きの起動は、別の席の確かめにだけ使う
    spent = used_up if own.cancelled else set()
    # 中止を打ち直さないことと、登録簿が別の席を持つことは別の事実なので、使い切った続きの起動のレーンも席を確かめ、両方に載せる
    foreign = {name for name in (counted & (scheduled | used_up)) - has_seat if named_cap.held_seat(listed.get(name))}
    clash = foreign & used_up
    stopped = set(own.final)
    # 打ち直しても起動できない失敗で止まり、別の席も残るレーン。席を戻しても、この版では起動し直せず枠を占め続けるので、
    # 食い違いを解けば空く本数（`held`）から外し、起動の許可が要る本数に数える
    clash_final = set() if own.cancelled else clash & stopped
    held = foreign - spent - clash_final
    # 実行中か区切りで止めた計画で使い切った続きの起動は、リクエストを閉じるまで打ち直されない。席の有無とは別に、打ち直せるかで分ける。
    # 打ち直しても起動できない失敗で止まったレーンは、閉じても打ち直されないので別に分ける
    final = (used_up & stopped) - spent - foreign
    reopen = used_up - spent - foreign - final
    rest = counted - spent - foreign - reopen - final
    running = got.running & rest
    stalled = {name for name in running if listed[name].get("state") == liveness.WRAPPER_STALLED}
    active = running - stalled
    blocked = (active - has_seat) & scheduled
    working = active - blocked
    due = (rest - active) & has_seat & scheduled
    rested = rest - running
    idle = rested & has_seat - due
    bare = rested - has_seat
    stray = stalled - has_seat - rowful
    stuck = stalled - has_seat - stray
    free = got.total + 1 - cap
    # 席の無い `reopen` は、リクエストを閉じた後の打ち直しも起動の許可を通る。`final` は、この版では原因を除いても起動し直せず
    # 席の有無によらず枠を占め続けるので、いまの上限で空けられる本数に数えない。別の席も残る `final`（`clash_final`）も、席を戻した後に
    # `final` へ移るだけで枠は空かないので、同じに数える
    gated = len(bare) + len(stuck) + len(blocked) + len(spent) + len(reopen - has_seat) + len(final) + len(clash_final) + 1
    # 別の席が残るレーンは、食い違いを解くまで続きの起動が断られて枠を占め続けるので、要る上限に足す
    occupied = gated + len(held)
    if gated > cap:
        action, need = RAISE_CAP, occupied
    elif occupied > cap:
        action, need = RESOLVE_SEAT, occupied
    else:
        action, need = (WAIT if len(working) + len(due) >= free else RECOVER), None
    # 計画上のレーンの名前と起動のキーを添えるレーン。判定ごとに 1 回だけ作り、ループでは所属だけを確かめる
    labelled = foreign | reopen | final
    keyed = reopen | final | clash
    return Split(
        _ordered(working),
        _ordered(due),
        _ordered(idle),
        _ordered(stalled & has_seat - due),
        _ordered(stuck),
        _ordered(bare),
        free,
        action,
        need,
        _ordered(stray),
        _ordered(blocked),
        own.cancelled,
        own.plan,
        _ordered(spent),
        _ordered(foreign),
        len(held),
        _ordered(clash),
        _ordered(reopen),
        _ordered(final),
        _ordered(reopen & has_seat),
        tuple((name, lane_name) for name, lane_name in own.names if name in labelled),
        _ordered(clash_final),
        tuple(k for k in own.keys if k[0] in keyed),
        own.closed,
    )


def _ordered(group: Collection[str]) -> tuple[str, ...]:
    return tuple(sorted(group))


def own_only_detail(parts: Split, total: int, cap: int) -> str:
    """同じ計画のレーンだけで上限に当たった待ちの理由へ足す文。内訳の名前と、起動に要る減らす本数と、対処を書く。本数と対処は
    `own_only_split` が決めた値を使い、ここでは数え直さない。"""

    def names(group: tuple[str, ...]) -> str:
        return ", ".join(group) or "なし"

    # 登録の食い違いを運用担当へ引き継ぐレーンは、`ndf lanes status` の行を探せるように計画上のレーンの名前も添える
    label = dict(parts.labels)
    foreign = ", ".join(f"{name}（計画のレーン {label[name]}）" if name in label else name for name in parts.foreign) or "なし"

    resume = "" if parts.cancelled else "ので再開が要る"
    lead = (
        f"（数えた {total} 本はどれもこの計画のレーン。起動には稼働中のレーンがあと {parts.free} 本減る必要がある。"
        f"ラッパーが作業中のレーン: {names(parts.working)}。"
        "ラッパーは動いているが席が無く、続きの起動（中止・回答の後の next など）の入力を受け取るには起動の許可を通して置き換える"
        f"必要があるレーン: {names(parts.blocked)}。"
        f"ラッパーが動いていないか停止状態で、席が残り、続きの起動が予定されているレーン: {names(parts.due)}。"
        f"ラッパーは動いていないが席が残り、続きの起動が予定されていない{resume}レーン: {names(parts.idle)}。"
        f"ラッパーが停止状態で席が残り、復旧すれば上限の判定を経ずに続きを起動できるレーン: {names(parts.stalled)}。"
        f"ラッパーが停止状態で実行中の作業が無く、ラッパーを止めるだけで枠が空くレーン: {names(parts.stray)}。"
        f"ラッパーが停止状態で席が無く、復旧にも起動の許可が要るレーン: {names(parts.stuck)}。"
        f"ラッパーも席も無く実行中の作業を持つレーン: {names(parts.bare)}。"
        "中止の起動が打ち直しの回数を使い切り、この `ndf lanes run` が終わるまで中止を打ち直さないレーン: "
        f"{names(parts.spent)}。"
        "登録簿に別の作業の席が残り、続きの起動が席の確かめで断られるので、上限を変えても起動できず登録の食い違いを確かめる必要がある"
        f"レーン: {foreign}。"
    )
    if not parts.cancelled:
        # 中止した計画にはリクエストを書かないので、リクエストを閉じるまで打ち直されないレーンは載せない
        lead += (
            f"続きの起動が打ち直しの回数を使い切り、「起動に失敗した」のリクエストを閉じるまで打ち直されないレーン: {names(parts.reopen)}。"
            f"続きの起動が打ち直しても同じになる失敗で止まり、リクエストを閉じても打ち直されないレーン: {names(parts.final)}。"
        )
    if parts.clash_final:
        # 別の席も残る `final` は、席を戻しても `final` へ移るだけで枠が空かないので、枠を占め続ける本数に数えたことを書く
        lead += (
            f"登録の食い違いを確かめる必要があるレーンのうち {', '.join(parts.clash_final)} は、続きの起動が打ち直しても同じになる失敗で"
            "も止まっており、登録を実行中の作業の席に戻してもこの版では起動し直せず枠を占め続けるので、起動の許可が要るレーンと同じに数える。"
        )
    held = parts.held
    # 別の席も残る `final` は上で許可が要る本数に数えたので、ここで言う別の席が残るレーンはそれ以外のものである
    other = "それ以外に" if parts.clash_final else ""
    if parts.action == RAISE_CAP and parts.need_cap is not None:
        gated = parts.need_cap - 1 - held
        kinds = [
            "起動の許可が要るレーン",
            *(["中止を打ち直さないレーン"] if parts.spent else []),
            *(["打ち直しても同じになる失敗で止まったレーン"] if parts.final or parts.clash_final else []),
        ]
        what = "と".join(kinds) + "の" if len(kinds) > 1 else "起動の許可が要る"
        text = lead + f"ほかのレーンが作業を終えても、{what} {gated} 本とこのレーンで上限 {cap} を超えるので、"
        if held:
            text += (
                f"{other}登録簿に別の作業の席が残る {held} 本も合わせて、上限を {parts.need_cap} 以上へ引き上げるまで起動できない。"
                "別の席が残るレーンは、食い違いを解くまで枠を占め続ける。"
                "登録を実行中の作業の席に戻せば、そのレーンは上限の判定を経ずに続きを起動できるので、"
                f"要る上限は {gated + 1} になる。登録の席を空にした場合は、そのレーンも起動の許可が要るレーンに変わるので、"
                f"要る上限は {parts.need_cap} のままである"
            )
        else:
            text += f"上限を {parts.need_cap} 以上へ引き上げるまで起動できない"
    elif parts.action == RESOLVE_SEAT and parts.need_cap is not None:
        text = (
            lead + f"{other}登録簿に別の作業の席が残る {held} 本は、続きの起動が席の確かめで断られ、食い違いを解くまで枠を占め続ける。"
            "登録を実行中の作業の席に戻せば、そのレーンは上限の判定を経ずに続きを起動できるので、上限を変えなくても、"
            "次の待ちの理由が示す対処で起動できるようになる。"
            "登録の席を空にした場合は、そのレーンも起動の許可が要るレーンに変わる。次の対処は修正後の内訳で決まるので、次の待ちの理由に"
            f"従う。別の席が残るレーンをすべて空にした場合は、上限を {parts.need_cap} 以上へ引き上げるまで起動できない。"
            f"食い違いを解かずに上限を {parts.need_cap} 以上へ引き上げた場合も、ほかのレーンが必要な数の枠を空けるまでは次の待ちの理由が示す対処（待機や復旧）が要り、別の席が残るレーンの続きの起動は届かないので、登録の食い違いは別に解く必要がある"
        )
    elif parts.action == RECOVER:
        resume = "" if parts.cancelled else "か、席が残るレーンを再開する"
        # いまの上限のまま閉じて稼働中の数を減らせるのは、席が残る `reopen` だけ（席の無いものは閉じた後の打ち直しも許可で待つ）。
        # 末尾の案内は席の有無を問わずに並べるので、枠を空けられるレーンの名前はここに書く
        # 打ち直しても同じになる失敗で止まったレーン（`final`）は、この版では起動し直せないので選択肢に挙げない
        reopen = (
            f"か、レーン {', '.join(_refs(parts, parts.seated_reopen))} の「起動に失敗した」のリクエストを閉じて続きの起動を打ち直させる"
            if parts.seated_reopen
            else ""
        )
        text = (
            lead + f"作業中のレーンと続きの起動が予定されたレーンだけでは {parts.free} 本空かないので、"
            f"停止状態のレーンを復旧するか、作業の無いラッパーを止める{resume}{reopen}必要がある。"
            f"作業を終えたレーンと止めた作業の無いラッパーが、あわせて {parts.free} 本になると起動できる"
        )
    else:
        text = lead + f"作業中のレーンか続きの起動が予定されたレーンのうち {parts.free} 本が作業を終えると起動できる"
    # 続きの起動を使い切ったレーンの打ち直しの案内は、上限の待ちの対処によらず出す
    note = _spent_note(parts) if parts.cancelled else _reopen_note(parts)
    return text + note + "）"


def _spent_note(parts: Split) -> str:
    """中止した計画で中止の起動を使い切ったレーンの、打ち直しの案内。登録簿に別の席が残るレーン（`Split.clash`）は、打ち直しても中止が
    席の確かめで断られるので、先に登録の食い違いを解くよう書き、解いた後に打ち直す時期も書く（食い違いを解いても、今の
    `ndf lanes run` が終わるまでは打ち直さないため）。重なりは `own_only_split` が求めた値を使う。"""
    clash = parts.clash
    retry = parts.spent if not clash else _ordered(set(parts.spent) - set(clash))
    after = "現在の `ndf lanes run` が `cancel_failed` で終わった後に"
    text = ""
    if retry:
        lanes = "中止の起動を使い切ったレーン" if not clash else f"中止の起動を使い切ったレーンのうち {', '.join(retry)} "
        text += f"。{lanes}は、{after}、`ndf lanes run {parts.plan}` を打ち直すと中止を試し直す"
    if clash:
        text += (
            f"。中止の起動を使い切ったレーンのうち {', '.join(clash)} は、登録簿に別の作業の席が残るので、"
            f"`ndf lanes run {parts.plan}` を打ち直しても中止が席の確かめで断られる。打ち直す前に登録の食い違いを解く必要がある。"
            f"解いた後も、{after}、`ndf lanes run {parts.plan}` を打ち直すと中止を試し直す"
        )
    return text


def _refs(parts: Split, group: Collection[str]) -> list[str]:
    """続きの起動を使い切ったレーンを、理由の文で指す形（ラッパーの名前に、計画上のレーンの名前・使い切った起動のキー・
    「起動に失敗した」のリクエストの ID を添える）。リクエストは、まだ書かれていないか、開いているか、閉じているかを書き分ける
    （閉じたリクエストの読み方は `_reopen_note` が添える）。ラッパーの名前は切り詰められることがあり、同じレーンに古い `/goal` と
    今の next の失敗のリクエストが並ぶこともあるので、`ndf lanes status` の計画上のレーンの名前とリクエストの ID で閉じる対象を特定できるようにする。"""
    label = dict(parts.labels)
    found = {name: (key, request) for name, key, request in parts.keys}
    shut = set(parts.closed)
    refs = []
    for name in group:
        extra = [f"計画のレーン {label[name]}"] if name in label else []
        if name in found:
            key, request = found[name]
            extra.append(f"起動のキー {key}")
            if not request:
                extra.append("リクエストはまだ書かれていない")
            else:
                extra.append(f"閉じたリクエスト {request}" if request in shut else f"リクエスト {request}")
        refs.append(f"{name}（{'・'.join(extra)}）" if extra else name)
    return refs


def _reopen_note(parts: Split) -> str:
    """実行中か区切りで止めた計画で続きの起動を使い切ったレーンの、打ち直しの案内。耐久ワークフローは「起動に失敗した」のリクエストを
    閉じるまで打ち直さないので、登録簿の席を直しただけでは続きの入力が届かない。別の席が残るレーン（`Split.clash`）には、先に登録の
    食い違いを解いてからリクエストを閉じるよう書く。

    打ち直しても起動できない失敗（`RunState.final`。`Split.final`・`Split.clash_final`）は、リクエストを閉じても `_reopen_closed` が
    候補に戻さないので、閉じる案内をしない。この版の `ndf lanes start` は実行中の計画を断り、区切りで止めた計画を再開しても耐久
    ワークフローは前の起動の記録（`final` を含む）を残したまま続くので、再開で起動し直せるとは書かない。原因を除いても今の
    `ndf lanes run` の間は打ち直されないことと、前の起動の記録を忘れて起動し直す再開の指示は `ndf lanes start` が実行中の計画に
    再開の指示を書く版で使えることを書く（#4575 の Task 6）。"""
    close = (
        "「起動に失敗した」のリクエストを `ndf lanes request close` で閉じると、耐久ワークフローが続きの起動を打ち直す。"
        "リクエストが開いていれば、計画を止めたまま閉じてよい。区切りで止めた計画でリクエストがまだ書かれていなければ、再開した後に開く"
    )
    restart = (
        "リクエストが開いていれば、計画を止めたまま理由を読んで原因を除く。区切りで止めた計画でリクエストがまだ書かれていなければ、"
        "再開した後に開く。原因を除いても、今の `ndf lanes run` の間は打ち直されない。この版の `ndf lanes start` は実行中の計画を"
        "断り、区切りで止めた計画を再開しても前の起動の記録は残る。前の起動の記録を忘れて起動し直す再開の指示は、`ndf lanes start` が"
        "実行中の計画に再開の指示を書く版で使える"
    )
    final_clash = set(parts.clash_final)
    retry_clash = tuple(name for name in parts.clash if name not in final_clash)
    text = ""
    if parts.reopen:
        text += f"。続きの起動を使い切ったレーン {', '.join(_refs(parts, parts.reopen))} は、{close}"
    if parts.final:
        text += (
            f"。続きの起動が打ち直しても同じになる失敗で止まったレーン {', '.join(_refs(parts, parts.final))} は、"
            f"リクエストを閉じても打ち直されない。{restart}"
        )
    if retry_clash:
        text += (
            f"。続きの起動を使い切ったレーンのうち {', '.join(_refs(parts, retry_clash))} は、登録簿に別の作業の席が残るので、"
            f"リクエストを閉じても続きの起動が席の確かめで断られる。先に登録の食い違いを解き、その後に{close}"
        )
    if parts.clash_final:
        text += (
            f"。続きの起動が打ち直しても同じになる失敗で止まったレーンのうち {', '.join(_refs(parts, parts.clash_final))} は、"
            f"登録簿に別の作業の席も残る。先に登録の食い違いを解き、その後に、{restart}"
        )
    if parts.closed and text:
        # 閉じたリクエストは、再開しても `_reopen_closed` が開き直さないので、記録した失敗の理由を読む場所を書く
        text += (
            f"。「閉じたリクエスト」と書いたものは計画を再開しても開き直されないので、記録した失敗の理由は"
            f" `ndf --output-format=json lanes status {parts.plan} --request <ID>` を実行し、`metrics.closed_requests` の同じ ID の行の"
            " `detail` で読む"
        )
    return text


def over_cap(
    got: Count, limit: int, observed: bool, own: Optional[PlanLanes] = None, listed: Optional[Mapping[str, Mapping[str, Any]]] = None
) -> Optional[dict[str, Any]]:
    """数えた結果 `got` と上限 `limit` から待たせるかを決める。収まれば None、超えれば待たせた起動の結果（`waiting`）。
    `observed` はラッパーの一覧を読めたか（読めなければ待ちの理由を `OBSERVE` にする）。`own` は自分の計画、`listed` はラッパーの
    一覧で、一覧を読めて数えたラッパーがすべて自分の計画にあれば、その内訳と対処（`own_only_split`）を 1 回だけ求めて待ちの理由に載せる。"""
    if admit(got.total, limit):
        return None
    if not observed:
        return waiting(OBSERVE, got, limit)
    mine = {name for name, _ in own.lanes} if own is not None else set()
    parts = (
        own_only_split(got, limit, own, listed) if listed is not None and own is not None and got.lanes and set(got.lanes) <= mine else None
    )
    return waiting(RULE, got, limit, parts)


def cap(environ: Optional[Mapping[str, str]] = None, state_dir: Optional[Path] = None) -> int:
    """マシン全体の稼働中の数の上限（`named_cap.read`。判定のたびに読み直す）。壊れた値は `NamedCapError`。"""
    where = identity.load().state_dir if state_dir is None else state_dir
    return named_cap.read(os.environ if environ is None else environ, where).value


# --- 読み取り（ステートマシン・登録簿）と排他 --------------------------------------------------------------


def lanes_of(
    view: PlanView,
    rows: Mapping[str, list[LaneRow]],
    due: Collection[str] = (),
    spent: Collection[str] = (),
    final: Collection[str] = (),
    keys: Collection[Sequence[str]] = (),
    pending: Collection[str] = (),
) -> PlanLanes:
    """読んだ計画のレーン（ラッパーの名前・実行中の行を持つか・実行中の行の席）。`due` は、耐久ワークフローが続きの起動を打つ
    （打ち直す）レーンの名前で、起動を決める側（`run_decide.continuing`。起動の手の `Launch.due`）が決めた値を渡す。ここでは行から
    決め直さない。打ち直しの回数を使い切った起動は起動を決める側が外すので、上限の待ちの内訳と起動の対象が食い違わない。`spent` は、
    中止の起動を使い切ったレーンの名前で、起動を決める側（`run_decide.exhausted`。起動の手の `Launch.spent`）が決めた値を渡す。
    `final` は `spent` のうち打ち直しても起動できない失敗で止まったレーンの名前（`Launch.final`）。`keys` は `spent` のレーンの
    （レーンの名前, 使い切った起動のキー）（`Launch.keys`）で、読んだ計画のリクエストのうち中身の `launch` がそのキーのものの ID を
    添える（`_request_ids`。開いたものを優先し、無ければ閉じた最後のもの）。`pending` は `keys` のキーのうち今回の失敗の知らせを
    まだ書いていないもの（`Launch.pending`）で、ID を空（まだ書かれていない）にする。`keys` が空なら（起動の許可が集計にだけ使う他の計画や
    `ndf lanes status`）リクエストを走査しない。計画は起動の許可の前に読んでいるので、読み取りは増えない。"""
    # ラッパーの名前は直列化とハッシュで求めるので、レーンごとに 1 回だけ求めて各項目で使い回す
    names = tuple((launch.view_wrapper(view, name), name) for name in view.lanes)
    lanes = tuple((wrapper, any(r.state == RUNNING for r in rows[name])) for wrapper, name in names)
    seats = tuple((wrapper, f"{view.lanes[name].machine_id}:{r.key}") for wrapper, name in names for r in rows[name] if r.state == RUNNING)
    wanted, gave_up, hopeless = set(due), set(spent), set(final)
    scheduled = tuple(wrapper for wrapper, name in names if name in wanted)
    exhausted = tuple(wrapper for wrapper, name in names if name in gave_up)
    stopped = tuple(wrapper for wrapper, name in names if name in hopeless)
    used, closed = _request_ids(view, names, keys, pending) if keys else ((), ())
    return PlanLanes(
        view.machine_id,
        lanes,
        seats=seats,
        plan=view.name,
        due=scheduled,
        cancelled=view.state == CANCELLED,
        spent=exhausted,
        final=stopped,
        names=names,
        keys=used,
        closed=closed,
    )


def _request_ids(
    view: PlanView, names: Sequence[tuple[str, str]], keys: Collection[Sequence[str]], pending: Collection[str] = ()
) -> tuple[tuple[tuple[str, str, str], ...], tuple[str, ...]]:
    """使い切った起動のキー `keys` ごとの（ラッパーの名前, キー, リクエストの ID）と、そのうち閉じたリクエストの ID。

    開いたリクエストを優先し、無ければ閉じた最後のリクエストを選ぶ。どちらも無ければ ID は空文字列（まだ書いていない）。今回の失敗の
    知らせをまだ書いていないキー（`pending`）は、同じキーの過去のリクエストが残っていても ID を空文字列にする。閉じたリクエストを打ち
    直した後の失敗で、前の失敗のリクエストを今回のものとして案内しないためである。照合するキーがある計画でだけ呼び、走査はリクエストの
    履歴を 1 回だけにする。"""
    later = set(pending)
    wanted = {key for _, key in keys if key not in later}
    opened: dict[str, str] = {}
    shut: dict[str, str] = {}
    for r in view.requests.values():
        key = r.body.get("launch")
        if key in wanted:
            (opened if r.closed is None else shut)[key] = r.key
    wrappers = {name: wrapper for wrapper, name in names}
    used = tuple((wrappers[name], key, opened.get(key) or shut.get(key, "")) for name, key in keys if name in wrappers)
    closed = tuple(dict.fromkeys(request for _, key, request in used if request and key not in opened))
    return used, closed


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
            held = over_cap(got, limit, table is not None, own, seen)
            if held is not None:
                return held
            try:
                index_plan(where)
            except OSError as exc:
                return {"ok": False, "detail": f"マシンの計画の索引を書けない: {exc}"}
            return go(held_seats(plans, lane_wrapper))
    except LockBusy:
        return waiting(LOCK, None, None)
