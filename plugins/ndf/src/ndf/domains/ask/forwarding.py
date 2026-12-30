"""受け付けの質問の形を直して人へ出すときの検査と送信。`ndf ask forward`（会話が書いた資料）と
`ndf supervisor --draft-ask`（1 回の AI の呼び出しが書いた資料）が、同じ検査を通す（#7658）。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import design_settings
from ndf.domains.ask import beginner_exit, choose, intake, kids, prepare, shape, wording


class ReadyForPerson(NamedTuple):
    """人へ出す前の検査の結果。`problems` か `refused` があれば出さない。"""

    question: Any
    problems: list[dict[str, str]]
    notices: list[dict[str, str]]
    refused: Optional[str] = None


def ready_for_person(question: Mapping[str, Any], reshaped: Any, language: str, cwd: Path) -> ReadyForPerson:
    """受け付けの質問 `question` の、直した項目 `reshaped` を確かめ、残す形に組む。省いた頼んでいること・対象・資料は受け付けの質問から補う。"""
    given = intake.completed(question, reshaped)
    only = choose.only_choices(cwd, os.environ)
    out, bad = given, shape.problems(given)
    if not bad:
        out, bad = prepare.prepared(given, cwd, question)
        bad += choose.options_problem(given) if only else []
    # 渡さなかった項目は受け付けの質問のものが人へ出るので、合わせた形で見る
    said = wording.check(intake.with_kept(question, given), language, cwd)
    if bad or said.stops:
        return ReadyForPerson(out, [*bad, *said.stops], said.notices)
    return ReadyForPerson(out, [], said.notices, intake.forward_problem(question, out, only))


def send_forward(folder: Path, question: Mapping[str, Any], ready: Mapping[str, Any], language: str, cwd: Path) -> bool:
    """検査を通った `ready` を人へ出す。先に出していれば何も変えずに偽。
    設計の承認で書けるようになる設定の値は、資料を書いた AI が省いても、人が読んでから回答できるように足す（#7711）。"""
    lines = design_settings.told_lines(question["decide"]) if "decide" in question else []
    ready = {**ready, "findings": [*ready["findings"], *(line for line in lines if line not in ready["findings"])]}
    if not kids.is_for_guardian(question):
        ready = beginner_exit.fixed_question(ready, "forward", cwd, os.environ)
    return intake.forward(folder, question, ready, language)
