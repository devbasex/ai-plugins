"""CI の結果の読み取りと、落ちたチェックの分類（外部との接続の層。SF3・SF4）。

読み手は CI の状態を `gh pr checks` の文や Markdown から読まず、この関数が返す停止理由の種類だけで次の手を
決める。種類とルートは停止理由の表（`contracts/causes/`）が持つ。

| 読んだ結果 | 種類 |
| --- | --- |
| 落ちたテストのチェック（分割ジョブ `<名前> (k/n)` を含む） | `test_failed` |
| 落ちたテスト以外のチェック | `check_failed` |
| 終わっていないチェック | `ci_pending` |
| ランナーの割り当ての待ちだけが `ci.runner-wait` を超えた・終わったのに結論の無いチェック | `infra_wait` |
| 一覧が出そろった後も現れない必須のチェック | `precondition` |
| チェックの一覧が空で、PR が衝突している（`NoChecks`） | `base_conflict` |
| チェックの一覧が空のまま、待つ上限（`no_checks_limit`）を過ぎた（`NoChecks`） | `no_checks` |
| マージが落ちた後で、落ちたチェックが無い | `not_ci` |
"""

from __future__ import annotations

import fnmatch
import json
import re
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypeVar

from ndf.adapters import git
from ndf.adapters.github import PER_PAGE, GitHub, GitHubError, Pull, text_of
from ndf.adapters.github_merge import TARGET_MOVED
from ndf.contracts import facts, limits
from ndf.testing import ci_logs, declared, junit

T = TypeVar("T")


class State(StrEnum):
    """チェックの状態（`Check.state`）。"""

    DONE = "done"
    QUEUED = "queued"
    RUNNING = "running"
    STALE = "stale"  # 終わった時刻があるのに結論が無い


# 読んだ結果（`Reading.verdict`）。語彙・優先する順・停止理由の種類は表が持つ（members の名前は id の大文字）
VERDICTS = "ci-verdicts"
Verdict = StrEnum("Verdict", [(i.upper(), i) for i in facts.ids(VERDICTS)])
# 通過として読む結論（SKIPPED・NEUTRAL を通す）。ほかの結論で終わったチェックは落ちたと数える。表は contracts/domains/ci-outcomes.json
PASSING = frozenset(facts.ids(facts.CI_OUTCOMES, outcome="passed"))
# 失敗として数える結論（取り消しは含まない。cross-review のラウンドの始めの読み取りが取り消しを分ける。#4850 の決定 7）
FAILING = frozenset(facts.ids(facts.CI_OUTCOMES, outcome="failed"))
# ランナーの割り当てを待つ状態（ランナーの待ちは呼ぶ側の待ちの予算に数えない。#2719）。待つ状態のうち実行中と結果の届いていない状態を除く
QUEUED_STATES = frozenset(facts.ids(facts.CI_OUTCOMES, outcome="pending")) - {"in_progress", "expected"}
# 取り消しの結論（`facts.ci_cancelled`）。承認の後のマージ（#5119）が、取り消された実行を分けるのに使う
CANCELLED = facts.ci_cancelled()
# ファイルを決められない testcase の理由を、理由の文に並べる件数（残りは「ほか N 件」）
UNRESOLVED_SHOWN = 3
# 分割ジョブの名前の末尾（`pytest (0/2)`）
_SHARD = re.compile(r"\s*\(\d+/\d+\)$")


class Check(NamedTuple):
    """1 つのチェックの最新の実行。`state` は `queued`・`running`・`done`・`stale`（終わった時刻があるのに結論が無い）。"""

    name: str
    state: str
    conclusion: str
    job: int
    suite: Optional[int] = None  # 属する check suite（Actions のワークフローの実行）の id。無い一覧は None

    @property
    def failed(self) -> bool:
        return self.state == State.DONE and self.conclusion not in PASSING


def _state_of(status: str, conclusion: str, completed: str) -> str:
    """check run の `status`・`conclusion`・`completed_at`（小文字・空文字に揃えた値）から `Check.state` を決める。"""
    if status == "completed" or (completed and conclusion):
        return State.DONE
    if completed:
        return State.STALE
    if status in QUEUED_STATES:
        return State.QUEUED
    return State.RUNNING


def check_of(run: dict) -> Check:
    """REST の check run 1 件を読む。

    `status` が `completed` でなくても、終わった時刻と結論があれば終わったとして読む（GitHub の状態の不整合。#2690）。
    終わった時刻があり結論の無いものは `stale` にし、待ち続けない。
    """
    status, conclusion, completed = text_of(run["status"]).lower(), text_of(run["conclusion"]).lower(), text_of(run["completed_at"])
    state = _state_of(status, conclusion, completed)
    return Check(text_of(run["name"]), state, conclusion if state == State.DONE else "", int(run["id"]), _suite_id(run))


def _suite_id(run: Mapping[str, Any]) -> Optional[int]:
    """check run の属する check suite の id（`check_suite.id`）。無ければ None。"""
    suite = run.get("check_suite")
    got = suite.get("id") if isinstance(suite, Mapping) else None
    return int(got) if isinstance(got, int) else None


def ended_with(run: Mapping[str, Any]) -> Optional[str]:
    """workflow の実行（REST の 1 件）が終わっていれば結論、終わっていなければ None。"""
    if text_of(run["status"]).lower() != "completed":
        return None
    return text_of(run["conclusion"]).lower()


def _newness(run: dict, index: int) -> tuple:
    """新しさ（大きいほど新しい）。時刻の無い実行（まだ始まっていない再実行）は最も新しい。"""
    stamp = max(text_of(run["completed_at"]), text_of(run["started_at"]))
    return (0 if stamp else 1, stamp, int(run["id"]), index)


def _run_skipped(run: dict) -> bool:
    """結論が skipped の実行か。"""
    return text_of(run["conclusion"]).lower() == "skipped"


def latest(runs: Iterable[dict]) -> list[Check]:
    """同じ名前のチェックを最新の実行 1 件へ畳む（再実行で通ったチェックは通ったとして読む）。並びは名前の順。

    同じ名前に skipped でない実行があれば、skipped の実行は畳む対象から外す。本文の編集などの後の実行が
    skipped を返しても、先の失敗を隠さない（#3594・#3445）。
    """
    rows = list(runs)
    ran = {text_of(r["name"]) for r in rows if not _run_skipped(r)}
    best: dict[str, tuple[tuple, dict]] = {}
    for i, run in enumerate(rows):
        name, rank = text_of(run["name"]), _newness(run, i)
        if name in ran and _run_skipped(run):
            continue
        if name not in best or rank >= best[name][0]:
            best[name] = (rank, run)
    return [check_of(best[name][1]) for name in sorted(best)]


def _unprefixed(name: str) -> str:
    """ワークフローの名前の前置き `<ワークフロー> / ` を最後の ` / ` で外した名前（空白と分割ジョブの末尾は残す）。"""
    return name.rpartition(" / ")[2]


def bare_name(name: str) -> str:
    """検証に使う名前。分割ジョブの末尾 `(k/n)` と、ワークフローの名前の前置き `<ワークフロー> / ` を外す。"""
    return _SHARD.sub("", _unprefixed(name)).strip()


def bare_names(names: Iterable[str]) -> set[str]:
    """検証に使う名前（`bare_name`）の集合。テストのチェックの名前を 1 度だけ揃えて、分類の間で使い回す。"""
    return {bare_name(n) for n in names}


def _short_name(name: str) -> str:
    """ワークフローの名前の前置き `<ワークフロー> / ` を外し、前後の空白を除いた名前（分割ジョブの末尾は保つ）。"""
    return _unprefixed(name).strip()


def required_key(name: str) -> str:
    """必須のチェックの検証のキー。分割ジョブを名指しした（`pytest (1/2)`）ものはその分割を保ち、ほかは `bare_name`。

    名指しした分割を畳むと、`pytest (0/2)` だけが通った時点で `pytest (1/2)` も揃ったと読んでしまう。
    """
    short = _short_name(name)
    return short if _SHARD.search(short) else bare_name(name)


def _fulfils(check_name: str, key: str) -> bool:
    """チェックが必須のキー（`required_key`）に当たるか。分割を名指ししたキーはその分割だけに当たる。"""
    return _short_name(check_name) == key if _SHARD.search(key) else bare_name(check_name) == key


def fulfils(check_name: str, required: str) -> bool:
    """チェックが必須のチェック `required` に当たるか（`read` と同じ検証。発行元の検証もこれで揃える。#3506）。"""
    return _fulfils(check_name, required_key(required))


def is_test_check(name: str, tests: Iterable[str]) -> bool:
    """チェックがテストのチェックか。名前の一致か、分割ジョブ（`pytest (1/2)`）の一致で数える（#3153）。"""
    return bare_name(name) in bare_names(tests)


def _partition(items: Iterable[T], name_of: Callable[[T], str], test_names: set[str]) -> tuple[list[T], list[T]]:
    """(テストのチェック, テスト以外) に 1 回の走査で分ける。並びと重なりは保つ。"""
    hits: list[T] = []
    others: list[T] = []
    for item in items:
        (hits if bare_name(name_of(item)) in test_names else others).append(item)
    return hits, others


class Reading(NamedTuple):
    """必須のチェックを 1 回読んだ結果。`listed` は、必須かどうかによらず、チェックの一覧に 1 つでもチェックがあるか
    （必須のチェックより先に動くジョブが動いていれば真。`NoChecks` が CI の始まっていない PR と見分ける）。"""

    failed_tests: list[Check]
    failed_other: list[Check]
    running: list[str]
    queued: list[str]
    stale: list[str]
    missing: list[str]
    settled: bool
    listed: bool = False

    @property
    def verdict(self) -> str:
        """当たる判定のうち、表（`VERDICTS`）の上の行のもの。"""
        hits = {
            Verdict.TEST_FAILED: self.failed_tests,
            Verdict.CHECK_FAILED: self.failed_other,
            Verdict.PENDING: self.running or self.queued or (self.missing and not self.settled),
            Verdict.MISSING: self.missing,
            Verdict.STALE: self.stale,
        }
        # 通ったのは、ほかのどの判定にも当たらないときだけ（表の行の位置によらない）
        hits[Verdict.PASSED] = not any(hits.values())
        return next(name for name in Verdict if hits[name])

    @property
    def only_queued(self) -> bool:
        """終わっていないチェックが、すべてランナーの割り当てを待っている。"""
        return bool(self.queued) and not self.running


def _match_required(checks: list[Check], wanted: set[str]) -> tuple[list[Check], set[str]]:
    """(必須のキーのどれかに当たるチェック, 当たるチェックのあった必須のキー)。検証は `_fulfils`。"""
    mine = [c for c in checks if any(_fulfils(c.name, w) for w in wanted)]
    present = {w for w in wanted if any(_fulfils(c.name, w) for c in mine)}
    return mine, present


def _shard_only(checks: list[Check], key: str) -> list[Check]:
    """必須のキー `key` に分割ジョブ（`<名前> (k/n)`）だけが当たるとき、その分割ジョブ。名前どおりのチェックがあれば空。

    分割ジョブの後に集計のジョブ（名前が `key` そのもの）を置くワークフローでは、集計のジョブのチェックは分割ジョブが
    終わるまで作られない。分割ジョブだけが当たる間は、集計のジョブがまだ現れていないだけかもしれない（#4403）。"""
    if _SHARD.search(key):
        return []
    hits = [c for c in checks if _fulfils(c.name, key)]
    return [] if any(not _SHARD.search(_short_name(c.name)) for c in hits) else hits


def suites_to_ask(runs: Iterable[dict], required: Iterable[str]) -> set[int]:
    """状態を読めないと待ちを決められない check suite の id。分割ジョブだけが当たる必須のキーの、すべて終わった分割ジョブの suite。"""
    checks = latest(runs)
    asked: set[int] = set()
    for key in {required_key(r) for r in required}:
        shards = _shard_only(checks, key)
        if shards and all(c.state != State.QUEUED and c.state != State.RUNNING for c in shards):
            asked |= {c.suite for c in shards if c.suite is not None}
    return asked


def _awaits_aggregate(shards: list[Check], open_suites: Optional[Collection[int]], settled: bool) -> bool:
    """分割ジョブ `shards` だけが当たる必須のキーが、まだ集計のジョブを待つか（`shards` が空なら待たない）。

    分割ジョブの属するワークフローの実行（check suite）がすべて終わっていれば、集計のジョブはもう現れない。suite を
    読めない（`open_suites` が None・id が無い）ときは、一覧のチェックがすべて終わるまで待つ（`settled`）。"""
    if not shards:
        return False
    if open_suites is None or any(c.suite is None for c in shards):
        return not settled
    return any(c.suite in open_suites for c in shards)


def read(runs: Iterable[dict], required: Iterable[str], tests: Iterable[str], open_suites: Optional[Collection[int]] = None) -> Reading:
    """必須のチェック（分割ジョブを含む）の今の状態を読む。

    一覧にまだ現れない必須のチェックは、ほかのチェックが終わるまでは push の直後として待ち（`pending`）、
    一覧のチェックがすべて終わった後も現れなければ `missing` にする（#2317）。一覧のチェックがすべて終わっていても、
    `open_suites` に終わっていない check suite があれば、`needs` の先の集計のジョブがまだ作られていないだけのことがあるので待つ（#6061）。

    分割ジョブだけが当たる必須のキーは、分割ジョブの属するワークフローの実行が終わるまで現れていないと数える
    （集計のジョブがまだ作られていないだけのことがある。#4403）。`open_suites` は終わっていない check suite の id
    （コミットの suite を読んだ結果）。None なら一覧のチェックがすべて終わったかで代える。
    """
    checks, test_names = latest(runs), bare_names(tests)
    wanted = {required_key(r) for r in required}
    mine, present = _match_required(checks, wanted)
    settled = bool(checks) and not open_suites and all(c.state in (State.DONE, State.STALE) for c in checks)
    # 分割ジョブだけが当たり、属するワークフローの実行が終わっていないキーは、集計のジョブを待つ（実行中として数える）
    awaited = sorted(k for k in present if _awaits_aggregate(_shard_only(checks, k), open_suites, settled))
    present.difference_update(awaited)
    failed_tests, failed_other = _partition((c for c in mine if c.failed), lambda c: c.name, test_names)
    return Reading(
        failed_tests=failed_tests,
        failed_other=failed_other,
        running=[c.name for c in mine if c.state == State.RUNNING] + awaited,
        queued=[c.name for c in mine if c.state == State.QUEUED],
        stale=[c.name for c in mine if c.state == State.STALE],
        missing=sorted(wanted - present),
        settled=settled,
        listed=bool(checks),
    )


def split_failed(names: Iterable[str], tests: Iterable[str]) -> tuple[list[str], list[str]]:
    """落ちたチェックの名前を (テストのチェック, テスト以外) に分ける（SF4）。"""
    return _partition(names, lambda n: n, bare_names(tests))


class Classifier(NamedTuple):
    """読んだ結果を停止理由の種類へ分ける前提。`tests` はテストのチェックの名前、`merge_failed` はマージの段階が
    落ちたと読んだチェックの名前（マージの後の判定だけが渡す）。"""

    tests: Iterable[str]
    merge_failed: Optional[Iterable[str]] = None

    def cause(self, reading: Reading) -> Optional[str]:
        """読んだ結果の停止理由の種類。通っていれば None。

        マージの段階がテストのチェックの落ちを読んでいれば、読み直しでまとめのチェックが終わっていなくても
        `test_failed` にする（#3153）。マージの後で落ちたチェックがどこにも無ければ `not_ci`（CI 以外の理由で断られた）。
        """
        merged = self.from_merge()
        if merged == "test_failed":
            return merged
        verdict = reading.verdict
        if merged is not None and verdict in (Verdict.PENDING, Verdict.PASSED):
            return merged
        if verdict == Verdict.PASSED:
            return "not_ci" if self.merge_failed is not None else None
        return str(facts.value(VERDICTS, verdict, "cause"))

    def from_merge(self) -> Optional[str]:
        """マージの段階が落ちたと読んだチェックだけで決まる種類（テストのチェックなら `test_failed`、ほかなら `check_failed`）。
        引き継いだ落ちが無ければ None。読んだ一覧が空でも、この種類はチェックの未出現（`NoChecks`）より先に返す。"""
        merged_tests, merged_other = split_failed(self.merge_failed if self.merge_failed is not None else [], self.tests)
        if merged_tests:
            return "test_failed"
        return "check_failed" if merged_other else None


def cause_of(reading: Reading, tests: Iterable[str], merge_failed: Optional[Iterable[str]] = None) -> Optional[str]:
    """読んだ結果の停止理由の種類（`Classifier.cause`）。通っていれば None。"""
    return Classifier(tests, merge_failed).cause(reading)


def files_of(nodes: Iterable[str]) -> list[str]:
    """node id のテストのファイル（重ねない・昇順）。CI の修正が push の前に手元で打つ範囲（#3188）。"""
    return sorted({n.partition("::")[0] for n in nodes})


class ReadSource(StrEnum):
    """落ちたテストの読み元（読み取りの記録の `source`）。"""

    JUNIT = "junit"
    LOG = "log"
    NONE = "none"


@dataclass(frozen=True)
class FailedTestSource:
    """落ちたテストの組み立ての入力。

    `junit_artifacts` は JUnit の成果物の名前の glob（設定に無ければ None）、`suites` はテストの suite（`runner` と `ci_jobs`）、
    `tracked` は作業ディレクトリが追跡するファイル（根からの相対パス）。
    """

    junit_artifacts: Optional[str] = None
    suites: tuple[Mapping[str, Any], ...] = ()
    tracked: frozenset[str] = frozenset()

    @classmethod
    def from_work(cls, cwd: Path) -> FailedTestSource:
        """作業場所から根へ探した設定ファイルの glob と suite、リポジトリ全体の追跡するファイルを読む。

        設定ファイルを読めなければ glob も suite も無いとして、git を読めなければ追跡するファイルを空として続ける。
        """
        ci_section = declared.test_section(cwd).get("ci")
        glob = ci_section.get("junit_artifacts") if isinstance(ci_section, dict) else None
        try:
            listed = git.Git(cwd).run("ls-files", "-z", "--full-name", ":/")
        except git.GitError:  # git でない場所は JUnit のファイルを決めず、ログへ移る
            listed = ""
        return cls(
            junit_artifacts=glob if isinstance(glob, str) and glob else None,
            suites=tuple(declared.load_suites(cwd)),
            tracked=frozenset(p for p in listed.split("\0") if p),
        )


class FailedTestRead(NamedTuple):
    """落ちたテストのチェック 1 件の読み取りの記録（CI の結果 JSON の `metrics.failed_test_reads` の 1 要素）。

    `run_id` はジョブが属するワークフローの実行、`runner` は当たる suite の `runner`、`found` は読めた件数
    （読み元 `junit` なら実行の成果物から読めた件数）、`reason` は読めなかった理由（読めたときは空）。
    """

    check: str
    run_id: Optional[int]
    runner: Optional[str]
    source: ReadSource
    found: int
    reason: str

    @classmethod
    def unread(cls, check: str, run_id: Optional[int], runner: Optional[str], reason: str) -> FailedTestRead:
        """読めなかった記録（読み元 `none`・0 件）。"""
        return cls(check, run_id, runner, ReadSource.NONE, 0, reason)

    def as_metric(self) -> dict:
        return {
            "check": self.check,
            "run_id": self.run_id,
            "runner": self.runner,
            "source": str(self.source),
            "found": self.found,
            "reason": self.reason,
        }


class FailedTests(NamedTuple):
    """組み立ての出力。`nodes` は落ちたテスト（重ねない・昇順）、`reads` はチェックごとの記録（入力の順）、
    `job_errors` はジョブかワークフローの実行を読めなかった理由。"""

    nodes: list[str]
    reads: list[FailedTestRead]
    job_errors: list[str]


class _RunJunit(NamedTuple):
    """1 つのワークフローの実行の成果物の読み取り。`ok` は「成果物から読めた」、`fetched` は取得を試みた ZIP の本数。"""

    nodes: tuple[str, ...]
    ok: bool
    reason: str
    fetched: int


class _Run(NamedTuple):
    """実行ごとに 1 回だけ読む事実。`error` はワークフローの実行を読めなかった理由。"""

    error: str
    runner: Optional[str]
    runner_reason: str
    junit: Optional[_RunJunit]


def _workflow_file(path: str) -> str:
    """ワークフローの実行の `path`（`.github/workflows/<ファイル>@<ref>`）から `@` 以降を外す。"""
    return path.partition("@")[0]


def runner_of(workflow_file: str, suites: Sequence[Mapping[str, Any]]) -> tuple[Optional[str], str]:
    """ワークフローのファイルに `ci_jobs`（`#` より前）が当たる suite の `runner` を 1 つに決める。

    返すのは (`runner`, 理由)。当たらないか `runner` が 2 種類以上なら `runner` は None で、理由を持つ。
    """
    runners: set[str] = set()
    for suite in suites:
        jobs = suite.get("ci_jobs")
        if not isinstance(jobs, list) or not any(isinstance(j, str) and j.partition("#")[0] == workflow_file for j in jobs):
            continue
        runner = suite.get("runner")
        runners.add(runner if isinstance(runner, str) else "")
    if not runners:
        return None, f"ワークフロー {workflow_file} に当たる suite が無い（ci_jobs）"
    if len(runners) > 1:
        return None, f"ワークフロー {workflow_file} に runner の違う suite が当たる: {'・'.join(sorted(runners))}"
    only = runners.pop()
    return (only, "") if only else (None, f"ワークフロー {workflow_file} に当たる suite に runner が無い")


def _artifact_size(art: Mapping[str, Any]) -> int:
    size = art.get("size_in_bytes")
    return size if isinstance(size, int) and not isinstance(size, bool) else 0


def _read_zips(github: GitHub, hits: list[dict], tracked: frozenset[str]) -> _RunJunit:
    """当たる成果物を順に取得して読む。読めなければ `ok` 偽で理由を返す。"""
    nodes: set[str] = set()
    unresolved: list[str] = []
    fetched = 0
    for art in hits:  # noqa: NDF201 上限: 成果物は取得のスロット（github.failed-logs）の残り本数まで（呼び手が比べ済み）
        fetched += 1
        name = text_of(art.get("name"))
        try:
            for xml in junit.xml_members(github.artifact_zip(int(art["id"]))):
                got = junit.junit_failures(xml, tracked)
                nodes.update(got.nodes)
                unresolved.extend(got.unresolved)
        except (GitHubError, junit.JunitError) as exc:
            return _RunJunit((), False, f"成果物 {name} を読めない: {exc}", fetched)
    if unresolved:
        rest = f" ほか {len(unresolved) - UNRESOLVED_SHOWN} 件" if len(unresolved) > UNRESOLVED_SHOWN else ""
        return _RunJunit((), False, "; ".join(unresolved[:UNRESOLVED_SHOWN]) + rest, fetched)
    if not nodes:
        return _RunJunit((), False, "成果物に落ちたテストが無い", fetched)
    return _RunJunit(tuple(sorted(nodes)), True, "", fetched)


def _read_run_junit(github: GitHub, run_id: int, glob: str, tracked: frozenset[str], room: int) -> _RunJunit:
    """1 つのワークフローの実行の成果物から落ちたテストを読み、その実行を「成果物から読めた」とするかを決める。

    当たる成果物が残りの取得のスロット `room` を超えれば、ZIP を 1 本も取得しない（一部だけ読んでも使わない）。
    """
    try:
        arts = github.run_artifacts(run_id)
    except GitHubError as exc:
        return _RunJunit((), False, f"成果物の一覧を読めない: {exc}", 0)
    hits = [a for a in arts if fnmatch.fnmatchcase(text_of(a.get("name")), glob) and not a.get("expired")]
    if not hits:
        return _RunJunit((), False, f"JUnit の成果物（{glob}）に当たる成果物が無い", 0)
    if len(hits) > room:
        return _RunJunit((), False, f"当たる成果物 {len(hits)} 本が取得のスロットの残り {room} 本を超える（上限 github.failed-logs）", 0)
    big = [a for a in hits if _artifact_size(a) > junit.MAX_ARTIFACT_BYTES]
    if big:
        name = text_of(big[0].get("name"))
        return _RunJunit((), False, f"成果物 {name} が {_artifact_size(big[0])} バイトで上限 {junit.MAX_ARTIFACT_BYTES} を超える", 0)
    return _read_zips(github, hits, tracked)


def _joined(*reasons: str) -> str:
    return "; ".join(r for r in reasons if r)


class _Assembly:
    """`failed_tests_of` の 1 回の組み立ての途中の状態（実行ごとの読み取りと、残りの取得のスロット）。"""

    def __init__(self, github: GitHub, source: FailedTestSource, room: int) -> None:
        self.github = github
        self.source = source
        self.room = room
        self.runs: dict[int, _Run] = {}
        self.nodes: set[str] = set()
        self.job_errors: list[str] = []

    def _run(self, run_id: int) -> _Run:
        """実行の事実（ワークフローのファイル・`runner`・成果物の読み取り）を 1 回だけ読む。"""
        if run_id in self.runs:
            return self.runs[run_id]
        try:
            path = text_of(self.github.workflow_run(run_id).get("path"))
        except GitHubError as exc:
            found = _Run(str(exc), None, "", None)
        else:
            runner, why = runner_of(_workflow_file(path), self.source.suites)
            got = None
            if self.source.junit_artifacts is not None:
                got = _read_run_junit(self.github, run_id, self.source.junit_artifacts, self.source.tracked, self.room)
                self.room -= got.fetched
            found = _Run("", runner, why, got)
        self.runs[run_id] = found
        return found

    def read(self, check: Check) -> FailedTestRead:
        """チェック 1 件を、成果物を先に、ログを後に読む。"""
        try:
            job = self.github.job(check.job)
        except GitHubError as exc:
            self.job_errors.append(str(exc))
            return FailedTestRead.unread(check.name, None, None, str(exc))
        try:
            run_id = int(job["run_id"])
        except (KeyError, TypeError, ValueError):
            why = f"ジョブ {check.job} の応答に run_id が無い"
            self.job_errors.append(why)
            return FailedTestRead.unread(check.name, None, None, why)
        run = self._run(run_id)
        if run.error:
            self.job_errors.append(run.error)
            return FailedTestRead.unread(check.name, run_id, None, run.error)
        if run.junit is not None and run.junit.ok:
            self.nodes.update(run.junit.nodes)
            return FailedTestRead(check.name, run_id, run.runner, ReadSource.JUNIT, len(run.junit.nodes), "")
        return self._read_log(check, run_id, run)

    def _read_log(self, check: Check, run_id: int, run: _Run) -> FailedTestRead:
        art = run.junit.reason if run.junit is not None else ""
        if run.runner is None:
            return FailedTestRead.unread(check.name, run_id, None, _joined(art, run.runner_reason))
        parser = ci_logs.parser_of(run.runner)
        if parser is None:
            reason = _joined(art, f"runner {run.runner} のログのパーサーが無い")
            return FailedTestRead.unread(check.name, run_id, run.runner, reason)
        try:
            log_text = self.github.job_log(check.job)
        except GitHubError as exc:
            return FailedTestRead.unread(check.name, run_id, run.runner, _joined(art, f"ログを読めない: {exc}"))
        found = parser(log_text)
        self.nodes.update(found)
        return FailedTestRead(check.name, run_id, run.runner, ReadSource.LOG, len(found), art)


def failed_tests_of(github: GitHub, checks: Iterable[Check], source: FailedTestSource) -> FailedTests:
    """落ちたテストのチェックごとに、JUnit の成果物を先に、ログを後に読み、落ちたテストと読み取りの記録を組む。

    - 読むチェックと取得する ZIP の本数は、どちらも `github.failed-logs` の件数まで。超えたチェックは読み元 `none`
    - 成果物の読み元は実行ごとに決める（成果物は実行に付き、どのジョブの XML かは分からない）
    - ジョブかワークフローの実行を読めないチェックだけを読み元 `none` にし、ほかのチェックは読み続ける（`GitHubError` を外へ投げない）
    """
    cap = int(limits.value("github.failed-logs", "count"))
    listed = list(checks)
    assembly = _Assembly(github, source, cap)
    # 上限: ジョブ github.failed-logs 件まで（contracts/limits/github.failed-logs.json）
    reads = [assembly.read(c) for c in listed[:cap]]
    over = f"読むチェックの上限 github.failed-logs（{cap} 件）を超えた"
    reads += [FailedTestRead.unread(c.name, None, None, over) for c in listed[cap:]]
    return FailedTests(sorted(assembly.nodes), reads, assembly.job_errors)


@dataclass
class WatchResult:
    """待ちの結果。`runner_exhausted` はランナーの割り当ての待ちが `ci.runner-wait` を超えたこと。"""

    reading: Reading
    rounds: int
    elapsed: float
    queued_for: float
    runner_exhausted: bool = False

    def cause(self, tests: Iterable[str], merge_failed: Optional[Iterable[str]] = None) -> Optional[str]:
        return self.cause_by(Classifier(tests, merge_failed))

    def metrics(self) -> dict[str, Any]:
        """結果 JSON の `metrics` の、待ちの計測値。"""
        return {"rounds": self.rounds, "elapsed": round(self.elapsed, 1), "queued_for": round(self.queued_for, 1)}

    def cause_by(self, classifier: Classifier) -> Optional[str]:
        """停止理由の種類。ランナーの割り当ての待ちだけで上限を超えた `ci_pending` は `infra_wait`。"""
        kind = classifier.cause(self.reading)
        return "infra_wait" if kind == "ci_pending" and self.runner_exhausted else kind


def check_wait_interval() -> float:
    """方針 `test-triage.check-wait` の最初の間隔の秒（`poll` を使わずに 1 回だけ待つ呼び手が使う）。"""
    return float(limits.policy("test-triage.check-wait").interval)


def poll(
    read: Callable[[], T], settled: Callable[[T], bool], until: float, clock: Callable[[], float], sleep: Callable[[float], None]
) -> tuple[T, bool]:
    """`settled` が真になるか時刻 `until`（`clock` の値）まで、`read` を方針 `test-triage.check-wait` の間隔で読み直す（#4795）。

    間隔は `Watch` と同じ規則（`_next_interval`。読んだ値が変わらない間は伸ばす）で、最後の眠りは `until` までの残りに縮め、
    期限の時刻に最後の 1 回を読む。返すのは最後に読んだ値と、`settled` が真になったか（期限に当たったら偽）。"""
    policy = limits.policy("test-triage.check-wait")
    interval, previous = float(policy.interval), None
    while True:
        value = read()
        if settled(value):
            return value, True
        now = clock()
        if now >= until:
            return value, False
        interval = _next_interval(previous, value, interval, policy)
        previous = value
        sleep(min(interval, until - now))


def _next_interval(previous: Optional[Any], reading: Any, interval: float, policy: limits.Policy) -> float:
    """この周の眠りの間隔。最初の周は最初の値、変化が無い間は前の間隔に倍率をかけて伸ばす（頭打ちは `max_interval`）。

    読んだ結果が変わった（チェックが動いた）周は、倍率 1 ステップだけ縮める（最初の値より短くしない。不足 g）。
    最初の値まで戻すと、チェックが順に終わる CI では変化のたびに 10 秒へ戻って伸びず、読み取りの回数が増える。
    """
    if previous is None:
        return float(policy.interval)
    if reading != previous:
        return max(float(policy.interval), interval / float(policy.factor))
    return min(interval * float(policy.factor), float(policy.max_interval))


@dataclass
class Watch:
    """必須のチェックの結論が出るまで読み直す。

    - 間隔は方針 `test-triage.check-wait`（最初の間隔・倍率・頭打ち）。読んだ結果が変わらない間は伸ばし、変われば
      最初の間隔へ戻す（不足 g）。待ちの合計は呼ぶ側が `budget` で渡す
    - 最後の眠りは上限までの残りに縮め、上限の時刻に最後の 1 回を読む（上限より前に打ち切らない。#2224）
    - 終わっていないチェックがすべてランナーの割り当てを待つ間は `budget` に数えず、`ci.runner-wait` で別に数える（#2719）
    - 読むたびに `on_round` へ読んだ結果と経過の秒を渡す（待つ間に何を待っているかを出す。#2317）
    - `decided` が真を返したら、結論の出ていないチェックが残っていても待たずに返す（マージの段階から引き継いだ
      失敗で停止理由が決まっているとき、読み直しに API と待ちを使わない）
    - 予算は `started`（`clock` の値）から数える。省けば作った時点。前の段階で待ち始めた呼び手は、その時刻を渡して
      同じ予算を引き継ぐ。始まりの時刻は `started` で読める
    - `cap` があれば、読んだ時刻を渡して返る秒より長くは眠らない（`decided` が見る別の期限を過ぎて眠らない。`NoChecks.left`）
    """

    reader: Callable[[], Reading]
    budget: float
    on_round: Optional[Callable[[Reading, float], None]] = None
    decided: Optional[Callable[[Reading], bool]] = None
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    started: Optional[float] = None
    cap: Optional[Callable[[float], Optional[float]]] = None
    _queued: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        # 省いたら作った時点から数える（`run` の前の API の呼び出しも `remaining` で同じ予算に入れる）
        if self.started is None:
            self.started = self.clock()

    def remaining(self) -> float:
        """待ちに使える残りの秒。ランナーの割り当ての待ちは予算に数えない（API の上限の待ちの締め切りに使う）。"""
        return self._remaining_at(self.clock())

    def _remaining_at(self, now: float) -> float:
        """時刻 `now` での待ちに使える残りの秒（ランナーの割り当ての待ちを予算に数えない）。"""
        return self.budget - (now - self.started - self._queued)

    def until(self, read_once: Callable[[], T], done: Callable[[T], bool], on_wait: Optional[Callable[[T, float], None]] = None) -> T:
        """`read_once` を、結果が `done` になるまで、待ちと同じ予算の残りと間隔の方針で呼び直す。最後に読んだ結果を返す
        （予算を使い切れば `done` でないまま返す）。チェックの結論の外に決まるのを待つ値に使う。眠る前に毎回、読んだ結果と
        予算の残りの秒を `on_wait` へ渡す（待つ間に何を待っているかを出す）。"""
        policy = limits.policy("test-triage.check-wait")
        interval = float(policy.interval)
        while True:
            got = read_once()
            left = self.remaining()
            if done(got) or left <= 0:
                return got
            if on_wait is not None:
                on_wait(got, left)
            self.sleep(min(interval, left))
            interval = min(interval * float(policy.factor), float(policy.max_interval))

    def run(self) -> WatchResult:
        policy = limits.policy("test-triage.check-wait")
        runner_cap = limits.seconds("ci.runner-wait")
        interval, rounds = float(policy.interval), 0
        previous: Optional[Reading] = None
        while True:
            rounds += 1
            reading, now, done = self._round(rounds)
            if done is not None:
                return done
            interval = _next_interval(previous, reading, interval, policy)
            previous = reading
            wait = self._next_wait(reading, interval, now, runner_cap)
            if wait <= 0:
                return self._exhausted_result(reading, rounds, now, runner_cap)
            limit = self.cap(now) if self.cap is not None else None
            if limit is not None:
                wait = max(0.0, min(wait, limit))
            self.sleep(wait)
            if reading.only_queued:
                # 眠りは頼んだ秒より短くならない。時計の差が丸めで縮んでも、頼んだ秒は数える
                self._queued += max(self.clock() - now, wait)

    def _round(self, rounds: int) -> tuple[Reading, float, Optional[WatchResult]]:
        """1 周（`rounds` 周目）: 読み、経過の秒を `on_round` へ渡し、結論が出た（か `decided` が真）なら結果を返す。

        返すのは読んだ結果・読んだ時刻・待ちを終える結果（読み直すなら None）。
        """
        reading = self.reader()
        now = self.clock()
        elapsed = now - self.started
        if self.on_round is not None:
            self.on_round(reading, elapsed)
        if reading.verdict != Verdict.PENDING:
            return reading, now, WatchResult(reading, rounds, elapsed, self._queued)
        if self.decided is not None:
            stop = self.decided(reading)
            # `decided` は PR や設定を読むことがあり、その時間も予算に数える（残りは読んだ後の時刻から求める）
            now = self.clock()
            if stop:
                return reading, now, WatchResult(reading, rounds, now - self.started, self._queued)
        return reading, now, None

    def _exhausted_result(self, reading: Reading, rounds: int, now: float, runner_cap: float) -> WatchResult:
        """待ちが上限に達したときの結果。ランナーの割り当ての待ちだけで上限を超えたら `runner_exhausted`。"""
        exhausted = reading.only_queued and self._queued >= runner_cap
        return WatchResult(reading, rounds, now - self.started, self._queued, exhausted)

    def _next_wait(self, reading: Reading, interval: float, now: float, runner_cap: float) -> float:
        """時刻 `now` から次に眠る秒。上限までの残りに縮める。0 以下なら上限に達した。"""
        if reading.only_queued:
            return min(interval, runner_cap - self._queued)
        return min(interval, self._remaining_at(now))


# コミットの check suite の一覧（`GET /repos/<owner>/<repo>/commits/<sha>/check-suites`）の経路のひな形
CHECK_SUITES_PATH = "/repos/{repo}/commits/{sha}/check-suites"
# ワークフローの実行の check suite を作る App の名前（`app.slug`）
ACTIONS_APP = "github-actions"


def check_suite_states(github: GitHub, sha: str) -> dict[int, str]:
    """コミット `sha` の check suite の id と状態（`completed`・`in_progress`・`queued` など。小文字）。Actions ではワークフローの
    実行の状態（#4403）。要求は 1 回で、1 ページ目（`PER_PAGE` 件）だけを読む（載らない suite は呼び手が読めないものとして扱う）。
    GitHub は、チェックを登録しない App にも `queued` のまま終わらない suite を作る。待つと終わらないので外す（`_idle_app`）。"""
    body = github.rest("GET", CHECK_SUITES_PATH.format(repo=github.repo, sha=sha), params={"per_page": PER_PAGE})
    rows = body.get("check_suites") if isinstance(body, dict) else None
    return {
        s["id"]: text_of(s.get("status")).lower()
        for s in (rows if isinstance(rows, list) else [])
        if isinstance(s, dict) and isinstance(s.get("id"), int) and not isinstance(s.get("id"), bool) and not _idle_app(s)
    }


def _idle_app(suite: Mapping[str, Any]) -> bool:
    """GitHub Actions でない App の、チェックが 1 つも無い check suite か（Actions の実行は、ジョブが始まる前でも待つ）。"""
    app = suite.get("app")
    return suite.get("latest_check_runs_count") == 0 and isinstance(app, Mapping) and app.get("slug") != ACTIONS_APP


def read_head_checks(github: GitHub, sha: str, required: Iterable[str], tests: Sequence[str]) -> Reading:
    """コミット `sha` の必須のチェックを 1 回読む。分割ジョブだけが当たる必須のキーか、一覧のチェックがすべて終わっても現れない
    必須のチェックがあれば、コミットの suite の状態も 1 回で読む。終わっていない suite があれば、現れるのを待つ（#6061）。

    suite がすべて終わっていれば、一覧を読んでから終わるまでの間に現れたチェックを落とさないよう、一覧を読み直して決める。
    読むべき suite が一覧に 1 つでも無ければ suite を読めないものとし（`open_suites` は None）、一覧のチェックがすべて終わるまで待つ。"""
    runs, names = github.check_runs(sha), list(required)
    reading, asked = read(runs, names, tests), suites_to_ask(runs, names)
    if not asked and reading.verdict != Verdict.MISSING:
        return reading
    states = check_suite_states(github, sha)
    if not asked <= states.keys():
        return reading
    open_suites = {i for i, state in states.items() if state != "completed"}
    reading = read(runs, names, tests, open_suites)
    return read(github.check_runs(sha), names, tests, open_suites) if reading.verdict == Verdict.MISSING else reading


def watch_head(github: GitHub, sha: str, required: list[str], tests: list[str]) -> Callable[[], Reading]:
    """コミット `sha` の必須のチェックを読む関数（`Watch.reader` に渡す）。読めなければ `GitHubError`。"""
    return lambda: read_head_checks(github, sha, required, tests)


def job_notes(hub: GitHub, run_id: int, conclusion: str) -> list[str]:
    """実行 `run_id` のジョブのうち、結論が `conclusion` のジョブの注記をジョブの順に並べる。

    ジョブを結論で絞ってから id を整数にし、その後で注記を読む（絞った外のジョブの id の形は問わない）。
    読めなければ `GitHubError`、ジョブの id の形が違えば `KeyError`・`TypeError`・`ValueError` をそのまま上げる。"""
    ids = [int(j["id"]) for j in hub.run_jobs(run_id) if j.get("conclusion") == conclusion]
    return [n for job in ids for n in hub.check_annotations(job)]


def cancelled_notes(hub: GitHub, run_id: int) -> Optional[list[str]]:
    """取り消された実行 `run_id` のジョブのうち、結論が取り消し（`CANCELLED`）のジョブの注記。読めなければ None。

    取り消した主体の判定（`release_approval.cancel_cause_of`）は呼び手が行う。`release-steps dispatch-merge` と、耐久ワークフローの
    承認の後のマージ（#5119）が同じ集め方を使う。"""
    try:
        return job_notes(hub, run_id, CANCELLED)
    except (GitHubError, KeyError, TypeError, ValueError):  # noqa: NDF401 ネットワーク: 読めない注記は主体の決まらない取り消しにする
        return None


# チェックの一覧が空のまま待つ上限の秒の方針（`contracts/limits/`）。プロジェクトの設定 `ci.no_checks_seconds` があればそちらを使う
NO_CHECKS = "ci.no-checks"
# 待つ上限の秒を書く、プロジェクトの設定（`.ndf/project.json`）の `ci` の下のキー
NO_CHECKS_KEY = "no_checks_seconds"


def no_checks_limit(cwd: Path) -> float:
    """チェックの一覧が空のまま待つ上限の秒。作業場所の設定の `ci.no_checks_seconds`（正の数）があればその値、無ければ・読めなければ
    上限の設定 `ci.no-checks`。外部の CI がチェックを遅れて登録するプロジェクトは、設定で延ばす（#5230）。"""
    return no_checks_limit_of(declared.section(cwd, "ci").get(NO_CHECKS_KEY))


def no_checks_limit_of(value: object) -> float:
    """設定の `ci.no_checks_seconds` の値 `value` から決まる上限の秒。正の数でなければ上限の設定 `ci.no-checks`（マージ先の設定の
    本文を読む呼び手も、項目を省いた設定を上限の設定の既定値まで解く）。"""
    held = no_checks_setting(value)
    return held if held is not None else limits.seconds(NO_CHECKS)


def no_checks_setting(value: object) -> Optional[float]:
    """設定の `ci.no_checks_seconds` の値。正の数でなければ None（作業場所の設定とマージ先の設定の本文が同じ判定を使う）。"""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def no_checks_from(project: object) -> float:
    """マージ先の設定（読んだ JSON）の `ci.no_checks_seconds`（無ければ上限の設定 `ci.no-checks` の既定値）。"""
    section = project.get("ci") if isinstance(project, dict) else None
    return no_checks_limit_of(section.get(NO_CHECKS_KEY) if isinstance(section, dict) else None)


def no_checks_of(branch: str, project: object, read: Callable[[str], Optional[str]]) -> Callable[[str], float]:
    """マージ先のブランチ → 上限の秒（`Lander.no_checks`）。判定で読んだ `branch` の設定 `project` から始め、ほかのブランチ宛ての
    PR（本番の変更をベースブランチへ戻す PR）の上限を使うときだけ、`read`（ブランチ → 設定の本文。無ければ None）でそのブランチの
    設定を 1 回読む。設定が無い・壊れていれば既定値で待つ。GitHub を読めない一時的な失敗は覚えずに上げ、呼び手が打ち直せる停止にする。"""
    held = {branch: no_checks_from(project)}

    def of(base: str) -> float:
        if base not in held:
            try:
                text = read(base)
                held[base] = no_checks_from(json.loads(text) if text is not None else None)
            except ValueError:  # 壊れた設定は値が無いとして既定値で待つ（設定が無いときも既定値。読めない失敗は呼び手へ上げる）
                held[base] = no_checks_from(None)
        return held[base]

    return of


# `NoChecks` が、読み直した PR がチェックを読んでいる対象から動いたと分かって止めたときの種類（マージが対象の動きで断られたときと
# 同じ語。結果には出さず、呼び手が照らし直す）
MOVED = TARGET_MOVED


def moved_from(target: Pull, now: Pull) -> bool:
    """読み直した PR `now` が、チェックを読んでいる対象 `target` から動いたか（HEAD・マージ先の違いか、マージされないまま閉じた）。"""
    closed = now.state != "open" and not now.merged
    return now.head_sha != target.head_sha or now.base_ref != target.base_ref or closed


@dataclass(eq=False)
class NoChecks:
    """`Watch.decided` に足す、PR の HEAD のチェックの一覧が空の間の見張り（#5230）。

    数えるのは一覧が空の間だけである。必須のチェックより先に動くジョブが一覧にあれば、CI は進んでいるので数え直す。

    - 待ちの始めに読んだ PR（`pull`）が衝突していれば（REST の `mergeable` が false）、待たずに `base_conflict` にする
      （GitHub は衝突した PR の CI を始めない）
    - PR を読み直すのは、GitHub が衝突の有無を計算中（`mergeable` が null）の間と、一覧が空のまま上限 `limit` を過ぎたときだけ
      （push の直後に一覧が空なだけの PR に、API の呼び出しを足さない）
    - 上限を過ぎたら、読み直した PR が衝突していれば `base_conflict`、していなければ `no_checks` にする

    止める種類と最後に読んだ PR は `kind` と `pull` に残る。`left` は上限までの残りの秒で、`Watch.cap` に渡して上限を過ぎて
    眠らないようにする。

    チェックを読んでいる対象（`target`。始めは `pull`）と、見張りが読み直した PR（`pull`）は分けて持つ。

    - `follow` は、チェックを読む側が持つ PR を返す関数である。その HEAD が `target` と違えば（push の直後に読み手が新しい HEAD へ
      追いついた）、対象を差し替えて数え直す
    - 読み直した PR の HEAD・マージ先が `target` と違うか、PR がマージされずに閉じていれば、`retarget`（読み直した PR を受ける）に
      聞く。偽なら対象をその PR に差し替えて数え直し、真か `retarget` が無ければ待たずに種類 `MOVED` で止める。呼び手は
      読み直した PR（`pull`）を、承認した対象との照らし合わせに通してから結果を組む"""

    hub: GitHub
    pull: Pull
    limit: float
    clock: Callable[[], float]
    since: Optional[float] = None
    kind: Optional[str] = None
    follow: Optional[Callable[[], Pull]] = None
    retarget: Optional[Callable[[Pull], bool]] = None
    target: Optional[Pull] = None
    # 上限を初めて使うとき（一覧が空だと分かったとき）に読む関数。あれば `limit` の代わりに使う（設定を読む呼び出しを後回しにする）
    limit_of: Optional[Callable[[], float]] = None

    def __post_init__(self) -> None:
        self.target = self.target if self.target is not None else self.pull

    def __call__(self, reading: Reading) -> bool:
        assert self.target is not None
        followed = self.follow() if self.follow is not None else None
        if followed is not None and followed.head_sha != self.target.head_sha:
            self.target = self.pull = followed
            self.since = None
        if reading.listed or reading.verdict != Verdict.PENDING or reading.running or reading.queued:
            self.since = None
            return False
        if not self.pull.merged and self.pull.mergeable is False:
            # 読んである PR で衝突が決まっていれば、上限の設定を読まずに止める
            self.kind = "base_conflict"
            return True
        if self.limit_of is not None:
            self.limit, self.limit_of = self.limit_of(), None
        now = self.clock()
        self.since = now if self.since is None else self.since
        overdue = now - self.since >= self.limit
        if overdue or (self.pull.mergeable is None and not self.pull.merged):
            self.pull = self.hub.pull(self.pull.number)
            if moved_from(self.target, self.pull):
                if self.retarget is None or self.retarget(self.pull):
                    self.kind = MOVED
                    return True
                self.target, self.since = self.pull, None
                return False
        if not self.pull.merged and self.pull.mergeable is False:
            self.kind = "base_conflict"
        elif overdue:
            self.kind = "no_checks"
        return self.kind is not None

    def left(self, now: float) -> Optional[float]:
        """時刻 `now` から上限までの残りの秒。一覧が空になっていなければ None。"""
        return None if self.since is None else self.limit - (now - self.since)

    def detail(self, elapsed: float) -> str:
        """止めた理由の文（`elapsed` は待った秒）。"""
        if self.kind == "base_conflict":
            return f"#{self.pull.number} がマージ先 {self.pull.base_ref} と衝突していて、GitHub が CI を始めない"
        return (
            f"#{self.pull.number}（{self.pull.head_sha[:12]}）のチェックの一覧が {int(elapsed)} 秒の間 空のままだった。"
            "対象のコミットのチェック実行（check run）が 1 件も見つからなかった"
            "（ワークフローの実行状況と、外部の CI が結果を登録する先を確かめる）"
        )


def stop_when_unlisted(watch: Watch, stall: NoChecks, decided: Optional[Callable[[Reading], bool]] = None) -> None:
    """対象を固定して待つ `watch` に、チェックの一覧が空の間の見張り `stall` を差し込む（`ndf ci watch` と `ndf ci merge --required`
    が同じ形で使う）。`decided` があれば先に見る。"""
    watch.decided = stall if decided is None else (lambda r: decided(r) or stall(r))
    watch.cap = stall.left
