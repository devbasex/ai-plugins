"""打つコマンドが、どの種類の検査で、CPU をいくつ割り当てるか（#8176）。設定の suite を読み、重さの判定は `weight` に任せる。

種類は、重いテスト（`weight.WHOLE`・`weight.SCOPE`・`DIRECT`）・軽いテスト（`records.LIGHT`）・静的解析（`slot_pool.LINT_KIND`）で、
スロットの記録の `kind` に残る。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from ndf import slot_pool
from ndf.testing import cpu_budget, declared, records, weight
from ndf.values import is_int

# 明示して流した（`ndf test-slot run`）、重いテストか重さの分からないコマンド
DIRECT = "direct"

Suites = Sequence[Mapping[str, object]]


def kind_of(command: str | Sequence[str], cwd: Path, suites: Suites | None = None) -> str | None:
    """`cwd` で打つコマンドの検査の種類。検査でなければ None。`suites` が None なら設定から読む。"""
    held = declared.all_suites(cwd) if suites is None else suites
    return _test_kind(command, cwd, held) or _lint_kind(command, cwd, held) or _light_kind(command, cwd, held)


def explicit_kind(command: str, cwd: Path, light: bool = False) -> str:
    """明示して流したコマンドの種類。重さの分からないコマンドは、重いテスト（`DIRECT`）として数える。

    軽いテストとほかのコマンドをつないだものは、`cd` などと、軽いテストの出力を受けるものを除くすべてが軽いテストのときだけ
    軽いテストにする（#8140）。`light` は、AI の Bash の hook が軽いテストと判定したしるしで、つないだものも軽いテストとして数える。
    """
    suites = declared.all_suites(cwd)
    if _test_kind(command, cwd, suites):
        return DIRECT
    if lint := _lint_kind(command, cwd, suites):
        return lint
    only_light = weight.only_tests(command, lambda text: _test_kind(text, cwd, suites, scoped=True) is not None)
    return records.LIGHT if light or only_light else DIRECT


def demand_of(
    command: str | Sequence[str], cwd: Path, kind: str, budget: cpu_budget.Budget, suites: Suites | None = None
) -> cpu_budget.Demand:
    """種類 `kind` と分かっているコマンドの、CPU の割り当て。"""
    slot_kind = records.slot_kind(kind)
    default = budget.default_cpus(slot_kind)
    matched = suites_run_by(command, cwd, kind, suites)
    if slot_kind == slot_pool.LINT_KIND:
        return budget.demand(slot_kind, declared=_most_cpus(matched, default))
    written = weight.parallel_count(command, matched, declared.composer_scripts(cwd))
    return budget.demand(slot_kind, written, _most_cpus(matched, default))


def suites_run_by(command: str | Sequence[str], cwd: Path, kind: str, suites: Suites | None = None) -> Suites:
    """種類 `kind` と分かっているコマンドが流す、設定の suite。"""
    held = declared.all_suites(cwd) if suites is None else suites
    if records.slot_kind(kind) == slot_pool.LINT_KIND:
        return [s for s in held if _lint_kind(command, cwd, [s])]
    return [s for s in held if _test_kind(command, cwd, [s], scoped=True)]


def _most_cpus(suites: Suites, default: int) -> int | None:
    """コマンドに当たる suite の `cpus` のいちばん大きい値。書いていない suite は `default` とする。当たる suite が無ければ None。"""
    found = [suite.get("cpus") for suite in suites]
    return max((one if is_int(one) and one > 0 else default for one in found), default=None)


def _test_kind(command: str | Sequence[str], cwd: Path, suites: Suites, scoped: bool = False) -> str | None:
    """テストとしての重さ（`weight.classify`）。"""
    return weight.classify(command, suites, scoped=scoped, scripts=declared.composer_scripts(cwd), folders=declared.folder_check(cwd))


def _lint_kind(command: str | Sequence[str], cwd: Path, suites: Suites) -> str | None:
    lints = [s for s in suites if not weight.is_test_suite(s)]
    return slot_pool.LINT_KIND if weight.is_lint(command, lints, scripts=declared.composer_scripts(cwd)) else None


def _light_kind(command: str | Sequence[str], cwd: Path, suites: Suites) -> str | None:
    return records.LIGHT if _test_kind(command, cwd, suites, scoped=True) else None
