"""直前の `enter` で出た critical・major を判定役に確かめる処理（#4363）。`drive` から呼ぶ。

`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。実行時に `drive` を import しない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.domains.crossreview import criteria_decide, reviewing, severity_decide, verify, verify_decide
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.fixer import Launcher
from ndf.domains.crossreview.journal import Checked


def confirm_heavy(
    run: Any,
    round_no: int,
    diff: Path,
    launch: Launcher,
    ctx: severity_decide.Context,
    filled: Optional[reviewing.FilledRead] = None,
) -> Checked:
    """直前の `enter` で新しく出たか戻った止める指摘と、前のラウンドで判定役が見つけて未解決のまま残る止める指摘を判定役に
    確かめ、回答をジャーナルへ当てる（#4363）。渡す指摘が無ければ起動しない。`ctx` は、回答を当て直した値で重さの表を引き直す材料（#5271）。

    判定役の起動は 1 回で、指摘ごとに、それを出した席が読んだ差分を渡す。席を埋めたラウンド（`filled`）の埋めた席の指摘は
    全差分、ほかはラウンドの差分 `diff` である（一方の差分に載る変更が、他方に載るとは限らない）。"""
    candidates = map(run.journal.rows.__getitem__, run.journal.fresh)
    # 前のラウンドから残る指摘は、`enter` の後の相手役の確かめ直しで直したになっていることがある
    heavy = [row for row in candidates if row.get("outcome") == fin.UNRESOLVED and heavy_severity(row.get("severity"))]
    asked = verify_decide.select(heavy)
    if not asked:
        return run.journal.apply_checks((), {}, ctx)
    diffs = {str(row["id"]): (diff,) if filled is None else filled.diffs(row.get("key"), diff) for row in asked}
    answers = verify.ask(run, round_no, asked, diffs, launch)
    run.warnings += [f"round {round_no}: {warning}" for warning in answers.warnings]
    checked = run.journal.apply_checks(list(diffs), answers.verdicts, ctx)
    run.warnings += run.journal.warnings
    return checked._replace(record=answers.record)


def heavy_severity(severity: object) -> bool:
    """尺度にある収束の妨げになる重さ（critical・major）か。重要度の無い引き継いだ行は偽。"""
    known = criteria_decide.severity_of(severity)
    return known is not None and criteria_decide.blocking(known)
