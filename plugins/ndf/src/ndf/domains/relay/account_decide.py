"""アカウントの選択（#4404 #4527 #5933 #6653）。どの場面も `choose` 1 つで決める。時計と、上限とみなす値の設定のほかの
ファイルを読まない純粋な関数。

基準は「できるだけ止まらずに開発でき、上限とみなす値（`relay.account-full`、98%）に達したアカウントを NDF のどの仕掛けでも
使わない」。7 日の窓はリセットの早いものから使う。5 時間の窓は速さの制限で、入りきるかの確かめにだけ使う。

- 使えるのは、使用率の API の結果（取得の記録。`Usage`）で上限でない登録済みアカウント。画面の行では決めない
- 並び（`ranked`）: 入りきる（`fits`）ものを入りきらないものより先に、その中では明示（環境変数 → 指定）を先に、
  残りは 7 日の窓のリセットの早い順 → 名前の順。7 日の窓が始まっていない（リセットが分からない）ものは同じ側の後ろ、
  使用率の分からない（記録の無い）ものはさらに後ろ
- 入りきるかは、起動の見込みの量（`Need`）と同時に動いているものの見込みの合計（`Pool.busy`）を、5 時間と 7 日の
  それぞれの使用率に足して上限とみなす値（`full_percent`）を超えないこと。見込みの量は場面で変える（`ndf run` の呼び出しは小さく、
  対話の会話は大きい）
- 動いている会話は上限とみなす値に達するまで替えない:

| 場面 | 判断 |
| --- | --- |
| `start`（最初の起動） | 並びの先頭。使用率を取れなかった名前（`Pool.unknown`）は取れた名前のすべての後。どれも取れなければ明示の名前だけ。候補がすべて上限なら `wait_reset`、候補が無ければ既定のログイン |
| `running`（区切り・見回り） | 今が上限でなければ替えない。上限なら並びの先頭へ、従量の接続なら上限でない候補の先頭へ戻る |
| `limit`（上限の後） | 今が API の結果で上限でなければ同じアカウントで続ける。上限なら並びの先頭、無ければ従量の接続、無ければ `wait_reset` |
| `auth`（認証の失敗の後） | 今を除いた並びの先頭、無ければ従量の接続、無ければ `stalled` |

返す `Pick.order` が起動の順（先頭が `account`）で、呼ぶ側はこれをそのまま起動の要求にする。
`Pool.candidates` は呼ぶ側が渡す起動できる登録済みアカウントの名前で、判断は候補と `Pool.fallbacks` の外の名前を返さない。
"""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Mapping, NamedTuple, Optional, Sequence

from ndf.contracts import limits
from ndf.domains.relay.account_registry import METERED

KEY_PREFIX = "key:"  # API キーの子の起動先の名前（`key:<キーの名前>`）
DEFAULT_LOGIN = "既定のログイン"  # 今が既定のログイン（名前が None）のときに理由の文へ書く名
AFTER_SCENES = ("limit", "auth")  # 今の起動先で続けられなくなった後の場面（`_after`）
SCENES = ("start", "running", *AFTER_SCENES)
WAIT_RESET = "wait_reset"  # 上限で起動先が無い判断（`Pick.kind`）
FULL_POLICY = "relay.account-full"  # 上限とみなす使用率の設定（百分率。#6653）


def full_percent() -> float:
    """上限とみなす使用率（百分率）。過ぎていない窓のどれかがこの値以上のアカウントを、どの仕掛けも起動に使わない（#6653）。"""
    return float(limits.value(FULL_POLICY, "count"))


class Usage(NamedTuple):
    """アカウント 1 つの使用率（使用率の API の取得の記録）。`percent` は窓の最大、`five`・`seven` は窓ごと（窓が無ければ None）。

    `percent` が None の行は、使用率は分からないが上限のもの（`limited` が真）だけである。
    `seven_resets_at`・`five_resets_at` は `seven`・`five` の値を出した窓のリセットの時刻（Unix 秒。窓が無いか過ぎていれば None）。
    """

    name: str
    percent: Optional[float]
    five: Optional[float]
    seven: Optional[float]
    seven_resets_at: Optional[float]
    limited: bool
    five_resets_at: Optional[float] = None


class Need(NamedTuple):
    """起動 1 つが使う見込みの量（窓の使用率の百分率の点。`relay.launch-need`）。"""

    five: float
    seven: float


NO_NEED = Need(0.0, 0.0)


class Pick(NamedTuple):
    """`kind` は `keep`（替えない）・`switch`（`account` へ替える）・`wait_reset`（替える先が無い）・
    `stalled`（認証の失敗で替える先が無い）。`order` は起動の順（`switch` の先頭は `account`）。"""

    kind: str
    account: Optional[str]
    reason: str
    order: tuple[str, ...] = ()


def metered(name: Optional[str]) -> bool:
    """従量の接続（`metered`・`key:<名前>`）の起動先か。"""
    return name is not None and (name == METERED or name.startswith(KEY_PREFIX))


def _sum(needs: Sequence[Need]) -> Need:
    return Need(sum(n.five for n in needs), sum(n.seven for n in needs))


def fits(u: Optional[Usage], need: Need, busy: Need = NO_NEED) -> bool:
    """見込み `need` が、同時に動いているものの見込み `busy` を引いた 5 時間と 7 日の残りに入るか。分からないものは入る。"""
    if u is None:
        return True
    if u.limited:
        return False
    total = _sum((need, busy))
    five, seven = (0.0 if v is None else v for v in (u.five, u.seven))
    full = full_percent()
    return five + total.five <= full and seven + total.seven <= full


def ranked(
    exclude: Optional[str],
    rows: Sequence[Usage],
    candidates: Sequence[str],
    need: Need,
    explicit: Sequence[str] = (),
    busy: Mapping[str, Sequence[Need]] = MappingProxyType({}),
) -> list[str]:
    """`candidates` から `exclude` と上限のものを除き、選ぶ順に並べた名前（モジュールの説明の「並び」）。"""
    by = {u.name: u for u in rows}
    first = {name: i for i, name in enumerate(dict.fromkeys(n for n in explicit if n))}
    keyed = []
    for name in dict.fromkeys(candidates):
        u = by.get(name)
        if name == exclude or (u is not None and u.limited):
            continue
        resets = math.inf if u is None or u.seven_resets_at is None else u.seven_resets_at
        place = first[name] if name in first else len(first)
        keyed.append((not fits(u, need, _sum(busy[name] if name in busy else ())), place, resets, u is None, name))
    return [key[-1] for key in sorted(keyed)]


def _label(name: str, rows: Sequence[Usage]) -> str:
    u = next((r for r in rows if r.name == name), None)
    if u is None or u.percent is None:
        return f"{name}（使用率が分からない）"
    return f"{name}（{u.percent:g}%）"


class Pool(NamedTuple):
    """選べる起動先。`candidates` は起動できる登録済みアカウント、`fallbacks` は従量の接続（起動できる順）、
    `explicit` は明示の名前（環境変数 → 指定の順。空文字は無いものとして読む）、`unknown` は打った時点の使用率を
    取れなかった名前（#5215）、`busy` は名前ごとの同時に動いているものの見込みの量（#5933）。"""

    candidates: Sequence[str]
    fallbacks: Sequence[str] = ()
    explicit: Sequence[str] = ()
    unknown: frozenset[str] = frozenset()
    busy: Mapping[str, Sequence[Need]] = MappingProxyType({})


def _unknown_order(pool: Pool) -> list[str]:
    """取れなかった候補の並び（明示 → 名前の順）。候補のすべてが取れなければ、明示の名前のうち候補にあるものだけ（#5215 の決定 4）。"""
    candidates = set(pool.candidates)
    names = candidates.intersection(pool.unknown)
    first = [n for n in dict.fromkeys(pool.explicit) if n in names]
    if names == candidates:
        return first
    return first + sorted(names.difference(first))


def _start(rows: Sequence[Usage], pool: Pool, need: Need) -> Pick:
    known = [n for n in pool.candidates if n not in pool.unknown]
    order = ranked(None, rows, known, need, pool.explicit, pool.busy) + _unknown_order(pool)
    if not order and known:  # 使用率を取れた候補が並びに 1 つも残らないのは、すべて上限のときだけ
        return Pick(WAIT_RESET, None, "起動できる登録済みアカウントがすべて上限に達している")
    if not order:
        return Pick("keep", None, "起動できる登録済みアカウントが無い。既定のログインで起動する")
    return Pick("switch", order[0], f"{_label(order[0], rows)} で起動する", tuple(order))


def _limited(name: Optional[str], rows: Sequence[Usage]) -> bool:
    """`name` の使用率の行が上限に当たっているか。行が無ければ偽。"""
    now = next((u for u in rows if u.name == name), None)
    return now is not None and now.limited


def _running(current: Optional[str], rows: Sequence[Usage], pool: Pool, need: Need) -> Pick:
    order = ranked(current, rows, pool.candidates, need, pool.explicit, pool.busy)
    if current is None or (not metered(current) and not _limited(current, rows)):
        who = DEFAULT_LOGIN if current is None else current
        return Pick("keep", current, f"{who} で続ける", tuple(n for n in (current, *order) if n is not None))
    if not order:
        return Pick("keep", current, f"{_label(current, rows)} から替える候補が無い", (current,))
    return Pick("switch", order[0], f"{_label(current, rows)} から {_label(order[0], rows)} へ替える", tuple(order))


def _after(scene: str, current: Optional[str], rows: Sequence[Usage], pool: Pool, need: Need) -> Pick:
    """`limit`・`auth` の判断（モジュールの説明の表）。"""
    who = DEFAULT_LOGIN if current is None else current
    usable = current is not None and not metered(current) and current in pool.candidates
    if scene == "limit" and usable and not _limited(current, rows):
        return Pick("switch", current, f"{current} は API の結果で上限でない。同じアカウントで続ける", (current,))
    tail = [f for f in pool.fallbacks if f != current]
    order = ranked(current, rows, pool.candidates, need, pool.explicit, pool.busy)
    what = f"{who} が上限に当たった" if scene == "limit" else f"{who} の認証に失敗した"
    if order:
        return Pick("switch", order[0], f"{what}。{_label(order[0], rows)} で再開する", tuple(order + tail))
    if tail:
        return Pick("switch", tail[0], f"{what}。登録済みの替え先が無いので従量の接続 {tail[0]} で再開する", tuple(tail))
    if scene == "limit":
        return Pick(WAIT_RESET, current, f"{what}。替える先が無い。リセットの後に同じアカウントで再開する")
    return Pick("stalled", current, f"{what}。替える先が無い")


def choose(scene: str, current: Optional[str], rows: Sequence[Usage], pool: Pool, need: Need) -> Pick:
    """場面 `scene` での起動先（モジュールの説明の表）。`pool` は選べる起動先（候補・従量の接続・明示の名前・同時に動いている
    ものの見込み）、`need` はこの起動の見込みの量。"""
    if scene not in SCENES:
        raise ValueError(f"場面 {scene} は無い")
    if scene == "start":
        return _start(rows, pool, need)
    if scene == "running":
        return _running(current, rows, pool, need)
    return _after(scene, current, rows, pool, need)
