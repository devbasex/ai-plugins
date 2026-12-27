"""出すコミットの CI のチェックを読み、結果が足りなければ CI を起動して待つ（`ndf run --release` の、版上げの PR を作らない形。#7020・#7372）。

同じコミットで 2 回起動しないよう、起動の前に GitHub からそのコミットの実行を読む。起動の記録のファイルは持たない。
終わった CI の合否も、起動の前と同じく、コミットのチェックの一覧（`check_reader`）で決める。
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping, Sequence
from http import HTTPStatus
from typing import Any, NamedTuple, Optional

from ndf.adapters import ci
from ndf.adapters.github import GitHub, GitHubError, run_commit
from ndf.contracts import facts, limits
from ndf.domains.run import transient

# 取り消しの結論
_CANCELLED = frozenset(facts.ids(facts.CI_OUTCOMES, outcome="cancelled"))
# 起動した直後で、GitHub からまだ読めない実行の代わりの値
_UNSEEN: Mapping[str, Any] = {"status": "unseen"}


class Checks(NamedTuple):
    """コミットのチェックを読んだ結果。`exhausted` は、待つ上限を使い切ったか。"""

    reading: ci.Reading
    exhausted: bool

    @property
    def passed(self) -> bool:
        return self.reading.verdict == ci.Verdict.PASSED

    @property
    def note(self) -> str:
        return note_of(self.reading)

    @property
    def only_missing(self) -> bool:
        """失敗したチェックも動いているチェックも無く、結果の無いチェックがあるだけか（#7372）。チェックが 1 つも無いコミットの
        判定は `missing` でなく `pending` なので、判定の名前では決めない。"""
        r = self.reading
        return bool(r.missing) and not (self.exhausted or r.failed_tests or r.failed_other or r.running or r.queued or r.stale)


def note_of(reading: ci.Reading) -> str:
    """通っていないチェックの、判定と名前。"""
    names = [c.name for c in reading.failed_other] or reading.running + reading.queued + reading.missing
    return f"{', '.join(names)}（{reading.verdict}）"


def check_reader(hub: GitHub, required: Sequence[str], budget: float, started: Optional[float] = None) -> Callable[[str], Checks]:
    """コミットのチェック `required` を読む関数。

    チェックが動いているか待機中なら、終わるまで待って読む。失敗したコミットと、チェックが 1 つも無く、これから作る check suite も
    無いコミット（push で CI を流さないリポジトリの先頭など）は待たない。待つ上限 `budget` 秒は `started`（`time.monotonic`。無ければ
    最初に読む時）から数え、読むコミットの全体で 1 つで、使い切ったら、残りのコミットは待たずに読む。"""
    spent = False

    def coming(sha: str, reading: ci.Reading) -> bool:
        return reading.listed or any(state != "completed" for state in ci.check_suite_states(hub, sha).values())

    def read(sha: str) -> Checks:
        nonlocal started, spent
        if not required:
            return Checks(ci.read([], [], []), exhausted=False)
        watch = ci.Watch(
            ci.watch_head(hub, sha, list(required), []), budget, decided=lambda now: spent or not coming(sha, now), started=started
        )
        started = watch.started
        reading = watch.run().reading
        spent = spent or (reading.verdict == ci.Verdict.PENDING and watch.remaining() <= 0) or reading.only_queued
        return Checks(reading, spent)

    return read


class Refused(Exception):
    """GitHub が、ワークフローの実行を読むか起動する要求を断った（権限・ファイル名の誤り・`workflow_dispatch` が無い）。"""


class Waited(NamedTuple):
    """待った実行。`started` は待ちを数え始めた時刻（`time.monotonic`）、`unfinished` は最後まで動かなかった理由（終わっていれば None）。"""

    commit: str
    url: str
    started: float
    unfinished: Optional[str]


def wait_run(hub: GitHub, workflow: str, branch: str, head: str, budget: float) -> Waited:
    """コミット `head` の `workflow` の実行を、起動した（か見つけた）時点から `budget` 秒まで待つ。実行が無ければ、ブランチ `branch` で起動する。

    起動に渡せるのはブランチの名前だけなので、起動の直前に `branch` が進むと、返す `commit` は `head` と違う。
    起動した実行の 404 は、`test-run.dispatch-visible` の秒の間だけ読み直す（#7437）。見つけた実行の 404 は読み直さない。"""
    unseen_for = 0.0
    try:
        run_id = _existing(hub, workflow, branch, head)
        if run_id is None:
            unseen_for = limits.seconds("test-run.dispatch-visible")
            run_id, url = hub.dispatch_workflow(workflow, branch)
            print(f"チェックの結果が足りないので、CI を起動した: {url}", file=sys.stderr, flush=True)
    except GitHubError as exc:
        if transient.is_transient(exc):
            raise
        raise Refused(str(exc)) from exc
    started = time.monotonic()
    run, ended = ci.poll(lambda: _read_run(hub, run_id, started + unseen_for), _run_completed, started + budget, time.monotonic, time.sleep)
    unfinished = None
    if not ended:
        unfinished = f"CI が待つ上限までに終わっていない: {run['html_url']} 。同じコマンドを実行し直すと、続きを待つ"
    elif run["conclusion"] in _CANCELLED:
        unfinished = f"CI が取り消された: {run['html_url']} 。同じコマンドを実行し直すと、最も新しいコミットを選び直す"
    return Waited(run_commit(run), str(run["html_url"]), started, unfinished)


def _read_run(hub: GitHub, run_id: int, unseen_until: float) -> Mapping[str, Any]:
    """実行 `run_id`。時刻 `unseen_until`（`time.monotonic`）より前の 404 は、まだ見えていない（`_UNSEEN`）と読む。"""
    try:
        return hub.workflow_run(run_id)
    except GitHubError as exc:
        if exc.status != HTTPStatus.NOT_FOUND or time.monotonic() >= unseen_until:
            raise
        return _UNSEEN


def _run_completed(run: Mapping[str, Any]) -> bool:
    return bool(run["status"] == "completed")


def _existing(hub: GitHub, workflow: str, branch: str, head: str) -> Optional[int]:
    """`head` の実行の番号。動いているものを先に、無ければ最も新しいものを選ぶ。取り消された実行は数えない。"""
    runs = [r for r in hub.workflow_runs(workflow, branch, head, event=None) if r["conclusion"] not in _CANCELLED]
    return next((int(r["id"]) for r in sorted(runs, key=_run_completed)), None)
