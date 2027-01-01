"""設定の質問への回答から、決まった値・決まらないキー・追加の質問・記録する決定を返し、PC と個人の設定を PC に残す（#7952。設計は issues/7718/design.md の「回答から値を決める」）。

値は、質問を出したときの材料（`setting_patrol_asks.Ask`）と対応表から決めるので、人に見せた値と同じになる。AI は、人が決めるキーの値を回答の後に決めない。
人が決めるキーの値が決まらなければ、今の値のまま残し、1 回だけ追加の質問で聞く。まだ計画の周からは呼ばない。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import result
from ndf.core import settings
from ndf.core.setting_decisions import HUMAN, Value, decider_of, record_home
from ndf.core.worker import Source
from ndf.domains.ask import files
from ndf.domains.ask import setting_choice as chosen
from ndf.domains.project import setting_questions as sq
from ndf.domains.queue import setting_patrol_asks as asks
from ndf.domains.queue.setting_patrol_asks import GapAsk, Left
from ndf.domains.run.spend import Spend
from ndf.domains.settings import answers, decide, gate, write

# AI が決めた値の、決定に残す名前
DECIDER = "NDF の設定の調べ"


class Answered(NamedTuple):
    """人が回答した質問（`ndf ask` の記録）と、その質問を出したときの材料。"""

    question: Mapping[str, Any]
    material: sq.Material


class Decided(NamedTuple):
    """決まった値と、記録する決定の根拠の欄（決めた者・理由・選んだ回答・人が選ばなかった推す回答）。"""

    value: Value
    grounds: dict[str, Any]


class Settled(NamedTuple):
    """回答から決まったこと。"""

    decided: dict[str, Decided]
    kept: dict[str, Left]  # 値が決まらず、今の値のまま残す、人が決めるキー
    for_ai: dict[str, Left]  # 回答を材料に、AI が決めるキー
    more: Optional[GapAsk] = None  # `kept` を 1 件にまとめた追加の質問
    failed: Optional[str] = None  # 追加の質問の案を書かせる AI を呼べなかった理由。もう一度呼べばやり直せる
    spent: Spend = Spend()


class Recorded(NamedTuple):
    """PC に残したキーと、残さなかったキーの理由。"""

    keys: list[str]
    refused: dict[str, str]
    spent: Spend = Spend()


def settle_answers(answered: Sequence[Answered], materials: Sequence[Source]) -> Settled:
    """出した質問がすべて片付いてから、その回答 `answered` をまとめて渡す。人が決めるキーが残れば、追加の質問を 1 件だけ組む。

    `materials` は、追加の質問の値の案を作るのに読ませる文。段階（`phase`）の質問は #7714 が値を決めるので、渡さない。"""
    decided: dict[str, Decided] = {}
    undecided: dict[str, Left] = {}
    for question, material in answered:
        name, label = question[chosen.FIELD][chosen.NAME], question["answer"]["option"]
        ids = {text: option for option, text in sq.option_labels(name).items()}
        got = sq.values_after(name, ids.get(label), material)
        decided |= _decided_by(question, got)
        said = _said_line(question)
        undecided |= {key: Left(material.now[key], why, said, material.found) for key, why in got.undecided.items()}
    kept = {key: one for key, one in undecided.items() if decider_of(settings.definition(key)) == HUMAN}
    for_ai = {key: one for key, one in undecided.items() if key not in kept}
    more = asks.draft_gaps(kept, materials)
    return Settled(decided, kept, for_ai, more.ask, more.failed, more.spent)


def settle_gaps(question: Mapping[str, Any], gaps: Mapping[str, sq.Gap]) -> Settled:
    """追加の質問 `question` への回答。決まらないキーは今の値のまま残し、もう聞かない。"""
    got = sq.gap_values(question["answer"]["option"], gaps)
    said = _said_line(question)
    return Settled(_decided_by(question, got), {key: Left(gaps[key].now, why, said, ()) for key, why in got.undecided.items()}, {})


def settle_setup(question: Mapping[str, Any], undecided: int) -> Optional[dict[str, Any]]:
    """「NDF の設定を行うか」への回答の、記録する中身。`undecided` は、まだ決めていない数。どちらでもない文での回答は、断りとして記録しないので None。

    回答に添えた文が秘密の形なら `write.Refused`。"""
    said = question["answer"]
    picked = next((c[chosen.SETUP] for c in question[chosen.FIELD][chosen.CHOICES] if c["option"] == said["option"]), None)
    if picked is None:
        return None
    return decide.setup_part(picked, said["by"] or write.writer_name(None), [said["note"]], undecided)


def record_personal(root: Path, settled: Settled, materials: Sequence[Source]) -> Recorded:
    """`settled` のうち PC と個人の設定を、値と決定の両方とも PC に残す。AI が決めるキーの値は、1 回の呼び出しで決めさせる。

    `root` はリポジトリのフォルダ。書く前の検査（値の形・人が選んだ値か・人が決めた値を変えないか）は `ndf settings set` と同じである。
    決定を残せない所（作り直すと消えるコンテナの中）では、値も書かず、AI も呼ばない。"""
    personal = [key for key in (*settled.decided, *settled.for_ai) if record_home(settings.definition(key)) != settings.REPO]
    refused = {
        key: "コンテナの中には決定を残せない。PC で残す"
        for key in personal
        if not decide.keeps_record(settings.definition(key), os.environ)
    }
    here = set(personal) - refused.keys()
    decided = {key: one for key, one in settled.decided.items() if key in here}
    for_ai = {key: one for key, one in settled.for_ai.items() if key in here}
    done = {key: _record_value(root, key, one.value, gate.Asked(choice=one.grounds["answer"]["id"])) for key, one in decided.items()}
    values = asks.choose_personal_values(for_ai, materials)
    done |= {
        key: _record_value(root, key, value, gate.Asked(by=DECIDER, reason=reason, by_ai=True))
        for key, (value, reason) in values.chosen.items()
    }
    refused |= values.refused | {key: got["summary"] for key, got in done.items() if got["status"] != result.OK}
    return Recorded([key for key in done if key not in refused], refused, values.spent)


def _decided_by(question: Mapping[str, Any], got: answers.Answered) -> dict[str, Decided]:
    """回答で決まった値。1 つも決まらない回答（選択肢でない文）には、決定の根拠を作らない。"""
    if not got.values:
        return {}
    grounds = decide.answer_part(question)
    return {key: Decided(value, grounds) for key, value in got.values.items()}


def _said_line(question: Mapping[str, Any]) -> str:
    return f"質問「{files.asked_text(question)}」への人の回答: {files.said(question['answer'])}"


def _record_value(root: Path, key: str, value: Value, asked: gate.Asked) -> dict[str, Any]:
    """値（書いていなければ消して既定のまま）を書き、決定を残す。"""
    found = settings.definition(key)
    scope = record_home(found)
    if not value.set:
        return gate.unset_checked(root, key, scope, asked)
    raw = value.value if isinstance(value.value, str) and found.schema.get("type") == "string" else json.dumps(value.value)
    return gate.set_checked(root, key, raw, scope, asked)
