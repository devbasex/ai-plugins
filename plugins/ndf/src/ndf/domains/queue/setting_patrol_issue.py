"""設定の見回りが作る Issue の題と本文（#7953）。書くのは、載せるキーごとの、人の回答から決まった値か、AI が決めるための材料と、決定を残すコマンドである。

PC と個人の設定は、Pull Request で変えられず、公開の Issue に載せないので、ここには渡さない。
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.core import setting_questions, settings
from ndf.core.approval_route import PHASE
from ndf.core.setting_decisions import Now
from ndf.domains.ask import setting_choice as chosen
from ndf.domains.queue.setting_patrol_book import Answer
from ndf.domains.queue.setting_patrol_drafts import finding_line
from ndf.domains.settings import survey as sv
from ndf.domains.settings.decide import FACTS_OPTION

BODY = "workflow/queue/setting_issue.md"
# 設定の Issue の題の先頭。開いている Issue を見分ける
TITLE_HEAD = "NDF の設定を決める"
# 置き換える前の、バージョンへの対応の Issue の題の先頭（#6855）。開いている間は、設定の Issue が開いているとみなす
OLD_TITLE_HEAD = "NDF の新しいバージョンに設定を合わせる"
HEADS = (TITLE_HEAD, OLD_TITLE_HEAD)
_NONE = "- 無い"


class Load(NamedTuple):
    """Issue に載せるもの。`now` はキーの今の値、`answered` は人の回答から決まったこと、`phase` は段階の質問への回答、`said` は AI が決めるキーの材料になる人の回答、
    `items` は残っている対応の項目、`mismatched` はキーの今の値と食い違う事実。"""

    keys: Sequence[str]
    findings: Sequence[sv.Finding]
    now: Mapping[str, Now]
    answered: Mapping[str, Answer]
    phase: Optional[Answer]
    said: Sequence[str]
    items: Sequence[str]
    mismatched: Mapping[str, Mapping[str, Any]]


def issue_text(load: Load, at: str) -> tuple[str, str]:
    """Issue の題と本文。題には調べの時刻 `at` を入れ、前の Issue と同じ題にしない。"""
    human = {key: load.answered[key] for key in load.keys if key in load.answered}
    values = [*human.items(), *([(PHASE, load.phase)] if load.phase is not None else [])]
    values.sort(key=lambda one: one[1].digest is None)  # 差分のハッシュは、ほかの値を書くと合わなくなるので、先に打たせる
    ai = [key for key in load.keys if key not in human]
    notes = [finding_line(one) for one in load.findings if one.kind != sv.UNDECIDED]
    return _title_from_questions(load.keys, at), contracts.load_text(BODY).format(
        version=identity.version_of(identity.ROOT),
        human="\n".join(_decided_line(key, answer, load) for key, answer in values) or _NONE,
        ai="\n".join(_key_line(key, load.now) for key in ai) or _NONE,
        said=_listed(load.said),
        findings=_listed(notes),
        items=_listed(f"`{one}`" for one in load.items),
    )


def _title_from_questions(keys: Iterable[str], at: str) -> str:
    """Issue の題。キーの質問の題を 2 つまで並べる。"""
    table = setting_questions.question_table()
    owners = [setting_questions.owning_questions(key, table.values()) for key in keys if key in settings.definitions()]
    about = list(dict.fromkeys(table[one[0]]["title"] for one in owners)) or ["残っている対応"]
    return f"{TITLE_HEAD}: {'・'.join(about[:2])}{' など' if len(about) > 2 else ''}（{at[:16].replace('T', ' ')} UTC の調べ）"


def _listed(lines: Iterable[str]) -> str:
    return "\n".join(f"- {' '.join(line.split())}" for line in lines) or _NONE


def _key_line(key: str, now: Mapping[str, Now]) -> str:
    if key not in now:
        return f"- `{key}`: 今の NDF が使わない名前。正しい名前に直す"
    return f"- `{key}`: 今の値は `{chosen.value_text(key, *now[key].value)}`"


def _decided_line(key: str, answer: Answer, load: Load) -> str:
    """人の回答から決まったこと 1 つと、値と決定を残すコマンド。"""
    said = " ".join(answer.said.split())
    if answer.value is None:
        return f"- `{key}`: 今の NDF が使わない名前。人が直してよいと回答した（{said}）"
    shown = chosen.value_text(key, *answer.value)
    choice = f"{chosen.CHOICE_OPTION} {answer.ident}"
    record = f"ndf settings decide {key} {choice}"
    head = f"- `{key}`: `{shown}` にする（{said}）。"
    if load.now[key].value == answer.value:
        return f"{head}値は変えず、`ndf settings decide {key} {_seen_facts(key, answer, load)}{choice}` を打つ"
    if answer.digest is not None:
        result = json.dumps({"status": "ok", "values": answer.value.value}, ensure_ascii=False)
        write = f"ndf project branch-strategy write --result <次の JSON を書いたファイル> --digest {answer.digest} {choice}"
        return f"{head}`{write}` の後に `{record}` を打つ。差分のハッシュが合わなければ書かずに、人へ戻す\n\n  ```json\n  {result}\n  ```"
    if not answer.value.set:
        return f"{head}`ndf settings unset {key} --scope {settings.REPO} {choice}` を打つ"
    raw = (
        answer.value.value
        if settings.definition(key).schema.get("type") == "string"
        else json.dumps(answer.value.value, ensure_ascii=False)
    )
    return f"{head}`ndf settings set {key} {shlex.quote(str(raw))} --scope {settings.REPO} {choice}` を打つ"


def _seen_facts(key: str, answer: Answer, load: Load) -> str:
    """今の値と食い違う事実のうち、人が回答したときに見たものを、決定の前提に残すオプション。無ければ空。"""
    facts = load.mismatched[key] if key in load.mismatched else {}
    seen = {name: value for name, value in facts.items() if name in answer.facts and answer.facts[name] == value}
    return f"{FACTS_OPTION} {shlex.quote(json.dumps(seen, ensure_ascii=False))} " if seen else ""
