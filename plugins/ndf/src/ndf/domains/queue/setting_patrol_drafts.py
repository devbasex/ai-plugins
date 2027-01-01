"""設定の見回りが出す質問を、リポジトリの事実から組む（#7953）。値の案と推す回答は `setting_patrol_asks` が AI に書かせる。

質問の表の「事実」のうち、ここで確かめられるもの（CI・必須のチェックなど）だけを渡す。読めないものは渡さず、回答の後の聞き直しに回す。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import Git, GitError
from ndf.adapters.git_untracked import indexed_files
from ndf.core import branch_strategy, json_pointer, setting_questions, settings, upgrades
from ndf.core import setting_decisions as core
from ndf.core.approval_route import PHASE, STRATEGY
from ndf.core.worker import Source
from ndf.domains.ask import files, prepare, setting_choice, shape, window
from ndf.domains.ask.summary import ASKS_FOR, HAPPENS_NEXT, PREMISE, PROBLEM, TARGET, TO_DECIDE
from ndf.domains.project import check, phase_facts, phase_judge, phase_question, strategy_measure
from ndf.domains.project import setting_questions as sq
from ndf.domains.project import strategy_write as bw
from ndf.domains.project.measure_ci import GhUnavailable, required_contexts
from ndf.domains.queue import setting_patrol_asks as asks
from ndf.domains.queue import setting_patrol_pick as pick
from ndf.domains.settings import survey as sv
from ndf.domains.settings.decisions import Survey

# 設定のキーでない名前（外したキー・知らないキーなど）を直すかの質問の区分と、選択肢
REPAIR_SOURCE = "ndf-ask:setting-repair"
FIX = "直す"
# Issue では直せない名前の、消し方
BY_HAND = "次に、`ndf settings migrate` が示す差分を確かめて書くか、書いてあるファイルから消す"
# commit の hook のファイル
_HOOKS = (".pre-commit-config.yaml", "lefthook.yml", ".husky/")
# AI に読ませる README の文字数と、ファイルの一覧の行数の上限
_README_LENGTH, _LISTED = 8000, 300


class Unaskable(Exception):
    """組んだ質問が、質問の形の検査に合わない。"""


class Place(NamedTuple):
    """質問を組む材料の読み口。`facts` は読めた事実、`coarse` は前提に残す粗い段階の値、`read` は GitHub の読み方。"""

    survey: Survey
    facts: phase_facts.Facts
    coarse: Mapping[str, Any]
    deadline: float
    read: phase_facts.Read
    repo: Optional[str]

    @property
    def main(self) -> Path:
        return self.survey.main


def found_lines(place: Place, findings: Iterable[sv.Finding] = ()) -> list[str]:
    """人と AI に見せる、確かめた事実の行。見つけたことを先頭に置く。無いと確かめたものは、質問に出せる行数に収まるよう 1 行にまとめる。"""
    phase = place.survey.now(settings.definition(PHASE)).value
    lines = [finding_line(one) for one in findings if one.kind != sv.UNDECIDED]
    lines.append(f"段階（{PHASE}）は {setting_choice.value_text(PHASE, *phase)}")
    shown = {name: _shown_fact(value) for name, value in place.coarse.items()}
    absent = [name for name, text in shown.items() if text == sv.NONE]
    lines += [f"{name}: {text}" for name, text in shown.items() if text != sv.NONE]
    return lines + ([f"無いと確かめたもの: {'・'.join(absent)}"] if absent else [])


def finding_line(one: sv.Finding) -> str:
    """見つけたこと 1 件と、その根拠。"""
    traces = [f"{t.name}{'' if t.value is None else f' {t.value}'}（{t.where}）" for t in one.evidence]
    return one.text + (f"。根拠: {'、'.join(traces)}" if traces else "")


def _shown_fact(value: Any) -> str:
    return value if isinstance(value, str) else "・".join(map(str, value)) or sv.NONE


def ai_sources(place: Place) -> list[Source]:
    """値の案を作るのに AI に読ませる文: README とファイルの一覧。"""
    top = place.survey.top
    name = next((n for n in ("README.md", "readme.md", "README") if (top / n).is_file()), None)
    readme = [] if name is None else [Source(name, "", "", (top / name).read_text(encoding="utf-8", errors="replace")[:_README_LENGTH])]
    folders = sorted({"/".join(path.split("/")[:3]) for path in _indexed_paths(place)})[:_LISTED]
    return [*readme, Source("リポジトリのファイル（上の 3 段まで）", "", "", "\n".join(folders))] if folders else readme


def _indexed_paths(place: Place) -> list[str]:
    try:
        return list(indexed_files(Git(place.survey.top, deadline=place.deadline)))
    except GitError:  # 一覧が無くても質問は組める（案の根拠が減るだけである）
        return []


# --- 質問の表の「事実」 ---


def _table_facts(place: Place) -> dict[str, Any]:
    """質問の表の「事実」の名前 → 値（無いと確かめたものは None）。確かめられないものは入れない。"""
    out: dict[str, Any] = {}
    if (ci := place.coarse.get("ci")) is not None and not ci:
        out |= dict.fromkeys(("pr_checks", "required_checks", "ci_toolchain"))
    elif (required := _enforced_checks(place)) is not None:
        out["required_checks"] = {"required_checks": required} if required else None
    paths = _indexed_paths(place)
    if paths and not any(path.startswith(_HOOKS) for path in paths):
        out["commit_hook_tools"] = None
    if (docs := place.coarse.get("docs")) is not None and not docs:
        out |= dict.fromkeys(("doc_places", "doc_catalog"))
    section = upgrades.folder_repo(place.survey.top).project().get(branch_strategy.SECTION)
    if section is not None:
        production, base = (json_pointer.value_of(section, f"/branches/{one}") for one in ("production", "base"))
        out["verify_branch"] = production != base
    return out


def _enforced_checks(place: Place) -> Optional[list[str]]:
    """GitHub が既定のブランチへのマージで必須にしているチェックの名前。読めなければ None。"""
    if place.repo is None:
        return None
    try:
        branch = Git(place.main, deadline=place.deadline).remote_default_branch()
        if branch is None:
            return None
        named = required_contexts(place.read(f"repos/{place.repo}/rules/branches/{branch}"))
        old = place.read(f"repos/{place.repo}/branches/{branch}")
    except (GhUnavailable, GitError):  # noqa: NDF401 外部コマンド: 読めない事実は渡さず、回答の後に聞き直す
        return None
    return sorted({*named} | set(json_pointer.value_of(old, "/protection/required_status_checks/contexts", [])))


def _strategies(place: Place, question: str) -> tuple[dict[str, Any], dict[str, str]]:
    """届け方の選択肢 → ブランチ戦略の値と、差分のハッシュ。作れない選択肢は入れない。"""
    values, digests = dict[str, Any](), dict[str, str]()
    try:
        measured = strategy_measure.measure_strategy(place.main, deadline=place.deadline)
    except (contracts.ContractError, GitError, check.CheckError, GhUnavailable):  # 測れなければ選択肢を出さない
        return values, digests
    for option, row in _table_values(question, [STRATEGY])[0].items():
        for kind in row["kinds"]:
            section = _filled_strategy(measured, kind)
            plan = None if section is None else bw.plan_write(place.survey.top, section)
            if plan is not None and not plan.failed and plan.digest is not None:
                values[option], digests[option] = section, plan.digest
                break
    return values, digests


def _filled_strategy(measured: dict[str, Any], kind: str) -> Optional[dict[str, Any]]:
    """測った名前を `kind` の既定の行に入れた値。残る質問には、測って見つけた始めの候補を入れる。決まらなければ None。"""
    given: dict[str, Any] = {"/kind": kind}
    for _ in range(2):
        got = strategy_measure.complete_answers(measured, given)
        if got["status"] == "ok":
            return dict(got["values"])
        given |= {q["pointer"]: q["candidates"][0] for q in got["questions"] if q["candidates"]}
        production = json_pointer.value_of(measured["values"], "/branches/production")
        usual = bw.load_presets()["kinds"][kind]["section"]["branches"]
        if (
            production is not None and usual["base"] == usual["production"]
        ):  # PR の履歴が無くても、本番へ直接マージする種類のマージ先は決まる
            given.setdefault("/branches/base", production)
    return None


# --- 質問を組んで出す ---


def draft_subjects(place: Place, picked: Sequence[pick.Ask]) -> dict[str, asks.Subject]:
    """出す質問ごとの、下書きの材料。"""
    facts = _table_facts(place)
    out = {}
    for one in picked:
        known = {key: settings.definition(key) for key in one.keys}
        values, digests = _strategies(place, one.question) if STRATEGY in known else ({}, {})
        rows = [row for options in _table_values(one.question, known) for row in options.values()]
        needed = {row[name] for row in rows for name in ("fact", "when") if name in row}
        out[one.question] = asks.Subject(
            {key: place.survey.now(found) for key, found in known.items()},
            {name: value for name, value in facts.items() if name in needed},
            found_lines(place, one.findings),
            values,
            digests,
            [key for key, found in known.items() if core.decider_of(found) == core.AI],
        )
    return out


def _table_values(name: str, keys: Iterable[str]) -> list[Mapping[str, Any]]:
    values = setting_questions.question_table()[name]["values"]
    return [values[key]["options"] for key in keys if key in values]


def phase_ask(place: Place) -> dict[str, Any]:
    """段階の質問（#7714 と同じ下書き）。"""
    facts = phase_facts.collect_facts(place.main, place.deadline, place.read, place.repo)
    judged = phase_judge.judge_phase(facts, phase_facts.phase_rules(), datetime.now(UTC))
    return phase_question.phase_draft(upgrades.folder_repo(place.survey.top).project(), facts, judged)


def repair_ask(place: Place, one: pick.Ask) -> dict[str, Any]:
    """設定のキーでない名前を、直すか（消すか新しい名前へ変えるか）を聞く質問。"""
    gone = any(finding.kind == sv.GONE_KEY for finding in one.findings)
    after = (
        f"消えるのは設定に残った古い名前だけである。{BY_HAND}"
        if names_by_hand(one)
        else "直すための Issue を作り、Pull Request で消すか、正しい名前に直す"
    )
    names = "・".join(one.keys)
    where = next(t.where for finding in one.findings for t in finding.evidence)
    path = place.main / where  # PC の設定のファイルは絶対パスで、そのまま使われる
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    leaf = f'"{one.keys[0].rpartition(".")[2]}"'
    at = next((n for n, line in enumerate(lines, 1) if leaf in line), 1)
    return {
        "source": REPAIR_SOURCE,
        ASKS_FOR: "choice",
        TARGET: {"kind": "inline", "place": f"{path}:{at}-{at}", "title": "使われていない設定を書いてある所"},
        PREMISE: f"NDF（この開発の自動化の道具）の設定のファイル（{where} など）に、今の NDF が使わない名前が残っている",
        "question": f"使われていない設定（{names}）を直してよいか",
        PROBLEM: "残っている間は、この設定でこのリポジトリの作業（ndf run）を始められない" if gone else "書いてある値は効いていない",
        TO_DECIDE: f"使われていない設定（{names}）を直してよいか。決まると、効かない設定を片付けられる",
        "findings": [finding_line(finding) for finding in one.findings],
        "options": [{"label": FIX, "changes": after}, {"label": sq.KEPT, "changes": "何も変えない。状況が変わるまで聞き直さない"}],
        shape.RECOMMENDATION: {"option": FIX, "reason": "今の NDF はこの設定を読まないので、残しても効かない"},
        HAPPENS_NEXT: after,
    }


def names_by_hand(one: pick.Ask) -> list[str]:
    """Issue で直せない名前: 外したキー（残っている間は `ndf run` を始められない）と、PC の設定のファイルに残る名前。"""
    return [
        key
        for finding in one.findings
        if finding.kind == sv.GONE_KEY or any(Path(trace.where).is_absolute() for trace in finding.evidence)
        for key in finding.keys
        if key in one.keys
    ]


def put_ask(main: Path, question: Mapping[str, Any], repo: Optional[str]) -> dict[str, Any]:
    """質問の形を確かめて、回答を待つ質問に残す。合わなければ `Unaskable`。題の先頭に、リポジトリの名前 `repo`（owner/name。GitHub の
    リモートが無ければディレクトリの名前）を置く。"""
    question = {**question, "question": f"{repo or main.name}: {question['question']}"}
    bad = [*shape.problems(question), *setting_choice.setting_problems(question)]
    ready, more = (question, bad) if bad else prepare.prepared(question, main, {})
    if more:
        raise Unaskable("; ".join(f"{row['name']}: {row['reason']}" for row in more))
    shown = setting_choice.with_writes_shown(ready) if setting_choice.is_choice(ready) else ready
    return window.put_question(shown, main, main)


def ask_text(question: Mapping[str, Any]) -> str:
    """質問の 1 文と、人の回答の仕方。"""
    return f"{files.asked_text(question)}。{setting_choice.how_to_choose(question)}"
