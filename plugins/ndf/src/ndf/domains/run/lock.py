"""マシン間の Issue のロック: 同じ Issue を 2 台のマシンが同時に流さない（#5926）。

共有する場所は GitHub だけにする。ロックは Issue ごとの隠れた git ref `refs/ndf/lock/<番号>` で、指すコミットのメッセージに
マシンの名前・掛けた時刻・期限・今の工程と最後に進んだ時刻を書く（木は空）。

- 掛ける: ref が無いことを条件に push する（`--force-with-lease=<ref>:`）。2 台が同時に掛けても 1 台だけが取れる
- 延ばす: 前のコミットの子を作り、ref が前のコミットを指すことを条件に push する。取り直された後は断られ、他人のロックを上書きしない
- 取り直す: 期限の切れたロックは、オーナーのマシンが落ちたものとして、ref がそのコミットを指すことを条件に置き換える
- 外す: ref が自分のコミットを指すことを条件に消す
- 版上げ: 1 つのリポジトリに 1 つの `refs/ndf/lock/release` を同じ手順で掛ける（`hold_release`。#6015）
- 棚卸し: 1 つのリポジトリに 1 つの `refs/ndf/lock/backlog` を同じ手順で掛ける（`hold_stocktake`。#6439）
- 版上げ・棚卸しを、ほかのマシンか同じマシンの別のプロセスが進めていて取れなければ `Busy`（待てば解ける）。`ndf supervisor` は
  止まりにせず待ち、外れたかを `release_busy`・`stocktake_busy` で見る（#6648）
- 版上げの質問: MINOR・MAJOR を出すかを人へ問うているマシンが、1 つの `refs/ndf/lock/release-ask` を同じ手順で掛けて周ごとに延ばす
  （`share_release_ask`）。ほかのマシンは `release_asked_by` で見て、自動の PATCH を待たせる（#6874）
- マージの順番: merge の工程の Issue は、同じコミットに押さえ（`turn`。押さえた時刻と変えたファイル）も書き、ほかのマシンの `order` が読む（#6083）
- 進み具合: 工程の境目と `ndf supervisor` の周ごとに、今の工程（`step`）と最後に進んだ時刻（`progressed_at`）を書く。記録はマシンごとにあるので、
  ほかのマシンは「動いているが進んでいない」をここから見分ける（#6127）
- 自分のロックは、マシンの名前でなく計画の識別値（`plan_identity`）で見分ける（`Lock.held_by`。#7877）。止まっている間もその Issue を
  どの計画が進めるかは、ロックでなく受け持ち（`owners`）が示す
- 読む: `git fetch` の 1 回で全部の ref とメッセージを手元の同じ名前へ写して読む

マシンの名前は環境変数 `NDF_MACHINE`、無ければホスト名。人が見て分かるように、Issue に `ndf: running (<マシン>)` のラベルを補助で付ける
（SSOT は ref。ラベルの失敗では止めない）。期限は上限の設定 `run.lock` の秒。

延ばすときの一時の失敗（通信の切れなど。`is_passing_failure`）は、期限が切れるまで間を置いてやり直す（`Held.keep`。#7457）。
期限の中では別のマシンが取り直せないので、待っても二重に流れない。
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

import tenacity
from filelock import FileLock, Timeout

from ndf import identity
from ndf.adapters import git
from ndf.adapters.git_parse import is_passing
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.run import ref_notes

_NS = ref_notes.NAMESPACE
PREFIX = f"refs/{_NS}/lock/"
LIMIT = "run.lock"
# 版上げのロックの番号（Issue の番号は 1 から）と、ref の末尾の名前
RELEASE, RELEASE_NAME = 0, "release"
# 棚卸し（`ndf supervisor` が流す棚卸し）のロックの番号と、ref の末尾の名前（#6439）
STOCKTAKE, STOCKTAKE_NAME = -1, "backlog"
# MINOR・MAJOR を出すかを人へ問うていることを知らせるロックの番号と、ref の末尾の名前（#6874）
RELEASE_ASK, RELEASE_ASK_NAME = -2, "release-ask"
# Issue でないロックの番号 → ref の末尾の名前
_NAMED = {RELEASE: RELEASE_NAME, STOCKTAKE: STOCKTAKE_NAME, RELEASE_ASK: RELEASE_ASK_NAME}
_NUMBERS = {name: number for number, name in _NAMED.items()}
MACHINE_ENV = identity.env_name("machine")
LABEL = f"{_NS}: running"
# 結果 JSON の metrics の、ロックをほかが持っていて始めなかったことのキー（版上げは `release`、棚卸しは `stocktake` の値の中。#6648）
BUSY = "busy"

# 前のオーナーから引き継いだことを Issue の本文に書く見出し
TOOK_OVER = "## ndf run がロックを取り直した"


class LockError(Exception):
    """ロックの保存先を読めない・書けない（取り合いに負けたのでない失敗）。"""


class Busy(LockError):
    """版上げ・棚卸しのロックを、ほかのマシンか同じマシンの別のプロセスが持っていて取れない（待てば解ける。#6648）。
    `holder` はそのときのロック（読めなければ None）。"""

    def __init__(self, detail: str, holder: Optional["Lock"] = None):
        super().__init__(detail)
        self.holder = holder


@dataclass(frozen=True)
class Lock:
    """1 つの Issue（`number` が `RELEASE` なら版上げ、`STOCKTAKE` なら棚卸し）のロック。`sha` は ref が指すコミット、`at`・`expires` は UTC の ISO 8601、`turn` はマージの順番の押さえ（`since`・`files`。無ければ None）。
    `step` は今の工程、`progressed_at` は最後に進んだ時刻（前のバージョンの NDF が書いたロックでは None）。
    `plan` は掛けた計画の識別値（版上げ・棚卸しのロックと、前のバージョンの NDF が書いたロックでは None）。"""

    number: int
    sha: str
    machine: str
    at: str
    expires: str
    turn: Optional[dict[str, Any]] = None
    step: Optional[str] = None
    progressed_at: Optional[str] = None
    plan: Optional[str] = None

    def held_by(self, who: str, plan: Optional[str]) -> bool:
        """マシン `who` の計画 `plan` が掛けたロックか。どちらかの識別値が無ければ、マシンの名前で見分ける。"""
        return self.machine == who if self.plan is None or plan is None else self.plan == plan

    def expired(self, now: datetime) -> bool:
        return now >= instant(self.expires)


@dataclass(frozen=True)
class Got:
    """掛けた結果。`lock` は取れたロック（取れなければ None）、`holder` は取れなかったときのオーナー、`took_over` は取り直した前のロック。"""

    lock: Optional[Lock]
    holder: Optional[Lock] = None
    took_over: Optional[Lock] = None


def machine(env: Mapping[str, str] = os.environ) -> str:
    """このマシンの名前。"""
    return env.get(MACHINE_ENV) or socket.gethostname()


def running_label(who: str) -> str:
    return f"{LABEL} ({who})"


def lock_ref(number: int) -> str:
    return f"{PREFIX}{_NAMED[number] if number in _NAMED else int(number)}"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def instant(text: str) -> datetime:
    """ISO 8601 の時刻。タイムゾーンの無い値は、UTC の時刻と比べられないので `ValueError`。"""
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        raise ValueError(f"タイムゾーンの無い時刻: {text}")
    return at


def _parse_lock(number: int, sha: str, text: str) -> Lock:
    body = text.split("\n", 1)[1] if "\n" in text else "{}"
    try:
        got = json.loads(body)
        instant(str(got["expires"]))
        return Lock(
            number,
            sha,
            str(got["machine"]),
            str(got["at"]),
            str(got["expires"]),
            *(got.get(k) for k in ("turn", "step", "progressed_at", "plan")),
        )
    # 読めないロック（期限の形が違うものも）は期限の切れたものとして扱い、取り直せるようにする
    except (ValueError, KeyError, TypeError, AttributeError):
        return Lock(number, sha, "?", "1970-01-01T00:00:00+00:00", "1970-01-01T00:00:00+00:00")


def _lasting(lock: Lock, now: datetime) -> Lock:
    """`now` から数えた期限を持つロック。"""
    return replace(lock, at=iso(now), expires=iso(now + timedelta(seconds=limits.seconds(LIMIT))))


def iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds")


def _lock_commit(g: git.Git, lock: Lock, parent: Optional[str]) -> Lock:
    """`lock` の中身を書いたコミットを作り、それを指すロックを返す。"""
    body = {k: v for k, v in asdict(lock).items() if k not in ("number", "sha")}
    message = f"{_NS} lock #{lock.number}\n" + json.dumps(body)
    return replace(lock, sha=ref_notes.commit_note(g, message, parent))


def _push(g: git.Git, remote: str, number: int, sha: str, expect: str) -> git.Completed:
    """ロックの ref が `expect`（空なら無いこと）のときだけ `sha`（空なら消す）にする（`ref_notes.push_note`）。"""
    return ref_notes.push_note(g, remote, lock_ref(number), sha, expect)


def _push_lock(g: git.Git, remote: str, number: int, sha: str, expect: str) -> bool:
    """`_push` が通れば True、断られたら False。"""
    return _push(g, remote, number, sha, expect).returncode == 0


def _cannot_write(number: int, done: git.Completed) -> LockError:
    """ref を書けなかったことを、git の出力（権限・衝突・ネットワークの区別）を添えて知らせる。"""
    return LockError(f"{lock_ref(number)} を書けない（{(done.stderr or done.stdout).strip() or f'終了コード {done.returncode}'}）")


def read_locks(g: git.Git, remote: str) -> dict[int, Lock]:
    """リモートのすべての Issue のロック（Issue の番号 → ロック）。期限の切れたものも返す。読めなければ `LockError`。"""
    return {number: found for number, found in _fetch_locks(g, remote).items() if number not in _NAMED}


def _fetch_locks(g: git.Git, remote: str) -> dict[int, Lock]:
    """リモートのすべてのロック。版上げのロックは番号 `RELEASE`、棚卸しのロックは `STOCKTAKE` で返す。"""
    try:
        return _all_in(ref_notes.fetch_notes(g, remote, PREFIX))
    except ref_notes.NoteError as exc:
        raise LockError(f"ロックを読めない: {exc}") from exc


def issue_locks(notes: Mapping[str, ref_notes.Note]) -> dict[int, Lock]:
    """読んだ記録 `notes`（`PREFIX` を除いた名前 → 記録）の、すべての Issue のロック。"""
    return {number: found for number, found in _all_in(notes).items() if number not in _NAMED}


def _all_in(notes: Mapping[str, ref_notes.Note]) -> dict[int, Lock]:
    out: dict[int, Lock] = {}
    for tail, note in notes.items():
        if tail.isdigit() or tail in _NUMBERS:
            number = _NUMBERS[tail] if tail in _NUMBERS else int(tail)
            out[number] = _parse_lock(number, note.sha, note.text)
    return out


class Mark(NamedTuple):
    """ロックを掛けるときに書くもの。`step` は今の工程（`ndf run` は工程の境目で書くので渡さない）、`plan` は計画の識別値。"""

    step: Optional[str] = None
    plan: Optional[str] = None


def take_lock(
    g: git.Git,
    remote: str,
    number: int,
    who: str,
    now: Optional[datetime] = None,
    mark: Mark = Mark(),
) -> Got:
    """Issue にロックを掛ける。自分（マシン `who` の計画 `mark.plan`）のロックなら延ばし、期限の切れた他人のロックは取り直す。取り合いに負けたらオーナーを返す。
    保存先の読み書きの失敗は、上限の設定の回数までやり直す（一時的な失敗で止めない）。"""
    return retrying_store()(_try_lock, g, remote, number, who, now or _utc_now(), mark)


def retrying_store() -> tenacity.Retrying:
    """保存先の読み書きの失敗（`LockError`・`GitError`）を、上限の設定の回数までやり直す。"""
    return tenacity.Retrying(
        retry=tenacity.retry_if_exception_type((LockError, git.GitError)),
        stop=tenacity.stop_after_attempt(int(limits.value(LIMIT, "attempts"))),
        wait=tenacity.wait_fixed(limits.value(LIMIT, "interval")),
        reraise=True,
    )


def read_turns(g: git.Git, remote: str) -> dict[int, Lock]:
    """マージの順番の押さえを持つ、期限の切れていないロック（Issue の番号 → ロック）。読めなければ上限の設定の回数まで読み直す。"""
    found, at = retrying_store()(read_locks, g, remote), _utc_now()
    return {number: held for number, held in found.items() if held.turn is not None and not held.expired(at)}


def _try_lock(g: git.Git, remote: str, number: int, who: str, now: datetime, mark: Mark) -> Got:
    current = _fetch_locks(g, remote).get(number)
    mine = current is not None and current.held_by(who, mark.plan)
    if current is not None and not mine and not current.expired(now):
        return Got(None, holder=current)
    fresh = Lock(number, "", who, "", "", step=mark.step, progressed_at=iso(now), plan=mark.plan)
    new = _lock_commit(g, _lasting(fresh, now), current.sha if mine else None)
    pushed = _push(g, remote, number, new.sha, current.sha if current is not None else "")
    if pushed.returncode == 0:
        return Got(new, took_over=None if current is None or mine else current)
    after = _fetch_locks(g, remote).get(number)
    if after is None or after.held_by(who, mark.plan):
        raise _cannot_write(number, pushed)
    return Got(None, holder=after)


def renew(g: git.Git, remote: str, lock: Lock, now: Optional[datetime] = None) -> Optional[Lock]:
    """ロックの期限を延ばす（`lock` の押さえ・工程・最後に進んだ時刻も書く）。別の計画に取り直されていれば None。同じ計画が先に延ばしていればそのロックを返す。
    保存先に届かない・ref が変わらないのに書けなければ、延びていないので `LockError`（git の出力を添える）。"""
    new = _lock_commit(g, _lasting(lock, now or _utc_now()), lock.sha)
    pushed = _push(g, remote, lock.number, new.sha, lock.sha)
    if pushed.returncode == 0:
        return new
    try:
        after = _fetch_locks(g, remote).get(lock.number)
    except LockError as exc:
        raise LockError(f"{_cannot_write(lock.number, pushed)}（{exc}）") from exc
    if after is not None and after.sha == lock.sha:
        raise _cannot_write(lock.number, pushed)
    if after is not None and after.held_by(lock.machine, lock.plan):  # 同じ計画の別のプロセス（queue と ndf run）が先に延ばした
        return after
    return None


def clear_turn(g: git.Git, remote: str, lock: Lock) -> bool:
    """マージの順番の押さえだけを消す。期限は延ばさない（`ndf run` が動いていないロックに使う。#6127）。書けなければ False。"""
    return _push_lock(g, remote, lock.number, _lock_commit(g, replace(lock, turn=None), lock.sha).sha, lock.sha)


def unlock(g: git.Git, remote: str, lock: Lock) -> bool:
    """自分のロックを外す。ref が別のコミットを指していれば外さない（False）。"""
    return _push_lock(g, remote, lock.number, "", lock.sha)


def running_elsewhere(locks: Mapping[int, Lock], who: str, now: Optional[datetime] = None, plan: Optional[str] = None) -> dict[int, Lock]:
    """マシン `who` の計画 `plan` のほかが流している（期限の切れていない）Issue → そのロック。"""
    now = now or _utc_now()
    return {n: lk for n, lk in locks.items() if not lk.held_by(who, plan) and not lk.expired(now)}


def took_over_text(old: Lock, who: str) -> str:
    """取り直したことを Issue の本文に書くセクション。"""
    return (
        f"{TOOK_OVER}\n\n"
        f"- 前のオーナー: {old.machine}（掛けた時刻 {old.at}・期限 {old.expires}）\n"
        f"- 取り直したマシン: {who}\n"
        f"- 期限が切れたので、前のオーナーのマシンが落ちたものとして続ける。push 済みのブランチがあればそこから続ける\n"
    )


def is_passing_failure(exc: BaseException) -> bool:
    """ロックの読み書きの失敗が、間を置いてやり直せば通りうる一時の失敗か。git の誤りの文で見分ける。"""
    return isinstance(exc, (LockError, git.GitError)) and is_passing(str(exc))


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


@dataclass
class Held:
    """流している Issue のロックと、延ばすための保存先（`ndf run` の Issue ごとの作業が持つ）。"""

    g: git.Git
    remote: str
    lock: Lock
    name: Optional[str] = None  # 人が読む文に書く番号（`flow.Job.name`）。無ければ `#<番号>`
    unmarked: bool = False  # 流しているラベルを、ロックより先に外し終えたか（`after_merge.unmark_running`）

    def lapsed(self) -> bool:
        """最後に延ばしてから上限の設定 `run.lock` の秒が過ぎ、別のマシンが取り直せるようになったか。"""
        return self.lock.expired(_utc_now())

    def keep(
        self,
        step: Optional[str] = None,
        nap: Optional[Callable[[float], None]] = _sleep,
        again: Callable[[BaseException], bool] = is_passing_failure,
    ) -> bool:
        """期限を延ばす。`step` を渡せば、その工程へ今進んだことも書く。別のマシンに取り直されていれば False。
        一時の失敗なら、期限が切れるまで `nap`（秒を渡す）で間を置いて延ばし直す。`nap` が None なら間を置かない。`again` は一時の失敗とみなす規則。
        それでも延ばせないか、一時の失敗でなければ、`LockError` か `GitError`。"""
        moved = {} if step is None else {"step": step, "progressed_at": iso(_utc_now())}
        for _ in range(2):  # 同じマシンの queue が先に延ばしていれば、そのロックへもう一度書く
            got = self._retrying_renew(nap, again)(renew, self.g, self.remote, replace(self.lock, **moved))
            if got is None:
                return False
            self.lock = got
            if replace(got, **moved) == got:
                break
        return True

    def _retrying_renew(self, nap: Optional[Callable[[float], None]], again: Callable[[BaseException], bool]) -> tenacity.Retrying:
        """一時の失敗だけを、期限が切れるまでやり直す。期限が過ぎていても、上限の設定の回数まではやり直す。"""
        attempts = int(limits.value(LIMIT, "attempts"))

        def told(state: tenacity.RetryCallState) -> None:
            if state.attempt_number == attempts:  # すぐには戻らないときに 1 回だけ知らせる
                failed = state.outcome.exception() if state.outcome is not None else None
                what = self.name or lock_ref(self.lock.number)
                print(f"{what} のロックを延ばせないので、期限 {self.lock.expires} までやり直す: {failed}", file=sys.stderr, flush=True)

        return tenacity.Retrying(
            retry=tenacity.retry_if_exception(again),
            stop=lambda state: nap is None or (state.attempt_number >= attempts and self.lapsed()),
            wait=tenacity.wait_exponential(multiplier=limits.value(LIMIT, "interval"), max=limits.value(LIMIT, "max_interval")),
            sleep=nap or _sleep,
            before_sleep=told,
            reraise=True,
        )

    def hold_turn(self, turn: Optional[dict[str, Any]]) -> None:
        """マージの順番の押さえをロックに書く（None なら消す）。期限も延びる。書けなければ `LockError`。"""
        retrying_store()(self._try_turn, turn)

    def _try_turn(self, turn: Optional[dict[str, Any]]) -> None:
        before = self.lock
        got = renew(self.g, self.remote, replace(before, turn=turn))
        if got is None:
            raise LockError(f"{self.name or f'#{before.number}'} のロックを別のマシンが取り直した")
        self.lock = got
        if got.turn != turn:  # 同じマシンの queue が先に延ばした。そのロックへ書き直す
            raise LockError(f"{lock_ref(before.number)} を先に延ばされた")


@contextmanager
def hold_release(repo: Path) -> Iterator[Held]:
    """版上げの間、リポジトリの版上げのロックを持つ。ほかが持っていて取れなければ `Busy` で、版上げを始めない（#6015・#6648）。

    失敗・承認待ちで止まっても外す。続きの位置は GitHub から読むので、どのマシンからでも続けられる。"""
    with _hold_named(repo, RELEASE, "版上げ") as held:
        yield held


@contextmanager
def hold_stocktake(repo: Path) -> Iterator[Held]:
    """棚卸しの間、リポジトリの棚卸しのロックを持つ。ほかが持っていて取れなければ `Busy` で、棚卸しを始めない（#6439・#6648）。

    見直しと大整理は 1 つのセッションだけが行う決まり（Skill `backlog-refinement` の並列のセッション）を、マシンをまたいで守る。"""
    with _hold_named(repo, STOCKTAKE, "棚卸し") as held:
        yield held


def release_busy(repo: Path) -> bool:
    """版上げのロックを、ほかのマシンか同じマシンの別のプロセスが持っているか（#6648）。読めなければ `LockError`。"""
    return _named_busy(repo, RELEASE)


def stocktake_busy(repo: Path) -> bool:
    """棚卸しのロックを、ほかのマシンか同じマシンの別のプロセスが持っているか（#6648）。読めなければ `LockError`。"""
    return _named_busy(repo, STOCKTAKE)


def share_release_ask(repo: Path) -> None:
    """MINOR・MAJOR を出すかを人へ問うていることを、ほかのマシンへ知らせる（周ごとに呼んで延ばす。#6874）。

    質問が終わっても外さず、延ばすのをやめて期限で外れるのに任せる。ほかのマシンが先に問うていれば、何もしない。"""
    main, remote = git.Git(repo).main_and_remote()
    take_lock(git.Git(main), remote, RELEASE_ASK, machine())


def release_asked_by(repo: Path) -> Optional[str]:
    """MINOR・MAJOR を出すかを人へ問うている、ほかのマシンの名前（#6874）。無ければ None、読めなければ `LockError`。"""
    main, remote = git.Git(repo).main_and_remote()
    held = running_elsewhere(retrying_store()(_fetch_locks, git.Git(main), remote), machine()).get(RELEASE_ASK)
    return None if held is None else held.machine


def _local_lock(main: Path, number: int) -> FileLock:
    """Issue でないロック `number` の、手元の排他ファイル。"""
    return FileLock(str(places.prepare_locks(main) / f"ndf-run-{_NAMED[number]}.lock"), timeout=0)


def _named_busy(repo: Path, number: int) -> bool:
    """手元の排他ファイルが取れないか、期限の切れていないリモートのロックがあれば真。"""
    main, remote = git.Git(repo).main_and_remote()
    local = _local_lock(main, number)
    try:
        local.acquire()
    except Timeout:  # noqa: NDF401 ファイル: 排他ファイルを取れなければ、別のプロセスが持っている
        return True
    local.release()
    held = retrying_store()(_fetch_locks, git.Git(main), remote).get(number)
    return held is not None and not held.expired(_utc_now())


def _remote_holder(g: git.Git, remote: str, number: int) -> Optional[Lock]:
    """今のリモートのロック `number`。読めなければ None（断る理由に添えるだけなので止めない）。"""
    try:
        return _fetch_locks(g, remote).get(number)
    except (LockError, git.GitError):  # noqa: NDF401 外部コマンド: オーナーを添えられないだけで、断ることは変わらない
        return None


@contextmanager
def _hold_named(repo: Path, number: int, what: str) -> Iterator[Held]:
    """Issue でないロック `number`（作業の名前 `what`）を持つ。ほかが持っていて取れなければ `Busy`、保存先の失敗は `LockError`。

    マシンの名前で見分けるロックは同じマシンの 2 本目を断らないので、手元の排他ファイルも持つ。終われば外す。"""
    main, remote = git.Git(repo).main_and_remote()
    main_git = git.Git(main)
    local = _local_lock(main, number)
    try:
        local.acquire()
    except Timeout as exc:
        raise Busy(f"このマシンの別のプロセスが{what}を進めている", _remote_holder(main_git, remote, number)) from exc
    try:
        got = take_lock(main_git, remote, number, machine())
        if got.lock is None:
            holder = got.holder
            raise Busy(
                f"他のマシン {holder.machine} が{what}を進めている（ロックの期限 {holder.expires}）"
                if holder
                else f"他のマシンが{what}を進めている",
                holder,
            )
        held = Held(main_git, remote, got.lock)
        try:
            yield held
        finally:
            try:
                unlock(held.g, held.remote, held.lock)
            except git.GitError as exc:
                print(f"{what}のロックを外せない（期限で外れる）: {exc}", file=sys.stderr, flush=True)
    finally:
        local.release()
