"""`ndf settings decide`: 設定の今の値を、決めた者・根拠・前提とともに記録する（#7718）。設定の値は書かない。
`ndf settings setup`: 「NDF の設定を行うか」への人の回答を記録する（#7910）。`decide` は作業場所の `.ndf/upgrades.json` に書き、
`setup` は既定のブランチの同じファイルへ直接入れる（`setup_record`。#7944）。

AI の会話の中では、人が決めるキー・人が決めた値・決めた者の分からない値の変更・書いてあるコマンドの変更を、質問で人が選んだ値（`--choice`）と
今の値が同じときだけ受ける（#7937）。リポジトリの設定が変わったかは、ベースブランチから分かれた所のコミットと比べる。1 つでも断る理由があれば、何も書かない。
値を書いて決定も残す `ndf settings set`・`unset` は `gate` が受け持ち、決定の行はここが作る。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import cached_property
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters import secret_lines
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.core import branch_strategy, setting_questions, settings, start_point, upgrades
from ndf.core import setting_decisions as core
from ndf.domains.ask import files, setting_choice, shape, window_kind
from ndf.domains.records import jsonl
from ndf.domains.settings import decisions, scopes, setup_record, write
from ndf.domains.settings.decisions import SCHEMA, Survey, decision_item, personal_path, read_personal
from ndf.domains.settings.default_branch import committed_repo
from ndf.domains.settings.survey import SOME, path_premise_names
from ndf.domains.settings.upgrades import change_record, with_fresh

# 設計の承認を根拠にした決定の、質問の名前
DESIGN = "design_approval"
# 決めるときに見た、リポジトリの事実を渡すオプション
FACTS_OPTION = "--facts"
STOPS = (upgrades.UpgradeError, settings.SettingsError, contracts.ContractError, GitError, start_point.StartPointError)


class Asked(NamedTuple):
    """記録を頼まれた決定 1 つ。`facts` は、決めるときに見たリポジトリの事実（前提の名前 → 値）。"""

    key: str
    reason: Optional[str]
    premises: Sequence[str] = ()
    facts: Mapping[str, Any] = {}


class Order(NamedTuple):
    """`ndf settings decide` の引数のうち、決めることを渡すもの。`facts` は、`key` を決めるときに見た事実の JSON。"""

    key: Optional[str] = None
    reason: Optional[str] = None
    file: Optional[str] = None
    facts: Optional[str] = None


# リポジトリの事実を集め、`Survey.facts` に置く処理
ReadFacts = Callable[[Survey], object]


def asked_decisions(path: Path) -> list[Asked]:
    """`--file` の JSON の決定。形が違うか、同じキーが 2 回あれば `Refused`。"""
    try:
        data = upgrades.parsed_settings(path.name, path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise write.Refused("invalid", f"{path} が読めない（{exc}）") from exc
    errors = contracts.schema_errors(data, f"{SCHEMA}#/$defs/Asked")
    if errors:
        raise write.Refused("invalid", f"{path} を読めない: {'; '.join(errors)}")
    rows = [Asked(**row) for row in data[decisions.NAME]]
    twice = contracts.duplicates(one.key for one in rows)
    if twice:
        raise write.Refused("invalid", f"同じキーを 2 回渡している: {'・'.join(twice)}")
    return rows


def _facts_in(text: str) -> dict[str, Any]:
    """`--facts` の JSON の object。形が違えば `Refused`。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise write.Refused("invalid", f"{FACTS_OPTION} が JSON の形でない（{exc}）") from exc
    if not isinstance(data, dict):
        raise write.Refused("invalid", f"{FACTS_OPTION} が JSON の object でない")
    return data


def _ordered(order: Order, choice: Optional[str]) -> list[Asked]:
    """引数で頼まれた決定。組み合わせが違えば `Refused`。"""
    key, reason, file, facts = order
    alone = key is not None and file is None and (reason is not None or choice is not None)
    if not alone and (key is not None or file is None or reason is not None):
        raise write.Refused("invalid", f"<キー> と --reason（か {setting_choice.CHOICE_OPTION}）の組か、--file のどちらか 1 つを渡す")
    if file is None:
        return [Asked(str(key), reason, facts={} if facts is None else _facts_in(facts))]
    if facts is not None:
        raise write.Refused("invalid", f"{FACTS_OPTION} は <キー> と一緒に渡す。--file では、JSON の facts に書く")
    return asked_decisions(Path(file))


# --- 作業の前の値 ---


def _before_work(survey: Survey) -> Optional[upgrades.Repo]:
    """ベースブランチから分かれた所のコミットの、`.ndf/` の読み口。ベースブランチが決まっていないリポジトリなら None。"""
    git = Git(survey.top)
    remote = git.remote()
    strategy = "branch_strategy" in upgrades.folder_repo(survey.top).project()
    base = branch_strategy.load(survey.top).base if strategy else git.remote_default_branch(remote)
    if base is None:
        return None
    return committed_repo(git, git.merge_base("HEAD", start_point.resolve(git, base, remote)[1]))


def _prior(survey: Survey, before: Optional[upgrades.Repo], found: settings.Definition) -> core.Prior:
    """キー `found` の、作業の前の値と決定。"""
    row = survey.row(found)
    if before is None or core.record_home(found) != settings.REPO:
        return core.Prior(survey.now(found).value if row is None else core.value_in(row), row, committed=False)
    data = before.read(found.file)
    present, value = (False, None) if data is None else settings.own_value(data, found, found.pointer)
    decided = upgrades.whole_record(before).decisions
    return core.Prior(core.Value(True, value) if present else core.Value(False, None), decided.get(found.key), committed=True)


# --- 記録する ---


def keeps_record(found: settings.Definition, env: Mapping[str, str]) -> bool:
    """キー `found` の決定を、ここから残せるか。PC の中に残す決定は、作り直すと消えるコンテナの中では残さない。"""
    return core.record_home(found) == settings.REPO or not settings.in_container(env)


def _refuse_secret(reason: str, what: str) -> None:
    if secret_lines.contains_secret(reason):
        raise write.Refused("refused", f"{what} の根拠が秘密（token・API キー）の形に当たるので記録しない")


def answer_part(question: Mapping[str, Any], more: str = "") -> dict[str, Any]:
    """質問 `question` での人の選択を根拠にした、決定の行の欄。人の文が無ければ `more` を添える。"""
    said = question["answer"]
    given = question.get(setting_choice.FIELD)
    if given is None:
        name = DESIGN
    elif setting_choice.NAME in given:
        name = given[setting_choice.NAME]
    else:
        (name,) = setting_questions.owning_questions(given[setting_choice.KEY], setting_questions.question_table().values())
    pushed = question[shape.RECOMMENDATION]["option"] if question.get(shape.RECOMMENDATION) else said["option"]
    note = said["note"] or more
    return {
        "by": {"kind": core.HUMAN, "name": said["by"] or write.writer_name(None)},
        "reason": f"質問「{files.asked_text(question)}」に「{said['option']}」と回答した{f'。{note}' if note else ''}",
        "answer": {"question": name, "option": said["option"], "id": question["id"]},
        **({"rejected": pushed} if pushed != said["option"] else {}),
    }


class Recorder:
    """決定を確かめて行にする。`ai` は、AI の会話の外でも AI が決めた値として扱うか。"""

    def __init__(self, survey: Survey, by: Optional[str], ai: bool = False) -> None:
        self.survey = survey
        self.ai = ai or window_kind.ai_session(survey.env)
        self.by = {"kind": core.AI, "name": by or "AI"} if self.ai else {"kind": core.HUMAN, "name": write.writer_name(by)}

    @cached_property
    def _before(self) -> Optional[upgrades.Repo]:
        return _before_work(self.survey)

    def row(self, asked: Asked, choice: Optional[str]) -> dict[str, Any]:
        """今の値の決定の行。`choice` は、人が今の値を選んだ質問の ID。記録できなければ `Refused`。"""
        found = settings.definition(asked.key)
        now = self.survey.now(found)
        if now.value.set:
            write.check_value(now.value.value, found)
        if choice is not None:
            scopes_of = core.SCOPES_OF[core.record_home(found)]
            question = setting_choice.chosen_question(self.survey.main, found.key, now.value, scopes_of, choice)
            return self.made(found, now, asked, question, False)
        existing = self.ai and self._existing(found, now.value)
        return self.made(found, now, asked, None, existing)

    def made(
        self, found: settings.Definition, now: core.Now, asked: Asked, question: Optional[Mapping[str, Any]], existing: bool
    ) -> dict[str, Any]:
        """値 `now` の決定の行。`question` は、人がその値を選んだ質問。根拠が空・秘密の形か、決定を残せない所なら `Refused`。"""
        why = "" if asked.reason is None else asked.reason.strip()
        part = {"by": self.by, "reason": why} if question is None else answer_part(question, why)
        if not part["reason"]:
            raise write.Refused("invalid", f"{found.key} の根拠が空である")
        _refuse_secret(part["reason"], found.key)
        if found.rules.no_decision is not None:
            raise write.Refused("refused", f"{found.key} は決めなくてよい（{found.rules.no_decision}）")
        if not keeps_record(found, self.survey.env):
            detail = f"{found.key} の決定は PC の中に残すので、コンテナの中では記録しない（作り直すと消えるため）。PC で打つ"
            raise write.Refused("refused", detail)
        return {
            **{"set": now.value.set, "value": now.value.value, **part},
            **({core.EXISTING: True} if existing else {}),
            **{"at": jsonl.now(), scopes.NDF_VERSION: identity.version_of(identity.ROOT), core.DEFINITION: now.definition},
            core.PREMISES: {
                **self._premises(found, asked.premises),
                **self._seen_facts(found, asked.facts),
                **self._matched_paths(found, now.value),
            },
        }

    def refusal(self, found: settings.Definition, new: core.Value, priors: Iterable[core.Prior]) -> Optional[str]:
        """AI が、`priors` の値の後に `new` を決めてはいけない理由。決めてよければ None。"""
        if core.decider_of(found) == core.HUMAN:
            return core.HUMAN_KEY
        rows = (self.survey.row(found), self.survey.elsewhere(found))
        return next((why for p in priors if (why := core.ai_refusal(found, new, p, (*rows, p.row))) is not None), None)

    def prior(self, found: settings.Definition) -> core.Prior:
        """作業の前の値と決定。"""
        return _prior(self.survey, self._before if core.record_home(found) == settings.REPO else None, found)

    def _existing(self, found: settings.Definition, now: core.Value) -> bool:
        """AI が記録してよいかを確かめ、決めた者の分からない値を残す決定かを返す。"""
        prior = self.prior(found)
        why = self.refusal(found, now, [prior])
        if why is not None:
            detail = (
                f"{found.key} は、{why}。AI の会話の中からは、人が質問で今の値を選んだときだけ記録する。"
                f"`ndf settings decide {found.key} {setting_choice.CHOICE_OPTION} <質問の ID>` を打つか、"
                f"人が自分の端末で `ndf settings decide {found.key} --reason <理由>` を打つ"
            )
            raise write.Refused("refused", detail)
        return core.is_existing(now, prior)

    def _premises(self, found: settings.Definition, names: Sequence[str]) -> dict[str, Any]:
        """前提の名前と今の値。知らない前提と、リポジトリの記録に PC の値を残す前提は断る。"""
        got = self.survey.premises(dict.fromkeys(names))
        unknown = [name for name in names if name not in got]
        if unknown:
            raise write.Refused(
                "invalid", f"{found.key} の知らない前提: {'・'.join(unknown)}。使えるのは {core.SETTING_PREMISE}<設定のキー>"
            )
        homes = {name: core.record_home(settings.definition(name.removeprefix(core.SETTING_PREMISE))) for name in names}
        personal = [name for name, home in homes.items() if home != settings.REPO]
        if personal and core.record_home(found) == settings.REPO:
            raise write.Refused("refused", f"{found.key} の前提 {'・'.join(personal)} は PC か個人の設定なので、リポジトリの記録に入れない")
        return got

    def _seen_facts(self, found: settings.Definition, seen: Mapping[str, Any]) -> dict[str, Any]:
        """決めるときに見た事実。今の値を調べられない事実と、今の値と違うものは断る。"""
        now = self.survey.facts
        unread = [name for name in seen if name not in now]
        if unread:
            usable = "・".join(now) or "無い"
            raise write.Refused(
                "invalid", f"{found.key} の前提の事実 {'・'.join(unread)} は、調べていないか読めない。今使えるのは {usable}"
            )
        wrong = [f"{name} は {value} でなく {now[name]}" for name, value in seen.items() if value != now[name]]
        if wrong:
            raise write.Refused("refused", f"{found.key} の前提の事実が、実際と違う: {'、'.join(wrong)}。今の事実を見て決め直す")
        return dict(seen)

    def _matched_paths(self, found: settings.Definition, value: core.Value) -> dict[str, str]:
        """今、当たるファイルがある値のパス。後で当たらなくなると見直すために、前提に残す。初めから当たらないパスは残さない。"""
        now = self.survey.path_premises(path_premise_names(found.key, value))
        return {name: seen for name, seen in now.items() if seen == SOME}


def _put_shared(survey: Survey, rows: Mapping[str, Any]) -> None:
    """リポジトリの設定の決定を、リポジトリの記録へ足す。"""
    change_record(survey.top, survey.main, lambda before: before._replace(decisions=with_fresh(before.decisions, rows)))


def _put_personal(survey: Survey, home: str, rows: Mapping[str, Any]) -> None:
    """PC と個人の設定の決定を、その PC のファイルへ足す。"""
    path = personal_path(survey.env)
    with write.settings_lock(path, None):
        data = read_personal(survey.env)
        section = data[home] if home == settings.PC else data[home].setdefault(str(survey.main), {})
        section.update(rows)
        write.replace_file(path, write.settings_text(data))


def put_rows(survey: Survey, rows: Mapping[str, dict[str, Any]]) -> None:
    """キー → 決定の行を、決定を残す所ごとに記録する。"""
    by_home: dict[str, dict[str, Any]] = {}
    for key, row in rows.items():
        by_home.setdefault(core.record_home(settings.definition(key)), {})[key] = row
    for home, fresh in by_home.items():
        if home == settings.REPO:
            _put_shared(survey, fresh)
        else:
            _put_personal(survey, home, fresh)


def shown_decisions(root: Path, keys: Iterable[str]) -> list[dict[str, Any]]:
    """記録した後の、`keys` の結果 JSON の項目。"""
    after = Survey(root)
    return [decision_item(after.judged(settings.definition(key))) for key in keys]


def record_decisions(root: Path, asked: Sequence[Asked], by: Optional[str], choice: Optional[str], read: ReadFacts) -> dict[str, Any]:
    """`asked` の全部を確かめてから記録する。"""
    survey = Survey(root)
    if any(one.facts for one in asked):
        read(survey)
    recorder = Recorder(survey, by)
    put_rows(survey, {one.key: recorder.row(one, choice) for one in asked})
    items = shown_decisions(root, [one.key for one in asked])
    return result.result(scopes.TOOL, result.OK, f"設定の決定を {len(items)} 個のキーで記録した", items, scopes.stamp())


def decide_keys(root: Path, order: Order, by: Optional[str], choice: Optional[str], read: ReadFacts) -> dict[str, Any]:
    """引数の決定を記録する。`choice` は、人が今の値を選んだ質問の ID。断る理由があれば、何も書かずに止まる。"""
    try:
        return record_decisions(root, _ordered(order, choice), by, choice, read)
    except setting_choice.Refused as exc:
        return write.refused_result(write.Refused("refused", f"{exc}。何も記録していない"))
    except (write.Refused, *STOPS) as exc:
        return write.refused_result(exc)


# --- 「NDF の設定を行うか」 ---


def record_setup(
    root: Path, answer: str, reason: Optional[str], choice: Optional[str], hub_of: setup_record.HubOf = setup_record.github_of
) -> dict[str, Any]:
    """「NDF の設定を行うか」への回答 `answer` を、理由と、まだ決めていない数とともに記録する。人の端末か、質問 `choice` での人の選択が
    あるときだけ受ける。断る理由があれば、何も書かずに止まる。

    人の選択は、記録を入れた後に使用済みにする。push に失敗しても、人に聞き直さずに同じ選択でやり直せる。"""
    try:
        survey = Survey(root)
        name, said, spend = _setup_answer(survey, answer, choice)
        undecided = core.state_counts(survey.judged_in(True))[core.UNDECIDED]
        part = setup_part(answer, name, (said, reason), undecided)
        row = {**part, "at": jsonl.now(), scopes.NDF_VERSION: identity.version_of(identity.ROOT)}
        text = setting_choice.setup_text(answer)
        where = setup_record.put_setup(survey.top, survey.main, row, text, hub_of)
        spend()
    except setting_choice.Refused as exc:
        return write.refused_result(write.Refused("refused", str(exc)))
    except (write.Refused, GitHubError, *STOPS) as exc:
        return write.refused_result(exc)
    summary = f"{text}。まだ決めていない設定は {undecided} 個。{where}"
    return result.result(scopes.TOOL, result.OK, summary, [], {**scopes.stamp(), "setup": answer, core.UNDECIDED: undecided})


def setup_part(answer: str, name: str, reasons: Iterable[Optional[str]], undecided: int) -> dict[str, Any]:
    """「NDF の設定を行うか」への `name` の回答の、記録する行の中身。理由は `reasons` の空でない始めの 1 つ。秘密の形なら `Refused`。"""
    why = next((one.strip() for one in reasons if one is not None and one.strip()), None)
    if why is not None:
        _refuse_secret(why, "「NDF の設定を行うか」")
    row = {"choice": answer, "by": {"kind": core.HUMAN, "name": name}, "undecided": undecided}
    return row if why is None else {**row, "reason": why}


def _setup_answer(survey: Survey, answer: str, choice: Optional[str]) -> tuple[str, Optional[str], Callable[[], None]]:
    """回答した人の名前・回答に添えた文・人の選択を使用済みにする処理。"""
    if choice is not None:
        picked = setting_choice.claim_setup(survey.main, answer, choice)
        said = picked.question["answer"]
        return said["by"] or write.writer_name(None), said["note"], picked.spend
    if window_kind.ai_session(survey.env):
        raise write.Refused(
            "refused",
            "「NDF の設定を行うか」は人が決める。AI の会話の中からは、人の選択なしに記録しない。人が自分の端末で "
            f"`ndf settings setup {answer} --reason <理由>` を打つか、質問で人が選んだ後に "
            f"`{setting_choice.CHOICE_OPTION} <質問の ID>` を付けて打つ",
        )
    return write.writer_name(None), None, lambda: None
