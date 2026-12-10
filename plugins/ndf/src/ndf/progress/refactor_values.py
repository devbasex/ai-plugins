"""工程「リファクタリング」の差し込み `refactor` の値（`ndf.progress.invoke` から分けた。#3908 の Task 8）。

設定（`workflow.launch.refactor`）が無ければ既定の起動を組み（#3908 の決定 7）、実装計画の「リファクタリングの時機」の
スプリントの終わりの行を候補のファイルへ書いて `--candidates` を足す（#3879 構成要素 5）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.core import branch_strategy, issue_docs, route
from ndf.core.route import launch_scripts
from ndf.core.plan import inputs_decide as plan_inputs
from ndf.core.plan import review_units_decide as review_units
from ndf.progress import command
from ndf.testing import means

# 必須のチェックを持つ設定のキーの道（`invoke.PROJECT_KEYS` の `required` と同じ場所。単位の経路も読む）
REQUIRED_CHECKS = means.REQUIRED_CHECKS_KEYS


REFACTOR_CANDIDATES = "refactor-candidates.md"
# implementation-plan の「リファクタリングの時機」の表（時機 | 対象 | 理由）の、スプリントの終わりの行の時機。
# 見出しと「しない」は単位の表の読み手が持つ
SPRINT_END = "スプリントの終わり"


def _cells(line: str) -> list[str]:
    """Markdown の表の行の列。エスケープしたパイプ（`\\|`）は列を区切らず、列の中では `|` に戻す。"""
    return plan_inputs.split_row(line)


def _sprint_end_rows(text: str) -> list[tuple[str, str]]:
    """実装計画の「リファクタリングの時機」の表（時機 | 対象 | 理由）の、スプリントの終わりの行の (対象, 理由)。

    見出しが無ければ空。対象が「しない」の行は含めない。
    """
    lines = text.splitlines()
    heading = next(
        (i for i, line in enumerate(lines) if line.startswith("#") and line.lstrip("#").strip() == review_units.TIMING_HEADING), None
    )
    if heading is None:
        return []
    found = []
    for line in lines[heading + 1 :]:
        if line.startswith("#"):
            break
        cells = _cells(line) if line.startswith("|") else []
        if len(cells) == 3 and cells[0].startswith(SPRINT_END) and cells[1] != review_units.NO_TARGET:
            found.append((cells[1], cells[2]))
    return found


def _candidates(worktree: str, issues: Sequence[Any]) -> list[str]:
    """課題の実装計画のスプリントの終わりの行を、課題の番号を添えた候補の行にしたもの。"""
    lines: list[str] = []
    for number in issues:
        plan = Path(worktree) / issue_docs.PLAN_FILE.format(number=number)
        if plan.is_file():
            lines += [
                f"- #{number}: {target}" + (f"（理由: {why}）" if why else "")
                for target, why in _sprint_end_rows(plan.read_text(encoding="utf-8"))
            ]
    return lines


def _default_launch(values: Mapping[str, route.Value], project: Mapping[str, Any], worktree: str) -> Optional[list[str]]:
    """設定（`workflow.launch.refactor`）が無いときの `refactor` の既定の起動（決まらなければ None）。

    マージ先は読み込み済みの設定から（ファイルを読み直さない）求め、選ぶ PR のマージ先（`--pr-base`。#4716）に渡す。起点は工程の条件 `code_in_diff` と同じ規則
    （`command.base_ref`）で決める。最終ゲートの確かめ先は、工程の条件 `tests_verifiable` と同じ `means.decide` で決め、
    必須のチェックなら `--required <名前>...`、手元のテストなら `--local-test` を渡す（#4566 の不変条件 I1）。手段が無ければ None。
    ブランチ戦略の設定が検査に落ちれば `route.RouteError`（`route.default_base` と同じ理由の文）。
    """
    branch = values.get("branch")
    found = means.decide(project)
    gate = {
        means.Kind.REQUIRED_CHECKS: ["--required", *found.required],
        means.Kind.LOCAL_TEST: [route.LOCAL_TEST_FLAG],
    }.get(found.kind)
    if not isinstance(branch, str) or not branch or gate is None:
        return None
    try:
        base = branch_strategy.of_project(project).pr_target("sprint")
    except branch_strategy.StrategyError as exc:
        raise route.RouteError(f"base を決められない: {exc.reason}") from None
    start = command.base_ref(Git(Path(worktree)), base)
    return launch_scripts.refactor_launch(branch, start.ref, start.arg, base, gate)


def fill(
    t: route.Template, values: Mapping[str, route.Value], issues: Sequence[Any], state_dir: Path, *, project: Mapping[str, Any]
) -> dict[str, route.Value]:
    """cross-refactoring の `refactor`: 設定が無ければ既定の起動を組み、課題の実装計画のスプリントの終わりの候補を
    `state_dir` へ書いて後ろに `--candidates` を足す。

    実装計画か表の無い課題は飛ばす。候補が 1 行も無ければ何も書かず、起動は今のまま。既定も組めなければ空（呼び手が
    `refactor` を欠けとして挙げる）。
    """
    given, worktree = values.get("refactor"), values.get("worktree")
    if t.name != route.REFACTOR_TEMPLATE or not isinstance(worktree, str):
        return {}
    launch = given if isinstance(given, list) else _default_launch(values, project, worktree)
    if launch is None:
        return {}
    lines = _candidates(worktree, issues)
    if not lines:
        return {"refactor": launch}
    out = state_dir / REFACTOR_CANDIDATES
    out.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return {"refactor": [*launch, "--candidates", str(out)]}
