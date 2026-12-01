"""ラウンドの始めの CI の失敗の読み取り（#4850 の決定 7・受け入れ条件 16）。

前のラウンドの修正で CI が落ちていると、次のラウンドを始める時点で分かっているものだけを修正担当へ渡す。CI が実行中なら
待たない（常に待つと遅くなる）。読み方はプランの `ci` のステップと同じ経路（`adapters/ci.read`・`failed_tests_of`）を使う。

記録（`rounds[].ci`）の形:

| キー | 中身 |
| --- | --- |
| `head` | 読んだコミット |
| `failed` | 失敗した必須のチェックの名前（取り消しを除く） |
| `skipped` | 終わったのに結論の無いチェックと、取り消したチェック（表 `ci-outcomes` で失敗と数えない結論）の名前 |
| `settled` | 必須のチェックがすべて終わっていたか（真の結果だけを同じ起動の中で使い回す） |
| `check_runs` | 失敗したテストのチェックの check run の id（落ちたテストを読み直すかの判定に使う） |
| `tests` | 失敗したテストの id |
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import ci
from ndf.adapters.github import GitHub
from ndf.testing import declared, means, scoped


class CiPort(Protocol):
    """CI を読む口。`check_runs` はコミットのチェックの生の一覧、`failed_tests` は落ちたテストのチェックから落ちたテストを読む。"""

    def check_runs(self, sha: str) -> list[dict[str, Any]]: ...

    def failed_tests(self, checks: list[ci.Check]) -> ci.FailedTests: ...


@dataclass(frozen=True)
class GitHubCi:
    """GitHub の REST で読む `CiPort`。落ちたテストの読み方（JUnit の成果物・suite）は作業場所の設定から決める。"""

    github: GitHub
    cwd: Path

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        return self.github.check_runs(sha)

    def failed_tests(self, checks: list[ci.Check]) -> ci.FailedTests:
        return ci.failed_tests_of(self.github, checks, ci.FailedTestSource.from_work(self.cwd))


class CiInput(NamedTuple):
    """修正担当へ渡す CI の失敗。`failed` は失敗したチェックの名前、`tests` は失敗したテストの id、`files` はそのテストのファイル
    （ラウンドの関連するテストに足す）。"""

    failed: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    files: tuple[str, ...] = ()


def ci_names(worktree: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """（必須のチェック, テストのチェック）の名前。必須のチェックは PR の HEAD の `.ndf/project.json` の `ci.required_checks`、
    テストのチェックはプランの値 `tests` と同じく空。設定を読めなければ必須のチェックも無いとする。"""
    try:
        found = declared.read_ndf_settings(worktree)
    except declared.NdfSettingsError:
        return (), ()
    project = found[1] if found is not None else None
    return (means.decide(project).required if isinstance(project, Mapping) else ()), ()


def read_round_ci(
    port: CiPort,
    head: str,
    names: tuple[tuple[str, ...], tuple[str, ...]],
    seen: dict[str, dict[str, Any]],
    previous: Optional[Mapping[str, Any]],
) -> Optional[dict[str, Any]]:
    """チェックの一覧を 1 回読み、`rounds[].ci` の記録を返す（必須のチェックが無ければ None）。待たない。

    同じ起動の同じ HEAD の確定した結果は `seen` から返す。落ちたテストは、落ちたテストのチェックの check run の id が前の記録
    （`previous`）に無いときだけ読む。チェックの一覧を読めなければ `GitHubError` を送る（呼び手が注意に載せて進む）。"""
    required, tests = names
    if not required:
        return None
    if head in seen:
        return seen[head]
    reading = ci.read(port.check_runs(head), required, tests)
    cancelled = [c for c in (*reading.failed_tests, *reading.failed_other) if c.conclusion not in ci.FAILING]
    failed_tests = [c for c in reading.failed_tests if c not in cancelled]
    failed_other = [c for c in reading.failed_other if c not in cancelled]
    ids = [c.job for c in failed_tests]
    record: dict[str, Any] = {
        "head": head,
        "failed": sorted([c.name for c in (*failed_tests, *failed_other)]),
        "skipped": sorted([*reading.stale, *(c.name for c in cancelled)]),
        "settled": not (reading.running or reading.queued or (reading.missing and not reading.settled)),
        "check_runs": ids,
        "tests": [],
    }
    if ids:
        record["tests"] = _known_tests(previous, ids)
        if record["tests"] is None:
            record["tests"] = list(port.failed_tests(failed_tests).nodes)
    if record["settled"]:
        seen[head] = record
    return record


def _listed(record: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = record.get(key)
    return tuple(str(v) for v in value) if isinstance(value, list) else ()


def _known_tests(previous: Optional[Mapping[str, Any]], ids: Sequence[int]) -> Optional[list[str]]:
    """前の記録が同じ check run の落ちたテストを持っていればその id、持っていなければ None（読み直す）。"""
    known = previous.get("check_runs") if previous is not None else None
    if previous is None or not isinstance(known, list) or not set(ids) <= set(known):
        return None
    return list(_listed(previous, "tests"))


def ci_input(record: Optional[Mapping[str, Any]]) -> CiInput:
    """記録から、修正担当へ渡す失敗したチェックの名前とテストの id、関連するテストに足すファイルを返す（記録が無ければ空）。"""
    if record is None:
        return CiInput()
    tests = _listed(record, "tests")
    return CiInput(_listed(record, "failed"), tests, tuple(scoped.files_of(tests)))
