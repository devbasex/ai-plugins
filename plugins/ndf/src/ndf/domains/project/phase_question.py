"""段階（`phase`）を人に選んでもらう質問の下書き。`ndf ask open --file` へそのまま渡せる形にする（#7714）。

選ぶと変わることの文は、`ndf project approval` と同じ関数（`approval_route.said_of`）から作る。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf import contracts
from ndf.core import approval_route
from ndf.core.settings import choices_of
from ndf.domains.ask import setting_choice, shape
from ndf.domains.ask.summary import HAPPENS_NEXT, PREMISE, PROBLEM, TARGET, TO_DECIDE
from ndf.domains.project import check
from ndf.domains.project import phase_facts as pf
from ndf.domains.project.phase_facts import Fact, Facts
from ndf.domains.project.phase_judge import NAMES, Judged, fact_phrase, few
from ndf.domains.project.setting_questions import IN_REPO, KEPT

_UNSEEN = "GitHub に跡を残さずに公開したもの（手での配置・外部のサービスなど）は調べられない。あれば、推す値は合わない"


def phase_draft(project: Mapping[str, Any], facts: Facts, judged: Judged) -> dict[str, Any]:
    """今の設定 `project` と、事実と、判定から組んだ質問。"""
    labels = {value: f"{meaning.split(':')[0]}にする（{value}）" for value, meaning in choices_of(approval_route.PHASE).items()}
    options = [
        {"label": labels[value], "changes": f"{meaning}。{approval_route.said_of({**project, 'phase': value})}"}
        for value, meaning in choices_of(approval_route.PHASE).items()
    ]
    now = approval_route.said_of(project)
    kept = {setting_choice.VALUE: project["phase"]} if "phase" in project else {setting_choice.UNSET: True}
    current = f"今の値は {project['phase']}" if "phase" in project else "今は設定が無く、運用中と同じに扱う"
    return {
        "source": setting_choice.SOURCE,
        "asks_for": "choice",
        TARGET: {"kind": "inline", "place": _choices_place(), "title": "リポジトリの段階（project.phase）で選べる値"},
        PREMISE: f"NDF は、本番へ入れる前に人の承認が必要かを、リポジトリの段階で決める。{current}。使う人の広さで選ぶ",
        "question": "このリポジトリの段階を、どれにするか",
        PROBLEM: "止まる作業は無い。回答が来るまでは今の設定のまま進める",
        TO_DECIDE: "このリポジトリの段階を、どれにするか。決まると、本番へ入れる前に人の承認を待つかを、段階に合わせられる",
        HAPPENS_NEXT: f"選んだ値だけを設定のファイル（project.json）の phase に書き、Pull Request で入れる。「{KEPT}」なら何も書かない。{IN_REPO}",
        "findings": [f"調べた結果: {judged.reason}", *_fact_lines(facts), _UNSEEN],
        "options": [*options, {"label": KEPT, "changes": f"設定を変えない。{now}"}],
        shape.RECOMMENDATION: {"option": KEPT if judged.recommended is None else labels[judged.recommended], "reason": judged.why},
        setting_choice.FIELD: {
            "key": setting_choice.PHASE,
            # 「今のままにする」も、今の値に決めた記録（`ndf settings decide --choice`）の根拠にできるようにする
            "writes": [*({"option": label, setting_choice.VALUE: value} for value, label in labels.items()), {"option": KEPT, **kept}],
        },
    }


def _fact_lines(facts: Facts) -> list[str]:
    """読めた事実と、読めなかった事実の行。"""
    history = facts[pf.COMMITS]
    rows = []
    if history.read:
        period = (
            f"（{_date_only(history.first)}〜{_date_only(history.last)}、書いた人 {facts[pf.AUTHORS].value} 人）" if history.value else ""
        )
        rows.append(f"変更の履歴: {fact_phrase(pf.COMMITS, history)}{period}")
    if facts[pf.FILES].read:
        rows.append(f"ファイル: {fact_phrase(pf.PROGRAM_FILES, facts[pf.PROGRAM_FILES])}・{fact_phrase(pf.FILES, facts[pf.FILES])}")
        rows.append(f"CI とデプロイの設定: {_first_names(facts[pf.DEPLOY_FILES])}")
        rows.append(f"パッケージとコンテナの定義: {_first_names(facts[pf.ANY_PACKAGE_FILES])}")
    rows += [f"公開の跡: {fact_phrase(n, facts[n])}{_period(facts[n])}" for n in pf.TRACES if facts[n].value]
    none = [NAMES[n][0] for n in pf.TRACES if facts[n].read and not facts[n].value]
    rows += [f"見つからなかった公開の跡: {'・'.join(none)}"] if none else []
    if facts[pf.OUTSIDE_USERS].read:
        rows.append(f"使う人の跡: {fact_phrase(pf.OUTSIDE_USERS, facts[pf.OUTSIDE_USERS])}")
    unread: dict[str, list[str]] = {}
    for name in (*pf.FROM_GIT, *pf.TRACES, pf.OUTSIDE_USERS):
        if (why := facts[name].why) is not None and name in NAMES:
            unread.setdefault(why, []).append(NAMES[name][0])
    return rows + [f"読めなかったこと: {'・'.join(names)}（{why}）" for why, names in unread.items()]


def _first_names(fact: Fact) -> str:
    return few([f"`{name}`" for name in fact.value]) if fact.value else "無し"


def _period(fact: Fact) -> str:
    return "" if fact.first is None else f"（{_date_only(fact.first)}〜{_date_only(fact.last)}）"


def _date_only(time: Any) -> str:
    return str(time)[:10]


def _choices_place() -> str:
    """段階の値の意味を書いた所（設定のスキーマの `choices` の行の範囲）。"""
    path = contracts.contracts_dir() / check.SCHEMA
    lines = path.read_text(encoding="utf-8").splitlines()
    named = next(i for i, line in enumerate(lines) if line.strip() == '"phase": {')
    start = next(i for i in range(named, len(lines)) if lines[i].strip() == '"choices": {')
    end = next(i for i in range(start, len(lines)) if lines[i].strip().startswith("}"))
    return f"{path}:{start + 1}-{end + 1}"
