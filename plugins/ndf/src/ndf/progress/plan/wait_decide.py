"""オーガナイザーの `ndf lanes wait` の判断（#3097・SF9）。DB も時計も読まない純粋な関数である。

- 知らせは、渡した番号（`--after`）より後の計画のステートマシンの事象のうち、オーガナイザーが自分で書いたのでないもの
  （リクエストが開いた・計画が完了した・行が待ちに入った・行が終わった）をすべて返す。最新の 1 件だけを返して途中の知らせを読み飛ばさない。開いた後に
  閉じたリクエスト（レーンが動き出して耐久ワークフローが閉じた止まりの知らせなど。#2585）は返さない
- 計画が終わっていれば（完了・中止）、知らせが無くても待ちを終える
- 回答が載った後に conductor が next を打たないまま猶予を過ぎた行（止まり）は、まだ知らせていないもの
  （`--known-stalls` に無いもの）があれば待ちを終える
- 次に打つ `wait` は結果の `next` に載せる。番号は返した知らせの最後の番号で、回答の後も同じ規則で選ぶ
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ndf.contracts import result
from ndf.progress.lane.types import LANE_HELD, LANE_ROW_ENDED

# 待ちを終える計画の事象（オーガナイザー以外が書くもの）。行のフェーズの待ち（`lane_held`）と行の終わり（`lane_row_ended`）を含む（#4050）
NOTICE_KINDS = ("request_opened", "plan_completed", LANE_HELD, LANE_ROW_ENDED)


@dataclass(frozen=True)
class Seen:
    """1 回の読み: 計画の状態とそれが終わり（完了か中止）か・番号より後の知らせ・最後の番号・止まりのキー（`<レーン>/<行>`）。"""

    state: str
    ended: bool
    notices: tuple[dict[str, Any], ...]
    last_seq: int
    stalls: tuple[str, ...]
    # 見守りプロセスの状態（`up`・`restarted`・`down`・`busy`）。`down` は起動し直せない計画で居ないとき、`busy` は確かめられなかったとき
    keeper: str = "up"
    # `wait` が読みの後に決めた値: この読みが警告で返る理由か・次の `wait` に通知済みのフラグが効くか
    keeper_warn: bool = False
    keeper_known: bool = False


def keeper_step(keeper: str, known: bool) -> tuple[bool, bool]:
    """見守りプロセスの状態と通知済みのフラグから、（警告で返るか, 次もフラグが効くか）を返す。

    居る（`up`・`restarted`）ならフラグは効かなくなる。居ない（`down`）ときは、フラグが無ければ警告で返り、次からフラグが効く。
    確かめられなかった（`busy`）ときは、警告で返らずフラグもそのまま保ち、次の読みで確かめ直す（#5550）。
    """
    if keeper == "busy":
        return False, known
    if keeper != "down":
        return False, False
    return not known, True


def notices(events: Iterable[dict[str, Any]], after: int) -> list[dict[str, Any]]:
    """番号 `after` より後の、待ちを終える事象（`model.Event.as_dict` の形）をすべて番号の順で返す。閉じたリクエストの
    `request_opened` は返さない（もう回答する要が無い）。"""
    seen = list(events)
    closed = {e["row_key"] for e in seen if e["kind"] == "request_closed"}
    return [
        e for e in seen if e["seq"] > after and e["kind"] in NOTICE_KINDS and not (e["kind"] == "request_opened" and e["row_key"] in closed)
    ]


def done(seen: Seen, known: Iterable[str], keeper_known: bool = False) -> bool:
    """待ちを終えるか。見守りプロセスが居ないことを、まだ知らせていなければ終える。"""
    return bool(seen.notices) or seen.ended or bool(set(seen.stalls) - set(known)) or keeper_step(seen.keeper, keeper_known)[0]


def next_wait(plan: str, seen: Seen, keeper_known: bool = False) -> dict[str, Any]:
    """次に打つ wait（返した番号の後から、知らせた止まりを渡して待つ）。見守りプロセスの通知済みのフラグが効いていれば付ける。"""
    stalls = ["--known-stalls", *seen.stalls] if seen.stalls else []
    flag = ["--keeper-down-known"] if keeper_known or seen.keeper_known else []
    return result.command("lanes", "wait", plan, "--after", str(seen.last_seq), *stalls, *flag)
