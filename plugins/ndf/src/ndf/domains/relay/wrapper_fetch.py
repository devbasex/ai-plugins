"""ラッパーの使用率の API の取得のスレッド（#3604 #3864 の決定 4。`wrapper.py` から行数の上限のため分けた）。

見回りが取り直すアカウントをキューへ入れ、別のスレッドが 1 本ずつ `accounts.fetch_usage` を打って結果を返りのキューへ
入れる。見回りと端末の中継を止めない。ファイルを書くのは取得の中だけで、このスレッドは画面と `log.jsonl` に書かない
（返りを読む見回り（`FetchSteps._drain_fetch`）が書く）。止めるとき（`close`）は未開始の取得を捨て、`FetchGate` を閉じて
新しい GET と更新を始めさせず、送り始めた往復が終わるのを待つ。

上限を見た直後の取り直しが取得の排他を取れなければ（`accounts.LOCK_BUSY`）、取得のスレッドは `accounts.Busy` を返りの
キューへ入れて次の仕事へ進む。見回りのスレッドだけが保留（`Fetcher.held`）を読み書きし、`relay.usage-busy-retry` を
過ぎた見回りの 1 回で頼んだ時刻のまま入れ直す（#5215 の決定 7）。

ログインの期限の予告（`_tell_logins`。#6586）も見回りが通知の送り先へ送る。

取得の前に、資格情報をファイルに置くアカウントのトークンを更新し（`account_renewal.keep_fresh`）、できなければ見回りが理由を画面に出す。
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Union

from ndf.adapters import claude_usage
from ndf.contracts import limits
from ndf.domains.hooks import outbox
from ndf.domains.relay import account_renewal, accounts, launch_inputs, login_expiry

# 使用率の API の応答の形が変わったときの 1 行（値と本文は出さない）
SHAPE_LINE = "ndf-relay: 使用率の API の応答の形が変わった。最後に取れた値で続ける"
# ファイルに置くアカウントのトークンを、claude より前に更新できなかったときの 1 行（#6146）
RENEWAL_LINE = "ndf-relay: アカウント {name} のトークンを保てない（{why}）"

Fetch = Callable[..., Union[claude_usage.Usage, accounts.LockBusy, None]]  # `accounts.fetch_usage` の形（テストは偽物を渡す）
Result = Union[claude_usage.Usage, accounts.Busy, Exception, None]


class Fetcher:
    """ラッパー 1 つの取得のスレッド。`busy` は取得の途中の名前、`tried` は名前ごとに最後にキューへ入れた登録の世代と時刻（壁時計）。

    `held` は排他を取れずに保留した取り直し（名前 → (対象と頼んだ時刻, 次に試す時刻)）で、見回りのスレッドだけが読み書きする。
    """

    def __init__(self, fetch: Fetch):
        self.fetch = fetch
        self.gate = accounts.FetchGate()
        self.jobs: queue.Queue[Optional[tuple[accounts.FetchTarget, float, bool, Optional[float]]]] = queue.Queue()
        self.done: queue.Queue[tuple[str, Result]] = queue.Queue()
        self.busy: set[str] = set()
        self.tried: dict[str, tuple[str, float]] = {}
        self.held: dict[str, tuple[accounts.Busy, float]] = {}
        self.shape_told = False
        self.renewals: queue.SimpleQueue[tuple[str, Optional[account_renewal.Trouble]]] = queue.SimpleQueue()
        self.trouble_told: dict[str, str] = {}  # 名前ごとに、画面へ出した更新できない理由の符号
        self.thread: Optional[threading.Thread] = None
        self.closed = False

    def put(self, target: accounts.FetchTarget, now: float, force: bool = False, since: Optional[float] = None) -> None:
        """取り直すアカウントをキューへ入れる（初めてならスレッドを始める）。`force` なら取り直しの間隔を待たない。

        `since` は取り直しを頼んだ時刻（その後の成功が記録にあれば GET を打たない）。`force` で渡さなければ `now` を
        頼んだ時刻にするので、最初の投入でも、排他を取った時点で、頼んだ時刻の後の成功を使い回す。保留から入れ直すときは
        最初に頼んだ時刻を渡す。
        """
        if force and since is None:
            since = now
        if self.thread is None:
            self.thread = threading.Thread(target=self._work, name="ndf-relay-usage-fetch", daemon=True)
            self.thread.start()
        self.busy.add(target.name)
        self.tried[target.name] = (target.generation, now)
        self.jobs.put((target, now, force, since))

    def _work(self) -> None:
        while True:
            job = self.jobs.get()
            if job is None:
                return
            target, now, force, since = job
            got: Result
            try:
                self.renewals.put((target.name, account_renewal.keep_fresh(target, self.gate)))
                raw = self.fetch(target, now, force, self.gate) if since is None else self.fetch(target, now, force, self.gate, since=since)
                got = accounts.Busy(target, now if since is None else since) if raw is accounts.LOCK_BUSY else raw
            except Exception as exc:  # noqa: BLE001 ネットワーク: スレッドを止めず、返りのキューで見回りへ渡す（見回りが記録する）
                got = exc
            self.done.put((target.name, got))

    def results(self) -> list[tuple[str, Result]]:
        """返りのキューに溜まった結果（名前, 結果か例外か None）。取得の途中の名前から外す。"""
        out: list[tuple[str, Result]] = []
        while True:
            try:
                name, got = self.done.get_nowait()
            except queue.Empty:  # 溜まった分を読み終えた
                return out
            self.busy.discard(name)
            out.append((name, got))

    def close(self) -> None:
        """未開始の取得を捨て、GET と更新を始めさせず、送り始めた往復と今の取得が終わるまで待つ（2 回目からは何もしない）。"""
        if self.closed:
            return
        self.closed = True
        while True:
            try:
                self.jobs.get_nowait()
            except queue.Empty:  # 未開始の取得を捨て終えた
                break
        self.jobs.put(None)
        self.gate.close()
        if self.thread is not None:
            self.thread.join(accounts.fetch_wait())


class FetchSteps:
    """`Wrapper` の使用率の取得の手。属性と記録の手（`_log`・`_say`・`_inputs`）は `Wrapper` が持つ。"""

    store: Path
    fetcher: Optional[Fetcher]
    due_memo: dict[str, tuple[tuple, float]]
    wall: Any  # 壁時計（`now()`）
    s: Any  # `wrapper.Settings`（import の輪を作らないよう型の名前だけで受ける）
    reader: launch_inputs.Reader
    login_check_at: float = 0.0  # 次にログインの期限を見直す時刻
    _log: Callable[[Mapping[str, Any]], None]
    _say: Callable[[str], None]
    _inputs: Callable[[float, bool], launch_inputs.Inputs]

    def _queue_fetch(self, now: float) -> None:
        """取り直す登録済みアカウント（動いていないものも、待つ間も）を今の登録の世代と組にしてキューへ入れる（決定 4）。

        取り直すのは、最後に試した時刻から `relay.usage-fetch` を過ぎたか、その後のリセットを過ぎたとき（`accounts.due_at`）。
        取得の記録のスタンプと `tried` が同じ間は、その時刻を再利用する（見回りごとに取得の記録を開かない）。
        """
        f = self.fetcher
        if f is None:
            return
        for name, (busy, at) in list(f.held.items()):
            if at <= now:  # 保留から外してから入れ直す（再び排他を取れなければ `_drain_fetch` が保留へ戻す）
                del f.held[name]
                f.put(busy.target, now, force=True, since=busy.since)
        usage = self._inputs(now, False).usage
        if usage is None:
            return
        interval = limits.seconds("relay.usage-fetch")
        for name, gen in usage.generations.items():
            last = f.tried.get(name)
            tried = last[1] if last is not None and last[0] == gen else None  # 登録し直した名前は旧い世代の投入時刻を使わない
            if name in f.busy or name in f.held:
                continue
            path = accounts.fetch_path(self.store, name, gen)
            key = (gen, launch_inputs.stamp(path), tried)
            memo = self.due_memo.get(name)
            at = memo[1] if memo is not None and memo[0] == key else accounts.due_at(path, interval, tried)
            if at <= now:
                f.put(accounts.FetchTarget(self.store, name, gen), now)
                self.due_memo.pop(name, None)
            else:
                self.due_memo[name] = (key, at)

    def _drain_fetch(self) -> None:
        """取得の返りを読む。形の変化は 1 つのラッパーで 1 回だけ知らせ、取れたら次の変化でまた知らせる（決定 4）。"""
        f = self.fetcher
        if f is None:
            return
        self._tell_renewals(f)
        failed = []
        for name, got in f.results():
            if isinstance(got, Exception):
                failed.append({"account": name, "error": type(got).__name__})
                continue
            if isinstance(got, accounts.Busy):  # 排他を取れなかった取り直しを保留し、間隔を置いて入れ直す
                f.held[name] = (got, self.wall.now() + limits.seconds("relay.usage-busy-retry"))
                continue
            if got is None:
                continue
            if got.error == "shape" and not f.shape_told:
                f.shape_told = True
                self._say(SHAPE_LINE)
                self._log({"kind": "usage_shape", "account": name, "items": list(got.missing)})
            elif got.error is None:
                f.shape_told = False
        if failed:
            self._log({"kind": "usage_fetch_failed", "count": len(failed), "sample": failed[:10]})

    def _tell_logins(self, now: float) -> None:
        """ログインの期限の予告を、設定があれば通知の送り先（`ndf notify` と同じ Slack）へ送る。見直しは `relay.login-check` 秒に 1 回。

        画面には出さない（会話の AI が hook の知らせで案内する。#7049）。送り先が無ければ、知らせた記録も取らない（同じ登録簿を使う、
        送り先のあるラッパーを黙らせない）。"""
        if now < self.login_check_at:
            return
        self.login_check_at = now + limits.seconds("relay.login-check")
        ends, cwd = self.reader.login_ends(now), str(self.s.cwd)
        if not any(login_expiry.near(end, now) for end in ends.values()):
            return
        try:
            if outbox.notify_configured(outbox.lenient_notify_env(self.s.environ, cwd)):
                for line in login_expiry.claim_notices(self.store, ends, now):
                    outbox.notify(self.s.state_dir, "login-expiry", {"text": line, "cwd": cwd}, self.s.environ)
        except OSError as exc:  # 設定を読めない・送信待ちへ書けなくても見回りを止めない
            self._log({"kind": "login_notice_failed", "error": type(exc).__name__})

    def _tell_renewals(self, f: Fetcher) -> None:
        """トークンを更新できない理由を画面と記録に出す。同じ理由は 1 回だけで、更新できたら次の失敗でまた出す。"""
        while not f.renewals.empty():
            name, trouble = f.renewals.get_nowait()
            if trouble is None:
                f.trouble_told.pop(name, None)
            elif f.trouble_told.get(name) != trouble.code:
                f.trouble_told[name] = trouble.code
                self._say(RENEWAL_LINE.format(name=name, why=trouble.why(name)))
                self._log({"kind": "token_renewal_failed", "account": name, "reason": trouble.code})
