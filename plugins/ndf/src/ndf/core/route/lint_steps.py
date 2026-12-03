"""実装のプランの、push の前の静的解析のステップの組と、組むか・どこから流し直すかの判定（#5007）。

`ndf.core.route` が読み込んで公開する（呼び手は `route.LINT_STEPS`・`route.declares_lint` などで使う）。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.testing import declared, scoped

# 静的解析の修正（`lint-fix`）のコミットを手元のテストで確かめ直すステップ。テストが落ちれば手元のテストの修正（`test-repeat`）へ進む。
# 手元のテストのステップと静的解析のステップの両方に入れ、どちらを外す設定でも外す（PR 5191 の指摘 r1-5）
LINT_TEST_STEPS = tuple(f"lint-test{suffix}" for suffix in ("", "-reviewed", "-fixed"))
# push の前に静的解析を打つステップと、落ちたときに数えて直すステップの組。設定に静的解析の suite が無いリポジトリのプランからは外す（#5007）
LINT_STEPS = (
    *(f"{base}{suffix}" for suffix in ("", "-reviewed", "-fixed") for base in ("lint", "lint-repeat", "lint-fix")),
    *LINT_TEST_STEPS,
)
# 単位の再開で流し直す始まりの候補（この順。組んだプランにある最初のステップを選ぶ。#5007 の決定 5）
RESTART_STEPS = ("test", *LINT_STEPS[:1], "push")
# 静的解析の落ちを数えるステップ → 打ち直しで戻る静的解析のステップ。数えるステップで止まった回（`fix_limit` など）を打ち直すとき、
# 前の回の `lint.json` を数え直さずに検査を打ち直して合否を取り直す（数えた履歴は残す。PR 5191 の指摘 r1-4）
RECHECK_OF = {f"lint-repeat{suffix}": f"lint{suffix}" for suffix in ("", "-reviewed", "-fixed")}


def restart_step(plan: Mapping[str, Any], start: str) -> str:
    """単位を流し直す始まり `start` を、組んだプランにあるステップへ合わせる（#5007 の決定 5）。`RESTART_STEPS` の `start` 以降でプランにある最初のステップを返す。"""
    ids = {str(s["id"]) for s in plan["steps"]}
    if start in ids or start not in RESTART_STEPS:
        return start
    return next((x for x in RESTART_STEPS[RESTART_STEPS.index(start) :] if x in ids), start)


def recheck_step(start: str) -> str:
    """止まった回を打ち直す始まり `start`。静的解析の落ちを数えるステップなら、対応する静的解析のステップ（`RECHECK_OF`）。"""
    return RECHECK_OF[start] if start in RECHECK_OF else start


def declares_lint(location: Path) -> bool:
    """`location` で打つ `ndf route lint` が静的解析の suite を見つけるか。

    `ndf route lint` と同じく、`location` から根へ向かって最初に見つかる `.ndf/project.json` を読む。単発のプラン
    （`ndf route render・run`）と工程のプラン（`ndf.progress.invoke.prepare_plan`）の両方が、静的解析のステップを組むかを
    ステップを打つ場所を渡してこれで決める（PR 5191 の指摘 r1-2）。
    """
    try:
        found = declared.read_ndf_settings(location)
    except declared.NdfSettingsError:  # noqa: NDF401 ファイル: 読めない設定は ndf route lint が止めるので、ステップを残して検査を飛ばさない
        return True
    data = found[1] if found is not None else None
    test = data.get("test") if isinstance(data, dict) else None
    return bool(scoped.lint_suites(test if isinstance(test, dict) else {}))
