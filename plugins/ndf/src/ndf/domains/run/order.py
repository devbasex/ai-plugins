"""マージの順番: 変えたファイルの重なる PR を 1 つの列にし、先の PR がマージされるまで後の PR のマージを待たせる（#5828・#6083）。

並行して流すと、衝突を解いて CI を待つ間にほかの PR が先に入り、また衝突する。そこで merge の工程に着いた PR は、CI を待つ前に
記録（`record`）の `hold` へ実際に変えたファイル・pid・時刻を書いて順番を押さえ、マージされるまで押さえ続ける。
先に押さえた PR と変えたファイルが重なれば待つ。重ならない PR は待たない。マージで作り直すファイル（`regenerate`）は、AI を呼ばずに
解けるので重なりに数えない。待つのは順番を付けるためだけで、止めない・失敗にしない。
衝突を解いて CI を待つのは、重なる PR のうち 1 件だけにする（#6820）。上限の時間を過ぎても、動いている先の PR は待ち、承認か人のマージを
待って止まっている PR だけを、知らせて追い越す。
押さえは、その Issue が進行中（`running`）でプロセスが生きているときに効く。生死は pid と開始時刻で見る（pid の使い回しを生きているとみなさない。#6233）。
マージの承認が済んだ後に、聞き直しかマージを待って止まった Issue（`waiting`）の押さえも、プロセスによらず効く。承認が済んでマージを待つ PR を、
同じファイルに触る PR が追い越して衝突させ、承認を聞き直させないためである。マージの承認が済んだ PR は、再実行しても列の位置を保つ（#6350）。
記録はマシンごとにあるので、押さえは Issue のロック（`lock`）にも書き、ほかのマシンの押さえはロックから読む。
新しいバージョンへの切り替え（`relaunch`）で止まった実行は、押さえに `relaunched` を付けて止まり、起動し直しても列の位置を保つ（#6772）。
順番を待つ間も、読み直すたびに新しいバージョンを確かめて切り替える。バージョンの違う実行が残り、違う順を読み続けるのを避ける（#6812）。
起動し直す間は押さえが効かないので、重なる後の PR が先にマージを始めることがある。順番を待ち終えた押さえには `landing` を付け、
始めの時刻によらず先にマージさせる（二重にマージしない）。`landing` は、衝突を解いて押さえ直しても、マージされるまで残す（#6820）。
AI が衝突を解く間は押さえに `resolving` を付ける。順番を待つ PR は、いまマージできるかを読み直すたびに確かめ、できなければ押さえに `unready` を
付ける。先の相手がどれも `resolving` か `unready` なら、マージできる PR は待たずに追い越す（`Turn.OVERTAKE`。#6820）。
ただし、衝突を解いている相手を自分のマージがまた衝突させるなら（`git merge-tree` で試す。呼び手の `collides`）、解き終えるのを待つ。
相手が解き始めてから上限の時間を過ぎても解き終えなければ、まだ誰も相手をまた衝突させていない間だけ追い越す（1 件だけ）。急ぎの Issue は待たない（#6969）。
そのため `resolving` の押さえには、相手の push した先頭・解き始めたときのマージ先・解き始めた時刻も書く。
CI・検査の失敗を直す間は押さえに `fixing` を付けて順番を譲り、後の PR を先にマージさせる。押さえた時刻は残すので、直して戻れば列の元の位置に着く（#6271）。
待つ間は、待っている相手と待ち始めた時刻を記録の `waiting` に残し、`--status` が相手を出す（#6271）。待つ間も読み直すたびに工程の中の動きとして
知らせ（`pulse`）、記録の最後に変わった時刻を進める。`ndf supervisor` は、待っているのに記録が古いままの `ndf run` を固まったとみなす（#6424）。
急ぎの Issue は、`ndf supervisor` が記録の保存先の `merge-first/<番号>.json` に移した時刻を書いて列の先頭へ移す（`move_first`。#6790）。マージを始めた
相手（`landing`）は追い越さない。同じマシンの実行は書いた時から、ほかのマシンの実行は、移した Issue が押さえの `front` に写してロックへ書いた時から従う。
それでも互いに相手を先とみなして待つ形になったら（相手の待つ相手に自分がいる）、番号の小さい方が進み、大きい方は知らせて待つ（#6812）。
待つ相手は、記録の `waiting` と、ほかのマシンのためにロックの押さえの `waiting_for` から読む。
待つ間に自分の PR が外でマージされたら（呼び手の `merged`）、待つのをやめる（#6790）。

デフォルトブランチの CI が落ちている間は、`ndf supervisor` が記録の保存先の `merge-hold.json` に止める求め（pid・開始時刻・ホスト・マシン・直す Issue・理由）を書く（#5894）。
直す Issue のほかの `ndf run` は、マージの前にこれを読み、求めが消えるまで待つ（上限で進まない）。求めは書いたプロセスが生きているときだけ効く（ほかのマシンの求めは確かめられないので効くとみなし、同じマシンの作り直す前のコンテナの求めは効かない）。
直す Issue は順番も待たない（先の PR が、直すのを待っているため）。

変えたファイルが重なっても、実際に衝突しない PR の組は互いに待たない（#6980）。押さえには PR の先頭（`head`）も書き、順番を待つ PR は
読み直すたびに、先の PR の先頭と自分の先頭を `git merge-tree` で試す（呼び手の `apart`）。衝突しない相手は待たず、CI が通った順にマージする。
衝突を解いている相手は、上の追い越しの決まり（#6969）に任せて試さない。試せないときは、今までどおりファイルの重なりで待つ。
文面では衝突しないが合わせると壊れる変更は、マージ先の push の CI が見つけ、上のマージの止め（#5894）で受ける。
"""

from __future__ import annotations

import json
import os
import socket
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
from datetime import datetime
from enum import Enum
from typing import Any, Optional

from ndf import process_start
from ndf.adapters.git import Git, GitError
from ndf.core import tracker
from ndf.core.json_files import read_json, write_json
from ndf.domains.run import check_waits, halt, lock, outage, pulse, queue_slot, record, regenerate, test_waits
from ndf.domains.run.flow import RELAUNCHED, RUNNING, WAITING, Job, approved, check_version, now

# デフォルトブランチの CI が落ちている間の、マージを止める求め（記録の保存先の中）
BASE_HOLD = "merge-hold.json"
# 列の先頭へ移した時刻のフォルダ（記録の保存先の中）と、その時刻（`time.time`）を持つ押さえのキー（#6790）
FIRST, FRONT = "merge-first", "front"
# 記録の `waiting` の `kind`: 先の PR のマージを待つ・デフォルトブランチの CI の直しを待つ・先の PR が衝突を解き終えるのを待つ（#6969）
TURN, BASE, RESOLVE = "turn", "base", "resolve"
# 押さえのキー: その Issue が順番を待っている相手の番号（#6812）
WAITING_FOR = "waiting_for"
# 押さえのキー: 順番を待ち終えてマージを始めた・CI か検査の失敗を直している・AI が衝突を解いている・その失敗を直して戻った・
# 順番を待っているが、衝突か CI でいまはマージできない（#6820）
LANDING, FIXING, RESOLVING, REPAIRED, UNREADY = "landing", "fixing", "resolving", "repaired", "unready"
# `resolving` の押さえのキー: push した作業ブランチの先頭・解き始めたときのマージ先・解き始めた時刻（`time.time`。#6969）
RESOLVING_HEAD, RESOLVING_BASE, RESOLVING_AT = "resolving_head", "resolving_base", "resolving_at"
# 押さえのキー: 押さえたときの作業ブランチの先頭（後の PR が、実際に衝突するかを試す。#6980）
HEAD = "turn_head"
# 押さえのうち、このマシンのプロセスだけが読む項目（ロックには書かない）
_LOCAL = ("pid", "start", RELAUNCHED)
# ほかの Issue の押さえに `_live_claims` が添えるキー: 承認か人のマージを待って止まっている
PARKED = "parked"
# 互いに待っているとみなすまでに、続けて読む回数。列の順が変わった直後は、相手の `waiting_for` がまだ古いことがある
MUTUAL_READS = 3

# 衝突を解いている先の押さえを、自分の先頭（真）かいまのマージ先（偽）のマージがまた衝突させるか（#6969）
Collides = Callable[[Mapping[str, Any], bool], bool]
# 先の相手の押さえ（Issue の番号 → 押さえ）のうち、自分の先頭とマージしても衝突しないと試せた相手の番号（#6980）
Apart = Callable[[Mapping[int, Mapping[str, Any]]], set[int]]


class Turn(Enum):
    """順番を待ち終えた理由: 自分の番が来た・先の相手を追い越してマージする・待つ間に自分の PR がマージされた。"""

    MINE = "mine"
    OVERTAKE = "overtake"
    MERGED = "merged"


def pr_files(job: Job) -> list[str]:
    """作業場所の HEAD がマージ先から変えたファイル。マージで作り直すファイルは除く。"""
    return regenerate.without_generated(job, Git(job.tree).changed_files(f"{job.data['remote']}/{job.data['base']}", "HEAD"))


def claim_turn(job: Job, files: Sequence[str], head: Optional[str] = None) -> None:
    """マージの順番を押さえる。押さえ直しても始めの時刻は変えない（順番を保つ）。作業ブランチの先頭 `head` も書く（渡さなければ前の値を残す。#6980）。

    別のプロセスが書いた押さえは、止まっていた間に後の PR が進んでいるので、列の最後に付け直す。ただしマージの承認が済んだ PR と、
    新しいバージョンで起動し直した実行（押さえの `relaunched`。#6772）は位置を保つ。"""
    held = job.data.get("hold")
    same = held and (held["pid"] == os.getpid() or held.get(RELAUNCHED))  # 続けて流している実行
    since = held["since"] if same or (held and job.data.get("merge_approved_head")) else now()
    flags = {}
    if same:  # 衝突を解いた後も、マージを始めたフラグは残す（#6820）
        flags = {LANDING: bool(held.get(LANDING)), REPAIRED: bool(held.get(FIXING) or held.get(REPAIRED))}
    pid = os.getpid()
    hold = {"pid": pid, "start": process_start.recorded_start(pid), "files": sorted(files), "since": since}
    head = head or (held.get(HEAD) if same else None)
    if head:
        hold[HEAD] = head
    _put_hold(job, {**hold, **{k: True for k, on in flags.items() if on}})


def _put_hold(job: Job, hold: dict[str, Any]) -> None:
    """押さえを記録とロックに書く。"""
    job.save(hold=hold)
    share_turn(job, {k: v for k, v in hold.items() if k not in _LOCAL})


def _flag(job: Job, *on: str, off: Sequence[str] = ()) -> None:
    """押さえに `on` のフラグを付け、`off` のフラグを外す。押さえていないか、変わらなければ何もしない。"""
    held = job.data.get("hold")
    if held is None:
        return
    hold = {**{k: v for k, v in held.items() if k not in off}, **dict.fromkeys(on, True)}
    if hold != held:
        _put_hold(job, hold)


def start_landing(job: Job) -> None:
    """順番を待ち終えてマージを始めるフラグ（`landing`）を押さえに付ける。付いた押さえは、始めの時刻の早い PR も先に通す（#6772）。"""
    _flag(job, LANDING, off=[UNREADY])


def stop_landing(job: Job) -> None:
    """マージを始めたフラグを外し、列の元の位置へ戻る。先の相手を追い越したが、マージできなかった（#6820）。"""
    _flag(job, off=[LANDING])


def start_resolving(job: Job, head: Optional[str] = None, since: Optional[str] = None) -> None:
    """AI が衝突を解く間、押さえに `resolving` を付ける。マージできる後の PR が追い越せる。`claim_turn` で押さえ直すと外れる（#6820）。

    push した先頭 `head` と、解くマージ先 `since` と、解き始めた時刻も書き、後の PR がまた衝突させるかを試せるようにする（#6969）。"""
    held = job.data.get("hold")
    if held is None:
        return
    shas = {k: v for k, v in ((RESOLVING_HEAD, head), (RESOLVING_BASE, since)) if v}
    _put_hold(job, {**held, RESOLVING: True, RESOLVING_AT: time.time(), **shas})


def resolving(job: Job) -> bool:
    """AI が衝突を解いている（押さえに `resolving` が付いている）か。"""
    held = job.data.get("hold")
    return bool(held and held.get(RESOLVING))


def step_aside(job: Job) -> None:
    """CI・検査の失敗を直す間、押さえに `fixing` を付けて順番を譲る。直して `claim_turn` で押さえ直すと外れる。押さえていなければ何もしない。"""
    _flag(job, FIXING, off=[LANDING])


def drop_turn(job: Job) -> None:
    job.save(hold=None)
    _first_path(job.folder, job.number).unlink(missing_ok=True)
    share_turn(job, None)


def share_turn(job: Job, turn: Optional[dict[str, Any]]) -> None:
    """押さえを、先頭へ移した時刻も添えて Issue のロックに書く（None なら消す）。書けなくても止めずに知らせる。"""
    if job.held is None or (turn is None and job.held.lock.turn is None):
        return
    try:
        job.held.hold_turn(None if turn is None else _with_front(job.folder, job.number, turn))
    except (lock.LockError, GitError) as exc:
        job.say(f"マージの順番をほかのマシンへ知らせられない: {exc}")


# --- 急ぎの Issue を列の先頭へ移す（#6790） ------------------------------------------------


def _first_path(folder: Path, number: int) -> Path:
    return folder / FIRST / f"{number}.json"


def _with_front(folder: Path, number: int, hold: Mapping[str, Any]) -> dict[str, Any]:
    """Issue `number` の押さえに、列の先頭へ移した時刻（`FRONT`）を添えたもの。移していなければそのまま。"""
    moved = read_json(_first_path(folder, number))
    return dict(hold) if moved is None else {**hold, FRONT: moved[FRONT]}


def _line_place(hold: Mapping[str, Any], number: int) -> tuple[float, str, int]:
    """列の中の位置（小さいほど先）。先頭へ移したものは後に移したほど先、ほかは押さえた時刻の順。"""
    return -hold[FRONT] if FRONT in hold else 0.0, hold["since"], number


def move_first(job: Job) -> Optional[str]:
    """`job` の Issue をマージの列の先頭へ移す。列の順が変わらなければ、移さずに理由を返す。"""
    hold = job.data.get("hold")
    if hold is None or not _in_force(job.data):
        return "このマシンのマージの列にいない（マージの工程に着いていないか、止まっているか、ほかのマシンが流している）"
    if hold.get(LANDING):
        return "もうマージを始めている"
    before = _claims_before(job, hold["files"])
    if not before:
        return "先にマージさせる Issue が無く、もう先頭にいる"
    if all(h.get(LANDING) for h in before.values()):
        return f"先の {_names(job, sorted(before))} はもうマージを始めたので追い越さない"
    write_json(_first_path(job.folder, job.number), {FRONT: time.time()})
    return None


def _share_place(job: Job, first: Sequence[int]) -> None:
    """待つ間に先頭へ移された時刻と、待っている相手 `first` が、ロックの押さえと違えば書く（ほかのマシンも順に従い、互いに待つ形を見分ける）。"""
    turn = None if job.held is None else job.held.lock.turn
    if turn is None:
        return
    place = {**_with_front(job.folder, job.number, turn), WAITING_FOR: list(first)}
    if place != turn:
        share_turn(job, place)


def _live_claims(job: Job) -> dict[int, dict[str, Any]]:
    """ほかの Issue の効いている押さえ（Issue の番号 → 押さえ）。このマシンの記録にある Issue は記録で、ほかはロックで見る。"""
    rows = record.read_all(job.folder)
    found = {
        n: {**_with_front(job.folder, n, data["hold"]), WAITING_FOR: _turn_waits(data), PARKED: data["status"] == WAITING}
        for n, data in rows.items()
        if data.get("hold") and _in_force(data)
    }
    if job.held is not None:
        try:
            shared = lock.read_turns(job.held.g, job.held.remote)
        except (lock.LockError, GitError) as exc:
            job.say(f"ほかのマシンのマージの順番を読めない: {exc}")
            shared = {}
        who = job.held.lock.machine
        found |= {n: held.turn for n, held in shared.items() if held.turn and (held.machine != who or n not in rows)}
    found.pop(job.number, None)
    return found


def _turn_waits(data: Mapping[str, Any]) -> list[int]:
    """記録の Issue が、順番を待っている相手の番号。待っていなければ空。"""
    waiting = data.get("waiting")
    return waiting["issues"] if waiting and waiting["kind"] in (TURN, RESOLVE) else []


def _in_force(data: Mapping[str, Any]) -> bool:
    """押さえが効いているか: 進行中でプロセスが生きているか、マージの承認が済んだ後に待っている（却下の後の待ちは効かない）。"""
    if data.get("status") == WAITING:
        return approved(data)
    return data.get("status") == RUNNING and _alive(data["hold"])


def ahead(job: Job, files: Sequence[str]) -> list[int]:
    """先にマージさせる Issue の番号。"""
    return sorted(_claims_before(job, files))


def _claims_before(job: Job, files: Sequence[str]) -> dict[int, dict[str, Any]]:
    """先にマージさせる Issue の押さえ。変えたファイルが重なり、失敗を直していないもの。自分も押さえていれば、列の位置（`_line_place`）が
    先のものとマージを始めたもの（`landing`）だけ。自分がもうマージを始めていれば、ほかにマージを始めたものだけ（#6820）。"""
    mine, touched = job.data.get("hold"), set(files)
    rows = {n: h for n, h in _live_claims(job).items() if touched & set(h["files"]) and not h.get(FIXING)}
    if not mine:
        return rows
    if mine.get(LANDING):
        return {n: h for n, h in rows.items() if h.get(LANDING)}
    place = _line_place(_with_front(job.folder, job.number, mine), job.number)
    return {n: h for n, h in rows.items() if h.get(LANDING) or _line_place(h, n) < place}


def _can_overtake(job: Job, claims: Mapping[int, Mapping[str, Any]], ready: Callable[[bool], bool]) -> bool:
    """先の相手 `claims` がどれも衝突を解いているかマージできずに待っていて、自分はいまマージできるか。マージできなければ押さえに `unready` を付ける。

    `ready` には、CI の失敗を直して戻ったか（CI の結果を待たずに追い越してよいか）を渡す。"""
    if not _none_mergeable(claims):
        return False
    held = job.data.get("hold")
    if ready(held is not None and REPAIRED in held):
        return True
    _flag(job, UNREADY)
    return False


def _none_mergeable(claims: Mapping[int, Mapping[str, Any]]) -> bool:
    """先の相手がどれも衝突を解いているか、マージできずに待っているか。"""
    return all(h.get(RESOLVING) or h.get(UNREADY) for h in claims.values())


def _resolvers_to_wait(job: Job, claims: Mapping[int, Mapping[str, Any]], collides: Collides, seconds: float) -> list[int]:
    """衝突を解いている先の相手のうち、自分がマージするとまた衝突させるので、解き終えるのを待つ相手（#6969）。

    急ぎの Issue は待たない。解き始めてから `seconds` を過ぎた相手は、いまのマージ先がまだ相手をまた衝突させていなければ待たない（1 件だけ追い越す）。"""
    if read_json(_first_path(job.folder, job.number)) is not None:
        return []
    late = time.time() - seconds
    resolving = {n: h for n, h in claims.items() if h.get(RESOLVING) and collides(h, True)}
    return sorted(n for n, h in resolving.items() if (RESOLVING_AT in h and h[RESOLVING_AT] > late) or collides(h, False))


def _passed(job: Job, claims: Mapping[int, Mapping[str, Any]], reads: Counter[int]) -> set[int]:
    """先の Issue のうち、互いに待つ形（相手も自分を待っている）が続いたので待たずに進む、番号の大きい相手。

    続けて読んだ回数を `reads` に書き、`MUTUAL_READS` に届いたら 1 度だけ知らせる。"""
    counts = {n: reads[n] + 1 for n, hold in claims.items() if WAITING_FOR in hold and job.number in hold[WAITING_FOR]}
    reads.clear()
    reads.update(counts)
    for n in sorted(n for n, count in counts.items() if count == MUTUAL_READS):
        way = "番号の小さいこちらが先に進む" if job.number < n else "番号の小さい相手が進むのを待つ"
        job.say(f"{_names(job, [n])} と互いにマージを待っている（NDF のバージョンが違うと順の読み方が違うことがある）→ {way}")
    return {n for n, count in counts.items() if count >= MUTUAL_READS and job.number < n}


def _never_merged() -> bool:
    """自分の PR のマージを確かめない待ち。"""
    return False


def _never_ready(_repaired: bool) -> bool:
    """先の相手を追い越さない待ち。"""
    return False


def _never_collides(_hold: Mapping[str, Any], _mine: bool) -> bool:
    """衝突を試さない待ち（追い越しを衝突で止めない）。"""
    return False


def _never_apart(_claims: Mapping[int, Mapping[str, Any]]) -> set[int]:
    """衝突を試さず、ファイルの重なる相手をみな待つ待ち。"""
    return set()


@dataclass(frozen=True)
class Overtaking:
    """先の相手を追い越すかを呼び手へ聞く: いまマージできるか（`ready`。CI の失敗を直して戻ったかを渡す）と、衝突を解いている相手の
    押さえを、自分の先頭（真）かいまのマージ先（偽）のマージがまた衝突させるか（`collides`。#6969）と、先の相手のうち自分の先頭と
    マージしても衝突しないので待たない相手（`apart`。#6980）。"""

    ready: Callable[[bool], bool] = _never_ready
    collides: Collides = _never_collides
    apart: Apart = _never_apart


_NO_OVERTAKING = Overtaking()


def _merged_outside(job: Job, merged: Callable[[], bool]) -> bool:
    """待つ間に自分の PR がマージされたか。`ndf run --stop` の求めがあれば `Halted` を上げる。"""
    if halt.requested(job.folder, job.number):
        raise halt.Halted()
    if not merged():
        return False
    job.say("待つ間に自分の PR がマージされた → 待つのをやめる")
    return True


def wait_turn(
    job: Job,
    files: Sequence[str],
    seconds: float,
    interval: float,
    merged: Callable[[], bool] = _never_merged,
    overtaking: Overtaking = _NO_OVERTAKING,
) -> Turn:
    """先にマージさせる Issue が無くなるまで待つ。待つ間も `ndf run --stop` の求めで止まる。
    `seconds` を過ぎたら、承認か人のマージを待って止まっている相手だけを、知らせて追い越す。動いている相手は待ち続ける。追い越すと、
    待っていた PR が一度に衝突を解き始めるためである（#6820）。
    待つ間に自分の PR がマージされたら（`merged`）待つのをやめ、いまマージできれば（`overtaking.ready`）衝突を解いている相手を追い越す（`_can_overtake`）。
    ただし相手をまた衝突させるなら（`overtaking.collides`）、解き終えるのを待つ（`_resolvers_to_wait`。#6969）。
    NDF の新しいバージョンが入ったら `Relaunch` を上げる。互いに待つ形が続いたら、番号の大きい相手は待たない（#6812）。
    衝突を解いていない先の相手のうち、自分の先頭とマージしても衝突しない相手（`overtaking.apart`）は待たない（#6980）。"""
    deadline, since = time.monotonic() + seconds, now()
    told: Optional[tuple[list[int], list[int]]] = None  # 知らせた、待つ相手
    told_apart: set[int] = set()  # 知らせた、衝突しないので待たない相手
    reads: Counter[int] = Counter()
    skipped: set[int] = set()  # 上限を過ぎて追い越した、止まっている相手
    turn = Turn.MINE
    try:
        while not _fixes_base(job):
            claims = _claims_before(job, files)
            leaving = _passed(job, claims, reads) | _clear_of(job, claims, overtaking.apart, told_apart)
            if time.monotonic() >= deadline:
                leaving |= _skip_parked(job, claims, skipped, seconds)
            claims = {n: h for n, h in claims.items() if n not in leaving}
            if not claims:
                break
            if _merged_outside(job, merged):
                return Turn.MERGED
            first = sorted(claims)
            back = _resolvers_to_wait(job, claims, overtaking.collides, seconds) if _none_mergeable(claims) else []
            if not back and _can_overtake(job, claims, overtaking.ready):
                job.say(f"{_names(job, first)} はまだマージできない → 先にマージする")
                turn = Turn.OVERTAKE
                break
            check_version(job)
            if (first, back) != told:
                _tell_wait(job, first, back, since)
                told = (first, back)
            _share_place(job, first)
            pulse.seen(time.monotonic())  # 待っているのも動きに数え、記録の時刻を進める
            time.sleep(interval)
    finally:
        if told is not None:
            job.save(waiting=None)
    if told is not None:
        claim_turn(job, files)  # 待つ間に近づいたロックの期限を延ばす
    return turn


def _clear_of(job: Job, claims: Mapping[int, Mapping[str, Any]], apart: Apart, told: set[int]) -> set[int]:
    """衝突を解いていない先の相手のうち、衝突しないので待たない相手。新しく見つけた相手を知らせ、`told` に足す。"""
    clear = apart({n: h for n, h in claims.items() if not h.get(RESOLVING)})
    if clear - told:
        job.say(f"変えたファイルは重なるが、{_names(job, sorted(clear - told))} とは衝突しない → 待たない")
        told |= clear
    return clear


def _tell_wait(job: Job, first: list[int], back: list[int], since: str) -> None:
    """待つ相手を知らせ、記録の `waiting` に書く。衝突を解き終えるのを待つ相手 `back` がいれば、その相手を書く（#6969）。"""
    if back:
        job.say(f"衝突を解いている {_names(job, back)} を、先にマージするとまた衝突させる → 解き終えるのを待つ")
        job.save(waiting={"kind": RESOLVE, "issues": back, "since": since})
        return
    job.say(f"変えたファイルの重なる {_names(job, first)} を先にマージさせる → 待つ")
    job.save(waiting={"kind": TURN, "issues": first, "since": since})


def _skip_parked(job: Job, claims: Mapping[int, Mapping[str, Any]], skipped: set[int], seconds: float) -> set[int]:
    """待つ上限を過ぎたので追い越す、承認か人のマージを待って止まっている相手。新しく追い越す相手がいれば知らせ、`skipped` に足す。"""
    parked = {n for n, hold in claims.items() if hold.get(PARKED)}
    if parked - skipped:
        job.say(f"{seconds:g} 秒待っても、承認か人のマージを待つ {_names(job, sorted(parked - skipped))} がマージされない → 待たずに進む")
        skipped |= parked
    return parked


def _issue_list(numbers: Sequence[int], shown: Callable[[int], str]) -> str:
    return "・".join(shown(n) for n in numbers)


def _names(job: Job, numbers: Sequence[int]) -> str:
    """`job` と同じリポジトリの相手 `numbers` を、人が読む文に書く形で並べる（Redmine のチケットは `#R<番号>`。#7151）。"""
    return _issue_list(numbers, lambda n: record.shown_number(job.folder, n))


# スロットの取り直しの待ちの文: ndf supervisor が書いた空きスロットの有無（まだ書いていなければ None）→ 文（#7000）
_SLOT_TEXT = {
    False: "ndf supervisor のスロットに空きが無い。空くのを待っている",
    True: "ndf supervisor のスロットに空きはあり、渡されるのを待っている",
    None: "ndf supervisor のスロットを求め、空きを確かめるのを待っている",
}


def waiting_text(waiting: Mapping[str, Any], at: datetime, shown: Callable[[int], str] = tracker.issue_ref) -> str:
    """記録の `waiting` を、待っている相手と待った分で書く。`shown` は相手の番号を人が読む文に書く形にする関数。"""
    spent = f"{(at - datetime.fromisoformat(waiting['since'])).total_seconds() / 60:.0f} 分"
    if waiting["kind"] == TURN:
        return f"{_issue_list(waiting['issues'], shown)} のマージを待っている（{spent}）"
    if waiting["kind"] == RESOLVE:
        return f"{_issue_list(waiting['issues'], shown)} が衝突を解き終えるのを待っている（先にマージすると、また衝突させる。{spent}）"
    if waiting["kind"] == test_waits.KIND:  # 子のテストがテストのスロットを待っている（#6374）
        return f"テストのスロットの待機（{spent}）" + (f"。使っている実行: {waiting['reason']}" if waiting["reason"] else "")
    if waiting["kind"] == queue_slot.KIND:  # AI の工程へ戻る前に、返したスロットを取り直す（#6641）。空きの有無を分ける（#7000）
        return f"{_SLOT_TEXT[waiting.get(queue_slot.ROOM)]}（{spent}）"
    if waiting["kind"] == check_waits.KIND:  # マージを断った必須のチェックが終わるのを待っている（#6822）
        return f"{waiting['reason']}（{spent}）"
    if waiting["kind"] == outage.KIND:  # 管理先か AI の API に接続できない（#7640）
        return f"{waiting['reason']}（{spent}）"
    fixer = f"{_issue_list(waiting['issues'], shown)} が直すのを" if waiting["issues"] else "直るのを"
    return f"{waiting['reason']} → {fixer}待っている（{spent}）"


# --- デフォルトブランチの CI が落ちている間のマージの止め（#5894） ------------------------------


def hold_merges(folder: Path, fix: Optional[int], reason: str) -> None:
    """直す Issue `fix` のほかのマージを止める求めを書く（書いたこのプロセスが生きている間だけ効く）。"""
    pid = os.getpid()
    owner = {"pid": pid, "start": process_start.recorded_start(pid), "host": socket.gethostname(), "machine": lock.machine()}
    write_json(folder / BASE_HOLD, {**owner, "fix": fix, "reason": reason})


def lift_merges(folder: Path) -> None:
    (folder / BASE_HOLD).unlink(missing_ok=True)


def _base_hold(folder: Path) -> Optional[dict[str, Any]]:
    """効いている止める求め。無いか、書いたプロセスが死んでいれば None（求めは置き換えで書くので、書きかけを読まない）。"""
    path = folder / BASE_HOLD
    held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    if held is None:
        return None
    if held.get("host") != socket.gethostname():  # 同じマシンの別のホストは作り直す前のコンテナで、書いたプロセスはもう無い
        return held if held.get("machine") != lock.machine() else None
    return held if _alive(held) else None


def _alive(owner: dict[str, Any]) -> bool:
    """記録の pid と開始時刻のプロセスが動いているかもしれないか。pid が別のプロセスに使い回されていれば偽。"""
    return process_start.still_running(int(owner["pid"]), owner.get("start")) is not False


def _fixes_base(job: Job) -> bool:
    """落ちているデフォルトブランチの CI を直す Issue か。"""
    held = _base_hold(job.folder)
    return held is not None and held["fix"] == job.number


def merges_held(folder: Path, number: int) -> Optional[str]:
    """Issue `number` のマージを止める理由。止めなければ None。"""
    held = _base_hold(folder)
    if held is None or held["fix"] == number:
        return None
    return str(held["reason"])


def wait_base(job: Job, interval: float, merged: Callable[[], bool] = _never_merged) -> bool:
    """マージを止める求めが消えるまで待つ。上限で進まない。待つ間も `ndf run --stop` の求めで止まる。
    待つ間に自分の PR がマージされたら（`merged`）、待つのをやめて真を返す。"""
    told, since = None, now()
    try:
        while (reason := merges_held(job.folder, job.number)) is not None:
            if _merged_outside(job, merged):
                return True
            if reason != told:
                job.say(f"{reason} → マージを止めて待つ")
                held = _base_hold(job.folder)  # 直す Issue の無い求め（`fix` が None）もある
                fixer = [held["fix"]] if held is not None and held["fix"] is not None else []
                job.save(waiting={"kind": BASE, "issues": fixer, "since": since, "reason": reason})
                told = reason
            pulse.seen(time.monotonic())
            time.sleep(interval)
    finally:
        if told is not None:
            job.save(waiting=None)
    return False
