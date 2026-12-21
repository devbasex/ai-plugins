"""マージの順番: 変えたファイルの重なる PR を 1 つの列にし、先の PR がマージされるまで後の PR のマージを待たせる（#5828・#6083）。

並行して流すと、衝突を解いて CI を待つ間にほかの PR が先に入り、また衝突する。そこで merge の工程に着いた PR は、CI を待つ前に
記録（`record`）の `hold` へ実際に変えたファイル・pid・時刻を書いて順番を押さえ、マージされるまで押さえ続ける。
先に押さえた PR と変えたファイルが重なれば待つ。重ならない PR は待たない。マージで作り直すファイル（`regenerate`）は、AI を呼ばずに
解けるので重なりに数えない。待つのは順番を付けるためだけで、止めない・失敗にしない（上限の時間を過ぎたら知らせて進む）。
押さえは、その Issue が進行中（`running`）でプロセスが生きているときに効く。生死は pid と開始時刻で見る（pid の使い回しを生きているとみなさない。#6233）。
マージの承認が済んだ後に、聞き直しかマージを待って止まった Issue（`waiting`）の押さえも、プロセスによらず効く。承認が済んでマージを待つ PR を、
同じファイルに触る PR が追い越して衝突させ、承認を聞き直させないためである。マージの承認が済んだ PR は、再実行しても列の位置を保つ（#6350）。
記録はマシンごとにあるので、押さえは Issue のロック（`lock`）にも書き、ほかのマシンの押さえはロックから読む。
新しいバージョンへの切り替え（`relaunch`）で止まった実行は、押さえに `relaunched` を付けて止まり、起動し直しても列の位置を保つ（#6772）。
起動し直す間は押さえが効かないので、重なる後の PR が先にマージを始めることがある。順番を待ち終えた押さえには `landing` を付け、
始めの時刻によらず先にマージさせる（二重にマージしない）。
CI・検査の失敗を直す間は押さえに `fixing` を付けて順番を譲り、後の PR を先にマージさせる。押さえた時刻は残すので、直して戻れば列の元の位置に着く（#6271）。
待つ間は、待っている相手と待ち始めた時刻を記録の `waiting` に残し、`--status` が相手を出す（#6271）。待つ間も読み直すたびに工程の中の動きとして
知らせ（`pulse`）、記録の最後に変わった時刻を進める。`ndf supervisor` は、待っているのに記録が古いままの `ndf run` を固まったとみなす（#6424）。

デフォルトブランチの CI が落ちている間は、`ndf supervisor` が記録の保存先の `merge-hold.json` に止める求め（pid・開始時刻・ホスト・マシン・直す Issue・理由）を書く（#5894）。
直す Issue のほかの `ndf run` は、マージの前にこれを読み、求めが消えるまで待つ（上限で進まない）。求めは書いたプロセスが生きているときだけ効く（ほかのマシンの求めは確かめられないので効くとみなし、同じマシンの作り直す前のコンテナの求めは効かない）。
直す Issue は順番も待たない（先の PR が、直すのを待っているため）。
"""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Sequence
from pathlib import Path
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Optional

from ndf import process_start
from ndf.adapters.git import Git, GitError
from ndf.core.json_files import write_json
from ndf.domains.run import halt, lock, pulse, queue_slot, record, regenerate, test_waits
from ndf.domains.run.flow import RELAUNCHED, RUNNING, WAITING, Halted, Job, approved, now

# デフォルトブランチの CI が落ちている間の、マージを止める求め（記録の保存先の中）
BASE_HOLD = "merge-hold.json"
# 記録の `waiting` の `kind`: 先の PR のマージを待つ・デフォルトブランチの CI の直しを待つ
TURN, BASE = "turn", "base"


def pr_files(job: Job) -> list[str]:
    """作業場所の HEAD がマージ先から変えたファイル。マージで作り直すファイルは除く。"""
    return regenerate.without_generated(job, Git(job.tree).changed_files(f"{job.data['remote']}/{job.data['base']}", "HEAD"))


def claim_turn(job: Job, files: Sequence[str]) -> None:
    """マージの順番を押さえる。押さえ直しても始めの時刻は変えない（順番を保つ）。

    別のプロセスが書いた押さえは、止まっていた間に後の PR が進んでいるので、列の最後に付け直す。ただしマージの承認が済んだ PR と、
    新しいバージョンで起動し直した実行（押さえの `relaunched`。#6772）は位置を保つ。"""
    held = job.data.get("hold")
    kept = held and (held["pid"] == os.getpid() or job.data.get("merge_approved_head") or held.get(RELAUNCHED))
    since = held["since"] if kept else now()
    pid = os.getpid()
    job.save(hold={"pid": pid, "start": process_start.recorded_start(pid), "files": sorted(files), "since": since})
    share_turn(job, {"since": since, "files": sorted(files)})


def start_landing(job: Job) -> None:
    """順番を待ち終えてマージを始めるフラグ（`landing`）を押さえに付ける。付いた押さえは、始めの時刻の早い PR も先に通す（#6772）。"""
    held = job.data["hold"]
    job.save(hold={**held, "landing": True})
    share_turn(job, {"since": held["since"], "files": held["files"], "landing": True})


def step_aside(job: Job) -> None:
    """CI・検査の失敗を直す間、押さえに `fixing` を付けて順番を譲る。直して `claim_turn` で押さえ直すと外れる。押さえていなければ何もしない。"""
    held = job.data.get("hold")
    if held is None:
        return
    job.save(hold={**held, "fixing": True})
    share_turn(job, {"since": held["since"], "files": held["files"], "fixing": True})


def drop_turn(job: Job) -> None:
    job.save(hold=None)
    share_turn(job, None)


def share_turn(job: Job, turn: Optional[dict[str, Any]]) -> None:
    """押さえを Issue のロックに書く（None なら消す）。書けなくても止めずに知らせる。"""
    if job.held is None or (turn is None and job.held.lock.turn is None):
        return
    try:
        job.held.hold_turn(turn)
    except (lock.LockError, GitError) as exc:
        job.say(f"マージの順番をほかのマシンへ知らせられない: {exc}")


def _live_claims(job: Job) -> dict[int, dict[str, Any]]:
    """ほかの Issue の効いている押さえ（Issue の番号 → 押さえ）。このマシンの記録にある Issue は記録で、ほかはロックで見る。"""
    rows = record.read_all(job.folder)
    found = {number: data["hold"] for number, data in rows.items() if data.get("hold") and _in_force(data)}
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


def _in_force(data: Mapping[str, Any]) -> bool:
    """押さえが効いているか: 進行中でプロセスが生きているか、マージの承認が済んだ後に待っている（却下の後の待ちは効かない）。"""
    if data.get("status") == WAITING:
        return approved(data)
    return data.get("status") == RUNNING and _alive(data["hold"])


def ahead(job: Job, files: Sequence[str]) -> list[int]:
    """先にマージさせる Issue の番号。変えたファイルが重なり、失敗を直していない押さえ。自分も押さえていれば、先に押さえたものと
    マージを始めたもの（`landing`）だけ。"""
    mine, touched = job.data.get("hold"), set(files)
    rows = {n: h for n, h in _live_claims(job).items() if touched & set(h["files"]) and not h.get("fixing")}
    return sorted(n for n, h in rows.items() if not mine or h.get("landing") or (h["since"], n) < (mine["since"], job.number))


def wait_turn(job: Job, files: Sequence[str], seconds: float, interval: float) -> None:
    """先にマージさせる Issue が無くなるまで待つ。`seconds` を過ぎたら知らせて進む（止めない）。待つ間も `ndf run --stop` の求めで止まる。"""
    deadline, told, since = time.monotonic() + seconds, None, now()
    try:
        while (first := ahead(job, files)) and not _fixes_base(job):
            if halt.requested(job.folder, job.number):
                raise Halted()
            if time.monotonic() >= deadline:
                job.say(f"{seconds:g} 秒待っても {_issue_list(first)} がマージされない → 待たずに進む")
                break
            if first != told:
                job.say(f"変えたファイルの重なる {_issue_list(first)} を先にマージさせる → 待つ")
                job.save(waiting={"kind": TURN, "issues": first, "since": since})
                told = first
            pulse.seen(time.monotonic())  # 待っているのも動きに数え、記録の時刻を進める
            time.sleep(interval)
    finally:
        if told is not None:
            job.save(waiting=None)
    if told is not None:
        claim_turn(job, files)  # 待つ間に近づいたロックの期限を延ばす


def _issue_list(numbers: Sequence[int]) -> str:
    return "・".join(f"#{n}" for n in numbers)


def waiting_text(waiting: Mapping[str, Any], at: datetime) -> str:
    """記録の `waiting` を、待っている相手と待った分で書く。"""
    spent = f"{(at - datetime.fromisoformat(waiting['since'])).total_seconds() / 60:.0f} 分"
    if waiting["kind"] == TURN:
        return f"{_issue_list(waiting['issues'])} のマージを待っている（{spent}）"
    if waiting["kind"] == test_waits.KIND:  # 子のテストがテストのスロットを待っている（#6374）
        return f"テストのスロットの待機（{spent}）"
    if waiting["kind"] == queue_slot.KIND:  # AI の工程へ戻る前に、返したスロットを取り直す（#6641）
        return f"ndf supervisor のスロットが空くのを待っている（{spent}）"
    fixer = f"{_issue_list(waiting['issues'])} が直すのを" if waiting["issues"] else "直るのを"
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


def wait_base(job: Job, interval: float) -> None:
    """マージを止める求めが消えるまで待つ。上限で進まない。待つ間も `ndf run --stop` の求めで止まる。"""
    told, since = None, now()
    try:
        while (reason := merges_held(job.folder, job.number)) is not None:
            if halt.requested(job.folder, job.number):
                raise Halted()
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
