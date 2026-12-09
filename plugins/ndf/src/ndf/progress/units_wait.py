"""`ndf progress wait` が読む、工程「実装」の単位の今と、止まった単位の再開のリクエスト（#5230）。

単位の今は、単位を流す処理（`units_flow`・`units_invoke`）が書く回の記録から読む（新しい記録は書かない）。

| 状態 | 読む記録 |
| --- | --- |
| `stopped`（conductor へ戻した） | 今の `run.json` の回の結果のバックアップが `stopped` で、その回の最後の選択の記録（`route_chosen`）が conductor へ向く。止まった時刻は選択の記録のファイルの更新時刻（秒より細かい） |
| `running` | 子のプロセスの記録（`steps/<ステップ>.pid.json`）が残り、その子のプロセスの組が動いているステップがある（`plan_steps.running_steps`） |
| `idle` | どちらでもない（ステップの間か、回が終わった） |

止まった回を同じ保存先で打ち直すと `run.json` のキーが変わり、前の結果は今の回のものでなくなるので、止まりとして読まない。
単位の保存先の下の、衝突を解く手順の保存先（`<単位>/base-sync/<番号>`）は別の単位にせず、元の単位の今に含める。

止まった単位の再開（`ndf progress resume`）は、リクエスト（`resume_request`）を書くだけである。リクエストを受けるのは動いている
工程の単位を流す処理（`units_flow.flow`。`Requests.take` を `Ops.resumed` に渡す）で、空いた並列のスロットで、単位の起動の経路
（`units_invoke._start_unit`。単位の範囲の指示と環境変数を組み直す）から止まったステップの続きを流す。工程の外で単位のプランを
打たないので、単位の起動の環境が欠けず、結果は工程のマージと後の単位の起動に入る。

再開のコマンドとリクエストは、止まりの時刻（`--stopped-at`。回の記録の更新時刻で、回か実行が変われば変わる）で 1 つの止まりに
結び付ける。打ち直した古いコマンドは、同じ単位の後の止まりを再開しない（書く側も受ける側も、今の止まりと照らす）。

リクエストは、単位を流す処理の起動ごとの ID（`LAUNCH_FILE`）でも、その起動に結び付け、起動ごとの専用の保存先
（`<単位の根>/resume-requests/<起動の ID>/`）へ、`resume` の呼び出しごとに別の名前で書く（同じ単位へ重ねて打った `resume` の一方が
断っても、もう一方のリクエストを消さない）。起動の ID が残るのは、単位を流す処理がリクエストを受け付けている間だけである。
単位を流す処理は、頼んだ止まりが単位の今の止まりと合うリクエストだけを、起動の保存先の下の受領の記録の保存先（`taken/`）へ
同じ名前で移す。合わないリクエストは移さずに消す。受け付け中の読み取りは、移した受領の記録を並べない。

| 時点 | 単位を流す処理 | `resume` |
| --- | --- | --- |
| ステップを始める | 目印を書き直す前に、前の起動の ID を消す（`mark_current`） | 起動の ID が無いので受けない |
| 受け付けを始める（`Requests.open`） | 前の起動の保存先のリクエストと受領の記録を消し、自分の ID を書く。前の起動が受けたリクエストは、この起動が止まった単位をすべて始めることで果たす | 書いた後に目印と起動の ID を読み直し、書く前と違えば自分のリクエストだけを取り消して受けない |
| 待つものが無くなった（`Requests.suspend`） | ID を消してから、残ったリクエストを 1 回だけ読む（`units_flow._Flow.last_call`）。始め直した単位があれば ID を書き直す（`Requests.reopen`） | ID が消えた後に読み直せば自分のリクエストを取り消す。取り消す前に受領の記録へ移っていれば、最後の読み取りが受けたので受けたと返す。どちらも後始末で消えていれば、受けたかを確かめられないと返す |
| 受け付けを終える（`Requests.close`） | 自分の保存先のリクエストと、この起動が移した名前の受領の記録を消す。利用上限などで単位を始め直さなくなった後は、受けたまま読まなかったリクエストを残し、次の起動へ引き継ぐ | — |

工程が強制終了して `close` を通らなかったときも、前の起動の保存先は次の起動の `open` が消す（単位の実行の履歴は読まない）。

記録を消すときは、保存先をリンクをたどらずに開いた記述子から、名前を指定して消す（`_remove_records`）。ほかの利用者が名前を
差し替えられる保存先では消さない（工程の外のファイルを、工程を流す利用者の権限で消さない）。リクエストの保存先は、単位の根の
記述子から 1 要素ずつリンクをたどらずに開き、開いた保存先ごとに、ほかの利用者が差し替えられないことを確かめる。消すのは、名前が
起動の ID とリクエストの形（`LAUNCH_RE`・`REQUEST_RE`）に合い、中身の起動・呼び出し・単位が保存先と名前に合う記録（`_own_record`）
だけである。形や中身の違うファイル（利用者が置いたファイルや、リクエストのコピー）は残す。`resume` も同じ保存先を、リンクを
たどらずに開いて書く（`write_resume_request`。読む側が拒むリンクの先へ書いて、受けたと返さない）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import socket
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import process_group
from ndf.contracts import internal, limits, result, routing, worker_paths
from ndf.core.plan import cli as plan_cli
from ndf.core.plan import queue_decide
from ndf.core.plan import records as plan_records
from ndf.core.plan import runner as plan_runner
from ndf.core.plan import steps as plan_steps
from ndf.core.plan.transition_decide import USAGE_LIMIT
from ndf.progress import issue_values, plan_runs, units_flow

# 単位の根の、止まった単位の再開のリクエストの保存先（その下に起動ごとの保存先を置く。`ndf progress resume` が書き、動いている
# 工程の `units_flow.flow` が消費する）
RESUME_DIR = "resume-requests"
# 単位の根の、工程が再開のリクエストを読まなくなった目印（利用上限か作業場所への反映の停止。工程の起動ごとに消す）
HALT_FILE = "resume-halted"
# 作業の保存先の、今のステップの保存先を指す目印（`mark_current`）
CURRENT_FILE = "units-current"
# 単位の根の、単位を流す処理の起動の ID（`mark_current` が消し、`Requests.open` が書き、`Requests.close` が消し、`resume` がリクエストに添える）
LAUNCH_FILE = "resume-launch"
# `ndf progress` の名前（`run_failed.TOOL` と同じ求め方。run_failed を読むと読み込みが循環する）
TOOL = __package__.rpartition(".")[2]


def resume_request(units_root: Path, launch: str, branch: str, call: Optional[str] = None) -> Path:
    """単位の根 `units_root` の、起動 `launch` への単位 `branch` の再開のリクエストのファイル。起動ごとの保存先に、単位の道から
    決めた接頭辞と、`resume` の呼び出しごとの ID `call`（省けば新しく作る）を並べた名前で置く。起動ごとに分け、前の起動の後始末が
    後の起動のリクエストを消さない。呼び出しごとに分け、断った `resume` がほかの呼び出しのリクエストを消さない。"""
    return units_root / RESUME_DIR / launch / f"{_branch_key(branch)}.{call if call is not None else uuid.uuid4().hex}.json"


def _branch_key(branch: str) -> str:
    return hashlib.sha256(branch.encode()).hexdigest()[:16]


# 起動の ID（`uuid.uuid4().hex`）と、リクエストのファイルの名前（`resume_request`）の形。この形の名前だけを読み、消す
# （保存先に利用者が置いたファイルや、形の違う名前をパスの要素に使わない・消さない）。消すのは、中身の起動・呼び出し・単位が
# 名前と保存先に合うもの（`_is_own_record`）だけである。単位を流す処理が受け取ったリクエストは、起動の保存先の下の受領の記録の保存先
# （`TAKEN_DIR`）へ同じ名前で移す（`Requests.take` が移し、受け付けを終えるときに消す。受け付け中の読み取りは移したものを並べない）
REQUEST_SUFFIX, TAKEN_DIR = "json", "taken"
LAUNCH_RE = re.compile(r"[0-9a-f]{32}\Z")
REQUEST_RE = re.compile(r"(?P<key>[0-9a-f]{16})\.(?P<call>[0-9a-f]{32})\.json\Z")


def _remove_records(directory: Path, names: Iterable[str]) -> None:
    """保存先 `directory` の直下の記録 `names` を消す。保存先は信頼できる祖先のリンクだけを解いて 1 回だけ開き、その記述子から
    名前で消す（途中の要素を差し替えたリンクの先を消さない）。保存先が無い、ほかの利用者が名前を差し替えられる、記録がリンクか
    通常のファイルでないときは消さない（工程の外のファイルを、工程を流す利用者の権限で消さない）。"""
    try:
        with worker_paths.open_resolved(directory) as wd:
            worker_paths.check_unshared(wd)
            _remove_names(wd, names)
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 無いか確かめられない保存先の記録は消さずに残す
        return


def _remove_names(wd: worker_paths.WorkDir, names: Iterable[str]) -> None:
    for name in names:
        _remove_name(wd, name)


def _remove_name(wd: worker_paths.WorkDir, name: str) -> bool:
    """`wd` の直下の記録 `name` を消す。この呼び出しが消したら真（無い・確かめた後に消えた・リンクか通常のファイルでないときは偽）。"""
    try:
        return worker_paths.remove_file(wd, name) == "removed"
    except FileNotFoundError:  # noqa: NDF401 ファイル: 確かめた後にほかの手が移した・消した名前は、この呼び出しが消していない
        return False
    except worker_paths.EntryError:  # noqa: NDF401 ファイル: リンクか通常のファイルでない記録は消さずに残す
        return False


def _names_in(wd: worker_paths.WorkDir) -> list[str]:
    """開いた保存先 `wd` の直下の名前。`O_PATH` の記述子は一覧を読めないので、`.` を読み取りで開き直す（名前を解き直さない）。"""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        return os.listdir(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def _requests_dir(units_root: Path) -> Iterator[worker_paths.WorkDir]:
    """単位の根 `units_root` の再開のリクエストの保存先を、根の記述子からリンクをたどらずに開く（保存先がリンクなら
    `EntryUnsafe`、無ければ `FileNotFoundError`）。確かめは呼ぶ側が、最も深く開いた保存先に `check_unshared` で行う（祖先も確かめる）。"""
    with worker_paths.open_resolved(units_root) as root, worker_paths.open_existing_subdir(root, RESUME_DIR) as top:
        yield top


@contextlib.contextmanager
def _launch_dir(units_root: Path, launch: str) -> Iterator[worker_paths.WorkDir]:
    """起動 `launch` のリクエストの保存先を、`_requests_dir` の記述子からリンクをたどらずに開き、その保存先と祖先の名前を
    ほかの利用者が差し替えられないことを確かめる（差し替えられれば `EntryUnsafe`）。"""
    with _requests_dir(units_root) as top, worker_paths.open_existing_subdir(top, launch) as wd:
        worker_paths.check_unshared(wd)
        yield wd


@contextlib.contextmanager
def _taken_dir(wd: worker_paths.WorkDir) -> Iterator[worker_paths.WorkDir]:
    """確かめた起動の保存先 `wd` の、受領の記録の保存先（リンクをたどらずに開き、ほかの利用者が差し替えられないことを確かめる）。"""
    with worker_paths.open_existing_subdir(wd, TAKEN_DIR) as taken:
        worker_paths.check_unshared(taken)
        yield taken


def write_resume_request(units_root: Path, launch: str, name: str, text: str) -> None:
    """起動 `launch` へのリクエスト `name` を、読む側（`_launch_dir`）と同じ保存先へ書く。単位の根は読む側と同じく信頼できる祖先の
    リンクだけを解いて開き、その下の保存先はリンクをたどらずに開く（無ければ作る）。リンクや、ほかの利用者が差し替えられる保存先
    なら `EntryUnsafe` で書かない（読めない場所へ書いて受けたと返さない）。保存先を作る前に、その親を確かめる（ほかの利用者が
    差し替えられる場所に、`resume` を打った利用者の権限で保存先を作らない）。"""
    with contextlib.ExitStack() as stack:
        wd = stack.enter_context(worker_paths.open_resolved(units_root))
        for part in (RESUME_DIR, launch):
            # 子を作る前に、親とその祖先の名前をほかの利用者が差し替えられないことを確かめる（差し替えられる場所に作らない）
            worker_paths.check_unshared(wd)
            wd = stack.enter_context(worker_paths.open_subdir(wd, part, create=True))
        worker_paths.check_unshared(wd)
        worker_paths.write_file(wd, name, text, private=True)


def _own_record(wd: worker_paths.WorkDir, name: str, launch: str) -> Optional[dict[str, Any]]:
    """`wd` の記録 `name` が、起動 `launch` へ `resume` が書いたリクエスト（か、その受領の記録）なら、その中身。呼んだ利用者が持ち、
    中身の起動・呼び出しの ID・単位が、保存先と名前に合うものだけを返す（同じ形の名前で利用者が置いたファイルを読まない・消さない）。
    読めない・書きかけ・合わなければ None。"""
    m = REQUEST_RE.match(name)
    if m is None:
        return None
    try:
        raw = worker_paths.read_file(wd, name, owned=True)
        got = json.loads(raw) if raw is not None else None
    except (OSError, ValueError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 読めない・書きかけの記録は工程が作ったと確かめられない
        return None
    if not isinstance(got, dict) or got.get("launch") != launch or got.get("call") != m["call"]:
        return None
    branch = got.get("branch")
    return got if isinstance(branch, str) and _branch_key(branch) == m["key"] else None


def _is_own_record(wd: worker_paths.WorkDir, name: str, launch: str) -> bool:
    return _own_record(wd, name, launch) is not None


def _remove_ours(wd: worker_paths.WorkDir, launch: str) -> None:
    """`wd` の直下の、起動 `launch` のリクエストと受領の記録（`_is_own_record`）を消す。"""
    _remove_names(wd, [n for n in _names_in(wd) if _is_own_record(wd, n, launch)])


def _remove_launch_dirs(units_root: Path, launches: Optional[Iterable[str]] = None, taken: Optional[Collection[str]] = None) -> None:
    """単位の根 `units_root` の、起動 `launches`（省けば保存先にあるすべての起動）のリクエストの保存先を、中のリクエストごと消す。
    名前が起動の ID の形（`LAUNCH_RE`）の保存先の、工程が作ったリクエストと受領の記録（`_is_own_record`）だけを、確かめた保存先の記述子の
    下で、リンクをたどらずに消す。`taken`（この起動が受領の記録へ移した名前）を渡せば、受領の記録はその名前だけを消す（同じ名前と
    中身で置かれたコピーを消さない）。ほかの名前は残し、残した名前のある起動の保存先も残す。"""
    try:
        with _requests_dir(units_root) as top:
            worker_paths.check_unshared(top)
            names = _names_in(top) if launches is None else list(launches)
            _remove_launches(top, [n for n in names if LAUNCH_RE.match(n)], taken)
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 無いか確かめられない保存先は消さずに残す
        return


def _remove_launches(top: worker_paths.WorkDir, launches: Iterable[str], taken: Optional[Collection[str]]) -> None:
    for launch in launches:
        _remove_launch_dir(top, launch, taken)


def _remove_launch_dir(top: worker_paths.WorkDir, launch: str, taken: Optional[Collection[str]]) -> None:
    try:
        with worker_paths.open_existing_subdir(top, launch) as wd:
            worker_paths.check_unshared(wd)
            _remove_ours(wd, launch)
            _remove_taken_dir(wd, launch, taken)
        os.rmdir(launch, dir_fd=top.fd)  # `rmdir` はリンクをたどらない。中にほかの名前が残れば消さない
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: リンク・ディレクトリでない・空でない保存先は残す
        return


def _remove_taken_dir(wd: worker_paths.WorkDir, launch: str, moved: Optional[Collection[str]]) -> None:
    try:
        with _taken_dir(wd) as taken:
            if moved is None:
                _remove_ours(taken, launch)
            else:
                _remove_names(taken, [n for n in moved if _is_own_record(taken, n, launch)])
        os.rmdir(TAKEN_DIR, dir_fd=wd.fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 受け取ったリクエストが無い起動には受領の記録の保存先が無い
        return


def _has_receipt(wd: worker_paths.WorkDir, name: str) -> bool:
    """確かめた起動の保存先 `wd` に、リクエスト `name` の受領の記録があるか。"""
    try:
        with _taken_dir(wd) as taken:
            return worker_paths.entry_state(taken, name) is not None
    except FileNotFoundError:  # noqa: NDF401 ファイル: 受領の記録の保存先が無ければ、受け取っていない
        return False


def _retract(units_root: Path, launch: str, name: str) -> Optional[bool]:
    """`resume` が書いたリクエスト `name` を取り消す。取り消したら真、取り消す前に単位を流す処理が受け取っていれば（受領の記録が
    ある）偽。リクエストも受領の記録も無いか確かめられなければ None（受け付けを終えた後始末か、次の起動の後始末が消した。
    呼ぶ側が単位の今で確かめる）。名前を確かめた直後に受領の記録へ移されたときも、受領の記録を確かめる。"""
    try:
        with _launch_dir(units_root, launch) as wd:
            if _remove_name(wd, name):
                return True
            return False if _has_receipt(wd, name) else None
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 確かめられない保存先は、呼ぶ側が単位の今で確かめる
        return None


def wall() -> float:
    """経過の秒を測る時刻（epoch 秒。テストが差し替える）。"""
    return time.time()


class RoundNow(NamedTuple):
    """回の保存先 1 つの今。`since` は今のステップを始めた（止まった）時刻の epoch 秒で、分からなければ None。
    `cause`・`gaps` は conductor へ戻した回の、プランの結果の停止理由と欠け。"""

    state: str
    step: Optional[str]
    since: Optional[float]
    cause: Optional[dict[str, Any]] = None
    gaps: Optional[list[Any]] = None


IDLE = RoundNow("idle", None, None)


class UnitNow(NamedTuple):
    """単位 1 つの今（`branch` は単位の保存先の、単位の根からの道。`round`・`pr` は単位の最新の回）。"""

    branch: str
    round: int
    pr: Optional[int]
    now: RoundNow

    @property
    def state(self) -> str:
        return self.now.state

    @property
    def since(self) -> Optional[float]:
        return self.now.since

    def item(self, at: float) -> dict[str, Any]:
        """結果 JSON の項目（`elapsed` は時刻 `at` までの秒）。止まった単位だけ `cause` を持つ。"""
        row: dict[str, Any] = {"kind": "unit", "branch": self.branch, "round": self.round, "pr": self.pr, "state": self.state}
        row["step"] = self.now.step
        row["elapsed"] = round(at - self.since, 1) if self.since is not None else None
        if self.now.cause is not None:
            row["cause"] = self.now.cause
        return row


def _stopped_at(round_dir: Path, done: Optional[dict[str, Any]]) -> Optional[float]:
    """今の回が conductor へ戻して止まったなら、止まった時刻（選択の記録のファイルの更新時刻の epoch 秒）。"""
    if done is None or units_flow.stopped_step(done) is None:
        return None
    routes = plan_records.recorded_choices(round_dir)
    last = routes[-1] if routes else {}
    if last.get("to") != routing.CONDUCTOR or last.get("run_id") != done.get("run_id"):
        return None
    try:
        return (round_dir / plan_records.PROGRESS_FILE).stat().st_mtime
    except OSError:  # noqa: NDF401 ファイル: 読んだ直後に消えた記録は、止まりの時刻を持たないとみなす
        return None


def round_now(round_dir: Path) -> Optional[RoundNow]:
    """回の保存先 `round_dir` の今。結果を読めなければ（新しいバージョンの結果）None。"""
    try:
        _, done = plan_runs.previous(round_dir)
    except internal.InternalError:  # noqa: NDF401 ファイル: 新しいバージョンの結果は読まず、待ちの判断に使わない
        return None
    at = _stopped_at(round_dir, done)
    if done is not None and at is not None:
        cause = done["cause"] if isinstance(done.get("cause"), dict) else None
        gaps = done["gaps"] if isinstance(done.get("gaps"), list) else None
        return RoundNow("stopped", units_flow.stopped_step(done), at, cause, gaps)
    running = plan_steps.running_steps(round_dir)
    if running:
        step = max(running, key=lambda k: running[k])
        return RoundNow("running", step, running[step])
    return IDLE


def _sync_is_newer(sync: RoundNow, own: RoundNow) -> bool:
    """衝突を解く手順の今 `sync` が、単位の回の今 `own` より新しいか（動いているか止まった方を、時刻の新しい順に採る）。"""
    if sync.state == IDLE.state:
        return False
    if own.state == IDLE.state or own.since is None:
        return True
    return sync.since is not None and sync.since > own.since


def unit_dirs(units_root: Path) -> list[Path]:
    """単位の根 `units_root` の下の単位の保存先（道の順）。`run.json` を持つ番号のディレクトリを子に持つものを単位とし、
    その下（回の中身・衝突を解く手順の保存先）へは降りない。最初の回より先に衝突を解く手順だけが走った単位は、その手順の
    保存先（`<単位>/base-sync`）でなく元の単位を返す。"""
    found = set()
    for top, dirs, _ in os.walk(units_root):
        here = Path(top)
        if any(d.isdigit() and (here / d / plan_runner.RUN_FILE).is_file() for d in dirs):
            found.add(here.parent if here.name == queue_decide.BASE_SYNC and here != units_root else here)
            dirs.clear()
        else:
            dirs.sort()
    return sorted(found)


def _signature(round_dir: Path) -> tuple[Optional[int], ...]:
    """回の今を読む記録の更新時刻（ns）の組。同じなら前に読んだ今をそのまま使う。"""
    names = ("", plan_runner.RUN_FILE, plan_runner.RESULTS_DIR, plan_records.PROGRESS_FILE, plan_steps.STEPS_DIR, units_flow.PR_NUMBER_FILE)
    got = []
    for name in names:
        try:
            got.append((round_dir / name).stat().st_mtime_ns)
        except OSError:  # まだ無い記録は、無いことを組に入れる
            got.append(None)
    return tuple(got)


class UnitsReader:
    """1 つの工程のステップの単位の根 `units_root` を、`ndf progress wait` の待ちの間に繰り返し読む。記録が変わらない回は
    読み直さない（待ちの読み取りごとに、止まった回の記録を先頭から読み直さない）。"""

    def __init__(self, units_root: Path) -> None:
        self.units_root = units_root
        self._seen: dict[Path, tuple[tuple[Optional[int], ...], Optional[RoundNow], Optional[int]]] = {}

    def _round(self, round_dir: Path) -> tuple[Optional[RoundNow], Optional[int]]:
        sig = _signature(round_dir)
        held = self._seen.get(round_dir)
        if held is not None and held[0] == sig and (held[1] is None or held[1].state != "running"):
            # 動いている回は、記録が変わらなくても子のプロセスが終わりうるので読み直す（`plan_steps.running_steps`）
            return held[1], held[2]
        got = (round_now(round_dir), units_flow.round_pr(round_dir))
        self._seen[round_dir] = (sig, *got)
        return got

    def unit(self, unit_dir: Path) -> Optional[UnitNow]:
        """単位の保存先 `unit_dir` の今。最新の回と、衝突を解く手順の最新の回のうち新しい方の今を採る。回を読めなければ None。
        最初の回より先に衝突を解く手順だけが走った単位は、その手順の今を採り、回の番号を 0 にする。"""
        round_dir = units_flow.latest_round(unit_dir)
        sync_dir = units_flow.latest_round(unit_dir / queue_decide.BASE_SYNC)
        sync = self._round(sync_dir)[0] if sync_dir is not None else None
        branch = unit_dir.relative_to(self.units_root).as_posix()
        if round_dir is None:
            return UnitNow(branch, 0, None, sync) if sync is not None else None
        own, pr = self._round(round_dir)
        if own is None:
            return None
        now = sync if sync is not None and _sync_is_newer(sync, own) else own
        return UnitNow(branch, int(round_dir.name), pr, now)

    def __call__(self) -> list[UnitNow]:
        """単位の根の下の、単位の今（道の順）。"""
        return [u for u in (self.unit(d) for d in unit_dirs(self.units_root)) if u is not None]


class WaitFor(NamedTuple):
    """`ndf progress wait` の待ち方。`seconds` は待つ秒数の上限、`after` は返す単位の止まりの下限の時刻（epoch 秒。`--after`）、`cwd` は打った場所。"""

    seconds: float
    after: Optional[float] = None
    cwd: Optional[Path] = None


def _after_args(after: Optional[float]) -> tuple[str, ...]:
    # 丸めると、返した止まりの時刻より小さくなり、同じ止まりをもう一度返す。`repr` は float を丸めずに書く
    return () if after is None else ("--after", repr(float(after)))


def working_report(machine_id: str) -> dict[str, Any]:
    """流す作業が動いていて、何も流さないときの結果。終わりは `wait` で待つ。"""
    summary = f"ステートマシン {machine_id} を流す作業が動いている。終わりは wait で待つ"
    return result.result(TOOL, result.OK, summary, metrics={"machine_id": machine_id}, next=wait_command(machine_id, None))


def wait_command(machine_id: str, after: Optional[float]) -> dict[str, Any]:
    """`ndf progress wait` を打ち直すコマンド。`after` があれば、その時刻より後の単位の止まりだけを返す（`--after`）。"""
    return result.command(TOOL, "wait", machine_id, *_after_args(after))


def unit_resume_command(machine_id: str, unit: UnitNow, after: Optional[float]) -> dict[str, Any]:
    """止まった単位 `unit` の再開を、動いている工程へ渡すコマンド（`ndf progress resume`）。その止まりの時刻を `--stopped-at` で
    渡し、ほかの止まりを再開しない。`after` は続けて打つ `wait` へ運ぶ。"""
    assert unit.since is not None, "止まった単位は止まりの時刻を持つ（`round_now`）"
    return result.command(TOOL, "resume", machine_id, "--unit", unit.branch, "--stopped-at", repr(unit.since), *_after_args(after))


def unit_rows(units: Sequence[UnitNow], machine_id: str, after: Optional[float], new: Collection[str] = ()) -> list[dict[str, Any]]:
    """単位の、結果 JSON の項目。conductor へ戻した単位は、再開のコマンド（`next`）を持つ。`new` の単位（この `wait` が新たに
    見つけた止まり）は `new_stop: true` を持つ。"""
    at = wall()
    rows = []
    for u in units:
        row = u.item(at)
        if u.state == "stopped":
            row["new_stop"] = u.branch in new
            row["next"] = unit_resume_command(machine_id, u, after)
        rows.append(row)
    return rows


def mark_current(work_root: Path, step_dir: Path) -> None:
    """工程を流す作業がステップを始めるときに、そのステップの保存先 `step_dir` と、書いた作業（プロセスの組とホスト）を、作業の
    保存先 `work_root` の目印に書く。`wait` と `resume` は DB を読まずに、この目印から今のステップの単位の根を決める。"""
    # 目印を書き直す前に、そのステップの前の起動の ID を消す（新しい作業が受け付けを始めるまで、`resume` が前の起動の ID と
    # 新しい目印を組み合わせて受けない）
    _remove_records(step_dir / issue_values.UNITS_DIR, (LAUNCH_FILE,))
    record = {"step": step_dir.relative_to(work_root).as_posix(), "pgid": os.getpgrp(), "host": socket.gethostname()}
    # 既存の名前を開いてたどらず、新しい inode を公開する（共有の保存先でも、置かれたリンクの先を書き換えない）
    with worker_paths.open_or_create(work_root) as wd:
        worker_paths.write_file(wd, CURRENT_FILE, json.dumps(record) + "\n", private=True)


class Marker(NamedTuple):
    """目印（`mark_current`）の中身。`root` は今のステップの単位の根、`pgid`・`host` は目印を書いた作業。"""

    root: Path
    pgid: int
    host: Any


def current_marker(work_root: Path) -> Optional[Marker]:
    """作業の保存先 `work_root` の目印（`mark_current`）。ステップをまだ始めていないか、目印を書いた作業がこのホストでもう
    動いていなければ（次の作業の起動の間に残った前の目印）None。別のホストの作業は確かめられないので使う。"""
    try:
        record = json.loads((work_root / CURRENT_FILE).read_text(encoding="utf-8"))
        step, pgid, host = record["step"], record["pgid"], record["host"]
    except (OSError, ValueError, TypeError, KeyError):  # noqa: NDF401 ファイル: 目印が無い・書きかけなら、ステップをまだ始めていない
        return None
    if not isinstance(step, str) or not step or not isinstance(pgid, int):
        return None
    if host == socket.gethostname() and not process_group.group_alive(pgid):
        return None
    return Marker(work_root / step / issue_values.UNITS_DIR, pgid, host)


def current_root(work_root: Path) -> Optional[Path]:
    """作業の保存先 `work_root` の目印（`current_marker`）が指す、今のステップの単位の根（使えなければ None）。"""
    marker = current_marker(work_root)
    return marker.root if marker is not None else None


class UnitsWatch:
    """`ndf progress wait` の 1 回の待ちの間の、単位の見張り。単位の根は読み取りごとに `root_of()`（`current_root`。ファイルを
    1 つ読むだけで DB は読まない）で決め直し、待つ間に工程かステップ（世代）が変われば、新しい根の読み手に替える（先の工程から
    待ち始めても、実装の工程の単位を読む）。`after`（epoch 秒）より後に conductor へ戻した単位だけを返す。"""

    def __init__(self, root_of: Callable[[], Optional[Path]], after: float) -> None:
        self._root_of, self.after = root_of, after
        self._reader: Optional[UnitsReader] = None
        self.units: list[UnitNow] = []

    def poll(self) -> list[UnitNow]:
        """単位を読み直し、`after` より後に conductor へ戻した単位（戻した順）を返す。読んだ単位は `units` に残る。"""
        root = self._root_of()
        if root is None:
            self._reader = None
        elif self._reader is None or self._reader.units_root != root:
            self._reader = UnitsReader(root)
        self.units = self._reader() if self._reader is not None else []
        return back_to_conductor(self.units, self.after)


def back_to_conductor(units: Sequence[UnitNow], after: float) -> list[UnitNow]:
    """時刻 `after`（epoch 秒）より後に conductor へ戻した単位（戻した順）。それより前の止まりは、前の作業のものか、前の待ちが
    返したものとして数えない。"""
    hits = [(u.since, u) for u in units if u.state == "stopped" and u.since is not None and u.since > after]
    return [u for _, u in sorted(hits, key=lambda h: h[0])]


def returned_report(machine_id: str, units: Sequence[UnitNow], back: Sequence[UnitNow]) -> dict[str, Any]:
    """単位が conductor へ戻した `wait` の結果。種類は最初に戻した単位の停止理由。`next` は返した止まりより後の止まりだけを返す
    `wait` で、止まった単位の項目の `next` は、その単位を動いている工程で続ける再開のコマンドである。"""
    first, after = back[0], back[-1].since
    cause = first.now.cause
    kind = str(cause["kind"]) if cause is not None and "kind" in cause else "unknown"
    why = f"（{cause['detail']}）" if cause is not None and "detail" in cause else ""
    pr = f"、PR #{first.pr}" if first.pr is not None else ""
    detail = f"単位 {first.branch}（回 {first.round}{pr}）がステップ {first.now.step} で conductor へ戻した{why}"
    others = [u.branch for u in units if u.state == "running"]
    if others:
        detail += f"。ほかの単位はまだ動いている: {'、'.join(others)}"
    extra: dict[str, Any] = {}
    if kind == "incomplete":
        # 欠けの停止は欠けを持つ（結果のコントラクト）。単位の結果の欠けを運び、無ければ止まったステップを欠けにする
        extra["gaps"] = first.now.gaps if first.now.gaps else [{"kind": "step", "name": first.now.step, "reason": detail}]
    items = unit_rows(units, machine_id, after, {u.branch for u in back})
    return result.stopped(
        TOOL, kind, detail, items=items, metrics={"machine_id": machine_id}, next=wait_command(machine_id, after), **extra
    )


def add_arguments(sub: Any) -> None:
    """`ndf progress` の `wait` の `--after` と、`resume` の引数。"""
    help_after = "この時刻（epoch 秒）より後に conductor へ戻した単位だけを返す（単位の止まりを返した wait の next が渡す）"
    sub.choices["wait"].add_argument("--after", type=float, help=help_after)
    r = sub.add_parser("resume", help="conductor へ戻して止まった単位の再開を、動いている工程へ渡す")
    r.add_argument("machine_id")
    r.add_argument("--unit", required=True, help="止まった単位（wait の結果の単位の項目の branch）")
    help_stop = "再開する止まりの時刻（epoch 秒。wait の結果の単位の項目の next が渡す）。単位の今の止まりと違えば再開しない"
    r.add_argument("--stopped-at", type=float, required=True, help=help_stop)
    r.add_argument("--after", type=float, help="続けて打つ wait へ渡す時刻（epoch 秒。wait の結果の単位の項目の next が渡す）")


# --- 止まった単位の再開（`ndf progress resume`） --------------------------------------------------------------


def poll_seconds() -> float:
    """動いている工程が再開のリクエストを読む間隔の秒（`ndf progress wait` の読み取りの間隔と同じ）。"""
    return float(limits.value(plan_cli.WAIT_POLL, "interval"))


class Requests:
    """工程の単位の再開のリクエスト（単位の根 `units_root` の下の、単位のキー → 単位のブランチ）。`take` は、渡したキーのうち、
    この起動（`launch`）と今の止まりに結び付いたリクエストのある単位を返す。読んだリクエストは、止まりが違っても消す
    （古い止まりへの再開を、後の止まりに当てない）。受けたリクエストは受領の記録を残す（`resume` が受けたと返せる）。受け付けるのは `open` から `suspend`（か `close`）までの間だけである。"""

    def __init__(self, units_root: Path, branches: Mapping[str, str]) -> None:
        self.units_root, self.branches = units_root, branches
        self.launch = uuid.uuid4().hex
        self.halted = False
        self.taken: set[str] = set()  # この起動が受領の記録へ移したリクエストの名前（受け付けを終えるときに、この名前だけを消す）

    def _dir(self, key: str) -> Path:
        return self.units_root / self.branches[key]

    def take(self, keys: Collection[str]) -> list[str]:
        """キー `keys` の単位のうち、この起動への今の止まりの再開のリクエストがある単位。リクエストは、起動の保存先をリンクを
        たどらずに開いた記述子から 1 件ずつ読み、頼んだ止まりが単位の今の止まりと合うものだけを受領の記録の保存先へ移す
        （`resume` が受けたと返せる）。合わないものは移さずに消す（古い止まりへの再開を、後の止まりに当てない）。"""
        by_key = {_branch_key(self.branches[k]): k for k in keys}
        with contextlib.ExitStack() as stack:
            try:
                wd = stack.enter_context(_launch_dir(self.units_root, self.launch))
                asked = self._read_requests(wd, by_key)
            except (OSError, worker_paths.EntryError):  # 無いか確かめられない保存先は、リクエストが無いとみなす
                return []
            reader = UnitsReader(self.units_root)
            found = []
            for key in sorted(asked, key=list(keys).index):
                now = reader.unit(self._dir(key))
                held = now.since if now is not None and now.state == "stopped" else None
                if self._settle(wd, asked[key], held):
                    found.append(key)
            return found

    def _settle(self, wd: worker_paths.WorkDir, asked: Sequence[tuple[str, Optional[float]]], held: Optional[float]) -> bool:
        """1 つの単位へのリクエスト `asked` のうち、頼んだ止まりが今の止まり `held` と合うものを受領の記録へ移し（移した名前を
        覚え、受け付けを終えるときにその名前だけを消す）、合わないものを消す。1 件でも移したら真。"""
        took = False
        for name, stop in asked:
            if held is not None and stop == held and _mark_taken(wd, name):
                self.taken.add(name)
                took = True
            elif held is None or stop != held:
                _remove_name(wd, name)
        return took

    def _read_requests(self, wd: worker_paths.WorkDir, by_key: Mapping[str, str]) -> dict[str, list[tuple[str, Optional[float]]]]:
        """開いた起動の保存先 `wd` の、`by_key` の単位への、まだ受け取っていないリクエスト（単位のキー → リクエストの名前と、
        頼まれた止まりの時刻の組。時刻が読めなければ None）。受領の記録は別の保存先にあるので並べない。"""
        asked: dict[str, list[tuple[str, Optional[float]]]] = {}
        for name in _names_in(wd):
            m = REQUEST_RE.match(name)
            if m is None or m["key"] not in by_key:
                continue
            got = _own_record(wd, name, self.launch)
            if got is not None:
                asked.setdefault(by_key[m["key"]], []).append((name, _stop_of(got)))
        return asked

    def open(self) -> None:
        """受け付けを始める。前の起動の、再開を読まなくなった目印と、リクエストの保存先（強制終了で残ったものと、利用上限などで
        読まずに引き継いだもの）を消し、この起動の ID を書く。引き継いだリクエストは、この起動が止まった単位をすべて止まった
        ステップから始めることで果たす。"""
        _remove_records(self.units_root, (HALT_FILE,))
        _remove_launch_dirs(self.units_root)
        self.reopen()

    def reopen(self) -> None:
        """この起動の ID を書く（`open` と、最後の読み取りで単位を始め直した後の `units_flow.Ops.reopening`）。"""
        units_flow.write_round_record(self.units_root, LAUNCH_FILE, self.launch + "\n")

    def suspend(self) -> None:
        """受け付けを閉じる（`units_flow.Ops.closing`）。この起動が書いた ID だけを消す。後から書く `resume` は、読み直した ID が
        違うので自分のリクエストを消して受けない。閉じる前に書き終えたリクエストは、この後の最後の読み取りが受ける。"""
        if published_launch(self.units_root) == self.launch:
            _remove_records(self.units_root, (LAUNCH_FILE,))

    def close(self) -> None:
        """受け付けを終える。ID を消し、この起動のリクエストの保存先を、受領の記録ごと消す。単位を始め直さなくなった後（`halt`）は、受けたまま
        読まなかったリクエストを残し、次の起動へ引き継ぐ（次の起動の `open` が消す）。"""
        self.suspend()
        if not self.halted:
            _remove_launch_dirs(self.units_root, (self.launch,), self.taken)

    @contextlib.contextmanager
    def accepting(self) -> Iterator[Requests]:
        """`open` から `close` までの間（単位を流す処理が例外で抜けても、受け付けを終える）。"""
        self.open()
        try:
            yield self
        finally:
            self.close()

    def halt(self) -> None:
        """この起動が単位を始め直さなくなった目印を書く（`resume` が受けずに理由を返す。`units_flow.Ops.on_halt`）。"""
        self.halted = True
        path = self.units_root / HALT_FILE
        if not path.exists():
            self.units_root.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{wall()!r}\n", encoding="utf-8")


def _mark_taken(wd: worker_paths.WorkDir, name: str) -> bool:
    """リクエスト `name` を、受領の記録の保存先へ同じ名前で移す（無ければ作る）。受領の記録の保存先に同じ名前があれば置き換えず
    受け取らない（リンクを作ってから元を消す。どちらもリンクをたどらない）。元を消す前に `resume` が取り消していれば、作った
    受領の記録を消して受け取らない（取り消した `resume` と結果を合わせる）。移したら真。"""
    try:
        if worker_paths.entry_state(wd, name) is None:
            return False
        with worker_paths.open_subdir(wd, TAKEN_DIR, create=True) as taken:
            worker_paths.check_unshared(taken)
            os.link(name, name, src_dir_fd=wd.fd, dst_dir_fd=taken.fd, follow_symlinks=False)
            return _unlink_request(wd, taken, name)
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: リンク・通常のファイルでない・消えた・同じ名前のある名前は受け取らない
        return False


def _unlink_request(wd: worker_paths.WorkDir, taken: worker_paths.WorkDir, name: str) -> bool:
    """受領の記録 `name` を作った後に、元のリクエストを消す。取り消されて無ければ、作った受領の記録を消して偽。"""
    try:
        os.unlink(name, dir_fd=wd.fd)
    except FileNotFoundError:
        os.unlink(name, dir_fd=taken.fd)
        return False
    return True


def _stop_of(request: Mapping[str, Any]) -> Optional[float]:
    """リクエストの中身 `request` が指す止まりの時刻（数でなければ None。再開しない）。"""
    held = request.get("stopped_at")
    return float(held) if isinstance(held, (int, float)) and not isinstance(held, bool) else None


def published_launch(units_root: Path) -> Optional[str]:
    """単位の根 `units_root` の、単位を流す処理の起動の ID（`Requests.open`。受け付けを終えると消える）。受け付けていないか、
    起動の ID の形（`LAUNCH_RE`）でなければ None（形の違う値をリクエストのパスに使わない）。"""
    try:
        got = (units_root / LAUNCH_FILE).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 単位を流す処理がまだ起動していない
        return None
    return got if LAUNCH_RE.match(got) else None


class Target(NamedTuple):
    """再開を渡す先の工程。`root` は動いている工程のステップの単位の根（まだ無ければ None）、`live` は工程を流す作業が動いているか。
    `same` は、`root` を読んだ時の目印（書いた作業と、その作業が動いていること）が今も同じかを読み直す（リクエストを書いた後に、
    起動の ID と組で照らす。目印と ID はファイルを読むだけで、工程の稼働の排他を取り直さない）。"""

    machine_id: str
    root: Optional[Path]
    live: bool
    same: Callable[[], bool] = lambda: True


def _resume_refused(branch: str, now: Optional[UnitNow], stopped_at: float, halted: bool) -> Optional[str]:
    """単位 `branch` の今 `now` に、止まりの時刻 `stopped_at` の再開を渡せない理由（渡せれば None）。`halted` は、動いている工程が
    再開のリクエストを読まなくなった目印（`HALT_FILE`）があるか。"""
    if now is None:
        return f"単位 {branch} は、動いている工程のステップの単位に無い"
    if now.state != "stopped":
        return f"単位 {branch} は conductor へ戻して止まっていない（今の状態 {now.state}）"
    if now.since != stopped_at:
        return f"単位 {branch} の今の止まりは、再開を頼んだ止まり（時刻 {stopped_at!r}）と違う（前の再開の後に、また止まった）"
    if halted or (now.now.cause is not None and now.now.cause.get("kind") == USAGE_LIMIT):
        # 利用上限はすべての単位に効く。工程はこの実行の間は単位を始め直さない（`units_flow._Flow.halted`）
        return "動いている工程は、利用上限か作業場所への反映の停止で、この実行の間は単位を始め直さない（工程が止まった後に流し直す）"
    return None


def request_resume(target: Target, branch: str, stopped_at: float, after: Optional[float]) -> dict[str, Any]:
    """conductor へ戻した単位 `branch` の、時刻 `stopped_at` の止まりの再開のリクエストを書く。工程が動いていなければ、工程の
    打ち直し（`ndf progress next`）を返す。今の止まりが違う・工程が受けられない止まりなら、理由と次の `wait` を返す。"""
    mid = target.machine_id
    if not target.live or target.root is None:
        detail = f"ステートマシン {mid} の工程を流す作業が動いていない。工程を打ち直すと、止まった単位は止まったステップから続く"
        return result.stopped(TOOL, "precondition", detail, next=result.command(TOOL, "next", mid))
    unit_dir = target.root / branch
    now = UnitsReader(target.root).unit(unit_dir) if unit_dir in unit_dirs(target.root) else None
    refused = _resume_refused(branch, now, stopped_at, (target.root / HALT_FILE).exists())
    if refused is not None:
        return result.stopped(TOOL, "precondition", refused, next=wait_command(mid, after))
    assert now is not None
    launch = published_launch(target.root)
    if launch is None:
        detail = f"動いている工程は、まだ単位の再開を受け付けていない（単位 {branch} は、工程が単位を流し始めると止まったステップから続く）"
        return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    call = uuid.uuid4().hex
    request = json.dumps({"at": wall(), "stopped_at": stopped_at, "launch": launch, "branch": branch, "call": call}) + "\n"
    name = resume_request(target.root, launch, branch, call).name
    try:
        write_resume_request(target.root, launch, name, request)
    except FileNotFoundError:
        # 書く間に工程が受け付けを終え、起動の保存先を片付けた（一時ファイルの保存先を作れない）
        detail = f"再開を渡す間に、ステートマシン {mid} の工程が再開の受け付けを終えた。wait で今の単位の止まりを読み直す"
        return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    except (worker_paths.EntryError, OSError) as e:
        # 工程が読む保存先（リンクをたどらず、ほかの利用者が差し替えられない）に書けないなら、受けたと返さない
        detail = f"再開のリクエストの保存先 {target.root / RESUME_DIR} に、工程が読める形で書けない（{e}）。保存先を直してから打ち直す"
        return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    summary = f"単位 {branch} の再開を工程へ渡した。工程は空いた並列のスロットで、止まったステップ {now.now.step} から続ける"
    if not target.same() or published_launch(target.root) != launch:
        # 書く間に工程が打ち直されたか、受け付けを閉じた。この呼び出しが書いたリクエストだけを取り消す（ほかの呼び出しのリクエストは
        # 消さない）。取り消す前に受領の記録へ移っていれば、受け付けを閉じた後の最後の読み取りが受け取り、単位を始め直している
        retracted = _retract(target.root, launch, name)
        if retracted is None:
            # リクエストも受領の記録も後始末が消し、この呼び出しのリクエストを受け取ったかを確かめられない（単位が動いていても、
            # 別の再開のリクエストで始め直したのかもしれない）。受けたとは返さない
            detail = (
                f"再開を渡す間に、ステートマシン {mid} の工程が再開の受け付けを終え、リクエストの記録を片付けたので、単位 {branch} の"
                "再開が受け取られたかを確かめられない。wait で単位の今を読み、まだ止まっていれば resume を打ち直す"
            )
            return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
        if not retracted:
            summary = f"単位 {branch} の再開のリクエストを、受け付けを終える工程が受け取った。wait で単位の今を確かめる"
        else:
            detail = (
                f"再開を渡す間に、ステートマシン {mid} の工程が入れ替わったか、再開の受け付けを終えた。wait で今の単位の止まりを読み直す"
            )
            return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    return result.result(TOOL, result.OK, summary, items=[now.item(wall())], metrics={"machine_id": mid}, next=wait_command(mid, after))
