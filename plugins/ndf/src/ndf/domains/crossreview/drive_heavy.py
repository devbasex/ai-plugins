"""直前の `enter` で出た critical・major を判定役に確かめる処理（#4363）。`drive` から呼ぶ。

`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。実行時に `drive` を import しない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.domains.crossreview import criteria_decide, reviewing, verify, verify_decide
from ndf.domains.crossreview.fixer import Launcher
from ndf.domains.crossreview.journal import Checked


def confirm_heavy(
    run: Any,
    round_no: int,
    diff: Path,
    launch: Launcher,
    use_tracks: bool = False,
    filled: Optional[reviewing.FilledRead] = None,
) -> Checked:
    """直前の `enter` で新しく出たか戻った critical・major を判定役に確かめ、回答をジャーナルへ当てる（#4363）。渡す指摘が
    無ければ起動しない。`use_tracks` は、回答の指摘の種類を使う処理があるラウンドで真にする。

    判定役の起動は 1 回で、指摘ごとに、それを出した席が読んだ差分を渡す。席を埋めたラウンド（`filled`）の埋めた席の指摘は
    全差分、ほかはラウンドの差分 `diff` である（一方の差分に載る変更が、他方に載るとは限らない）。"""
    heavy = [row for row in map(run.journal.rows.__getitem__, run.journal.fresh) if heavy_severity(row.get("severity"))]
    asked = verify_decide.select(heavy, use_tracks)
    if not asked:
        return Checked()
    diffs = {str(row["id"]): (diff,) if filled is None else filled.diffs(row.get("key"), diff) for row in asked}
    answers = verify.ask(run, round_no, asked, diffs, launch)
    run.warnings += [f"round {round_no}: {warning}" for warning in answers.warnings]
    return run.journal.apply_checks(list(diffs), answers.verdicts)._replace(record=answers.record)


def heavy_severity(severity: object) -> bool:
    """尺度にある収束の妨げになる重さ（critical・major）か。重要度の無い引き継いだ行は偽。"""
    known = criteria_decide.severity_of(severity)
    return known is not None and criteria_decide.blocking(known)
