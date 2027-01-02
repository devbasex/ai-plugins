"""接続できない間の `ndf run` の待ち: 接続できない失敗を見分け、戻ったかを軽い要求で確かめる（#7640）。

- 見分け（`lost_place`）: 名前を引けない・接続できない・途中で切れた失敗だけを、接続できない相手（`TRACKER`・`AI`）にする。
  認証の失敗・利用上限・相手が返した誤り（5xx も）は当たらない
- 一時の失敗の見分け（`is_unreadable_for_now`）: 接続はできるのに、管理先が GitHub の上限か 5xx などで断った、待てば直る失敗（#7855）
- 戻りの確かめ（`is_connected`）: AI を呼ばず、応答が返るかだけを見る。記録にも環境にも頼らないので、計画からも呼べる
- 待ち（`wait_connected`）: 続けて決まった回数つながるまで待つ。短い間に切れたりつながったりする間は、続きを始めない。長さの上限は無い
- 待っているマーカー（`noted`）: 記録の保存先の `outages/<Issue の番号>.json`。着手のロックを待つ間は、まだ記録が無いか前の回のままなので、
  進み具合を読む側（`report.issue_records`）はこのマーカーを重ねて、流している途中で待っていると読む
"""

from __future__ import annotations

import os
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any, Optional

from ndf import process_start
from ndf.adapters import git, http
from ndf.adapters.git_parse import repo_of_url
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import limits
from ndf.core import tracker
from ndf.core.json_files import delete_by_number, path_by_number, read_by_number, write_json
from ndf.domains.relay import account_effective, account_registry
from ndf.domains.run import lock, stops

LIMIT = "run.outage"
FOLDER = "outages"
# 記録の `waiting` の種類（`order.waiting_text` が読む）
KIND = stops.OUTAGE
# 接続できない相手: Issue の管理先（GitHub・Redmine と、git のリモート）と、AI の API
TRACKER, AI = "tracker", "ai"
# 接続はできるが、上限で断られている相手。計画だけが見張る（#7856）
QUOTA = "graphql_quota"
LABELS = {TRACKER: "Issue の管理先", AI: "AI の API", QUOTA: "GitHub の GraphQL の上限"}
# 待っているマーカーの `place`: 管理先に接続はできるが、上限か一時の失敗で読めない（#7855）
UNREADABLE = "tracker_unreadable"
GITHUB_API = "https://api.github.com"


def lost_place(exc: Optional[BaseException]) -> Optional[str]:
    """失敗 `exc`（原因にした失敗をさかのぼる）が管理先に接続できない失敗なら `TRACKER`。ほかは None。

    AI の API に接続できない失敗は、AI の呼び出し（`ai.call_talk`）が `Failed.outage` に書く。"""
    seen: list[BaseException] = []
    while exc is not None and not any(exc is s for s in seen):  # 捕まえた失敗をもう一度上げると、原因が輪になることがある
        if _tracker_lost(exc):
            return TRACKER
        seen.append(exc)
        exc = exc.__cause__
    return None


def _tracker_lost(exc: BaseException) -> bool:
    if isinstance(exc, GitHubError):  # 証明書の誤りも応答の無い失敗になるが、待っても直らない
        return exc.unreached and "certificate" not in str(exc).lower()
    return isinstance(exc, (git.GitError, lock.LockError, RedmineError)) and http.connection_lost(str(exc))


def is_unreadable_for_now(exc: BaseException) -> bool:
    """管理先に接続はできたが、GitHub の上限か、5xx・応答の時間切れのように待てば直る失敗で断られたか（#7855）。
    接続できない失敗（`lost_place`）・証明書の誤り・認証や権限の失敗は偽。"""
    if isinstance(exc, GitHubError):
        return exc.recoverable and not exc.unreached
    return isinstance(exc, RedmineError) and (exc.kind in (Kind.server, Kind.timeout) or exc.status == HTTPStatus.TOO_MANY_REQUESTS)


def is_connected(place: str, main: Path, env: Mapping[str, str] = os.environ) -> bool:
    """相手 `place` に今つながるか。AI を呼ばない。`main` はメインディレクトリ。"""
    seconds = limits.seconds(LIMIT)
    if place == AI:
        return http.responds(_ai_url(env), seconds)
    remote_url = _remote_url(main)
    if remote_url is not None and not _git_reaches(main, seconds):
        return False
    return all(http.responds(url, seconds) for url in _tracker_urls(main, remote_url, env))


def _ai_url(env: Mapping[str, str]) -> str:
    region = env.get("AWS_REGION")
    if region and account_registry.provider_on(env.get("CLAUDE_CODE_USE_BEDROCK")):
        return f"https://bedrock-runtime.{region}.amazonaws.com"
    return account_effective.api_url(env)


def _remote_url(main: Path) -> Optional[str]:
    try:
        return git.Git(main).remote_url()
    except git.GitError:  # noqa: NDF401 ファイル: リモートが決まらないのは接続の切れでない。続きの工程が理由を出して止まる
        return None


def _git_reaches(main: Path, seconds: float) -> bool:
    """リモートへ `git ls-remote` を 1 回打って届くか。認証などで断られても、届いている。"""
    until = time.monotonic() + seconds
    g = git.Git(main)
    try:
        replace(g, deadline=until).remote_head(g.remote(), "HEAD")
    except git.GitError as exc:  # 締め切りまでに応答が無いのは、届かないのと同じ
        return time.monotonic() < until and not http.connection_lost(str(exc))
    return True


def _tracker_urls(main: Path, remote_url: Optional[str], env: Mapping[str, str]) -> list[str]:
    """管理先の API の URL。PR は GitHub に出すので、管理先が Redmine でも GitHub のリモートなら GitHub の API も見る。"""
    urls = [GITHUB_API] if remote_url is not None and repo_of_url(remote_url) is not None else []
    if tracker.kind_of(main) == tracker.REDMINE and (endpoint := tracker.redmine_config(main, env).endpoint):
        urls.append(endpoint)
    return urls


def wait_connected(reached: Callable[[], bool], pause: Callable[[float], None]) -> None:
    """`reached` が、上限の設定の回数だけ続けて真になるまで待つ。間は `pause` へ秒を渡す（止める求めがあれば `pause` が例外で抜ける）。"""
    need, streak = int(limits.value(LIMIT, "count")), 0
    while True:
        streak = streak + 1 if reached() else 0
        if streak >= need:
            return
        pause(limits.value(LIMIT, "interval"))


@contextmanager
def noted(folder: Path, number: int, place: str) -> Iterator[None]:
    """この間、Issue `number` が `place` に接続できずに待っているマーカーを置く。"""
    path, pid = path_by_number(folder / FOLDER, number), os.getpid()
    owner = {"pid": pid, "start": process_start.recorded_start(pid), "host": socket.gethostname()}
    write_json(path, {**owner, "place": place, "since": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    try:
        yield
    finally:
        delete_by_number(folder / FOLDER, [number])


def waiting_marks(folder: Path) -> dict[int, dict[str, Any]]:
    """今まさに接続が戻るのを待っている Issue → 進めているプロセスと待ち（記録の項目 `pid`・`pid_start`・`host`・`waiting` の形）。
    マーカーを書いたプロセスが動いていなければ入れない。"""
    out = {}
    for number, found in read_by_number(folder / FOLDER).items():
        if found["host"] != socket.gethostname() or process_start.still_running(found["pid"], found["start"]) is False:
            continue
        held = {"kind": KIND, "issues": [], "since": found["since"], "place": found["place"], "reason": lost_text(found["place"])}
        out[number] = dict(pid=found["pid"], pid_start=found["start"], host=found["host"], waiting=held)
    return out


def lost_text(place: str) -> str:
    if place == UNREADABLE:
        return f"{LABELS[TRACKER]}を上限か一時的な失敗で読めない。読めるようになるのを待っている"
    return f"{LABELS[place]}に接続できない。戻るのを待っている"
