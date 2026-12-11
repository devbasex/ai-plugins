"""見守りプロセス（`ndf lanes keep`。#4304）が耐久ワークフローを起動し直す環境。判断は `keep_decide` が持つ。

`ndf lanes start` の環境のうち、認証と設定の保存先と接続先とモデルを指す秘密でない値だけを `start.json` に残し、サブコマンドが
見守りプロセスを起動し直すときは、呼び出し元の環境からアカウントの値を取り除いて残した値を入れる。呼び出し元はレーンの
ことがあり、残すとレーンのアカウントを引き継ぐ。秘密の値は残せないので、計画を始めた環境が使う秘密の変数は名前だけを残す。
秘密でないと分かる値だけを残すので、環境変数の表に無い名前を持つ従量の接続の設定と、URL に userinfo（`user:pass@`）かクエリ
（`?` の後ろ）を持つ値も、秘密として扱う。

変数の名前はここに書かず、環境変数の表（`contracts/domains/env.json`）の列 `keeper`・`secret`・`provider`・`cloud`・
`child`・`area` で行を引く（#4304 の決定 14）。
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any, Optional

import psutil
import tenacity
from filelock import FileLock
from filelock import Timeout as FileLockTimeout

from ndf import identity
from ndf.contracts import causes, facts, limits
from ndf.contracts.provider_flag import declared_pairs, metered_checked, provider_on
from ndf.core import durable, durable_locks
from ndf.progress import lane, store
from ndf.progress import plan as table
from ndf.progress.lane import launch
from ndf.progress.plan import keep_decide
from ndf.progress.plan import run as plan_run
from ndf.progress.plan import run_failed
from ndf.values import URL_USERINFO

# 計画の記録の保存先（`plan_run.record_dir`）の中の、起動し直しに使う値のファイルと、見守りプロセスの排他のファイル
START_FILE = "start.json"
KEEP_LOCK = "keep.lock"
# 後を継ぐ見守りプロセス（`--succeed`）の記録と、`start` の起動の判断を直列にする排他のファイル（#5550 の決定 7）
SUCCEED_FILE = "keep.succeed"
SUCCEED_LOCK = "keep.succeed.lock"
SUCCEED_LIMITS = "plan.keep-succeed"
# 計画の DB の書き込みが混み合ったときの試し直しの間隔（`cause.store-busy`）
BUSY_LIMITS = "cause.store-busy"
# 見守りプロセスが計画のステートマシンへ書くときの書き手（`contracts/workflow/progress.json` の `actors`）
ACTOR = "keeper"
# `run` の結果の `outcome` のうち、見守りプロセスが付ける語
ALREADY, GAVE_UP, MIGRATED = "already", "gave_up", "migrated"
# 見守りプロセスが `run.log` へ足す 1 行の頭（子の出力の最後の結果 JSON を読むとき、この行は読み飛ばす）
NOTE_PREFIX = "ndf lanes keep: "
LIMITS = keep_decide.LIMITS
# 中継とレーンの 1 回の起動だけに意味がある変数の区分（名前が NDF_ の行）
_SESSION_AREAS = ("relay", "organizer")
# クエリを持つ URL。引数の名前では、キーを載せているかを言い切れないので、名前を問わない
_URL_QUERY = re.compile(r"://[^\s?]*\?")


def policy() -> keep_decide.Policy:
    """起動し直しの間隔と上限。"""
    return keep_decide.Policy(
        seconds=limits.seconds(LIMITS),
        max_seconds=limits.value(LIMITS, "max_seconds"),
        attempts=int(limits.value(LIMITS, "attempts")),
        stable_seconds=limits.value(LIMITS, "stable_seconds"),
    )


def _names(**where: Any) -> set[str]:
    return set(facts.ids("env", **where))


def _fallback() -> set[str]:
    """従量の接続の設定を値に持つ変数（列 `keeper` が drop の秘密の行）。値の中身で残すかを決める。"""
    return _names(keeper="drop", secret=True)


def _url_holds_secret(value: str) -> bool:
    """値の中の URL が資格情報を持ちうるか（userinfo かクエリがある）。"""
    return bool(URL_USERINFO.search(value) or _URL_QUERY.search(value))


def _holds_secret(value: str) -> bool:
    """従量の接続の設定が秘密を持ちうるか。

    持たないと言えるのは、全部の名前が環境変数の表の秘密でない行にあり、どの値の URL にも userinfo とクエリが無いときだけである。
    読めない値は、持つとして扱う。
    """
    got = declared_pairs(value)
    return got is None or not set(got) <= _names(secret=False) or any(_url_holds_secret(v) for v in got.values())


def _direct_clouds(environ: Mapping[str, str]) -> set[Optional[str]]:
    """`environ` が直接選んでいる提供元のクラウド（列 `cloud`）。値を解けない選択は、選んでいるとして扱う。"""
    return {r.get("cloud") for r in facts.rows("env", provider=True) if provider_on(environ.get(str(r["id"]))) is not False}


def _clouds(environ: Mapping[str, str]) -> set[Optional[str]]:
    """`environ` と、その中の読める従量の接続の設定が選んでいる提供元のクラウド。

    従量の接続の子は親の環境の認証のキーを使うので、設定の中の選択も、キーを数える判定と除く判定に含める。
    """
    declared = (declared_pairs(environ[name]) for name in _fallback() if name in environ)
    return _direct_clouds(environ).union(*(_direct_clouds(d) for d in declared if d is not None))


def _saved_names() -> set[str]:
    """値を残す候補の変数（保存先とアカウントとモデルの変数と、従量の接続で比べる秘密でない変数）。"""
    return _names(keeper="keep", secret=False) | (set(metered_checked()) - _names(secret=True))


def counted_secrets(environ: Mapping[str, str]) -> list[str]:
    """計画を始めた環境で、選んでいる提供元と認証の方式が使う秘密の変数の名前を返す。

    環境に値が真の提供元の選択が無ければ、提供元を使わない認証を数える（値を解けない選択では、Claude Code がこの認証を使いうる）。
    環境か従量の接続の設定が AWS と Foundry を選んでいれば、その認証とキーも数える。
    LLM ゲートウェイの認証とヘッダーは提供元によらず数える。値が空の変数は数えない（devcontainer などはホストで未設定の変数を
    空で定義する）。値を残す候補の変数でも、URL に userinfo かクエリがあれば秘密として数える。
    """
    clouds = _clouds(environ)
    groups = {"auth-any", "header"}
    if not any(provider_on(environ.get(name)) is True for name in facts.ids("env", provider=True)):
        groups.add("auth")
    if "aws" in clouds:
        groups |= {"aws", "aws-key"}
    if "foundry" in clouds:
        groups.add("foundry")
    used = {str(r["id"]) for r in facts.rows("env", secret=True) if r.get("keeper") in groups}
    used |= {name for name in _fallback() if name in environ and _holds_secret(environ[name])}
    used |= {name for name in _saved_names() & set(environ) if _url_holds_secret(environ[name])}
    return [n for n in facts.ids("env") if n in used and environ.get(n)]


def save_start(record: Path, cwd: Path, environ: Mapping[str, str]) -> None:
    """作業場所・残す変数の値・数えた秘密の変数の名前を `start.json`（権限 0600）へ書く。書けなければ `OSError`。"""
    counted = counted_secrets(environ)
    kept = (_saved_names() | _fallback()) - set(counted)
    body = {"cwd": str(cwd), "env": {k: v for k, v in environ.items() if k in kept}, "counted": counted}
    record.mkdir(parents=True, exist_ok=True)
    # 一時ファイルは 0600 で作られる。置き換えるまで、読み手は前の中身を読む
    handle, temp = tempfile.mkstemp(prefix=f".{START_FILE}.", dir=record)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(body, out, ensure_ascii=False)
        os.replace(temp, record / START_FILE)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_start(record: Path) -> Optional[dict[str, Any]]:
    """`start.json` の中身。無い・読めない・形が違えば None（起動し直せない計画として扱う）。"""
    try:
        got = json.loads((record / START_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない記録からは起動し直さず、呼び出し元が警告する
        return None
    if not isinstance(got, dict) or not isinstance(got.get("cwd"), str):
        return None
    env, counted = got.get("env"), got.get("counted")
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        return None
    if not isinstance(counted, list) or not all(isinstance(n, str) for n in counted):
        return None
    return got


def restart_env(caller: Mapping[str, str], saved: Mapping[str, Any]) -> dict[str, str]:
    """起動し直しの環境。呼び出し元から中継とセッションの変数とアカウントの変数を除き、計画を始めた時の値を入れる。

    AWS のアクセスキーはアプリを利用者へ届ける操作などにも使うので、計画を始めた環境と呼び出し元のどちらかが（従量の接続の設定を
    含めて）AWS を使う提供元を選んでいるときだけ除く。
    """
    rows = facts.rows("env")
    drop = {str(r["id"]) for r in rows if r.get("area") in _SESSION_AREAS and str(r["id"]).startswith("NDF_")}
    drop |= {str(r["id"]) for r in rows if "child" in r}  # 子への渡し方を持つ行は、セッションかアカウントの変数
    drop |= _names(keeper="keep") | _names(keeper="drop") | set(metered_checked())
    if "aws" not in _clouds(caller) | _clouds(saved["env"]):
        drop -= _names(keeper="aws-key")
    return {**{k: v for k, v in caller.items() if k not in drop}, **saved["env"]}


# --- 見守りプロセスの本体 -----------------------------------------------------------------------------------------


def hold_lock(record: Path, fd: Optional[int] = None) -> Optional[IO[str]]:
    """計画ごとの見守りプロセスの排他（`keep.lock`）を、待たずに取る。取れなければ None。

    `fd` が `keep.lock` を指すディスクリプタ（`fstat` の inode が同じ）なら、移行で引き継いだ排他なので、開き直さずにそれを使い、
    子へ継承しない設定に戻す。開き直して排他を取ると、引き継いだ排他と衝突して 2 本目として終わる。
    """
    record.mkdir(parents=True, exist_ok=True)
    path = record / KEEP_LOCK
    if fd is not None and _is_lock_fd(fd, path):
        os.set_inheritable(fd, False)
        return os.fdopen(fd, "a+", encoding="utf-8")
    handle = path.open("a+", encoding="utf-8")
    if not durable_locks.try_flock(handle, fcntl.LOCK_EX):
        handle.close()
        return None
    handle.truncate(0)
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def _is_lock_fd(fd: int, path: Path) -> bool:
    try:
        got, want = os.fstat(fd), path.stat()
    except OSError:  # noqa: NDF401 ファイル: 開けない・閉じたディスクリプタは引き継ぎでないとして開き直す
        return False
    return (got.st_dev, got.st_ino) == (want.st_dev, want.st_ino)


def alive(record: Path) -> bool:
    """見守りプロセスが動いているか（排他が取られているか）を待たずに確かめる。取れたらすぐ放す。"""
    path = record / KEEP_LOCK
    if not path.exists():
        return False
    with path.open("a+", encoding="utf-8") as handle:
        return not durable_locks.try_flock(handle, fcntl.LOCK_EX)


def hold_lock_until(
    record: Path,
    seconds: float,
    interval: float,
    ports: "Ports",
    fd: Optional[int] = None,
    take: Optional[Callable[[Path, Optional[int]], Optional[IO[str]]]] = None,
) -> Optional[IO[str]]:
    """`take`（既定は `hold_lock`）が取れるまで `interval` 秒おきに `seconds` 秒まで試す（上限ちょうどで最後に 1 回試す）。
    取れなければ None。"""
    deadline = ports.clock() + seconds
    # 上限の時刻ちょうどで最後に 1 回試して止める。待ちは `ports.sleep`、時刻は `ports.clock`
    retrying = tenacity.Retrying(
        retry=tenacity.retry_if_result(lambda got: got is None),
        stop=lambda _: ports.clock() >= deadline,
        wait=lambda _: interval,
        sleep=ports.sleep,
        retry_error_callback=lambda _: None,
    )
    return retrying(take or hold_lock, record, fd)


def holder(record: Path) -> Optional[int]:
    """`keep.lock` に書かれた、排他を持つ見守りプロセスの pid。ファイルが無い・読めない・数でなければ None。"""
    try:
        return int((record / KEEP_LOCK).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・読めない・数でないときは排他の主を知らない
        return None


@contextlib.contextmanager
def succession(record: Path) -> Iterator[None]:
    """`start` の起動の判断と `keep.succeed` の読み書きを直列にする排他（`keep.succeed.lock`、待つ形）。

    ファイルは置き換えも削除もしない（inode が変わると、古い inode で待つ側と新しいファイルを開く側が別々に取れる）。
    """
    record.mkdir(parents=True, exist_ok=True)
    with FileLock(record / SUCCEED_LOCK):
        yield


@contextlib.contextmanager
def try_succession(record: Path) -> Iterator[bool]:
    """`succession` と同じ排他を待たずに取る。取れれば真を、ほかの誰か（`start` の起動・後継の引き継ぎ）が持っていれば偽を返す。"""
    record.mkdir(parents=True, exist_ok=True)
    lock = FileLock(record / SUCCEED_LOCK, timeout=0)
    try:
        lock.acquire()
    except FileLockTimeout:
        yield False
        return
    try:
        yield True
    finally:
        lock.release()


def _pid_alive(pid: int) -> bool:
    return psutil.pid_exists(pid)


def lineage() -> set[int]:
    """自分と祖先のプロセスの pid。`start` が `keep.succeed` に書くのは切り離して起動したランチャーの pid である。`bin/ndf` は
    `uv run` を exec し、`uv run` は Python を子として起動するので、後継の Python の pid とは違い、祖先の側に入る。"""
    me = psutil.Process()
    try:
        return {me.pid, *(p.pid for p in me.parents())}
    except psutil.Error:  # 祖先を読めないときは自分の pid だけで照らす
        return {me.pid}


def _successor(record: Path) -> Optional[int]:
    try:
        got = json.loads((record / SUCCEED_FILE).read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):  # noqa: NDF401 ファイル: 無い・壊れた記録は後継が居ないとして扱う
        return None
    return got if isinstance(got, int) and not isinstance(got, bool) else None


def waiting_successor(record: Path, running: Optional[Callable[[int], bool]] = None) -> Optional[int]:
    """排他を待っている後継（のランチャー）の pid。`succession` の中で呼ぶ。記録が無い／壊れているときは None。

    後継は排他を取るのと記録を消すのを同じ `succession` の中で行う（`run`）ので、記録があれば、まだ排他を取っていない。
    記録の pid のプロセスが動いていなければ、記録を消して None を返す（異常終了で消せなかった記録の片付け）。
    """
    pid = _successor(record)
    if pid is None:
        return None
    if not (running or _pid_alive)(pid):
        (record / SUCCEED_FILE).unlink(missing_ok=True)
        return None
    return pid


def mark_successor(record: Path, pid: int) -> None:
    """後継のランチャーの pid を `keep.succeed` へ書く（`succession` の中で。一時ファイルを置き換える形）。
    書けなければ一時ファイルを消してから例外を上げる。"""
    record.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=record, prefix=f"{SUCCEED_FILE}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump({"pid": pid}, out)
        os.replace(tmp, record / SUCCEED_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def clear_successor(record: Path, mine: Collection[int]) -> None:
    """`keep.succeed` の pid が `mine`（後継の自分と祖先の pid。`lineage`）に入るときだけ消す（`succession` の中で）。"""
    if _successor(record) in mine:
        (record / SUCCEED_FILE).unlink(missing_ok=True)


def last_keeper_pid(view: Any) -> Optional[int]:
    """最新の起動し直しをやめた知らせ（閉じたものを含む）に、見守りプロセスが載せた自分の pid。無ければ None。"""
    downs = [r for r in view.requests.values() if r.body.get("kind") == keep_decide.RUN_DOWN and r.body.get("gave_up")]
    got = downs[-1].body.get("keeper_pid") if downs else None
    return got if isinstance(got, int) and not isinstance(got, bool) else None


def detach(plan: str, cwd: Path, env: Mapping[str, str], succeed: bool = False) -> int:
    """`ndf lanes keep <計画>` を切り離して起動し、pid を返す。出力は計画の記録の保存先の `run.log` へ足していく。

    `succeed` が真なら `--succeed`（前の見守りプロセスが排他を放すのを待って継ぐ）を付ける。"""
    where = plan_run.record_dir(cwd, plan)
    where.mkdir(parents=True, exist_ok=True)
    with (where / plan_run.RUN_LOG).open("ab") as log:
        proc = subprocess.Popen(
            [str(launch.entry()), "lanes", "keep", plan, *(["--succeed"] if succeed else [])],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            cwd=str(cwd),
            env=dict(env),
        )
    return proc.pid


def gave_up_open(view: lane.PlanView) -> bool:
    """起動し直しをやめた知らせ（開いた `run_down` で `gave_up` が真）があるか。"""
    return any(table.gave_up_down(r) for r in view.open_requests())


def ensure(where: plan_run.Where, plan: str, view: lane.PlanView, environ: Mapping[str, str]) -> tuple[str, Optional[str]]:
    """見守りプロセスが居なければ起動し直すか、警告の文を返す。（状態の語, 警告）。

    状態の語は `idle`（計画が動いていない）・`up`（動いている）・`restarted`（起動し直した）・`down`（起動し直せない計画で居ない）・
    `busy`（後継の確認の排他をほかの誰かが持っていて、居るかを確かめられなかった）。警告を返すのは `down` だけである。
    `busy` は居るとも居ないとも決めず、呼び出し元が次の確認に回す（`lanes wait` は通知済みのフラグを保つ）。
    """
    if view.state != lane.RUNNING:
        return "idle", None
    record = plan_run.record_dir(where.cwd, plan)
    if alive(record):
        return "up", None
    # 前の見守りプロセスが排他を放してから後継が取るまでの間は、待っている後継を見守りプロセスとして数える（`start` と同じ排他で判断する）。
    # 排他は待たない（`lanes wait` の期限を越えて止まらない）。ほかの誰か（`start`・後継・別の `ensure`）が持っていれば、
    # 居るかを確かめられないので起動を見送り、未確認（`busy`）として次の確認に回す
    with try_succession(record) as got:
        if not got:
            return "busy", None
        if alive(record) or waiting_successor(record) is not None:
            return "up", None
        saved = read_start(record)
        if saved is None or not keep_decide.restartable(saved["counted"], gave_up_open(view)):
            return "down", keep_decide.KEEPER_DOWN.format(plan=plan)
        detach(plan, Path(saved["cwd"]), restart_env(environ, saved))
    return "restarted", None


def launch_keeper(down_keeper: Optional[int], plan: str, record: Path, cwd: Path) -> Optional[int]:
    """見守りプロセスを起動して pid を返す。起動しなければ None。`succession` の中で呼ぶ。

    待っている後継が居れば起動しない。見守りプロセスが居なければ通常の起動をする。居て、排他を持つ pid が最新の知らせの
    `keeper_pid`（知らせを書いて終わる途中）と同じなら、後継（`--succeed`）を起動して記録する。それ以外は正常に動いているので省く。
    """
    if waiting_successor(record) is not None:
        return None
    env = dict(os.environ)
    if not alive(record):
        return detach(plan, cwd, env)
    owner = holder(record)
    if owner is None or owner != down_keeper:
        return None
    pid = detach(plan, cwd, env, succeed=True)
    mark_successor(record, pid)
    return pid


def probe(entry: Path, plan: str, cwd: Path, runner: Optional[Callable[..., Any]] = None) -> Optional[str]:
    """導入済みのバージョンの `ndf lanes status <計画>` を打ち、結果の `metrics.formats` を自分の形の番号と比べる。

    返りは `same`・`different`・`missing`（結果に項目が無い）。打てない・終了コードが 0 でない・結果を読めないなら None。
    """
    call = runner if runner is not None else subprocess.run
    try:
        done = call([str(entry), "lanes", "status", plan], capture_output=True, text=True, check=False, cwd=str(cwd))
    except OSError:  # noqa: NDF401 外部コマンド: 打てなければ移らず次の見回りで打ち直す
        return None
    got = launch.last_json(done.stdout) if done.returncode == 0 else None
    metrics = got.get("metrics") if got is not None else None
    if not isinstance(metrics, dict):
        return None
    if "formats" not in metrics:
        return "missing"
    return "same" if metrics["formats"] == lane.current_formats() else "different"


# `run` が起動する子のプロセスの口（テストは `poll`・`terminate`・`kill`・`wait`・`pid` を持つ偽を渡す）
Child = subprocess.Popen[bytes]


def _popen_run(argv: Sequence[str], cwd: Path, log: IO[bytes]) -> Child:
    return subprocess.Popen(
        list(argv), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, cwd=str(cwd)
    )


def _open_checked(conn: Any, pid: str, plan: str, body: dict[str, Any], reason: str, view: Optional[lane.PlanView] = None) -> str:
    if view is None:
        view, _ = lane.read_plan(conn, pid)
    body, note = keep_decide.checked_requests(plan, body, {k: r.lane for k, r in view.requests.items()})
    return table.open_request(conn, pid, body, f"{reason}。{note}" if note else reason, ACTOR, view=view)


@dataclass(frozen=True)
class StartCheck:
    """知らせを開く前に、`start` が先に確定したかを確かめる材料。`workflow` があればその実行の ID（`rerun` が真なら `--rerun` の ID）、
    無ければ目印 `since`（最後に反映した `start` の位置。計画の事象の番号）。どちらも無ければ確かめない。"""

    workflow: Optional[str] = None
    rerun: bool = False
    since: Optional[int] = None


def _started_first(events: Sequence[Any], check: StartCheck) -> bool:
    """見守りプロセスの知らせより先に、`start` が確定していたか（失敗した実行の ID か、目印の番号で確かめる。時刻は比べない）。"""
    if check.workflow is not None:
        got = table.resumed_for(events, check.workflow)
        return got.rerun if check.rerun else got.failed
    return check.since is not None and any(e.draft.kind == "plan_resumed" and e.seq > check.since for e in events)


def _open_run_down(where: plan_run.Where, plan: str, body: dict[str, Any], reason: str, check: Optional[StartCheck] = None) -> str | int:
    """計画の排他（`lock_plan`）の中で、`start` が先に確定したかを確かめ、確定していなければ知らせを開く（#5550 の決定 7）。

    開いたときはリクエストのキーを返す。`start` が先だったとき（`check` を渡したときだけ）は何も書かず、同じトランザクションで読んだ
    計画の事象の最後の番号（次の目印）を返す。確かめの中身は `StartCheck`。`body` の `requests` は、計画に保存した
    リクエストとそのレーンの組と突き合わせる（`keep_decide.checked_requests`）。突き合わせと採番には、同じトランザクションで読んだ 1 つの計画を使う。
    """
    pid = table.plan_id(where.repo, plan)
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        lane.lock_plan(conn, pid)
        view, events = lane.read_plan(conn, pid)
        if check is not None and _started_first(events, check):
            return max(e.seq for e in events)
        return _open_checked(conn, pid, plan, body, reason, view)


def _replace_run_down(where: plan_run.Where, plan: str, key: str, body: dict[str, Any], reason: str) -> bool:
    """開いている知らせ `key` を閉じ、`body` の知らせを開き直す（1 つのトランザクション）。

    `key` が既に閉じていれば（`start` が閉じた）何もせず偽を返す。
    """
    pid = table.plan_id(where.repo, plan)
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        if key not in {r.key for r in view.open_requests()}:
            return False
        table._append(conn, pid, table._close_request(key, "実行記録を読み直せたので知らせ直す", ACTOR))
        _open_checked(conn, pid, plan, body, reason)
    return True


def _run_down_open(where: plan_run.Where, plan: str, key: str) -> bool:
    """知らせ `key` がまだ開いているか（`start` が閉じていれば偽）。"""
    # 読むだけなので、書き込みの排他を取らない `store.read` で読む
    with store.open_store(where.url, where.root) as st:
        view, _ = store.read(st, lambda conn: lane.read_plan(conn, table.plan_id(where.repo, plan)))
    return key in {r.key for r in view.open_requests()}


def _run_down_told(where: plan_run.Where, plan: str) -> tuple[bool, int]:
    """形の番号の違いの知らせ（`gave_up` が偽の `run_down`）を、開いたものも閉じたものも含めて既に書いたかと、同じ読みで得た
    計画の事象の最後の番号（見守りプロセスの最初の目印。事象が無ければ 0）。"""
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        view, events = lane.read_plan(conn, table.plan_id(where.repo, plan))
    told = any(r.body.get("kind") == keep_decide.RUN_DOWN and not r.body.get("gave_up") for r in view.requests.values())
    return told, max((e.seq for e in events), default=0)


def _exec_keep(entry: str, argv: list[str]) -> None:
    os.execv(entry, argv)


@dataclass(frozen=True)
class Ports:
    """`run` が外へ出る口。テストは差し替え、本物は既定の値である。"""

    installed: Callable[[Path], Path] = launch.installed_entry
    own_entry: Callable[[], Path] = launch.entry
    spawn: Callable[[Sequence[str], Path, IO[bytes]], Child] = _popen_run
    probe: Callable[[Path, str, Path], Optional[str]] = probe
    open_run_down: Callable[..., str | int] = _open_run_down
    replace_run_down: Callable[[plan_run.Where, str, str, dict[str, Any], str], bool] = _replace_run_down
    run_down_open: Callable[[plan_run.Where, str, str], bool] = _run_down_open
    failed_among: Callable[[plan_run.Where, str, Sequence[str]], Optional[list[str]]] = lambda where, plan, ids: run_failed.failed_among(
        where.root, plan_run.durable_key(plan), ids
    )
    run_down_told: Callable[[plan_run.Where, str], tuple[bool, int]] = _run_down_told
    replace: Callable[[str, list[str]], None] = _exec_keep
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    poll: Callable[[], float] = lambda: plan_run.policy().poll


PORTS = Ports()


def _runlog(record: Path, line: str) -> None:
    try:
        with (record / plan_run.RUN_LOG).open("a", encoding="utf-8") as out:
            out.write(f"{NOTE_PREFIX}{line}\n")
    except OSError as exc:
        print(f"{NOTE_PREFIX}{plan_run.RUN_LOG} に残せない: {exc}", file=sys.stderr)


def _read_outcome(log: Path, offset: int, code: int) -> tuple[Optional[str], Optional[int], Optional[str], Optional[dict[str, Any]]]:
    """子の出力（`offset` より後）の最後の結果 JSON から、計画の終わりの語・終了コード・止まりの種類・失敗の要約を読む。

    `summary` は読まない（古い子や汎用の失敗の結果は例外の本文を載せうる）。失敗の要約は辞書でなければ None。
    """
    try:
        text = log.read_bytes()[offset:].decode("utf-8", errors="replace")
    except OSError:
        text = ""
    got = launch.last_json("\n".join(ln for ln in text.splitlines() if not ln.startswith(NOTE_PREFIX)))
    metrics = got.get("metrics") if got is not None else None
    metrics = metrics if isinstance(metrics, dict) else {}
    outcome, failure = metrics.get("outcome"), metrics.get("failure")
    kind = causes.kind_of(got.get("cause")) if got is not None else None
    return (outcome if isinstance(outcome, str) else None), code, kind, (failure if isinstance(failure, dict) else None)


def _exception_names(cls: type[BaseException] = BaseException) -> set[str]:
    """読み込んだ `BaseException` の子孫のクラスの名前（知らせの `error.type` を解決する既知の値）。"""
    out = {cls.__name__}
    for sub in cls.__subclasses__():
        out |= _exception_names(sub)
    return out


def resolvable(runs: Optional[Sequence[str]] = ()) -> keep_decide.Known:
    """知らせの項目を解決する既知の値（計画の耐久ステップの名前・例外のクラスの名前・実行記録で失敗したこの計画の実行の ID）。

    `runs` が None なら実行記録を読めなかった。
    """
    found = None if runs is None else frozenset(runs)
    return keep_decide.Known(steps=durable.step_names(), errors=frozenset(_exception_names()), runs=found)


def _stop_child(child: Child, seconds: float) -> None:
    """子へ SIGTERM を送り、`seconds` 秒待っても終わらなければ SIGKILL を送る。"""
    child.terminate()
    try:
        child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def run(where: plan_run.Where, plan: str, ports: Ports = PORTS, lock_fd: Optional[int] = None, succeed: bool = False) -> dict[str, Any]:
    """排他を取り、計画が終わるまで `keep_decide.decide` の手を行う。結果は `outcome` を持つ辞書。

    終わるのは、子が計画の終わりの語で終わった（`outcome` はその語）・起動し直しをやめた（`gave_up`）・排他を取れなかった
    （`already`。何もしない）ときである。移行（`migrate`）では、子を止めて排他を引き継げるようにし、導入済みのバージョンの
    `ndf lanes keep` へ自分を置き換える（戻らない。差し替えた口が戻ったときは `migrated`）。

    `succeed` が真なら前の見守りプロセスの後継で、排他を待たずに終わらず、`plan.keep-succeed` の秒まで空くのを待つ。`start` が書いた
    自分の後継の記録（`keep.succeed`。ランチャーの pid なので自分と祖先の pid で照らす）は、排他を取るのと同じ `succession` の中で
    消す（`start` と `ensure` が、排他を取った後継を待っている後継と数えない）。取れなければ終わる前に消す。
    """
    record = plan_run.record_dir(where.cwd, plan)
    if succeed:
        mine = lineage()

        def take(rec: Path, fd: Optional[int]) -> Optional[IO[str]]:
            with succession(rec):
                got = hold_lock(rec, fd)
                if got is not None:
                    clear_successor(rec, mine)
                return got

        lock = hold_lock_until(record, limits.seconds(SUCCEED_LIMITS), limits.value(SUCCEED_LIMITS, "interval"), ports, lock_fd, take)
        if lock is None:
            with succession(record):
                clear_successor(record, mine)
    else:
        lock = hold_lock(record, lock_fd)
    if lock is None:
        return {"outcome": ALREADY}
    with lock:
        keeper = _Keeper(where, plan, record, lock, ports)
        ended = keeper.loop()
    # 実行記録を読めずに知らせた後の読み直しは、排他を放してから行う（待つ間に `start --resume` が新しい見守りプロセスを起動できる）
    keeper.reverify()
    return ended


@dataclass(frozen=True)
class _Notice:
    """書き込みを待つ起動し直しをやめた知らせ。混雑の試し直しは、組んだ知らせをそのまま書く。"""

    body: dict[str, Any]
    reason: str
    workflow: Optional[str]
    rerun: bool
    seen: keep_decide.Seen
    # 実行記録を読めずに知らせた（開いた後に読み直して知らせ直す。`reverify`）
    unreadable: bool


class _Keeper:
    """見守りプロセスの 1 回の実行（排他を持っている間）。子と判断の状態を持ち、判断の手を 1 つずつ行う。"""

    def __init__(self, where: plan_run.Where, plan: str, record: Path, lock: IO[str], ports: Ports) -> None:
        self.where, self.plan, self.record, self.lock, self.ports = where, plan, record, lock, ports
        self.pol = policy()
        told, self.since = ports.run_down_told(where, plan)
        self.state = keep_decide.State(own=str(launch.OWN_VERSION), told_format=told)
        self.log = record / plan_run.RUN_LOG
        self.child: Optional[Child] = None
        self.started, self.offset = 0.0, 0
        self.ended: Optional[dict[str, Any]] = None
        self.code: Optional[int] = None
        # 実行記録を読めずに開いた知らせのキーと、そのときの観測（読み直して知らせ直す。`reverify`）
        self.unverified: Optional[tuple[str, keep_decide.Seen]] = None
        # 読み直しで読めた、実行記録で失敗したこの計画の実行の ID（読めるまで None）
        self.reread: Optional[list[str]] = None
        # 最後に反映した `start` の位置（計画の事象の番号。この番号より後の `plan_resumed` は、まだ反映していない `start`）
        # 計画の DB の混雑で書けなかった知らせ（次の見回りで、子を起動せずに書き込みだけを試し直す）と、前回の試し直しの間隔
        # （頭打ちで切った値を保つ。回数から倍率の累乗を求めると、回数の上限が無いので桁があふれる）
        self.pending_notice: Optional[_Notice] = None
        self.busy_interval: Optional[float] = None

    def loop(self) -> dict[str, Any]:
        """終わりの手が結果を置くまで、観測 → 判断 → 手を繰り返す。"""
        hands = {
            "start": self._hand_start,
            "watch": self._hand_watch,
            "wait": self._hand_wait,
            "tell_format": self._hand_tell,
            "give_up": self._hand_give_up,
            "finish": self._hand_finish,
            "migrate": self._hand_migrate,
        }
        while self.ended is None:
            if self.pending_notice is not None:
                self._retry_notice()
                continue
            seen = self._observe_child()
            step, self.state = keep_decide.decide(self.pol, self.state, seen)
            hands[step.kind](step, seen)
        return self.ended

    def _hand_start(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        self.offset = self.log.stat().st_size if self.log.exists() else 0
        with self.log.open("ab") as out:
            self.child = self.ports.spawn([str(self.ports.own_entry()), "lanes", "run", self.plan, "--instructed"], self.where.cwd, out)
        self.started = self.ports.clock()
        _runlog(self.record, f"耐久ワークフローを起動した（pid {self.child.pid}）")

    def _hand_watch(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        self.ports.sleep(self.ports.poll())

    def _failed_runs(self, seen: keep_decide.Seen) -> Optional[list[str]]:
        """子の返した実行の ID のうち、実行記録で状態が `ERROR` のもの。読めなければ None（記録された失敗かを確かめられない）。

        読めなければ、確かめられなかったこと（`keep_decide.UNVERIFIED`）を載せてすぐ知らせ、その後で `reverify` が読み直す。"""
        given = seen.failure.get("workflow") if seen.failure is not None else None
        return self.ports.failed_among(self.where, self.plan, [given]) if isinstance(given, str) else []

    def _notice(self, seen: keep_decide.Seen, runs: Optional[list[str]] = None, read: bool = True) -> tuple[str, str, dict[str, Any]]:
        """子の止まりから、知らせの原因・理由の文・項目を組む。`read` が偽なら実行記録を読まずに `runs` を使う。"""
        cause = keep_decide.notice_cause(seen.kind)
        # 実行の ID は子の値を信じず、実行記録で失敗したこの計画の実行と突き合わせる（記録は記録された失敗のときだけ読む）
        if read:
            runs = self._failed_runs(seen) if cause == keep_decide.WORKFLOW_FAILED else []
        reason, items = keep_decide.notice_of(self.plan, cause, self.code, seen.failure, resolvable(runs))
        # この計画の実行に当たらない `workflow_failed` は、項目を載せずに `other` として知らせる
        return (keep_decide.OTHER if cause == keep_decide.WORKFLOW_FAILED and not items else cause), reason, items

    def _body(self, cause: str, reason: str, items: dict[str, Any]) -> dict[str, Any]:
        # `keeper_pid` は、`start` が後継の要否を決めるのに使う（排他を持つ pid との一致）
        return {
            "kind": keep_decide.RUN_DOWN,
            "gave_up": True,
            "reason": reason,
            "log": str(self.log),
            "cause": cause,
            "keeper_pid": os.getpid(),
            **items,
        }

    def reverify(self) -> None:
        """実行記録を読めずに知らせた後、上限（`Policy.attempts` 回、間隔は倍々で `max_seconds` まで）まで読み直して知らせ直す。

        各回の初めに、`start` が知らせを閉じていれば（再開した）実行記録を照会せずにやめる。記録を読めた後は、読めた結果を
        保ったまま、計画の DB の混雑（`StoreBusy`）で書けなかった知らせ直しだけを残りの回でやり直す。上限に達したら、打ち切ったことを
        `run.log` に残す（元の知らせの理由が、そのときの再開の仕方を書いている）。
        """
        if self.unverified is None:
            return
        key, seen = self.unverified
        pol = self.pol
        retrying = tenacity.Retrying(
            retry=tenacity.retry_if_result(lambda ended: not ended),
            stop=tenacity.stop_after_attempt(pol.attempts),
            # 1 回目の前の眠りは下で打つので、n 回目の後は 2**n 倍を眠る
            wait=lambda rs: min(pol.seconds * 2**rs.attempt_number, pol.max_seconds),
            sleep=self.ports.sleep,
            retry_error_callback=lambda _: False,
        )
        self.ports.sleep(min(pol.seconds, pol.max_seconds))
        if retrying(self._reverify_once, key, seen):
            return
        why = "読めなかった" if self.reread is None else "読めたが、計画の DB が混み合い知らせを開き直せなかった"
        # 行に知らせのキーを載せ、前の打ち切りの行と見分けられるようにする
        _runlog(self.record, f"知らせ {key} の実行記録を {pol.attempts} 回まで読み直したが{why}ので、{keep_decide.REVERIFY_ENDED}")

    def _reverify_once(self, key: str, seen: keep_decide.Seen) -> bool:
        """読み直しの 1 回。やめてよければ（知らせ直した・知らせが閉じていた）真、次の回へ続けるなら偽。

        読めた実行記録は `reread` に保ち、次の回は照会し直さずに知らせ直しだけを打つ。"""
        if self.reread is None:
            if not self._still_open(key):
                _runlog(self.record, "知らせが閉じていたので読み直しをやめる")
                return True
            self.reread = self._failed_runs(seen)
            if self.reread is None:
                return False
        cause, reason, items = self._notice(seen, self.reread, read=False)
        try:
            done = self.ports.replace_run_down(
                self.where, self.plan, key, self._body(cause, reason, items), f"耐久ワークフローの起動し直しをやめた: {reason}"
            )
        except store.StoreBusy:
            _runlog(self.record, "計画の DB が混み合い、知らせを開き直せなかった。読めた実行記録のまま、次の回に書き直す")
            return False
        _runlog(self.record, f"実行記録を読み直せた（{reason}）" if done else "知らせが閉じていたので読み直しをやめる")
        return True

    def _still_open(self, key: str) -> bool:
        """知らせ `key` がまだ開いているか。計画の DB が混み合って読めなければ、開いているものとして読み直しを続ける。"""
        try:
            return self.ports.run_down_open(self.where, self.plan, key)
        except store.StoreBusy:
            _runlog(self.record, "計画の DB が混み合い、知らせが開いているかを読めなかったので、開いているものとして読み直す")
            return True

    def _hand_wait(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        self.child = None
        _, reason, _ = self._notice(seen)
        _runlog(self.record, f"耐久ワークフローが異常に終わった（{reason}）。{step.seconds:g} 秒後に起動し直す")
        self.ports.sleep(step.seconds)

    def _hand_tell(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        _runlog(self.record, f"導入済みの {step.reason} は計画の形の番号が違うので移らない")
        body = {"kind": keep_decide.RUN_DOWN, "gave_up": False, "installed": step.reason, "log": str(self.log)}
        reason = f"導入済みのバージョン {step.reason} は計画の形の番号が違うので、耐久ワークフローを移さない"
        self.ports.open_run_down(self.where, self.plan, body, reason)
        self.ports.sleep(self.ports.poll())

    def _hand_give_up(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        runs = self._failed_runs(seen) if keep_decide.notice_cause(seen.kind) == keep_decide.WORKFLOW_FAILED else []
        cause, reason, items = self._notice(seen, runs, read=False)
        why = (
            "記録された失敗は起動し直しても返し直すだけなので"
            if seen.kind == keep_decide.WORKFLOW_FAILED
            else f"同じ失敗が {self.pol.attempts} 回続いたので"
        )
        _runlog(self.record, f"{why}起動し直しをやめる（{reason}）")
        workflow = items.get("workflow") if cause == keep_decide.WORKFLOW_FAILED else None
        rerun = seen.failure is not None and seen.failure.get("rerun") is True
        self.pending_notice = _Notice(
            self._body(cause, reason, items), f"耐久ワークフローの起動し直しをやめた: {reason}", workflow, rerun, seen, runs is None
        )
        self._write_notice()

    def _write_notice(self) -> None:
        """知らせを開く書き込みを 1 回打つ。開いたら終わる。`start` が先に確定していたら、開かずに見守りを続ける。
        計画の DB が混み合っていれば、知らせを残して次の見回りに任せる（見守りプロセスは終わらない）。"""
        notice = self.pending_notice
        assert notice is not None
        try:
            got = self.ports.open_run_down(
                self.where, self.plan, notice.body, notice.reason, StartCheck(notice.workflow, notice.rerun, self.since)
            )
        except store.StoreBusy:
            _runlog(self.record, "計画の DB が混み合い、知らせを開けなかった。子を起動せずに書き込みだけを試し直す")
            return
        self.pending_notice = None
        if isinstance(got, int):
            # 先に `start` が確定していた。採用した `plan_resumed` を次に抑えに使わないよう、その番号を目印にして続ける
            self.since, self.child = got, None
            self.state = replace(self.state, failures=0, last_error=None)
            self.busy_interval = None
            _runlog(self.record, "知らせを開く前に start が確定していたので、知らせを開かずに耐久ワークフローを起動し直す")
            return
        if notice.unreadable:
            self.unverified = (got, notice.seen)
        self.ended = {"outcome": GAVE_UP, "reason": notice.body["reason"]}

    def _retry_notice(self) -> None:
        """混雑で書けなかった知らせの書き込みだけを、`cause.store-busy` の間隔（倍々で頭打ち）の後に試し直す。回数の上限は持たない。"""
        first, factor, cap = (limits.value(BUSY_LIMITS, k) for k in ("interval", "factor", "max_interval"))
        self.busy_interval = min(first if self.busy_interval is None else self.busy_interval * factor, cap)
        self.ports.sleep(self.busy_interval)
        self._write_notice()

    def _hand_finish(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        self.ended = {"outcome": seen.outcome}

    def _hand_migrate(self, step: keep_decide.Step, seen: keep_decide.Seen) -> None:
        """子を止め、排他を継承できるようにして、導入済みのバージョンの `ndf lanes keep` へ置き換わる。"""
        if self.child is not None:
            _stop_child(self.child, self.pol.seconds)
        entry = self.ports.installed(self.where.cwd)
        _runlog(self.record, f"導入済みのバージョン {entry.parent.parent} へ移る")
        fd = self.lock.fileno()
        os.set_inheritable(fd, True)
        self.ports.replace(str(entry), [str(entry), "lanes", "keep", self.plan, "--lock-fd", str(fd)])
        self.ended = {"outcome": MIGRATED}

    def _observe_child(self) -> keep_decide.Seen:
        """見回り 1 回の観測。子が動いていれば、導入済みのバージョンと、読む必要があれば形の番号を足す。"""
        if self.child is None:
            return keep_decide.Seen("none", None, None, None, None)
        code = self.child.poll()
        if code is not None:
            outcome, self.code, kind, failure = _read_outcome(self.log, self.offset, code)
            return keep_decide.Seen("exited", outcome, f"終了コード {code}", None, None, kind=kind, failure=failure)
        entry = self.ports.installed(self.where.cwd)
        installed = identity.version_of(entry.parent.parent)
        formats = self.ports.probe(entry, self.plan, self.where.cwd) if keep_decide.needs_probe(self.state, installed) else None
        return keep_decide.Seen("running", None, None, installed, formats, self.ports.clock() - self.started)
