"""ラッパーの上限の後の取り直しの保留と入れ直し（#5215 の受け入れ条件 8、決定 7）。

取得の排他を取れなかった取り直しは、取得のスレッドが結果のキューで見回りへ渡し、見回りのスレッドだけが保留を持つ。
`relay.usage-busy-retry` を過ぎた見回りの 1 回で頼んだ時刻のまま入れ直し、その間もほかのアカウントの取得は進む。
取得のスレッドは起動せず、溜めた仕事をその場で `_work` に流す（本物の時間を待たない）。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ndf.adapters import claude_usage
from ndf.contracts import limits
from ndf.domains.relay import account_renewal, accounts, wrapper_fetch

T0 = 1_795_000_000.0
RETRY = limits.seconds("relay.usage-busy-retry")


class _Host(wrapper_fetch.FetchSteps):
    """`Wrapper` の代わりに、見回りの手が読む属性だけを持つ。"""

    def __init__(self, store: Path, fetch, names: list[str]) -> None:
        self.store = store
        self.fetcher = wrapper_fetch.Fetcher(fetch)
        self.fetcher.thread = object()  # スレッドを起動せず、`_run` で溜めた仕事を流す
        self.due_memo = {}
        self.wall = SimpleNamespace(now=lambda: self.now)
        self.now = T0
        self.logged: list = []
        self._log = self.logged.append
        self._say = lambda line: None
        usage = SimpleNamespace(generations={n: "g1" for n in names})
        self._inputs = lambda now, force: SimpleNamespace(usage=usage)

    def run_jobs(self) -> None:
        self.fetcher.jobs.put(None)
        self.fetcher._work()


class _Fetch:
    """偽の `fetch_usage`。`locked` の名前は force なら `LOCK_BUSY`。呼ばれた (名前, force, since) を残す。"""

    def __init__(self) -> None:
        self.locked: set[str] = set()
        self.calls: list[tuple[str, bool, object]] = []

    def __call__(self, target, now, force, gate, since=None):
        self.calls.append((target.name, force, since))
        if target.name in self.locked:
            return accounts.LOCK_BUSY if force else None
        return claude_usage.Usage(five_hour=(10.0, T0 + 3600))


def test_c8_a_busy_refetch_is_held_while_other_accounts_keep_fetching(tmp_path):
    fetch = _Fetch()
    fetch.locked.add("work1")  # 一覧がこのアカウントの取得の排他を持つ
    host = _Host(tmp_path, fetch, ["work1", "work2"])
    host.fetcher.put(accounts.FetchTarget(tmp_path, "work1", "g1"), T0, force=True)
    host.run_jobs()
    host._drain_fetch()
    busy, at = host.fetcher.held["work1"]
    assert busy == accounts.Busy(accounts.FetchTarget(tmp_path, "work1", "g1"), T0) and at == T0 + RETRY
    # 次に試す時刻の前の見回りの 1 回では入れ直さず、ほかのアカウントの見回りの取得は進む
    fetch.calls.clear()
    host._queue_fetch(T0 + 1)
    host.run_jobs()
    assert fetch.calls == [("work2", False, None)] and "work1" in host.fetcher.held


def test_c8_the_held_refetch_is_requeued_with_the_asked_time_until_the_lock_is_free(tmp_path):
    fetch = _Fetch()
    fetch.locked.add("work1")
    host = _Host(tmp_path, fetch, ["work1"])
    host.fetcher.put(accounts.FetchTarget(tmp_path, "work1", "g1"), T0, force=True)
    host.run_jobs()
    host._drain_fetch()
    # 時刻を過ぎた見回りの 1 回で入れ直し、再び排他を取れなくても保留が残る
    host.now = T0 + RETRY
    host._queue_fetch(T0 + RETRY)
    assert "work1" not in host.fetcher.held
    host.run_jobs()
    host._drain_fetch()
    assert fetch.calls[-1] == ("work1", True, T0) and host.fetcher.held["work1"][1] == T0 + 2 * RETRY
    # 排他が空いた後の見回りの 1 回で取り直す（頼んだ時刻のまま）
    fetch.locked.clear()
    host._queue_fetch(T0 + 2 * RETRY)
    host.run_jobs()
    host._drain_fetch()
    assert fetch.calls[-1] == ("work1", True, T0) and host.fetcher.held == {}


def test_c8_a_held_refetch_reuses_a_success_after_the_asked_time(tmp_path, monkeypatch):
    # 本物の fetch_usage: 頼んだ時刻の後にほかのプロセスが取り終えていれば、GET を打たずに None
    path = accounts.fetch_path(tmp_path, "work1", "g1")
    accounts.write_fetch(path, claude_usage.Usage(five_hour=(90.0, T0 + 3600)), T0 + 3)
    monkeypatch.setattr(accounts, "_fetch_locked", lambda f, force: (_ for _ in ()).throw(AssertionError("GET を打った")))
    host = _Host(tmp_path, accounts.fetch_usage, ["work1"])
    host.fetcher.held["work1"] = (accounts.Busy(accounts.FetchTarget(tmp_path, "work1", "g1"), T0), T0 + RETRY)
    host._queue_fetch(T0 + RETRY)
    host.run_jobs()
    assert host.fetcher.results() == [("work1", None)]


def test_c8_the_first_forced_refetch_reuses_a_success_after_the_asked_time(tmp_path, monkeypatch):
    # 最初の投入でも頼んだ時刻を渡し、投入から取得のスレッドが排他を取るまでの成功を使い回す
    path = accounts.fetch_path(tmp_path, "work1", "g1")
    accounts.write_fetch(path, claude_usage.Usage(five_hour=(90.0, T0 + 3600)), T0 + 3)
    monkeypatch.setattr(accounts, "_fetch_locked", lambda f, force: (_ for _ in ()).throw(AssertionError("GET を打った")))
    host = _Host(tmp_path, accounts.fetch_usage, ["work1"])
    host.fetcher.put(accounts.FetchTarget(tmp_path, "work1", "g1"), T0, force=True)
    host.run_jobs()
    assert host.fetcher.results() == [("work1", None)]


def test_6146_the_reason_a_token_cannot_be_renewed_is_told_once_until_it_recovers(tmp_path, monkeypatch):
    error = account_renewal.Trouble("refresh_error", False)
    results = iter([error, error, None, error])
    monkeypatch.setattr(account_renewal, "keep_fresh", lambda target, gate: next(results))
    host = _Host(tmp_path, _Fetch(), [])
    said: list[str] = []
    host._say = said.append
    counts = []
    for _ in range(4):
        host.fetcher.put(accounts.FetchTarget(tmp_path, "work1", "g1"), T0)
        host.run_jobs()
        host._drain_fetch()
        counts.append(len(said))
    assert counts == [1, 1, 1, 2]
    assert said[0] == wrapper_fetch.RENEWAL_LINE.format(name="work1", why=error.why("work1"))
    assert host.logged[0] == {"kind": "token_renewal_failed", "account": "work1", "reason": "refresh_error"}
